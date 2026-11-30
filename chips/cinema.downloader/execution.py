"""Downloader source execution (0.2.0, 2026-11-27): cinema.source-execution/1 and the built-in https handler of
cinema.source-handlers/1, over Cinema's cinema.media-transfer/1. Design: Cinema's research/SOURCE-EXECUTION-DESIGN-2026-11-27.md.

What it owns (policy and orchestration), and what it never does:
- STREAMS are source-session management plus direct playback delegation: it validates the request, checks the link
  with Cinema's bounded probe, refreshes it from the SAME provider when the link is refused (one bounded reacquisition,
  the same selected file only), keeps a session for as long as Cinema's playback lasts and hands the bare https address
  back for Cinema's own player. It never relays or buffers a media byte; the player demuxes, decodes, renders, seeks and
  buffers. Relay, authenticated streams, seamless mid-play refresh, HLS rewriting and torrents are not offered.
- SAVES are jobs: a bounded queue (16 waiting, 1 saving at a time), progress, pause, resume and cancel, retries with
  growing pauses that honour a service's Retry-After in full, resume only under Cinema's HTTP validators (otherwise an
  explicit restart, said on the job), and completion by Cinema that never overwrites a file.
- RESTART: a job continues by itself only when its provider declares reacquire and stated a durable reference; otherwise
  it waits ("needs the source again") until the same selection is opened, and attaches to it.
- What is kept in its storage: the job's selection, identity, provenance, destination and progress; never an address,
  a header value, a cookie or a credential.
- No provider, site, account or chip is named here: providers and handlers are found by contract.
- CACHED STREAMS (0.3.0, 2026-11-29; streaming.py): when Cinema's player connector can own a session resource
  (cinema.player-resource/1 describe.session_capture) and the link supports ranges with a known size, a stream is a
  cached session: Cinema's player reads a stable loopback resource whose bytes this module fetches ahead of it into a
  bounded RAM store (never to disk), reconnecting, honouring Retry-After and reacquiring an expired link only for the
  provably same representation. Otherwise streams are delegated as before.

Python 3.8 (Kodi's): standard library only (and Cinema's own modules)."""
import copy
import hashlib
import json
import secrets
import threading
import time
from collections import OrderedDict

from cinema_services import OwnerEnded, ServiceUnavailable

EXECUTION = ('cinema.source-execution', 1, 'downloader')
HANDLERS = ('cinema.source-handlers', 1)
BUILTIN = 'downloader.https'
MEDIA = ('cinema.media-transfer', 1, 'cinema')
PROVIDERS = 'cinema.media-provider'
PLAYER = ('cinema.player-resource', 1, 'cinema')
MAX_CACHED = 2
RANGE_FETCHES_PER_MODULE = 3          # Cinema's stream pool (cinema.media-transfer/1 describe: fetches_per_owner)
# The memory budget per cached stream (0.3.1): the user's choice in Settings (the manifest's declared preference, kept in
# this module's own storage), read when a NEW cached session opens; a session keeps the budget it opened with.
MEMORY_PREFERENCE, MEMORY_CHOICES_MIB, MEMORY_DEFAULT_MIB = 'stream_memory_mb', (128, 256, 512), 256
# 0.5.0 (Step 3): the OPTIONAL disk reserve, OFF by default: its space per stream and a separate write budget PER DAY (every
# byte charged counts, rewrites and failed writes too), both the user's choice in Settings, read when a NEW cached session
# opens (the budget again at every grant). The ledger (review S2): DISK_LEDGER {day, charged} in this module's own storage.
# - The day is the UTC calendar day, never going backwards: max(today in UTC, the ledger's day), so a clock set back never
#   gives a day's budget again (a clock set forward and back keeps the later day until it is reached).
# - WRITE-AHEAD: a reserve writes only from allowance granted in blocks of DISK_GRANT, each grant persisted in the ledger
#   BEFORE it is given; a grant the ledger cannot save is refused (that reserve stops writing; playback goes on from memory).
#   The ledger therefore never holds less than was written; a crash leaves it charged with at most the unused part of one
#   grant per stream (over-, never under-counted), and no number of crashes or streams passes the day's budget.
# - A reserve is bound to the day it opened: after midnight (UTC) it gets no grant from the new day (it stops writing), and
#   what it hands back at close is refunded to ITS day only, never to another.
DISK_PREFERENCE, DISK_CHOICES_MIB, DISK_DEFAULT_MIB = 'stream_disk_mb', (0, 1024, 2048, 4096), 0
DISK_WRITES_PREFERENCE, DISK_WRITES_CHOICES_MIB, DISK_WRITES_DEFAULT_MIB = 'stream_disk_writes_mb', (2048, 8192, 32768), 8192
DISK_LEDGER = 'disk_writes'
#   Durability: the ledger is the module's own storage (cinema_extensions: written aside, then os.replace; no fsync). A
#   grant saved before writing therefore survives a PROCESS crash; after a power loss or an OS crash the last grants may
#   be lost, so the daily cap is claimed for process crashes only (and nothing is claimed about the drive's wear).
_today = lambda: time.strftime('%Y-%m-%d', time.gmtime())   # the UTC day; tests substitute it


def _valid_day(text):
    """A real calendar date written YYYY-MM-DD (the only form the ledger writes)."""
    if not isinstance(text, str) or len(text) != 10:
        return False
    try:
        return time.strftime('%Y-%m-%d', time.strptime(text, '%Y-%m-%d')) == text
    except ValueError:
        return False
MAX_SESSIONS, MAX_JOBS, MAX_QUEUED, MAX_SAVING = 4, 32, 16, 1
RETRY_BASE, RETRY_MAX, RETRY_LIMIT = 30, 900, 6
PROVIDER_DEADLINE = 30.0
POLL_MS = 500
STORE_KEY = 'saves'
EXTENSIONS = {'video/mp4': 'mp4', 'video/x-matroska': 'mkv', 'video/webm': 'webm', 'video/quicktime': 'mov', 'video/mp2t': 'ts'}
_wall = time.time                   # tests substitute a modeled wall clock


def ok(value):
    return {'state': 'ok', 'value': value}


def refused(code, detail=None):
    out = {'state': 'refused', 'code': code}
    if detail:
        out['detail'] = detail
    return out


def none(code, detail=None):
    out = {'state': 'none', 'code': code}
    if detail:
        out['detail'] = detail
    return out


def failed(code, detail=None, retry_after=None):
    out = {'state': 'failed', 'code': code}
    if detail:
        out['detail'] = detail
    if retry_after:
        out['retry_after'] = int(retry_after)
    return out


def pinned_frames(validators):
    """0.6.0 (review F1): whether this session may declare frame_readers, i.e. promise Cinema that its resource serves ONE
    pinned representation for its whole life. Only a STRONG ETag pins it: every range is then conditional on it (If-Range;
    a change is validator_changed and the session fails, never spliced). No validator, a weak ETag or Last-Modified alone
    (one-second granularity) cannot prove two fetches are the same bytes, so frames of such a session stay honestly
    refused (coherence unknown) while playback goes on as before."""
    etag = (validators or {}).get('etag')
    return isinstance(etag, str) and len(etag) >= 2 and etag.startswith('"') and etag.endswith('"')


class _Changed(Exception):
    """A refreshed source is not the selected file: refused, never substituted."""


class HttpsHandler(object):
    """cinema.source-handlers/1, the built-in https transport: Cinema's media IO does the bytes."""
    CONTRACT_OPERATIONS = ('describe', 'probe', 'start', 'progress', 'cancel')

    def __init__(self, media):
        self.media = media

    def describe(self, args):
        # headers: the intents for which it honours a source's stated (non-sensitive) headers. A save sends them through
        # Cinema's IO; a stream is delegated to the player as a bare address, which cannot carry them (0.2.2).
        return ok({'kind': 'transport', 'accepts': [{'transport': 'https'}], 'intents': ['stream', 'save'],
                   'features': {'range': True, 'context_refs': False, 'relay': False, 'hls': False, 'headers': ['save']}})

    def _pass(self, name, args, keys):
        if self.media is None:
            return none('unsupported', 'media_transfer')
        if not isinstance(args, dict):
            return refused('invalid_request')
        return getattr(self.media, name)({k: v for k, v in args.items() if k in keys})

    def probe(self, args):
        return self._pass('probe', args, ('request',))

    def start(self, args):
        return self._pass('start', args, ('request', 'file', 'job', 'from_byte', 'restart', 'expect_size'))

    def progress(self, args):
        return self._pass('progress', args, ('transfer', 'wait_ms'))

    def cancel(self, args):
        return self._pass('cancel', args, ('transfer',))


def _value(answer):
    return answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None


WRITE_MAX = 1 << 20                   # 0.4.0: one commit of held bytes into a save's partial (cinema.media-transfer/1 minor 2)


def _norm(validators):
    """A representation's validators as Cinema records them: a strong ETag and/or Last-Modified (each or None)."""
    v = validators if isinstance(validators, dict) else {}
    etag = v.get('etag') if isinstance(v.get('etag'), str) and v['etag'].startswith('"') else None
    modified = v.get('last_modified') if isinstance(v.get('last_modified'), str) else None
    return dict(etag=etag, last_modified=modified)


def representation_key(request, size, validators):
    """0.4.0: the identity under which bytes may be SHARED between a stream and a save, or None (then nothing is shared).
    It is Cinema's explicit, authorized choice (the provider by its registry name, Cinema's exact selection and identity,
    never a title, a path or a size alone, never an address) bound to a VALIDATED representation: the declared size AND a
    strong ETag or Last-Modified that Cinema's own IO saw on this selection's link (probe, range or a save's partial).
    Without a validator, without an exact selection, or without a provider, nothing is shared: never a guess, never a splice."""
    v = _norm(validators)
    if type(size) is not int or size < 1 or not (v['etag'] or v['last_modified']):
        return None
    core = (request or {}).get('core') if isinstance(request, dict) else None
    core = core if isinstance(core, dict) else {}
    selection = core.get('selection') if isinstance(core.get('selection'), dict) else {}
    provider = (core.get('provenance') or {}).get('provider') if isinstance(core.get('provenance'), dict) else None
    if not isinstance(provider, str) or selection.get('match') != 'exact' or not (selection.get('file') or core.get('identity')):
        return None
    chosen = selection.get('file') or {}
    if chosen.get('size') is not None and chosen.get('size') != size:
        return None
    return json.dumps([provider, selection, core.get('identity'), size, v['etag'], v['last_modified']], sort_keys=True)


def source_lineage(request):
    """0.4.0 correction (R1): the source a request's bytes come from, as a fingerprint held in memory only (never stored,
    logged or answered): the provider, the transport, the exact stated address and the stated request context (header
    names/values, secret references). Matching metadata, size and validators from ANOTHER resource never prove the same
    bytes: sharing also needs the same lineage, validated by Cinema's IO on that very address (the opening probe, a range,
    or a save's own transfer). A provider's name is not an account boundary; a different address or context is
    another lineage, and nothing is shared across it."""
    stated = (request or {}).get('stated') or {}
    provider = (((request or {}).get('core') or {}).get('provenance') or {}).get('provider')
    raw = json.dumps([provider, stated.get('transport'), stated.get('address'), stated.get('headers') or [], stated.get('secret_refs') or []],
                     sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


class _PartialBacking(object):
    """0.4.0: a save's DURABLE bytes, through Cinema's job-owned partial read (never a path), for ONE generation of that
    file (R2): once the file holds another representation (a restart, a fresh transfer), Cinema refuses the read and the
    stream fetches instead."""

    def __init__(self, media, file, job, generation):
        self.media, self.file, self.job, self.generation = media, file, job, generation

    def read(self, offset, most):
        value = _value(self.media.read({'file': self.file, 'job': self.job, 'offset': offset, 'max': min(most, WRITE_MAX),
                                        'generation': self.generation}))
        if value is None:
            return None, None
        return value.get('data'), value.get('durable')


class Executor(object):
    """cinema.source-execution/1 (contracts/cinema.source-execution/1.json in Cinema). Each operation takes one object
    and answers the cinema.answer/1 envelope."""
    CONTRACT_OPERATIONS = ('describe', 'open', 'status', 'list', 'pause', 'resume', 'cancel', 'release', 'read')

    def __init__(self, ctx, media):
        import cinema_source_request as sr
        from cinema_media_providers import Client
        self.ctx, self.media, self.sr = ctx, media, sr
        self.client = Client(ctx.services)
        self.lock = threading.RLock()
        self.sessions = OrderedDict()
        self.live = {}                  # job -> the request with its address (this session only; never stored)
        self.transfers = {}             # job -> the running transfer and its handler
        self.flags = {}                 # job -> 'pause' | 'cancel' asked while it runs
        self.wake = threading.Event()
        self.jobs = OrderedDict()
        self.cached = OrderedDict()     # session -> (CachedSession, resource id)
        self._streaming = None
        self._slots = None              # the extra-fetch slots shared by its cached sessions (0.3.2)
        self.job_keys = {}              # 0.4.0: job -> its representation key (this instance only)
        self.job_lineage = {}           # 0.4.0 (R1): job -> the lineage its durable bytes were VALIDATED under, this instance
        self.opening = set()            # 0.4.0: keys of cached sessions being opened right now
        self.detached = []              # 0.4.0: sessions whose playback ended while a save still uses them
        self.disk_lock = threading.Lock()   # 0.5.0: every read-modify-write of the disk ledger
        self.nodes = self._nodes_module().NodeSaves(self, dict(ok=ok, refused=refused, none=none, failed=failed,
                                                               pinned_frames=pinned_frames))   # 0.7.0 (off by default)
        self._load()

    @staticmethod
    def _nodes_module():
        """nodes.py, loaded by path beside this file (as streaming.py): never put in sys.modules."""
        import importlib.util
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'nodes.py')
        spec = importlib.util.spec_from_file_location('cinema_downloader_nodes_%x' % id(path), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    # ---- storage (no address, header value or secret is ever kept) ---------------------------------------------------
    def _load(self):
        try:
            kept = (self.ctx.storage.get() or {}).get(STORE_KEY) or []
        except Exception:
            kept = []
        for record in kept if isinstance(kept, list) else []:
            if isinstance(record, dict) and isinstance(record.get('job'), str) and isinstance(record.get('request'), dict):
                if record.get('where') == 'node':
                    self.nodes.restarted(record)        # 0.7.0: never continued locally, never revived on the node
                elif record.get('state') in ('running', 'verifying'):
                    record['state'] = 'queued'          # it was stopped mid-way: continued (or waiting) as below
                self.jobs[record['job']] = record

    def _keep(self):
        if self.ctx.stopping.is_set():
            return
        with self.lock:
            done = [k for k, j in self.jobs.items() if j['state'] in ('done', 'cancelled', 'failed')]
            while len(self.jobs) > MAX_JOBS and done:
                self.jobs.pop(done.pop(0), None)
            records = [copy.deepcopy(j) for j in self.jobs.values()]
        try:
            self.ctx.storage.set(STORE_KEY, records)
        except Exception:
            pass

    # ---- describe ------------------------------------------------------------------------------------------------------
    def describe(self, args):
        usable = self.media is not None
        return ok({'intents': {
            'stream': {'supported': usable, 'delivery': ['session', 'player_direct'] if self._capture() else ['player_direct'],
                       'relay': False, 'seamless_refresh': self._capture(), 'context_refs': False,
                       'memory_max': self.memory_budget(), 'disk': False},
            'save': {'supported': usable, 'restart_recovery': 'provider_reference', 'waiting': MAX_QUEUED, 'saving': MAX_SAVING}},
            'transports': ['https'],
            'unsupported': ['relay', 'context_refs', 'hls', 'bittorrent'] + ([] if self._capture() else ['seamless_refresh'])})

    # ---- handlers (by contract; other modules' first, the built-in last) -------------------------------------------------
    def _handler(self, request, why=None):
        stated = request['stated']
        try:
            found = self.ctx.services.list(*HANDLERS)
        except Exception:
            found = []
        found = sorted(found, key=lambda e: (e['name'] == BUILTIN, e['name']))
        for entry in found:
            try:
                described = _value(entry['service'].describe({}))
            except Exception:
                continue
            if not isinstance(described, dict):
                continue
            accepts = [a.get('transport') for a in described.get('accepts') or [] if isinstance(a, dict)]
            features = described.get('features') or {}
            intent = request['core']['intent']
            headers = features.get('headers') if isinstance(features.get('headers'), list) else []
            # Never a handler that would drop what the source states: its context, or its headers for this intent.
            if stated.get('transport') not in accepts or intent not in (described.get('intents') or []):
                continue
            if stated.get('secret_refs') and features.get('context_refs') is not True:
                if why is not None:
                    why.append('context')                 # one takes the transport, but not the context it states
                continue
            if stated.get('headers') and intent not in headers:
                if why is not None:
                    why.append('headers')
                continue
            return entry['service']
        return None

    def _need(self, request):
        """What no handler met, for an honest "unsupported" (0.2.2): transport, unless one handler took the transport and
        the intent but not the context or headers the source states."""
        why = []
        handler = self._handler(request, why)
        return handler, ('context' if 'context' in why else 'headers' if 'headers' in why else 'transport')

    # ---- open --------------------------------------------------------------------------------------------------------
    def _checked(self, args):
        if not isinstance(args, dict) or not isinstance(args.get('request'), dict):
            return None, refused('invalid_request')
        try:
            request = self.sr.check(args['request'])
        except self.sr.Refused as exc:
            return None, (none('unsupported', exc.need) if exc.code == 'unsupported' else refused('invalid_request'))
        return request, None

    def open(self, args):
        if self.ctx.stopping.is_set():
            return refused('withdrawn')
        if self.media is None:
            return none('unsupported', 'media_transfer')
        request, problem = self._checked(args)
        if problem is not None:
            return problem
        handler, missing = self._need(request)
        if handler is None:
            return none('unsupported', missing)
        if request['core'].get('node') is not None:
            if request['core']['intent'] == 'stream':
                return self.nodes.open_stream(request, handler)   # 0.7.0: the user's per-stream node choice (never a fallback)
            return self.nodes.open(request, handler)        # 0.7.0: the user's per-job node choice (never a fallback)
        if request['core']['intent'] == 'stream':
            return self._open_stream(request, handler)
        return self._open_save(request)

    def _probe(self, request, handler):
        """(outcome, facts) for the link, after at most ONE reacquisition from the same provider when it was refused.
        Raises _Changed when a refreshed source is not the selected file."""
        facts = _value(handler.probe({'request': request})) or {'outcome': 'network'}
        if facts.get('outcome') == 'link_refused':
            fresh = self._reacquire(request)
            if fresh is None:
                return request, facts
            again = _value(handler.probe({'request': fresh})) or {'outcome': 'network'}
            if again.get('outcome') != 'ok':
                return fresh, again
            request, facts = fresh, again
        if facts.get('outcome') == 'ok' and not self.sr.same_content(request, size=facts.get('size')):
            raise _Changed()
        return request, facts

    def _open_stream(self, request, handler):
        try:
            request, facts = self._probe(request, handler)
        except _Changed:
            return refused('content_changed')
        problem = self._outcome_problem(facts)
        if problem is not None:
            return problem
        session = 's-' + secrets.token_hex(12)
        cached = self._open_cached(session, request, facts)
        if cached is not None:
            return cached
        with self.lock:
            self.sessions[session] = dict(request=request, opened=_wall(), provider=request['core']['provenance']['provider'])
            while len(self.sessions) > MAX_SESSIONS:
                self.sessions.popitem(last=False)          # the oldest session ends (its playback holds the address)
        return ok({'session': session, 'state': 'ready',
                   'play': {'address': request['stated']['address'], 'delivery': 'player_direct'},
                   'probe': {'range': bool(facts.get('range')), 'size': facts.get('size')}})

    # ---- cached sessions (0.3.0; streaming.py) ---------------------------------------------------------------------------
    def _player(self):
        try:
            return self.ctx.services.get(*PLAYER)
        except Exception:
            return None

    def _capture(self):
        player = self._player()
        try:
            return bool(player is not None and (_value(player.describe({})) or {}).get('session_capture'))
        except Exception:
            return False

    def _streaming_module(self):
        if self._streaming is None:
            import importlib.util
            import os
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'streaming.py')
            spec = importlib.util.spec_from_file_location('cinema_downloader_streaming_%x' % id(self), path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self._streaming = module
        return self._streaming

    def memory_budget(self):
        """Bytes of memory a NEW cached stream may hold: the saved choice when it is one of the declared choices (an int,
        never a bool or text), else the default. A store that cannot be read also gives the default."""
        try:
            value = (self.ctx.storage.get() or {}).get(MEMORY_PREFERENCE)
        except Exception:
            value = None
        if type(value) is not int or value not in MEMORY_CHOICES_MIB:
            value = MEMORY_DEFAULT_MIB
        return value << 20

    # ---- 0.5.0: the optional disk reserve (OFF by default) ------------------------------------------------------------
    def _choice(self, key, choices, default):
        try:
            value = (self.ctx.storage.get() or {}).get(key)
        except Exception:
            value = None
        return value if type(value) is int and value in choices else default

    def disk_plan(self):
        """(space, day) for a NEW cached session's disk reserve, or None: off (the default), an invalid choice (off), or
        less than one block of today's budget left. Nothing is charged here: a reserve pays as it writes (disk_grant)."""
        space = self._choice(DISK_PREFERENCE, DISK_CHOICES_MIB, DISK_DEFAULT_MIB) << 20
        if not space:
            return None
        with self.disk_lock:
            day, charged = self._ledger()
        if day is None:
            return None                                  # the ledger cannot be read: no disk reserve (fail closed)
        return (space, day) if self._daily() - charged >= (1 << 20) else None

    def _daily(self):
        return self._choice(DISK_WRITES_PREFERENCE, DISK_WRITES_CHOICES_MIB, DISK_WRITES_DEFAULT_MIB) << 20

    def _ledger(self):
        """(the ledger's day, bytes charged on it) with disk_lock held, or (None, None): FAIL CLOSED (no disk writes;
        playback goes on from memory). The day never goes backwards (see DISK_LEDGER).
        - A ledger genuinely ABSENT from the store (never written) is today with nothing charged.
        - A ledger PRESENT but malformed (not an object; a day that is not a real YYYY-MM-DD date; a charge that is not a
          non-negative int, a bool included) is never read as zero: it fails closed, so a damaged record can never give
          back a day's budget. An unreadable store fails closed too."""
        try:
            store = self.ctx.storage.get()
        except Exception:
            return None, None
        if not isinstance(store, dict):
            return None, None
        if DISK_LEDGER not in store:
            return _today(), 0
        entry = store[DISK_LEDGER]
        if not isinstance(entry, dict) or not _valid_day(entry.get('day')) or type(entry.get('charged')) is not int or entry['charged'] < 0:
            return None, None
        today = _today()
        if today > entry['day']:
            return today, 0                              # a later day starts with nothing charged
        return entry['day'], entry['charged']             # the same day, or a later one recorded (the clock went back)

    def disk_grant(self, day, want):
        """Write-ahead allowance for a reserve opened on `day`: at most `want` and what the day's budget has left, at least
        one block, persisted in the ledger BEFORE it is answered. 0 when it is another day, the budget is spent, or the
        ledger cannot be read or saved (that reserve then stops writing)."""
        with self.disk_lock:
            today, charged = self._ledger()
            if today is None or today != day:
                return 0
            grant = min(int(want), self._daily() - charged)
            if grant < (1 << 20):
                return 0
            try:
                self.ctx.storage.set(DISK_LEDGER, {'day': today, 'charged': charged + grant})
            except Exception:
                return 0
            return grant

    def disk_refund(self, day, unused):
        """A reserve closed normally: its granted, never charged allowance goes back to ITS day only (a later day keeps its
        own budget whole). A ledger that cannot be saved keeps the charge (conservative)."""
        if unused <= 0:
            return
        with self.disk_lock:
            today, charged = self._ledger()
            if today is None or today != day:
                return
            try:
                self.ctx.storage.set(DISK_LEDGER, {'day': today, 'charged': max(0, charged - int(unused))})
            except Exception:
                pass

    def _disk_reserve(self, streaming):
        plan = self.disk_plan()
        if plan is None:
            return None
        space, day = plan
        return streaming.DiskReserve(self.media, space, min(self._daily(), 1 << 40), log=self.ctx.log,
                                     grant=lambda want: self.disk_grant(day, want), released=lambda unused: self.disk_refund(day, unused))

    def _open_cached(self, session, request, facts, ranges=None, reacquire=None):
        """A cached session's answer, or None to delegate as before (no session capture, no ranges, no known size, a
        source with headers or context, or Cinema refused the resource). ranges / reacquire (0.7.0): a paired node's range
        source and its (absent) reacquisition, for the SAME session machinery; such a session shares no bytes with saves."""
        if not facts.get('range') or not isinstance(facts.get('size'), int) or facts['size'] < 1:
            return None
        if request['stated'].get('headers') or request['stated'].get('secret_refs') or not self._capture():
            return None
        player = self._player()
        streaming = self._streaming_module()
        validators = facts.get('validator') or {}
        def local_reacquire(current):
            fresh = self._reacquire(current)
            return fresh
        if self._slots is None:
            self._slots = streaming.StreamSlots(spare=max(0, RANGE_FETCHES_PER_MODULE - MAX_CACHED))
        key = representation_key(request, facts['size'], validators)
        lineage = source_lineage(request)
        with self.lock:
            self.opening.add(key)                 # 0.4.0: a save handed over now waits for this session (bounded)
        try:
            backing = self._backing_for(key, lineage) if ranges is None else None   # 0.4.0, before any fetch
            live = streaming.CachedSession(session, request, self.media, facts['size'], validators,
                                           reacquire if reacquire is not None else local_reacquire, log=self.ctx.log,
                                           memory_max=self.memory_budget(),   # snapshot: this session keeps it
                                           slots=self._slots, backing=backing, lineage=source_lineage if ranges is None else None,
                                           disk=self._disk_reserve(streaming),   # 0.5.0: None unless the user turned it on
                                           ranges=ranges)
            published = _value(player.publish({'session': session, 'size': facts['size'],
                                               'mime': (facts.get('mime') or request['stated'].get('mime') or 'application/octet-stream')[:60],
                                               'frame_readers': pinned_frames(validators)}))   # 0.6.0 (review F1)
            if not published:
                live.release()
                return None
            with self.lock:
                self.cached[session] = (live, published['resource'])
                while len(self.cached) > MAX_CACHED:
                    _, (old, resource) = self.cached.popitem(last=False)
                    self._end_cached(old, resource)
        finally:
            with self.lock:
                self.opening.discard(key)
        return ok({'session': session, 'state': 'ready', 'play': {'delivery': 'session', 'resource': published['resource']},
                   'probe': {'range': True, 'size': facts['size']}})

    # ---- 0.4.0: shared bytes between a stream and a save of the SAME representation ---------------------------------
    def _live_key(self, live):
        return representation_key(live.request, live.size, live.validators)

    def _backing_for(self, key, lineage):
        """A stream is opening (before its first fetch): each save of the same representation AND the same validated source
        lineage whose own transfer is fetching hands over to the shared session (core stops it at its durable length; the
        job goes on shared), and the durable bytes of such a save back the stream: (backing, durable) or None. Nothing is
        shared without a key (no validator, no exact selection), without the same lineage validated in this instance (R1),
        and only a partial whose recorded total and validators give the SAME key; the backing is bound to the partial's
        current generation (R2)."""
        if key is None:
            return None
        with self.lock:
            records = [(job, r) for job, r in self.jobs.items() if r.get('file') and r['state'] not in ('done', 'cancelled', 'failed')]
        found = None
        for job, record in records:
            with self.lock:
                running = self.transfers.get(job)
                handover = running is not None and running[0] != 'shared' and self.job_keys.get(job) == key \
                    and self.job_lineage.get(job) == lineage
                if handover:
                    self.flags[job] = 'share'
                    self._stop_transfer(job)
            if handover:                          # wait (bounded) for core's transfer to stop: its bytes are then durable
                end = time.monotonic() + 5.0
                while time.monotonic() < end and (self.transfers.get(job) or ('shared',))[0] != 'shared' and job in self.transfers:
                    time.sleep(0.02)
            part = _value(self.media.partial({'file': record['file'], 'job': job})) or {}
            if found is None and part.get('durable') and part.get('state') == 'partial' and self.job_lineage.get(job) == lineage \
                    and type(part.get('generation')) is int \
                    and representation_key(record['request'], part.get('total'), part.get('validators')) == key:
                found = (_PartialBacking(self.media, record['file'], job, part['generation']), part['durable'])
        return found

    def _shared_live(self, key, lineage):
        """A ready session of the same representation whose OWN validated lineage includes this request's (R1)."""
        if key is None or lineage is None:
            return None
        with self.lock:
            candidates = [entry[0] for entry in self.cached.values()] + list(self.detached)
        for live in candidates:
            with live.cond:
                validated = lineage in live.lineage
            if live.state == 'ready' and validated and self._live_key(live) == key:
                return live
        return None

    def _end_cached(self, live, resource):
        """The player's session ended: ONLY its reader goes. A save attached to it keeps the session for itself (detached)."""
        if live.release_playback():
            with self.lock:
                self.detached = [d for d in self.detached if d.state == 'ready'] + [live]
        player = self._player()
        if player is not None:
            try:
                player.withdraw({'resource': resource})
            except Exception:
                pass

    def read(self, args):
        """Cinema's player connector: bytes of a cached session from offset (waits at most wait_ms)."""
        if not isinstance(args, dict) or not isinstance(args.get('session'), str):
            return refused('invalid_request')
        with self.lock:
            entry = self.cached.get(args['session'])
        if entry is None:
            return refused('session_ended')
        streaming = self._streaming_module()
        try:
            reader = args.get('reader') if type(args.get('reader')) is int else None
            wait = min(15000, int(args.get('wait_ms', 0))) / 1000.0
            if args.get('purpose') == 'frame':      # 0.6.0: the engine's frame reader (a side reader; never the player's cursor)
                data = entry[0].frame_read(int(args.get('offset', 0)), int(args.get('max', 1 << 20)), wait)
            else:
                data = entry[0].read(int(args.get('offset', 0)), int(args.get('max', 1 << 20)), wait, reader)
        except streaming.Unavailable:
            return failed('unavailable')
        except streaming.Ended as exc:
            return refused('session_ended', exc.code)
        return ok({'data': data})

    def stream_counters(self):
        """0.6.0: each cached stream's counters, in opening order (no session id, address or title)."""
        with self.lock:
            lives = [live for live, _resource in self.cached.values()]
        return [live.counters() for live in lives]

    def stop_streams(self):
        """The instance stops (owner gone): EVERYTHING ends, the sessions a save still used included."""
        with self.lock:
            entries = list(self.cached.values())
            self.cached.clear()
            detached, self.detached = self.detached, []
        for live, resource in entries:
            live.release()
            self._end_cached(live, resource)
        for live in detached:
            live.release()

    @staticmethod
    def _outcome_problem(facts):
        outcome = facts.get('outcome')
        if outcome == 'ok':
            return None
        if outcome == 'link_refused':
            return refused('link_refused', 'http_%s' % facts.get('http', 0))
        if outcome == 'rate_limited':
            return failed('rate_limited', None, facts.get('retry_after'))
        if outcome == 'address_refused':
            return refused('link_refused', 'address')
        return failed('network')

    # ---- reacquisition (the same provider, the same file; bounded) -----------------------------------------------------
    def _reacquire(self, request):
        """A freshly stated source for the SAME selection, from its provider: the file locator again, else the source
        locator with an exact file match, else the durable reference (reacquire). None when none answers; _Changed when
        the provider now offers a different file."""
        provenance = request['core']['provenance']
        provider, locators = provenance['provider'], provenance.get('locators') or {}
        chosen = (request['core'].get('selection') or {}).get('file')
        if locators.get('file'):
            fresh = self._stream_of(provider, locators['file'], request)
            if fresh is not None:
                return fresh
        if locators.get('source'):
            answer = self.client.resolve(provider, locators['source'], deadline=PROVIDER_DEADLINE)
            if answer.get('status') == 'ok' and answer.get('files') and chosen:
                match = [f for f in answer['files'] if f.get('path') == chosen['path'] and (chosen.get('size') is None or f.get('size') == chosen['size'])]
                if not match:
                    raise _Changed()
                fresh = self._stream_of(provider, match[0]['locator'], request)
                if fresh is not None:
                    return fresh
            elif answer.get('status') == 'ok' and answer.get('stream') and not chosen:
                return self.sr.refreshed(request, answer['source'])
        reference = provenance.get('reference') or request['stated'].get('reference')
        if reference:
            answer = self.client.reacquire(provider, reference, deadline=PROVIDER_DEADLINE)
            if answer.get('status') == 'ok':
                if not self.sr.same_content(request, file=answer['file']):
                    raise _Changed()
                return self.sr.refreshed(request, answer['source'])
        return None

    def _stream_of(self, provider, locator, request):
        answer = self.client.resolve(provider, locator, deadline=PROVIDER_DEADLINE)
        if answer.get('status') == 'ok' and answer.get('stream') and 'unsupported' not in (answer.get('source') or {}):
            return self.sr.refreshed(request, answer['source'])
        return None

    def _can_reacquire(self, provider):
        described = self.client.describe(provider)
        return bool(described) and described['operations'].get('reacquire', {}).get('state') == 'supported'

    # ---- saves ---------------------------------------------------------------------------------------------------------
    @staticmethod
    def _same_selection(record, request):
        a, b = record['request']['core'], request['core']
        return (a['provenance']['provider'] == b['provenance']['provider'] and a.get('selection') == b.get('selection')
                and a.get('identity') == b.get('identity'))

    def _label(self, request):
        chosen = (request['core'].get('selection') or {}).get('file')
        if chosen:
            return chosen['path'].replace('\\', '/').rsplit('/', 1)[-1][:120]
        identity = request['core'].get('identity') or {}
        ext = (request['stated'].get('container') or '').lower() or EXTENSIONS.get(request['stated'].get('mime'), 'mkv')
        return '%s.%s' % ((identity.get('title') or 'Video')[:100], ext)

    def _open_save(self, request):
        destination = request['core'].get('destination')
        if not isinstance(destination, str):
            return refused('needs_destination')
        with self.lock:
            for job, record in self.jobs.items():
                if record['state'] in ('done', 'cancelled', 'failed') or record.get('where') == 'node' \
                        or not self._same_selection(record, request):
                    continue                                 # a node job is never attached to by a local save
                self.live[job] = request                 # the same selection again: it attaches (fresh address)
                if record['state'] == 'waiting':
                    record.update(state='queued', note='', retry_at=0)
                self._keep()
                self.wake.set()
                return ok({'job': job, 'state': record['state']})
            if sum(1 for j in self.jobs.values() if j['state'] in ('queued', 'running', 'paused', 'waiting')) >= MAX_QUEUED:
                return refused('busy')
            job = 'j-' + secrets.token_hex(12)
            self.jobs[job] = dict(job=job, state='queued', label=self._label(request), request=self.sr.durable(request),
                                  destination=destination, file=None, bytes=0, total=None, failures=0, retry_at=0, note='', created=int(_wall()))
            self.live[job] = request
        self._keep()
        self.wake.set()
        return ok({'job': job, 'state': 'queued'})

    def _job(self, args):
        job = args.get('job') if isinstance(args, dict) else None
        record = self.jobs.get(job) if isinstance(job, str) else None
        return job, record

    def status(self, args):
        if isinstance(args, dict) and isinstance(args.get('session'), str):
            with self.lock:
                session = self.sessions.get(args['session'])
                cached = self.cached.get(args['session'])
            if cached is not None:
                return ok(cached[0].status())
            return ok({'state': 'ready', 'mode': 'delegate'}) if session else refused('invalid_session')
        job, record = self._job(args)
        if record is None:
            return refused('invalid_job')
        if record.get('where') == 'node':
            self.nodes.refresh(record, force=True)
        return ok(self._public(record))

    @staticmethod
    def _public(record):
        out = {'job': record['job'], 'state': record['state'], 'label': record['label'], 'bytes': record.get('bytes', 0)}
        if record.get('total'):
            out['total'] = record['total']
        if record.get('note'):
            out['note'] = record['note']
        return out

    def list(self, args):
        with self.lock:
            remote = [r for r in self.jobs.values() if r.get('where') == 'node']
        for record in remote:
            self.nodes.refresh(record)                     # at most every 2 s per node job
        with self.lock:
            return ok({'jobs': [self._public(r) for r in self.jobs.values()]})

    def pause(self, args):
        job, record = self._job(args)
        if record is None:
            return refused('invalid_job')
        if record.get('where') == 'node':
            return self.nodes.pause(record)
        with self.lock:
            if record['state'] == 'running':
                self.flags[job] = 'pause'
                self._stop_transfer(job)
            elif record['state'] in ('queued', 'waiting'):
                record['state'] = 'paused'
        self._keep()
        return ok({'state': 'paused' if record['state'] in ('paused', 'running') else record['state']})

    def resume(self, args):
        job, record = self._job(args)
        if record is None:
            return refused('invalid_job')
        if record.get('where') == 'node':
            return self.nodes.resume(record)
        with self.lock:
            if record['state'] in ('paused', 'failed'):
                record.update(state='queued', failures=0, retry_at=0, note='')
        self._keep()
        self.wake.set()
        return ok({'state': record['state']})

    def cancel(self, args):
        job, record = self._job(args)
        if record is None:
            return refused('invalid_job')
        if record.get('where') == 'node':
            return self.nodes.cancel(record)
        with self.lock:
            if record['state'] == 'done':
                return ok({'state': 'done'})          # a finished file is the viewer's: nothing to cancel
            if record['state'] == 'running':
                self.flags[job] = 'cancel'
                self._stop_transfer(job)
                return ok({'state': 'cancelled'})
        self._discard(record)
        with self.lock:
            record['state'] = 'cancelled'
            self.live.pop(job, None)
        self._keep()
        return ok({'state': 'cancelled'})

    def release(self, args):
        session = args.get('session') if isinstance(args, dict) else None
        with self.lock:
            gone = self.sessions.pop(session, None) if isinstance(session, str) else None
            cached = self.cached.pop(session, None) if isinstance(session, str) else None
        if cached is not None:
            self._end_cached(*cached)
        return ok({'state': 'released'}) if gone or cached else refused('invalid_session')

    def _stop_transfer(self, job):
        running = self.transfers.get(job)
        if running is not None and running[0] != 'shared':     # a shared transfer sees its flag at its next step
            try:
                running[1].cancel({'transfer': running[0]})
            except Exception:
                pass

    def _discard(self, record):
        if record.get('file'):
            try:
                self.media.discard({'file': record['file'], 'job': record['job']})
            except Exception:
                pass

    # ---- providers coming and going ------------------------------------------------------------------------------------
    def provider_event(self, event):
        name, kind = (event or {}).get('name'), (event or {}).get('type')
        if not isinstance(name, str):
            return
        if kind == 'unavailable':
            with self.lock:
                for key in [k for k, s in self.sessions.items() if s['provider'] == name]:
                    del self.sessions[key]            # its sessions end with it; a playing address plays on in the player
        elif kind == 'available':
            self.wake.set()                           # a job waiting for this provider may continue

    # ---- the runner (one save at a time) --------------------------------------------------------------------------------
    def loop(self):
        while not self.ctx.stopping.is_set():
            job = self._next()
            if job is None:
                self.nodes.refresh_all()               # 0.7.0: node jobs' states, also while no page is open
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            try:
                self._run(job)
            except (OwnerEnded, ServiceUnavailable):
                return
            except Exception as exc:
                with self.lock:
                    record = self.jobs.get(job)
                    if record is not None and record['state'] == 'running':
                        record.update(state='failed', note='It stopped unexpectedly (%s).' % type(exc).__name__)
                self._keep()

    def _next(self):
        now = _wall()
        with self.lock:
            for job, record in self.jobs.items():
                if record['state'] == 'queued' and record.get('retry_at', 0) <= now and record.get('where') != 'node':
                    record['state'] = 'running'
                    return job
        return None

    def _set(self, job, **changes):
        with self.lock:
            record = self.jobs.get(job)
            if record is not None:
                record.update(changes)
        self._keep()

    def _request_for(self, job, record):
        """The live request (with a fresh address): held from this session, else reacquired by reference when the
        provider declares reacquire. None (the job waits for the viewer) otherwise."""
        request = self.live.get(job)
        if request is not None:
            return request
        durable = record['request']
        provider = durable['core']['provenance']['provider']
        reference = durable['core']['provenance'].get('reference')
        if not reference or not self._can_reacquire(provider):
            return None
        answer = self.client.reacquire(provider, reference, deadline=PROVIDER_DEADLINE)
        if answer.get('status') != 'ok':
            return None
        if not self.sr.same_content(durable, file=answer['file']):
            raise _Changed()
        request = dict(v=durable['v'], stated=dict(answer['source']), core=copy.deepcopy(durable['core']))
        self.live[job] = request
        return request

    def _run(self, job):
        record = self.jobs[job]
        try:
            request = self._request_for(job, record)
        except _Changed:
            self._set(job, state='failed', note='The source now offers a different file.')
            return
        if request is None:
            self._set(job, state='waiting', note='Open this title again to continue.')
            return
        handler = self._handler(request)
        if handler is None:
            self._set(job, state='failed', note='No handler can open this source.')
            return
        try:
            request, facts = self._probe(request, handler)
        except _Changed:
            self._set(job, state='failed', note='The source now offers a different file.')
            return
        self.live[job] = request
        if facts.get('outcome') != 'ok':
            return self._retry(job, facts.get('outcome'), facts)
        if not record.get('file'):
            reserved = _value(self.media.reserve({'destination': record['destination'], 'job': job, 'name': record['label']}))
            if reserved is None:
                self._set(job, state='failed', note='The save folder is no longer allowed.')
                return
            self._set(job, file=reserved['file'])
        restarted = False
        self.job_keys[job] = representation_key(request, facts.get('size'), facts.get('validator'))
        while True:
            outcome = self._transfer(job, record, request, handler, facts, restarted)
            if outcome == 'restart':
                restarted = True
                continue
            if outcome in ('share', 'handover'):
                continue          # to the shared session that just opened, or back to core's own transfer (resume, validated)
            return outcome

    def _flagged(self, job, record):
        """A pause or cancel asked before its transfer started: honoured now."""
        flag = self.flags.pop(job, None)
        if flag == 'cancel':
            self._discard(record)
            self._set(job, state='cancelled')
            self.live.pop(job, None)
        elif flag == 'pause':
            self._set(job, state='paused')
        elif flag == 'share':
            return None           # a handover asked before the transfer started: the shared path below takes it
        return flag

    def _transfer(self, job, record, request, handler, facts, restart_now):
        if self._flagged(job, record):
            return 'stopped'
        part = self.media.partial({'file': record['file'], 'job': job})
        if isinstance(part, dict) and part.get('code') == 'destination_gone':
            self._set(job, state='failed', note='The save folder is no longer allowed.')
            return 'failed'
        if isinstance(part, dict) and part.get('code') == 'withdrawn':
            with self.lock:
                record['state'] = 'queued'     # this instance ended: continued at the next start, never failed here
            raise OwnerEnded()
        part = _value(part) or {}
        durable = part.get('durable', 0)
        if part.get('state') in ('complete_ready', 'publishing', 'done'):
            return self._complete(job, record, request)     # transferred before a stop: only the completion is left
        key = self.job_keys.get(job) if not restart_now else None
        lineage = source_lineage(request)
        if durable > 0 and self.job_lineage.get(job) != lineage:
            key = None    # R1: durable bytes not validated under this lineage in this instance: Cinema's own resume first
        live = self._shared_live(key, lineage)
        end = time.monotonic() + 5.0
        while live is None and key is not None and key in self.opening and time.monotonic() < end:
            time.sleep(0.02)                      # a stream of this representation is opening: share it, not refetch
            live = self._shared_live(key, lineage)
        if live is not None:
            return self._transfer_shared(job, record, request, live, part)
        resume = durable > 0 and part.get('resumable') and facts.get('range') and not restart_now
        from_byte, restart = (durable, False) if resume else (0, durable > 0)
        chosen = (request['core'].get('selection') or {}).get('file') or {}
        args = {'request': request, 'file': record['file'], 'job': job, 'from_byte': from_byte, 'restart': restart}
        if chosen.get('size'):
            args['expect_size'] = chosen['size']
        started = handler.start(args)
        if _value(started) is None:
            code = started.get('code') if isinstance(started, dict) else None
            if code == 'destination_gone':
                self._set(job, state='failed', note='The save folder is no longer allowed.')
                return 'failed'
            return self._retry(job, 'network', {})
        transfer = started['value']['transfer']
        with self.lock:
            self.transfers[job] = (transfer, handler)
        try:
            while True:
                facts_now = _value(handler.progress({'transfer': transfer, 'wait_ms': POLL_MS})) or {'state': 'failed', 'error': 'network'}
                self._set(job, bytes=facts_now.get('bytes', 0), total=facts_now.get('total') or record.get('total'))
                if (facts_now.get('bytes') or 0) > from_byte:
                    # R1: Cinema's transfer passed its own fresh or resume checks on THIS address (Content-Range, size,
                    # If-Range) and wrote: the file's durable bytes are now this lineage's
                    self.job_lineage[job] = lineage
                if facts_now['state'] in ('queued', 'running'):
                    if self.ctx.stopping.is_set():
                        handler.cancel({'transfer': transfer})
                    continue
                break
        finally:
            with self.lock:
                self.transfers.pop(job, None)
        flag = self.flags.pop(job, None)
        if self.ctx.stopping.is_set() and facts_now['state'] == 'cancelled':
            with self.lock:
                record['state'] = 'queued'                   # continued at the next start (or waits for the viewer)
            return 'stopped'
        if flag == 'share':
            if facts_now['state'] == 'done':
                return self._complete(job, record, request)   # it finished before the handover: nothing to share
            return 'share'                                    # its durable bytes stay; the job goes on with the stream
        if flag:
            if flag == 'cancel':
                self._discard(record)
                self._set(job, state='cancelled')
                self.live.pop(job, None)
            else:
                self._set(job, state='paused')
            return 'stopped'
        if facts_now['state'] == 'cancelled':
            # Stopped by Cinema, not by the viewer: its folder revoked, or its transfer ended with this instance.
            part = self.media.partial({'file': record['file'], 'job': job})
            if isinstance(part, dict) and part.get('code') == 'destination_gone':
                self._set(job, state='failed', note='The save folder is no longer allowed.')
                return 'failed'
            return self._retry(job, 'network', {})
        if facts_now['state'] == 'done':
            return self._complete(job, record, request)
        error = facts_now.get('error')
        if error == 'resume_refused' and not restart_now:
            # Safe resume could not be established (the server ignored Range, the file changed, ...): an explicit
            # restart from the first byte, said on the job; never a splice onto the old bytes.
            self._set(job, note='Started again from the beginning: it could not continue safely (%s).' % (facts_now.get('reason') or 'resume'))
            return 'restart'
        return self._retry(job, error, facts_now)

    def _transfer_shared(self, job, record, request, live, part):
        """0.4.0: the save of a representation a cached stream session is reading (the SAME key). Its bytes come from that
        session's store, committed in order to the job's own partial through Cinema's job-owned write (fsynced, at the
        durable end, under the session's size and validators); its holes are fetched by the session's claims, after the
        player's demand. A partial of ANOTHER representation is never continued (restart, said on the job). Pause, cancel
        or a revoked folder end only this job; the stream plays on. If the session ends first (the stream's source failed or
        changed), the job goes back to Cinema's own transfer, which resumes only under its validators."""
        streaming = self._streaming_module()
        size, validators = live.size, _norm(live.validators)
        durable = part.get('durable', 0)
        same = durable > 0 and part.get('total') == size and part.get('validators') == validators
        position = durable if same else 0
        restart = durable > 0 and not same
        if restart:
            self._set(job, note='Started again from the beginning: the part already saved was another version of the file.')
        try:
            live.attach_save(job, position)
        except streaming.Ended:
            return 'handover'
        with self.lock:
            self.transfers[job] = ('shared', None)
        try:
            while position < size:
                flag = self.flags.get(job)
                if flag in ('pause', 'cancel'):
                    self.flags.pop(job, None)
                    if flag == 'cancel':
                        with self.lock:
                            self.transfers.pop(job, None)
                        self._discard(record)
                        self._set(job, state='cancelled')
                        self.live.pop(job, None)
                    else:
                        self._set(job, state='paused')
                    return 'stopped'
                if self.ctx.stopping.is_set():
                    with self.lock:
                        record['state'] = 'queued'
                    return 'stopped'
                try:
                    data = live.save_take(job, position, WRITE_MAX, POLL_MS / 1000.0)
                except streaming.Unavailable:
                    continue
                except streaming.Ended:
                    return 'handover'
                answer = self.media.write({'file': record['file'], 'job': job, 'offset': position, 'data': data, 'total': size,
                                           'validators': validators, 'restart': restart})
                value = _value(answer)
                if value is None:
                    code = answer.get('code') if isinstance(answer, dict) else None
                    if code == 'destination_gone':
                        self._set(job, state='failed', note='The save folder is no longer allowed.')
                        return 'failed'
                    if code == 'withdrawn':
                        # This instance ended (owner gone; the host sets "stopping" just after): the job stays queued to
                        # continue at the next start, and the runner ends now, so it is never picked up again by an
                        # instance whose calls are already refused (that would fail it as "no handler").
                        with self.lock:
                            record['state'] = 'queued'
                        raise OwnerEnded()
                    if code == 'representation_changed':
                        self.job_keys[job] = None             # not shared again this run: never spliced; Cinema's own
                        return 'handover'                     # transfer decides under its validators
                    return self._retry(job, 'storage', {})
                restart = False
                position = value['durable']
                self.job_lineage[job] = source_lineage(request)   # R1: bytes of a session that validated this lineage
                self._set(job, bytes=position, total=size)
        finally:
            with self.lock:
                if (self.transfers.get(job) or (None,))[0] == 'shared':
                    self.transfers.pop(job, None)
            live.detach_save(job)
        return self._complete(job, record, request)

    def _complete(self, job, record, request):
        self._set(job, state='verifying')
        chosen = (request['core'].get('selection') or {}).get('file') or {}
        args = {'file': record['file'], 'job': job}
        if chosen.get('size'):
            args['expect_size'] = chosen['size']
        done = self.media.complete(args)
        value = _value(done)
        if value is None:
            code = done.get('code') if isinstance(done, dict) else None
            if code == 'withdrawn':
                # This instance ended while it completed (0.2.1): nothing was published; the transferred file stays
                # and is completed at the next start.
                with self.lock:
                    record['state'] = 'queued'
                return 'stopped'
            if code == 'destination_gone':
                self._set(job, state='failed', note='The save folder is no longer allowed.')
                return 'failed'
            self._set(job, state='failed', note='The saved file did not match what was expected; it was not kept as finished.')
            return 'failed'
        self._set(job, state='done', note='Saved as %s.' % value['label'][:120], failures=0)
        self.live.pop(job, None)
        return 'done'

    def _retry(self, job, error, facts):
        """A failure: final for a refused link, a changed file or a revoked folder; otherwise retried with growing
        pauses (30 s doubled, at most 15 min, 6 times), never before a service's Retry-After."""
        record = self.jobs[job]
        final = {'link_refused': 'The source refused the link, also after asking the provider again.',
                 'content_changed': 'The source now offers a different file.',
                 'destination_gone': 'The save folder is no longer allowed.',
                 'too_large': 'The source sent more than the file it named.',
                 'address_refused': 'The source\'s address is not one Cinema connects to.'}
        if error in final:
            self._set(job, state='failed', note=final[error])
            return 'failed'
        failures = int(record.get('failures') or 0) + 1
        if failures > RETRY_LIMIT:
            self._set(job, state='failed', failures=failures, note='It failed %d times in a row; resume it to try again.' % RETRY_LIMIT)
            return 'failed'
        now = _wall()
        retry_at = now + min(RETRY_MAX, RETRY_BASE * 2 ** (failures - 1))
        if facts.get('not_before'):
            retry_at = max(retry_at, facts['not_before'])       # the service's minimum, in full
        self._set(job, state='queued', failures=failures, retry_at=int(retry_at + 0.999),
                  note='Trying again later (%s).' % (error or 'network'))
        return 'retry'
