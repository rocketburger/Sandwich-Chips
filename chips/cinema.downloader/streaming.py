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
- 0.3.2 (2026-11-29), adaptive parallel ranges: one coordinator per session and two FIXED workers. Each worker claims a
  range (single-flight, gap-aware, never overlapping a held span or another live claim) and every claim is reserved
  against the SAME per-stream memory budget, so retained plus reserved bytes stay within it whatever the worker count.
  A second fetch starts only for an established representation (its validator is known), only while one fetch was
  saturated under demand (the player waited, or the usable reserve shrank), and only if a spare slot is free among the
  executor's sessions (StreamSlots; Cinema's pool is 3 per module). It must raise USABLE delivery (how fast the
  contiguous ready edge advances; bytes beyond a gap do not count) by ADAPT_GAIN within ADAPT_TRIAL windows, and a trial
  window below the one-fetch rate ends it at once, or the stream goes back to one fetch for a hold that doubles (bounded); any
  pushback (busy, Retry-After, a network failure) goes back to one at once. A waiting read preempts speculative work; a
  seek cancels and closes obsolete fetches, and their late bytes are discarded; a refused link is reacquired ONCE for all
  workers (a revision), and Retry-After or back-off is one barrier for every worker that nothing shortens.
- corrections (2026-11-29 review): the store holds non-overlapping bounded segments (no duplication from overlapping
  retention windows; no whole-cache copy per read), and back-off and Retry-After are a monotonic deadline that reads and
  seeks cannot shorten.
- 0.4.0 (2026-11-29, Step 2: shared bytes for the SAME representation; the executor decides that it is the same):
  - a SAVE CONSUMER (attach_save / save_take / detach_save) reads committed bytes with its OWN linear position: it never
    moves the playback cursor, never preempts a playback read, and its holes are fetched through the SAME claims, workers,
    slots and memory budget (single-flight; no second payload cache). Playback demand comes first; while playback's ready
    reserve is below SAVE_YIELD its read-ahead also comes first; then a save's waiting hole; then the rest. A save keeps
    at most SAVE_KEEP bytes from its position (bounded retention); bytes evicted before it took them are fetched again,
    counted as save_refetched (explicit evidence, never silent).
  - a PARTIAL BACKING (set_backing): the durable bytes of a save of the same representation, read through Cinema's job-owned
    partial read; the player is served those from the file instead of fetching them again, and the fetcher treats them as held.
  - stop of playback (release_playback) ends ONLY the playback reader: a deliberate save attached keeps the session for
    itself (without a playback window); release() still ends everything (the executor's stop, owner gone).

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
SAVE_KEEP = 16 << 20                  # 0.4.0: bytes kept (and fetched ahead, without playback) from a save consumer's position
SAVE_YIELD = 16 << 20                 # 0.4.0: below this ready playback reserve, playback read-ahead outranks a save's hole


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


PARALLEL_MAX = 2                      # at most two fetches per stream (0.3.2)
ADAPT_WINDOW = 1.0                    # seconds of observation behind each adaptation decision
ADAPT_TRIAL = 2                       # windows a second fetch is given to prove it raises delivery
ADAPT_GAIN = 1.25                     # ... by at least this factor over one fetch's measured delivery
ADAPT_LOSS = 0.75                     # a trial window this far below one fetch's rate is a clear loss: stop at once
SATURATED = 0.8                       # the first fetch was active this share of a window: one connection is the limit
HOLD_MIN, HOLD_MAX = 4.0, 60.0        # after a second fetch did not help, or the origin pushed back: no new trial before
BUSY_WAIT, BUSY_LIMIT = 0.25, 120     # Cinema's stream pool was full: wait, never count it as a source failure (bounded)


class StreamSlots(object):
    """The EXTRA fetch slots shared by all cached sessions of one executor. Cinema's range pool allows 3 open fetches per
    module (6 in all); each session's FIRST fetch always has its own slot (at most MAX_CACHED sessions), and a second fetch
    takes a spare slot only when one is free, never waiting for it: no session can be starved by another's extra work."""

    def __init__(self, spare=1):
        self.lock = threading.Lock()
        self.spare = spare
        self.held = {}

    def take(self, owner):
        with self.lock:
            if self.spare <= 0:
                return False
            self.spare -= 1
            self.held[owner] = self.held.get(owner, 0) + 1
            return True

    def give(self, owner):
        with self.lock:
            if self.held.get(owner, 0) > 0:
                self.held[owner] -= 1
                self.spare += 1


class CachedSession(object):
    def __init__(self, session, request, media, size, validators, reacquire, memory_max=None, sleep=time.sleep, log=lambda t: None,
                 clock=time.monotonic, slots=None, backing=None, lineage=None):
        """media: the executor's cinema.media-transfer/1 handle; reacquire(request) -> a fresh request for the same selection
        or None (the executor's bounded reacquisition; raises when the provider now offers another file). slots: the
        executor's StreamSlots (a private one when absent)."""
        self.session, self.request, self.media, self.size = session, request, media, size
        self.validators = {k: v for k, v in (validators or {}).items() if v}
        self.reacquire, self.sleep, self.log, self.clock = reacquire, sleep, log, clock
        self.slots = slots or StreamSlots(1)
        self.not_before = 0.0               # no origin request before this (monotonic): Retry-After and back-off, all workers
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
        self.claims = {}                    # worker -> its claim: {start, end, position, generation, revision, fetch, cancelled}
        self.closing = []                   # fetch handles to close outside the lock (seek, preemption, release)
        self.revision, self.refreshing = 0, False
        self.chunk = MIN_CHUNK
        self.failures, self.backoff, self.busy = 0, BACKOFF_FIRST, 0
        # adaptation: how many fetches may run, and what was observed
        self.parallel, self.hold, self.hold_until = 1, HOLD_MIN, 0.0
        self.base_rate, self.trial, self.trial_done = None, [], 0
        self._window_reset(clock())
        self.state, self.code = 'ready', None
        self.stats = dict(fetched=0, ranges=0, cancelled=0, reconnects=0, refreshed=0, peak=0, escalations=0, downshifts=0,
                          busy=0, max_parallel=0, discarded=0, save_served=0, save_fetched=0, save_refetched=0, from_partial=0,
                          backing_discarded=0)
        # 0.4.0 correction (R1): the source lineages THIS session validated itself (its opening request, probed by Cinema's
        # IO, and every request a range_open then accepted under the recorded size and validators: a reacquired link
        # joins only that way). In memory only: a fingerprint, never an address.
        self.lineage_of = lineage
        self.lineage = {lineage(request)} if lineage else set()
        # 0.4.0: save consumers, the playback reader's presence, the partial backing, and every span ever committed (merged
        # runs: the evidence of a refetch after eviction)
        self.saves = {}                     # job -> {'position': int}
        self.save_waiting = []              # offsets save consumers wait on, newest last
        self.playback = True
        self.backing, self.backing_reach = (backing[0], max(0, int(backing[1]))) if backing else (None, 0)   # before any worker
        self.seen = []                      # merged [start, end) runs ever committed
        self._reason = 'playback'           # what the last _target served (claims record it)
        self.threads = [threading.Thread(target=self._worker, args=(i,), name='downloader-stream-%d' % i, daemon=True)
                        for i in range(PARALLEL_MAX)]
        self.thread = self.threads[0]
        for thread in self.threads:
            thread.start()

    @property
    def inflight(self):
        """Bytes reserved for ranges in flight, ALL workers (what is not committed yet)."""
        return sum(c['end'] - c['position'] + 1 for c in self.claims.values())

    @property
    def established(self):
        """The representation is pinned (its size and a validator), so more than one fetch may read it."""
        return bool(self.validators)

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
            data = None
            if self.store.available(offset) == 0 and self._backed(offset):
                data = self._backing_read(offset, min(most, READ_PIECE * 4))   # 0.4.0: a save's durable bytes, not fetched again
            if data:
                self.stats['from_partial'] += len(data)
            else:
                wait_entry = (offset, generation)
                self.waiting.append(wait_entry)
                if current and self.store.available(offset) == 0:
                    self._preempt_for(offset)
                self._close_pending()
                self.cond.notify_all()
                try:
                    while self.store.available(offset) == 0:
                        if self.state != 'ready':
                            raise Ended(self.code or 'session_ended')
                        if playback:
                            self.win_waited = True      # the player waited: demand outran delivery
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

    # ---- 0.4.0: the partial backing (a save's durable bytes of the same representation) ------------------------------------
    def set_backing(self, backing, reach):
        """backing.read(offset, most) -> (bytes, durable) from Cinema's job-owned partial read; reach: its durable length now.
        The executor sets it only for a save of the SAME representation (same selection, size and validators)."""
        with self.cond:
            self.backing, self.backing_reach = backing, max(0, int(reach))
            self.cond.notify_all()

    def _backed(self, offset):
        return self.backing is not None and 0 <= offset < self.backing_reach

    def _backing_read(self, offset, most):
        """Called with the lock held; the IO runs without it. Answers bytes or None (the backing is then dropped)."""
        backing = self.backing
        self.cond.release()
        try:
            try:
                data, durable = backing.read(offset, most)
            except Exception:
                data, durable = None, None
        finally:
            self.cond.acquire()
        if self.state != 'ready' or self.backing is not backing:
            # Late bytes of an ended session, or of a backing replaced or dropped meanwhile: discarded, as late network
            # bytes are (never answered). The caller then fetches (still authorized) or ends.
            if data:
                self.stats['backing_discarded'] += len(data)
            return None
        if not data:
            self.backing, self.backing_reach = None, 0     # gone (another representation, cancelled, revoked): fetch as before
        elif type(durable) is int:
            self.backing_reach = max(self.backing_reach, durable)
        return data or None

    # ---- 0.4.0: save consumers (a linear reader with its own position; never the playback cursor) ---------------------------
    def attach_save(self, job, position):
        with self.cond:
            if self.state != 'ready':
                raise Ended(self.code or 'session_ended')
            self.saves[job] = dict(position=position)
            self.cond.notify_all()

    def detach_save(self, job):
        with self.cond:
            self.saves.pop(job, None)
            alone = not self.saves and not self.playback
            self.cond.notify_all()
        if alone:
            self.release()

    def save_take(self, job, offset, most, wait):
        """Committed bytes at offset for the save `job` (at most `most`), waiting at most `wait` s for them. Its hole is
        fetched after playback's demand (see _target); it never moves the cursor and never preempts a playback read."""
        if not 0 <= offset < self.size:
            raise Ended('out_of_range')
        deadline = time.monotonic() + max(0.0, wait)
        with self.cond:
            if self.state != 'ready' or job not in self.saves:
                raise Ended(self.code or 'session_ended')
            self.saves[job]['position'] = offset
            self._evict()
            self.save_waiting.append(offset)
            self.cond.notify_all()
            try:
                while self.store.available(offset) == 0:
                    if self.state != 'ready' or job not in self.saves:
                        raise Ended(self.code or 'session_ended')
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise Unavailable()
                    self.cond.wait(min(left, 0.5))
            finally:
                self.save_waiting.remove(offset)
            data = self.store.take(offset, min(most, self.size - offset))
            self.saves[job]['position'] = offset + len(data)
            self.stats['save_served'] += len(data)
            self._evict()
            self.cond.notify_all()
            return data

    def release_playback(self):
        """The player's session ended: ONLY its reader goes (its window, metadata and waits); a deliberate save attached
        keeps the session for itself. Without one, everything ends (release). Returns whether the session lives on."""
        with self.cond:
            if not self.saves or self.state != 'ready':
                alone = True
            else:
                alone = False
                self.playback, self.cursor, self.meta, self.readers = False, None, [], {}
                self.generation += 1                 # playback's speculative work is obsolete; a save's is still wanted
                for claim in self.claims.values():
                    if not self._wanted(claim['position']):
                        self._cancel(claim)
                self._evict()
                self.cond.notify_all()
                self._close_pending()
        if alone:
            self.release()
        return not alone

    def _save_windows(self):
        return [(s['position'], min(self.size, s['position'] + SAVE_KEEP)) for s in self.saves.values()]

    def _seen_add(self, start, end):
        runs = Store.union(self.seen + [(start, end)])
        self.seen = [list(r) for r in runs][-512:]

    def _seen_overlap(self, start, end):
        return sum(max(0, min(end, b) - max(start, a)) for a, b in self.seen)

    def _classify(self, offset, most):
        """True for the playback reader; False for a metadata read (the cursor stays). A far read is a seek."""
        if self.cursor is None:
            self.cursor = offset
            return True
        frontier = self._free_from(self.cursor)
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
        self.generation += 1                # a seek: obsolete speculative work ends, its fetches are closed now
        self.cursor = offset
        self.chunk = MIN_CHUNK
        self._window_reset(self.clock())    # observations across a seek say nothing about delivery
        for claim in self.claims.values():
            if not self._wanted(claim['position']):
                self._cancel(claim)
        self._evict()
        return True

    def _zone(self, offset):
        return 'head' if offset < META_ZONE else 'tail' if offset >= self.size - META_ZONE else None

    def _window(self):
        return (max(0, self.cursor - REWIND), min(self.size, self.cursor + self.forward)) if self.cursor is not None else (0, 0)

    def _evict(self):
        ranges = [self._window()] + list(self.meta) + [(o, min(self.size, o + META_CHUNK)) for o, g in self.waiting if g == self.generation]
        ranges += self._save_windows()                           # 0.4.0: each save keeps at most SAVE_KEEP from its position
        self.store.keep(ranges)

    def _in_window(self, offset):
        lo, hi = self._window()
        return lo <= offset < hi

    def _wanted(self, position):
        """Whether bytes at position still serve the reader after a seek (in its window or a current wait)."""
        return (self._in_window(position) or any(o <= position < o + META_CHUNK for o, g in self.waiting if g == self.generation)
                or any(a <= position < b for a, b in self._save_windows()))

    # ---- claims: single-flight, gap-aware reservations of the same memory budget -----------------------------------------
    def _claimed(self, position):
        return next((c for c in self.claims.values() if c['position'] <= position <= c['end'] and not c['cancelled']), None)

    def _free_from(self, position):
        """The first byte at or after position that is neither held nor claimed by a live fetch."""
        while position < self.size:
            position = self.store.first_missing(position)
            if self._backed(position):
                position = self.backing_reach            # 0.4.0: a save's durable bytes are held, not fetched again
                continue
            claim = self._claimed(position)
            if claim is None:
                return position
            position = claim['end'] + 1
        return position

    def _bound(self, start):
        """Where a range from start must stop: the next held span or the next live claim (no overlap)."""
        stops = [self.store.next_start(start)] + [c['position'] for c in self.claims.values() if c['position'] > start and not c['cancelled']]
        stops = [s for s in stops if s is not None]
        return min(stops) if stops else self.size

    def _span(self, start, length):
        end = min(self.size, start + length, self._bound(start))
        if self.store.bytes + self.inflight + (end - start) > self.memory_max:
            self._evict()
            room = self.memory_max - self.store.bytes - self.inflight
            end = start + max(0, min(end - start, room))
        return (start, end - 1) if end > start else None

    def _target(self):
        """(start, end) of the next range for a free worker, or None: a current-generation wait no live fetch covers comes
        first (the newest first), then the file's start before the first read, then the nearest gap ahead of the cursor."""
        self._reason = 'playback'
        for offset, generation in reversed(self.waiting):
            if generation != self.generation or self.store.available(offset) or self._claimed(offset) or self._backed(offset):
                continue
            return self._span(offset, META_CHUNK if offset != self.cursor and not self._in_window(offset) else self.chunk)
        # 0.4.0: playback read-ahead outranks a save while its ready reserve is low
        if self.playback and self.cursor is not None and self._reserve() < SAVE_YIELD:
            span = self._ahead()
            if span is not None:
                return span
        self._reason = 'save'
        for offset in reversed(self.save_waiting):
            if self.store.available(offset) or self._claimed(offset):
                continue
            start = self._free_from(offset)
            if start < self.size and start < offset + SAVE_KEEP:
                return self._span(start, self.chunk)
        if self.saves and (not self.playback or self.cursor is None):
            # Without a playback reader the save drives read-ahead, bounded by its own keep window
            lowest = min(s['position'] for s in self.saves.values())
            start = self._free_from(lowest)
            if start < self.size and start < lowest + SAVE_KEEP:
                return self._span(start, self.chunk)
            return None
        self._reason = 'playback'
        if self.cursor is None:
            if self.store.bytes == 0 and not self.claims and self.playback:
                start = self._free_from(0)               # 0.4.0: a save's durable bytes are not fetched again at startup
                return self._span(start, MIN_CHUNK) if start < self.size else None
            return None
        return self._ahead()

    def _ahead(self):
        start = self._free_from(self.cursor)
        if start >= self.size or start - self.cursor >= self.forward:
            return None
        return self._span(start, self.chunk)

    def _cancel(self, claim):
        if not claim['cancelled']:
            claim['cancelled'] = True
            self.stats['cancelled'] += 1
            if claim['fetch'] is not None:
                self.closing.append(claim['fetch'])

    def _preempt_for(self, offset):
        """A wait no live fetch covers, with every allowed worker busy on speculative ranges: the speculative claim farthest
        ahead is cancelled (its fetch closed), so the waiting read is served next."""
        if self._claimed(offset):
            return
        busy = [c for c in self.claims.values() if not c['cancelled']]
        if len(busy) < self._allowed():
            return
        speculative = [c for c in busy if not any(c['position'] <= o <= c['end'] for o, g in self.waiting if g == self.generation)]
        if speculative:
            self._cancel(max(speculative, key=lambda c: c['position']))

    def _close_pending(self):
        """Closes the collected fetch handles OUTSIDE the lock (the cond is re-taken after); a blocked read then ends."""
        if not self.closing:
            return
        handles, self.closing = self.closing, []
        self.cond.release()
        try:
            for fetch in handles:
                try:
                    self.media.range_close({'fetch': fetch})
                except Exception:
                    pass
        finally:
            self.cond.acquire()

    # ---- adaptation (bounded; from what was actually observed) ---------------------------------------------------------
    def _allowed(self):
        return self.parallel if self.established else 1

    def _window_reset(self, now):
        self.win_start, self.win_bytes, self.win_active, self.win_waited = now, 0, [0.0] * PARALLEL_MAX, False
        self.win_reserve, self.win_frontier = None, None

    def _frontier(self):
        """The contiguous ready edge: the cursor plus its usable reserve (what the player can read without a gap)."""
        return self.cursor + self._reserve() if self.cursor is not None else 0

    def _reserve(self):
        """Contiguous USABLE bytes ready ahead of the cursor (bytes beyond a gap are not reserve)."""
        return self.store.available(self.cursor) if self.cursor is not None else 0

    def _adapt(self):
        """At the end of each observation window: delivered bytes per second, how busy the first fetch was, and whether
        the player waited or the usable reserve shrank. One fetch saturated under demand -> try a second (not during a
        hold); a second that did not raise delivery by ADAPT_GAIN within ADAPT_TRIAL windows -> back to one, with a
        growing hold; no demand -> back to one, without penalty."""
        now = self.clock()
        if self.win_reserve is None:
            self.win_reserve, self.win_frontier = self._reserve(), self._frontier()
        elapsed = now - self.win_start
        if elapsed < ADAPT_WINDOW:
            return
        # USABLE delivery: how fast the contiguous ready edge advanced (bytes beyond a gap do not count). A second fetch
        # that only fills ahead while slowing the range the player needs next (a shared, aggregate-limited origin) shows
        # here as no gain, and is dropped.
        rate = max(0, self._frontier() - self.win_frontier) / elapsed
        saturated = self.win_active[0] / elapsed >= SATURATED
        reserve = self._reserve()
        pressure = self.win_waited or (reserve < self.win_reserve and reserve < self.forward)
        if self.parallel == 1:
            if self.established and pressure and saturated and now >= self.hold_until:
                self.parallel, self.base_rate, self.trial, self.trial_done = 2, rate, [], 0
                self.stats['escalations'] += 1
                self.cond.notify_all()
        else:
            if not pressure:
                self.parallel, self.trial = 1, []           # nothing to gain now: back to one, no penalty
            else:
                self.trial.append(rate)
                # Progress with two fetches is lumpy (the ready edge jumps when the nearer range completes), so a trial
                # is judged once the second fetch has completed a range (at most 4 x ADAPT_TRIAL windows); only a clear
                # loss ends it before that.
                judged = len(self.trial) >= ADAPT_TRIAL and (self.trial_done > 0 or len(self.trial) >= 4 * ADAPT_TRIAL)
                if self.base_rate is not None and rate < self.base_rate * ADAPT_LOSS:
                    self._downshift()
                elif judged:
                    average = sum(self.trial) / len(self.trial)
                    if self.base_rate is not None and average < self.base_rate * ADAPT_GAIN:
                        self._downshift()
                    else:
                        self.hold = HOLD_MIN                # it helps: keep two, and forget past holds
        self._window_reset(now)
        self.win_reserve, self.win_frontier = reserve, self._frontier()

    def _downshift(self):
        """Back to one fetch, and no new trial before a hold that doubles each time (bounded): pushback or no gain."""
        if self.parallel > 1:
            self.stats['downshifts'] += 1
            for index, claim in self.claims.items():
                if index > 0 and not any(claim['position'] <= o <= claim['end'] for o, g in self.waiting if g == self.generation):
                    self._cancel(claim)             # its speculative rest would keep sharing the origin with what the player needs
        self.parallel, self.trial = 1, []
        self.hold_until = self.clock() + self.hold
        self.hold = min(HOLD_MAX, self.hold * 2)

    # ---- the workers ---------------------------------------------------------------------------------------------------
    def _worker(self, index):
        while True:
            with self.cond:
                claim, extra = None, False
                while self.state == 'ready':
                    self._adapt()
                    if index >= self._allowed() or self.clock() < self.not_before:
                        self.cond.wait(0.25)       # not allowed now, or the shared barrier (Retry-After, back-off) holds
                        continue
                    span = self._target()
                    if span is None:
                        self.cond.wait(0.25)
                        continue
                    if index > 0:
                        if not self.slots.take(self):
                            self.cond.wait(0.25)   # no spare slot among the sessions: one fetch here, no waiting for it
                            continue
                        extra = True
                    now = self.clock()
                    for_save = self._reason == 'save'
                    claim = dict(start=span[0], end=span[1], position=span[0], generation=self.generation, revision=self.revision,
                                 request=self.request, fetch=None, cancelled=False, last=now, for_save=for_save)
                    if for_save:
                        self.stats['save_refetched'] += self._seen_overlap(span[0], span[1] + 1)   # committed once, evicted since
                    self.claims[index] = claim
                    self.stats['max_parallel'] = max(self.stats['max_parallel'], len(self.claims))
                    self.stats['peak'] = max(self.stats['peak'], self.store.bytes + self.inflight)
                    break
                if self.state != 'ready':
                    return
            try:
                outcome = self._fetch(index, claim)
            except Exception:                  # the instance ended (its handles refuse) or Cinema's IO went away
                outcome = 'ended' if self.state != 'ready' else self._fail('failed')
            with self.cond:
                self.claims.pop(index, None)
                if extra:
                    self.slots.give(self)
                self._close_pending()              # whatever a failure, seek or preemption left to close
                self.cond.notify_all()
                if outcome in ('done', 'superseded', 'retry'):
                    if outcome == 'done':
                        self.chunk = min(MAX_CHUNK, self.chunk * 2)
                        if index > 0:
                            self.trial_done += 1
                    continue
                if outcome == 'ended':
                    return
                if outcome == 'busy':
                    self.busy += 1
                    self.stats['busy'] += 1
                    self._downshift()
                    if self.busy > BUSY_LIMIT and index == 0:
                        self._fail('busy')
                        return
                    self.cond.wait(BUSY_WAIT)
                    continue
                self.failures += 1
                self.chunk = MIN_CHUNK
                self._downshift()
                server_wait = isinstance(outcome, (int, float)) and not isinstance(outcome, bool)
                if self.failures > MAX_ATTEMPTS:
                    self._fail('rate_limited' if server_wait else 'network')
                    return
                wait = outcome if server_wait else self.backoff
                if not server_wait:
                    self.backoff = min(BACKOFF_MAX, self.backoff * 2)
                self.stats['reconnects'] += 1
                self.not_before = max(self.not_before, self.clock() + wait)   # a barrier only ever extended

    def _fetch(self, index, claim):
        """'done', 'superseded', 'retry' (a newer link exists), 'busy', 'ended', 'failed', or seconds to wait."""
        answer = self.media.range_open({'request': claim['request'], 'start': claim['start'], 'end': claim['end'],
                                        'expect_size': self.size, 'validators': self.validators})
        value = answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None
        if value is None:
            code = (answer or {}).get('code')
            if code == 'busy':
                return 'busy'
            return 'failed' if code is None else self._fail(code)
        outcome = value.get('outcome')
        if outcome == 'link_refused':
            return self._refresh(claim['revision'])
        if outcome == 'rate_limited':
            return float(value.get('retry_after') or BACKOFF_MAX)
        if outcome in ('validator_changed', 'size_changed'):
            return self._fail('content_changed')
        if outcome in ('range_ignored', 'content_range_mismatch', 'unsatisfiable', 'address_refused', 'http_status'):
            return self._fail('unsupported_range' if outcome != 'address_refused' else 'link_refused')
        if outcome != 'ok':
            return 'failed'
        fetch, position = value['fetch'], claim['start']
        with self.cond:
            if not self.validators:
                self.validators = {k: v for k, v in (value.get('validators') or {}).items() if v}
            if self.lineage_of is not None and self.validators:
                self.lineage.add(self.lineage_of(claim['request']))   # validated here: same size, same validators
            self.refusals = 0
            claim['fetch'] = fetch
            self.stats['ranges'] += 1
            stale = self.state != 'ready' or claim['cancelled']
        try:
            if stale:
                return 'ended' if self.state != 'ready' else 'superseded'
            while position <= claim['end']:
                with self.cond:
                    if self.state != 'ready':
                        return 'ended'
                    if claim['cancelled'] or (claim['generation'] != self.generation and not self._wanted(position)):
                        self._cancel(claim)
                        return 'superseded'
                piece = self.media.range_read({'fetch': fetch, 'max': READ_PIECE})
                got = piece.get('value') if isinstance(piece, dict) and piece.get('state') == 'ok' else None
                with self.cond:
                    if self.state != 'ready':
                        return 'ended'
                    if claim['cancelled']:
                        if got and got.get('data'):
                            self.stats['discarded'] += len(got['data'])   # a late completion: never committed
                        return 'superseded'
                    if got is None or got.get('outcome') != 'ok' or not got.get('data'):
                        return 'failed'
                    data = got['data']
                    now = self.clock()
                    self.store.commit(position, data)
                    self._seen_add(position, position + len(data))
                    if claim.get('for_save'):
                        self.stats['save_fetched'] += len(data)
                    claim['position'] = position + len(data)
                    self.win_bytes += len(data)
                    if index < len(self.win_active):
                        self.win_active[index] += max(0.0, now - claim['last'])
                    claim['last'] = now
                    self.stats['fetched'] += len(data)
                    self.stats['peak'] = max(self.stats['peak'], self.store.bytes + self.inflight)
                    self.failures, self.backoff, self.busy = 0, BACKOFF_FIRST, 0
                    self._adapt()
                    self.cond.notify_all()
                position += len(data)
                if got.get('done'):
                    break
            return 'done'
        finally:
            with self.cond:
                claim['fetch'] = None
            try:
                self.media.range_close({'fetch': fetch})
            except Exception:
                pass

    def _refresh(self, revision):
        """The link was refused. ONE reacquisition for all workers (single-flight): a worker whose refusal is older than the
        current link just retries with it; one that arrives during a refresh waits for it. The fresh link is used only if
        the representation is provably the same (range_open with the recorded size AND validators)."""
        with self.cond:
            while self.refreshing and self.state == 'ready':
                self.cond.wait(0.25)
            if self.state != 'ready':
                return 'ended'
            if self.revision != revision:
                return 'retry'                              # someone already refreshed: use the newer link
            if not self.validators:
                return self._fail_locked('link_changed')    # H2: nothing proves a refreshed link serves the same bytes
            self.refusals += 1
            if self.refusals > 1:
                return self._fail_locked('link_refused')    # refused again right after a reacquisition
            self.refreshing = True
            current = self.request
        fresh, problem = None, None
        try:
            fresh = self.reacquire(current)
        except Exception:
            problem = 'content_changed'
        with self.cond:
            self.refreshing = False
            self.cond.notify_all()
            if self.state != 'ready':
                return 'ended'                              # released meanwhile: a late reacquisition changes nothing
            if problem or fresh is None:
                return self._fail_locked(problem or 'link_refused')
            self.request = fresh
            self.revision += 1
            self.stats['refreshed'] += 1
        return 'retry'

    def _fail_locked(self, code):
        if self.state == 'ready':
            self.state, self.code = 'failed', code
            self.log('stream session failed: %s' % code)
        self.store.clear()
        for claim in self.claims.values():
            self._cancel(claim)
        self.cond.notify_all()
        return 'ended'

    def _fail(self, code):
        with self.cond:
            self._fail_locked(code)
            self._close_pending()
        return 'ended'

    def release(self):
        """Ends the session: every fetch is closed (a blocked read ends), every reservation released, nothing more scheduled."""
        with self.cond:
            if self.state == 'ready':
                self.state, self.code = 'released', 'session_ended'
            for claim in self.claims.values():
                self._cancel(claim)
            self.store.clear()
            self.meta, self.cursor, self.saves, self.backing = [], None, {}, None
            self.cond.notify_all()
            self._close_pending()

    def status(self):
        with self.cond:
            reserve = self._reserve()
            return dict(mode='cached', state=self.state if self.state != 'ready' else 'ready', reserve_bytes=max(0, reserve),
                        memory_bytes=self.store.bytes, code=self.code, fetches=len(self.claims), parallel=self._allowed(),
                        saves=len(self.saves), playback=self.playback)
