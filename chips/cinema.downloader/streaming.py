"""Downloader cached stream sessions (0.3.0, 2026-11-29). Design: Cinema's research/DOWNLOADER-ROADMAP-RESILIENT-STREAMING-2026-11-29.md.

One CachedSession per Play of a direct https source when Cinema's player connector can own it (cinema.player-resource/1
describe.session_capture). Cinema's connector asks read(offset, max, wait); this module answers from its RAM interval
store and fills that store AHEAD of the reader through Cinema's range IO (cinema.media-transfer/1 range_open/read/close).

What it owns (all policy, none of it in Cinema):
- the store: committed spans of ONE exact representation (the selected file's size and the validators seen at the first
  range), in memory only; accounting includes the in-flight range; never above memory_max. Consumed bytes outside the
  rewind window are dropped: in this mode no media byte is ever written to disk.
- demand: a read the player waits on comes first; then the nearest hole ahead of the cursor; then growing contiguous
  USABLE coverage ahead of it up to the forward target (bytes beyond a gap are not reserve). A read far from the cursor
  is a seek (a new generation: obsolete speculative work is cancelled; kept spans in the rewind or forward window stay),
  unless it is a small read in the file's first or last META_ZONE while the cursor is elsewhere (metadata: kept in a small
  allowance, the cursor does not move).
- request sizing: MIN_CHUNK after startup or a seek, doubling on clean delivery up to MAX_CHUNK, back to MIN_CHUNK after a
  failure. One range at a time.
- recovery: a stalled or dropped range is reopened at its first missing byte, conditioned on the representation's
  validators; Retry-After is honoured; a refused link is reacquired from the SAME provider (the executor's bounded
  reacquire) and used only when range_open with the recorded size AND validators succeeds. Without a strong ETag or
  Last-Modified a refreshed link cannot be proven to be the same bytes: the session then fails honestly (H2), nothing is
  spliced.
- release: everything ends on release(), the executor's stop or a fatal failure: the range is closed, the store freed.
- corrections (2026-11-29 review): the store holds non-overlapping bounded segments (no duplication from overlapping
  retention windows; no whole-cache copy per read), and back-off and Retry-After are a monotonic deadline that reads and
  seeks cannot shorten.

Python 3.8 (Kodi's): standard library only."""
import bisect
import threading
import time

MIN_CHUNK, MAX_CHUNK = 1 << 20, 8 << 20
MEMORY_MAX = 256 << 20
REWIND = 16 << 20
META_ALLOWANCE, META_ZONE, META_CHUNK = 8 << 20, 16 << 20, 1 << 20
READ_PIECE = 256 << 10
SEGMENT = 256 << 10                  # the store's largest segment (also the bound of a keep's boundary slice)
BACKOFF_FIRST, BACKOFF_MAX = 0.25, 4.0
MAX_ATTEMPTS = 12                     # consecutive failed ranges before the session fails


class Unavailable(Exception):
    """Not there yet: Cinema's connector closes early and the player reconnects."""


class Ended(Exception):
    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


class Store(object):
    """The RAM store (0.3.0 correction, 2026-11-29): NON-OVERLAPPING segments (start, bytes), sorted by start, each at most
    SEGMENT bytes. A committed piece is retained AS RECEIVED (Cinema's range_read answers at most 256 KiB; nothing is
    copied unless it overlaps what is already held or is longer than a segment). keep(ranges) takes the UNION of the
    ranges, keeps every segment inside it as the same object, slices at most the two boundary segments of each range
    (bounded scratch) and releases the rest: an unchanged keep copies no payload, and repeated keeps are idempotent.
    `bytes` is the retained payload exactly (Python's per-object overhead, a few dozen bytes per segment, is not in it).
    take() answers at most `most` bytes, joined from the segments (the only other copy, bounded by the read size)."""

    def __init__(self):
        self.starts, self.pieces = [], []
        self.bytes = 0
        self._kept = None                   # the normalized ranges of the last keep, until the next commit

    def _at(self, offset):
        i = bisect.bisect_right(self.starts, offset) - 1
        return i if i >= 0 and offset < self.starts[i] + len(self.pieces[i]) else None

    def available(self, offset):
        """How many bytes are committed contiguously from offset."""
        i, position = self._at(offset), offset
        while i is not None and i < len(self.starts) and self.starts[i] <= position < self.starts[i] + len(self.pieces[i]):
            position = self.starts[i] + len(self.pieces[i])
            i += 1
        return position - offset

    def take(self, offset, most):
        parts, position, left = [], offset, most
        i = self._at(offset)
        while i is not None and i < len(self.starts) and left > 0 and self.starts[i] <= position < self.starts[i] + len(self.pieces[i]):
            at = position - self.starts[i]
            part = memoryview(self.pieces[i])[at:at + left]
            parts.append(part)
            position += len(part)
            left -= len(part)
            i += 1
        return b''.join(parts)

    def first_missing(self, offset):
        return offset + self.available(offset)

    def next_start(self, offset):
        """The start of the first segment after offset (where a fetch from offset must stop), or None."""
        j = bisect.bisect_right(self.starts, offset)
        return self.starts[j] if j < len(self.starts) else None

    def commit(self, offset, data):
        """Adds the bytes at offset that are not held yet; what is already held stays as it was (the single commit path)."""
        if not isinstance(data, bytes):
            data = bytes(data)
        end, position = offset + len(data), offset
        while position < end:
            i = self._at(position)
            if i is not None:
                position = self.starts[i] + len(self.pieces[i])
                continue
            nxt = self.next_start(position)
            stop = end if nxt is None else min(end, nxt)
            whole = position == offset and stop == end
            piece = data if whole else data[position - offset:stop - offset]
            for at in range(0, len(piece), SEGMENT):
                part = piece if len(piece) <= SEGMENT else piece[at:at + SEGMENT]
                self._insert(position + at, part)
            position = stop
        self._kept = None

    def _insert(self, offset, piece):
        j = bisect.bisect_left(self.starts, offset)
        self.starts.insert(j, offset)
        self.pieces.insert(j, piece)
        self.bytes += len(piece)

    @staticmethod
    def union(ranges):
        merged = []
        for a, b in sorted((a, b) for a, b in ranges if b > a):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [(a, b) for a, b in merged]

    def keep(self, ranges):
        """Releases every committed byte outside the UNION of the given [start, end) ranges."""
        ranges = self.union(ranges)
        if ranges == self._kept:
            return                          # nothing was committed since the same keep: nothing to do
        starts, pieces, total, r = [], [], 0, 0
        for start, piece in zip(self.starts, self.pieces):
            stop = start + len(piece)
            while r < len(ranges) and ranges[r][1] <= start:
                r += 1
            k = r
            while k < len(ranges) and ranges[k][0] < stop:
                lo, hi = max(start, ranges[k][0]), min(stop, ranges[k][1])
                part = piece if (lo, hi) == (start, stop) else piece[lo - start:hi - start]   # a boundary: one bounded slice
                starts.append(lo)
                pieces.append(part)
                total += len(part)
                k += 1
        self.starts, self.pieces, self.bytes, self._kept = starts, pieces, total, ranges

    @property
    def spans(self):
        """The contiguous runs held, [start, length] (a view for reports and tests)."""
        runs = []
        for start, piece in zip(self.starts, self.pieces):
            if runs and runs[-1][0] + runs[-1][1] == start:
                runs[-1][1] += len(piece)
            else:
                runs.append([start, len(piece)])
        return runs

    @property
    def segments(self):
        return len(self.starts)

    def clear(self):
        self.starts, self.pieces, self.bytes, self._kept = [], [], 0, None


class CachedSession(object):
    def __init__(self, session, request, media, size, validators, reacquire, memory_max=None, sleep=time.sleep, log=lambda t: None,
                 clock=time.monotonic):
        """media: the executor's cinema.media-transfer/1 handle; reacquire(request) -> a fresh request for the same selection
        or None (the executor's bounded reacquisition; raises when the provider now offers another file)."""
        self.session, self.request, self.media, self.size = session, request, media, size
        self.validators = {k: v for k, v in (validators or {}).items() if v}
        self.reacquire, self.sleep, self.log, self.clock = reacquire, sleep, log, clock
        self.not_before = 0.0               # no origin request before this (monotonic): Retry-After and back-off
        self.memory_max = max(memory_max or MEMORY_MAX, 4 * MAX_CHUNK + REWIND + META_ALLOWANCE)
        self.forward = self.memory_max - REWIND - META_ALLOWANCE - MAX_CHUNK
        self.store = Store()
        self.cond = threading.Condition()
        self.cursor = None                  # the playback reader's position
        self.generation = 0
        self.waiting = []                   # (offset, generation) a reader waits on, newest last
        self.meta_next = None               # where the last metadata read ended
        self.readers = {}                   # reader -> (playback, generation) when it was first seen
        self.refusals = 0                   # link refusals since the last good range
        self.meta = []                      # metadata ranges [start, end) kept, newest last
        self.inflight = 0
        self.chunk = MIN_CHUNK
        self.state, self.code = 'ready', None
        self.fetch = None
        self.stats = dict(fetched=0, ranges=0, cancelled=0, reconnects=0, refreshed=0, peak=0)
        self.thread = threading.Thread(target=self._run, name='downloader-stream', daemon=True)
        self.thread.start()

    # ---- the reader side (Cinema's connector) --------------------------------------------------------------------------
    def read(self, offset, most, wait, reader=None):
        """reader: the connection these bytes are for (Cinema's connector numbers each request). Only a NEW reader is
        classified (continue, metadata or seek); a later read of the same reader continues it, and a reader superseded
        by a seek is still served but never moves the cursor or steers the fetcher."""
        if not 0 <= offset < self.size:
            raise Ended('out_of_range')
        deadline = time.monotonic() + max(0.0, wait)
        with self.cond:
            if self.state != 'ready':
                raise Ended(self.code or 'session_ended')
            known = self.readers.get(reader) if reader is not None else None
            if known is None:
                playback = self._classify(offset, most)
                generation = self.generation
                if reader is not None:
                    self.readers[reader] = (playback, generation)
                    while len(self.readers) > 16:
                        self.readers.pop(next(iter(self.readers)))
            else:
                playback, generation = known
            current = generation == self.generation
            playback = playback and current
            wait_entry = (offset, generation)
            self.waiting.append(wait_entry)
            self.cond.notify_all()
            try:
                while self.store.available(offset) == 0:
                    if self.state != 'ready':
                        raise Ended(self.code or 'session_ended')
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise Unavailable()
                    self.cond.wait(min(left, 0.5))
            finally:
                self.waiting.remove(wait_entry)
            data = self.store.take(offset, min(most, READ_PIECE * 4))
            if playback and generation == self.generation:   # a seek while it waited makes it a superseded reader
                self.cursor = offset + len(data)
                self._evict()
            else:
                self.meta_next = offset + len(data)
            self.cond.notify_all()
            return data

    def _classify(self, offset, most):
        """True for the playback reader; False for a metadata read (the cursor stays). A far read is a seek."""
        if self.cursor is None:
            self.cursor = offset
            return True
        frontier = self.store.first_missing(self.cursor)
        if self.cursor - REWIND <= offset <= max(frontier, self.cursor) + MIN_CHUNK:
            return True
        zone = self._zone(offset)
        if zone is not None and zone != self._zone(self.cursor) and offset != self.meta_next:
            # A small read at the other end of the file (an index or header) while playback is elsewhere: kept in the
            # metadata allowance; the cursor stays. A second read continuing it is playback there (a seek, below).
            self.meta = [r for r in self.meta if not (r[0] <= offset < r[1])]
            self.meta.append((offset, min(self.size, offset + META_CHUNK)))
            while sum(b - a for a, b in self.meta) > META_ALLOWANCE:
                self.meta.pop(0)
            return False
        self.generation += 1                # a seek: obsolete speculative work ends
        self.cursor = offset
        self.chunk = MIN_CHUNK
        self._evict()
        return True

    def _zone(self, offset):
        return 'head' if offset < META_ZONE else 'tail' if offset >= self.size - META_ZONE else None

    def _window(self):
        return (max(0, self.cursor - REWIND), min(self.size, self.cursor + self.forward)) if self.cursor is not None else (0, 0)

    def _evict(self):
        ranges = [self._window()] + list(self.meta) + [(o, min(self.size, o + META_CHUNK)) for o, g in self.waiting if g == self.generation]
        self.store.keep(ranges)

    # ---- the fetcher -----------------------------------------------------------------------------------------------------
    def _target(self):
        """(start, end, generation) of the next range to fetch, or None when there is nothing to do now."""
        for offset, generation in reversed(self.waiting):   # the newest wait first: that is what the player reads now
            if generation != self.generation:
                continue                                    # a reader from before a seek (its connection is going away)
            if self.store.available(offset) == 0:
                return self._span(offset, META_CHUNK if offset != self.cursor and not self._in_window(offset) else self.chunk)
        if self.cursor is None:
            return self._span(0, MIN_CHUNK) if self.store.bytes == 0 else None   # the file's start, before the first read
        start = self.store.first_missing(self.cursor)
        if start >= self.size or start - self.cursor >= self.forward:
            return None
        return self._span(start, self.chunk)

    def _in_window(self, offset):
        lo, hi = self._window()
        return lo <= offset < hi

    def _span(self, start, length):
        end = min(self.size, start + length)
        nxt = self.store.next_start(start)
        if nxt is not None:
            end = min(end, nxt)
        if self.store.bytes + (end - start) > self.memory_max:
            self._evict()
            if self.store.bytes + (end - start) > self.memory_max:
                end = start + max(0, self.memory_max - self.store.bytes)
        return (start, end - 1, self.generation) if end > start else None

    def _run(self):
        failures, backoff = 0, BACKOFF_FIRST
        while True:
            with self.cond:
                while self.state == 'ready':
                    target = self._target()
                    if target is not None:
                        break
                    self.cond.wait(0.5)
                if self.state != 'ready':
                    return
                self.inflight = target[1] - target[0] + 1
            try:
                outcome = self._fetch(*target)
            except Exception:                  # the instance ended (its handles refuse) or Cinema's IO went away
                outcome = 'ended' if self.state != 'ready' else self._fail('failed')
            with self.cond:
                self.inflight = 0
                self.stats['peak'] = max(self.stats['peak'], self.store.bytes)
            if outcome in ('done', 'superseded'):
                failures, backoff = 0, BACKOFF_FIRST
                if outcome == 'done':
                    self.chunk = min(MAX_CHUNK, self.chunk * 2)
                continue
            if outcome == 'ended':
                return
            failures += 1
            self.chunk = MIN_CHUNK
            server_wait = isinstance(outcome, (int, float)) and not isinstance(outcome, bool)
            if failures > MAX_ATTEMPTS:
                return self._fail('rate_limited' if server_wait else 'network')
            wait = outcome if server_wait else backoff
            backoff = min(BACKOFF_MAX, backoff * 2)
            self._cool_down(wait)

    def _cool_down(self, seconds):
        """No range is asked of the origin before a MONOTONIC deadline: a reader's notification, a seek or a metadata read
        wakes this wait but never shortens it (0.3.0 correction: a Retry-After was cut short by every read). Only release(),
        stop or a failure end it at once."""
        with self.cond:
            self.stats['reconnects'] += 1
            self.not_before = max(self.not_before, self.clock() + seconds)
            while self.state == 'ready':
                left = self.not_before - self.clock()
                if left <= 0:
                    return
                self.cond.wait(min(left, 0.25))

    def _fetch(self, start, end, generation):
        """'done', 'superseded' (a seek made it obsolete), 'ended', 'failed', or seconds to wait (Retry-After)."""
        answer = self.media.range_open({'request': self.request, 'start': start, 'end': end, 'expect_size': self.size,
                                        'validators': self.validators})
        value = answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None
        if value is None:
            return 'failed' if (answer or {}).get('code') in ('busy', None) else self._fail((answer or {}).get('code') or 'failed')
        outcome = value.get('outcome')
        if outcome == 'link_refused':
            return self._refresh()
        if outcome == 'rate_limited':
            return float(value.get('retry_after') or BACKOFF_MAX)
        if outcome in ('validator_changed', 'size_changed'):
            return self._fail('content_changed')
        if outcome in ('range_ignored', 'content_range_mismatch', 'unsatisfiable', 'address_refused', 'http_status'):
            return self._fail('unsupported_range' if outcome != 'address_refused' else 'link_refused')
        if outcome != 'ok':
            return 'failed'
        if not self.validators:
            self.validators = {k: v for k, v in (value.get('validators') or {}).items() if v}
        self.refusals = 0
        fetch, position = value['fetch'], start
        with self.cond:
            self.fetch = fetch
            self.stats['ranges'] += 1
        try:
            while position <= end:
                with self.cond:
                    if self.state != 'ready':
                        return 'ended'
                    if generation != self.generation and not self._wanted(position):
                        self.stats['cancelled'] += 1
                        return 'superseded'
                piece = self.media.range_read({'fetch': fetch, 'max': READ_PIECE})
                got = piece.get('value') if isinstance(piece, dict) and piece.get('state') == 'ok' else None
                if got is None or got.get('outcome') != 'ok' or not got.get('data'):
                    return 'failed' if position <= end else 'done'
                data = got['data']
                with self.cond:
                    if self.state != 'ready':
                        return 'ended'
                    self.store.commit(position, data)
                    self.stats['fetched'] += len(data)
                    self.inflight = max(0, self.inflight - len(data))
                    self.stats['peak'] = max(self.stats['peak'], self.store.bytes + self.inflight)
                    self.cond.notify_all()
                position += len(data)
                if got.get('done'):
                    break
            return 'done'
        finally:
            with self.cond:
                self.fetch = None
            try:
                self.media.range_close({'fetch': fetch})
            except Exception:
                pass

    def _wanted(self, position):
        """Whether bytes at position still serve the reader after a seek (in its window or a wait)."""
        return self._in_window(position) or any(o <= position < o + META_CHUNK for o, g in self.waiting if g == self.generation)

    def _refresh(self):
        """The link was refused: one bounded reacquisition, used only if the representation is provably the same."""
        if not self.validators:
            return self._fail('link_changed')          # H2: nothing proves a refreshed link serves the same bytes
        self.refusals += 1
        if self.refusals > 1:
            return self._fail('link_refused')          # refused again right after a reacquisition
        try:
            fresh = self.reacquire(self.request)
        except Exception:
            return self._fail('content_changed')
        if fresh is None:
            return self._fail('link_refused')
        with self.cond:
            self.request = fresh
            self.stats['refreshed'] += 1
        return 'failed'                                 # retried at once: range_open with the recorded size and validators

    def _fail(self, code):
        with self.cond:
            if self.state == 'ready':
                self.state, self.code = 'failed', code
                self.log('stream session failed: %s' % code)
            self.store.clear()
            self.cond.notify_all()
        return 'ended'

    def release(self):
        with self.cond:
            if self.state == 'ready':
                self.state, self.code = 'released', 'session_ended'
            self.store.clear()
            self.meta, self.cursor = [], None
            self.cond.notify_all()

    def status(self):
        with self.cond:
            reserve = self.store.first_missing(self.cursor) - self.cursor if self.cursor is not None else 0
            return dict(mode='cached', state=self.state if self.state != 'ready' else 'ready', reserve_bytes=max(0, reserve),
                        memory_bytes=self.store.bytes, code=self.code)
