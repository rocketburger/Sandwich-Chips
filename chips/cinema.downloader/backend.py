"""Downloader (cinema.downloader): keeps the data other chips DECLARE fresh, for them. It provides cinema.datasets/1 and
does its transfers through Cinema's cinema.transfer/1 (which it consumes, with the capability "transfer").

What it owns, and what it never does:
- WHEN: each consumer's fetch is one job, keyed by who granted it and which fetch (cinema.transfer/1 describe), never by
  the grant reference, so the frequent ensure() calls of a consumer's lookups share one job, one schedule and one
  transfer. A job is refreshed when its published copy is missing or older than the consumer asks (max_age_s), never
  while it runs, and never before its back-off ends.
- RETRIES: its own back-off is 60 s doubled per failure in a row, at most an hour. A service's rate limit (429/503) is a
  separate MINIMUM: Cinema states the server's Retry-After in full as an absolute not-before time (delta-seconds or an
  HTTP date, never shortened, 0.1.1), and it never asks again before it, however long. Both are kept in its storage as
  one absolute retry time, so a restart neither resets nor shortens them; freshness is always read from the consumer's published copy (describe), so a restart, or a copy
  Cinema adopted, never causes a needless download.
- AT MOST 2 transfers at once (Cinema's own bound is the same); more jobs wait their turn.
- PROGRESS: ensure / status answer at once (they never wait for a download): ready, refreshing (with bytes), or failed
  (with when it will try again).
- It never sees the bytes, a path or a URL: Cinema downloads under the consumer's own declaration and publishes the
  consumer's copy only after the consumer's own check. A copy always belongs to the consumer.
- Turned off or removed: its transfers end with it (Cinema retires them; nothing half-done is published) and its jobs
  are dropped; their back-off stays in its storage. A consumer keeps answering from what it has.

Python 3.8 (Kodi's): standard library only."""
import hashlib
import threading
import time

from cinema_services import OwnerEnded, ServiceUnavailable

CONTRACT, MAJOR, NAME = 'cinema.datasets', 1, 'downloader'
TRANSFER = ('cinema.transfer', 1, 'cinema')
BACKOFF, BACKOFF_MAX = 60, 3600
MAX_RUNNING = 2
BUDGET_S = 300                 # one transfer's time budget (Cinema allows at most 600)
TICK_S = 30.0                  # how often its own schedule looks again at the jobs it knows
POLL_MS = 250                  # short polls: a worker sees stopping within a quarter second
_wall = time.time              # tests substitute a modeled wall clock

_instance = None


def ok(value):
    return {'state': 'ok', 'value': value}


def refused(code, detail=None):
    out = {'state': 'refused', 'code': code}
    if detail:
        out['detail'] = detail
    return out


class Job(object):
    __slots__ = ('key', 'grant', 'max_age', 'priority', 'running', 'bytes', 'forced')

    def __init__(self, key):
        self.key, self.grant, self.max_age, self.priority = key, None, None, 'background'
        self.running, self.bytes, self.forced = False, 0, False


class Downloader(object):
    """cinema.datasets/1 (contracts/cinema.datasets/1.json in Cinema). Each operation takes one object and answers the
    cinema.answer/1 envelope."""
    CONTRACT_OPERATIONS = ('ensure', 'status', 'refresh', 'forget')

    def __init__(self, ctx, transfer):
        self.ctx, self.transfer = ctx, transfer
        self.lock = threading.Lock()
        self.jobs = {}
        self.slots = threading.BoundedSemaphore(MAX_RUNNING)

    # ---- the schedule kept in its storage (back-off only; freshness is the consumer's published copy) ------------------
    @staticmethod
    def _slot(key):
        return 'job-' + hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]

    def _kept(self, key):
        try:
            value = (self.ctx.storage.get() or {}).get(self._slot(key))
        except Exception:
            value = None
        return value if isinstance(value, dict) else {}

    def _keep(self, key, value):
        if self.ctx.stopping.is_set():
            return                          # nothing is written once it is being turned off
        try:
            self.ctx.storage.set(self._slot(key), value)
        except Exception:
            pass                           # stopping, or storage refused: the back-off is kept in this session only

    # ---- what a consumer asks ------------------------------------------------------------------------------------------
    def _args(self, args, need_age):
        if not isinstance(args, dict) or not isinstance(args.get('grant'), str):
            return None
        if need_age and not (type(args.get('max_age_s')) is int and 60 <= args['max_age_s'] <= 604800):
            return None
        if args.get('priority') not in (None, 'open', 'background'):
            return None
        return args

    def _describe(self, grant):
        """(key, published facts or None) of a grant through Cinema's metadata-only describe, or (None, refusal)."""
        try:
            answer = self.transfer.describe({'grant': grant})
        except (OwnerEnded, ServiceUnavailable):
            return None, refused('withdrawn')
        if answer.get('state') != 'ok':
            return None, refused('invalid_grant')
        facts = answer['value']
        return '%s:%s' % (facts['grantor'], facts['fetch']), facts.get('published')

    def _facts(self, job, published, now):
        """refreshing (a transfer runs: its bytes so far) | failed (its last refresh failed: when it tries again) | ready (a
        published copy exists; it may be older than asked while the next refresh waits) | failed (nothing yet)."""
        kept = self._kept(job.key)
        facts = {}
        if published:
            facts.update(generation=published['generation'], fetched=published['fetched'])
        if job.running:
            facts.update(state='refreshing', progress={'bytes': job.bytes})
        elif kept.get('failures') and now < kept.get('retry_at', 0):
            facts.update(state='failed', retry_at=int(kept['retry_at']))
        else:
            facts['state'] = 'ready' if published else 'failed'
        return facts

    def _due(self, job, published, now):
        if job.running or job.grant is None:
            return False
        kept = self._kept(job.key)
        if now < kept.get('retry_at', 0):
            return False                    # backing off (a refresh asked now still waits for it)
        if job.forced:
            return True
        return not published or now - published['fetched'] >= (job.max_age or BACKOFF_MAX)

    def _ask(self, args, need_age, force=False, start=True):
        args = self._args(args, need_age)
        if args is None:
            return refused('invalid_request')
        if self.ctx.stopping.is_set():
            return refused('withdrawn')
        key, published = self._describe(args['grant'])
        if key is None:
            return published                # its refusal
        now = _wall()
        with self.lock:
            job = self.jobs.get(key)
            if job is None:
                job = self.jobs[key] = Job(key)
            job.grant = args['grant']        # the newest authority of this consumer's fetch (its activation may be new)
            if need_age:
                job.max_age, job.priority = args['max_age_s'], args.get('priority') or job.priority
            job.forced = job.forced or force
            due = start and self._due(job, published, now)
            if due:
                job.running, job.bytes = True, 0
            facts = self._facts(job, published, now)
        if due:
            try:
                self.ctx.spawn(self._run, job)
            except Exception:
                with self.lock:
                    job.running = False
                return refused('withdrawn')
        return ok(facts)

    def ensure(self, args):
        return self._ask(args, need_age=True)

    def status(self, args):
        return self._ask(args, need_age=False, start=False)

    def refresh(self, args):
        return self._ask(args, need_age=False, force=True)

    def forget(self, args):
        args = self._args(args, need_age=False)
        if args is None:
            return refused('invalid_request')
        key, _ = self._describe(args['grant'])
        if key is None:
            return refused('invalid_grant')
        with self.lock:
            self.jobs.pop(key, None)
        self._keep(key, None)
        return ok({})

    # ---- one refresh ---------------------------------------------------------------------------------------------------
    def _run(self, job):
        with self.slots:                     # at most MAX_RUNNING at once; the rest wait their turn
            outcome = self._transfer(job)
        with self.lock:
            job.running, job.forced = False, False
        if outcome is None:
            return                           # stopped, or its grant ended: not a failure of the service
        kept, now = self._kept(job.key), _wall()
        if outcome == 'published':
            self._keep(job.key, {'failures': 0, 'retry_at': 0, 'last_ok': int(now)})
            return
        failures = int(kept.get('failures') or 0) + 1
        retry_at = now + min(BACKOFF_MAX, BACKOFF * 2 ** (failures - 1))     # its own bounded back-off
        if isinstance(outcome, tuple):       # ('rate_limited', not_before): the server's minimum, kept in full
            retry_at = max(retry_at, outcome[1] or 0)
            outcome = outcome[0]
        self._keep(job.key, {'failures': failures, 'retry_at': int(retry_at + 0.999), 'last_error': outcome})

    def _transfer(self, job):
        """-> 'published' | a failure code | ('rate_limited', seconds) | None (stopped, or the grant ended)."""
        if self.ctx.stopping.is_set():
            return None
        try:
            started = self.transfer.start({'grant': job.grant, 'budget_s': BUDGET_S})
            if started.get('state') != 'ok':
                return None if started.get('code') in ('invalid_grant', 'withdrawn', 'busy') else started.get('code')
            transfer = started['value']['transfer']
            while True:
                if self.ctx.stopping.is_set():
                    self.transfer.cancel({'transfer': transfer})
                    return None
                facts = self.transfer.progress({'transfer': transfer, 'wait_ms': POLL_MS})
                if facts.get('state') != 'ok':
                    return None
                facts = facts['value']
                job.bytes = facts.get('bytes', 0)
                if facts['state'] == 'staged':
                    break
                if facts['state'] == 'cancelled':
                    return None
                if facts['state'] == 'failed':
                    error = facts.get('error') or 'network'
                    # the server's not-before minimum, in full (absolute epoch seconds), when it stated one
                    return (error, facts.get('not_before')) if error == 'rate_limited' else error
            published = self.transfer.publish({'transfer': transfer})
        except (OwnerEnded, ServiceUnavailable):
            return None                      # it is being turned off
        if published.get('state') == 'ok':
            return 'published'
        if published.get('code') in ('withdrawn', 'invalid_grant'):
            return None                      # the consumer went away meanwhile: nothing to retry for it
        return published.get('code') or 'provider_failed'   # its check refused the copy, or a timeout: back off

    # ---- its own schedule ----------------------------------------------------------------------------------------------
    def tick(self):
        """Look again at the jobs it knows (their consumers' newest grants): refresh what became stale or whose back-off
        ended. A grant that ended is left until its consumer asks again."""
        for job in list(self.jobs.values()):
            if self.ctx.stopping.is_set() or job.grant is None or job.max_age is None:
                continue
            self._ask({'grant': job.grant, 'max_age_s': job.max_age, 'priority': job.priority}, need_age=True)

    def loop(self):
        while not self.ctx.stopping.wait(TICK_S):
            self.tick()


def _execution():
    """execution.py, loaded by path beside this file (as the host loads backend.py): never put in sys.modules."""
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'execution.py')
    spec = importlib.util.spec_from_file_location('cinema_downloader_execution_%x' % id(path), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def start(ctx):
    """Provides cinema.datasets/1 over this instance's own cinema.transfer/1 handle (unchanged since 0.1.1), and (0.2.0)
    source execution over Cinema's cinema.media-transfer/1: cinema.source-execution/1 and its built-in https handler
    (cinema.source-handlers/1, execution.py). A Cinema without cinema.transfer cannot run it: the start fails and says so."""
    global _instance, _executor
    transfer = ctx.services.get(*TRANSFER)
    if transfer is None:
        raise RuntimeError('this Cinema offers no %s/%d service' % TRANSFER[:2])
    _instance = Downloader(ctx, transfer)
    ctx.services.provide(CONTRACT, MAJOR, NAME, _instance)
    ctx.spawn(_instance.loop)
    execution = _execution()
    media = ctx.services.get(*execution.MEDIA)
    _executor = execution.Executor(ctx, media)
    ctx.services.provide(execution.HANDLERS[0], execution.HANDLERS[1], execution.BUILTIN, execution.HttpsHandler(media))
    ctx.services.provide(*(execution.EXECUTION + (_executor,)))
    ctx.services.watch(execution.PROVIDERS, _executor.provider_event)
    ctx.spawn(_executor.loop)
    # Its page part's reads (0.2.2, capability backend.reads): whether it can save now, its saves, and one save's
    # pause / resume / cancel. The page part says what to show; the skin draws it.
    ctx.reads.provide('state', _read_state)
    ctx.reads.provide('jobs', _read_jobs)
    ctx.reads.provide('job', _read_job)
    ctx.reads.provide('streams', _read_streams)   # 0.6.0: its cached streams' counters (no id, address or title)
    ctx.log('Downloader started (dataset refresh for the chips that hand it a grant; source execution: %s)'
            % ('direct https play and save' if media is not None else 'unavailable in this Cinema'))


_executor = None


def _read_streams(args):
    """0.6.0: each cached stream's state and counters (diagnostics for the page and proofs): never an id, address or title."""
    return dict(streams=_executor.stream_counters() if _executor is not None else [])


def _read_state(args):
    described = (_executor.describe({}).get('value') or {}) if _executor is not None else {}
    # 0.7.0: node_stream: whether "Play through a node" may be offered now (node streams on, a session-capturing player,
    # a paired node). The host still asks the user which node and confirms the link for each stream.
    node_stream = False
    try:
        node_stream = bool(_executor is not None and _executor.nodes.stream_ready())
    except Exception:
        node_stream = False
    return {'save': bool(((described.get('intents') or {}).get('save') or {}).get('supported')), 'node_stream': node_stream}


def _read_jobs(args):
    answer = _executor.list({}) if _executor is not None else {}
    return {'jobs': (answer.get('value') or {}).get('jobs', []) if answer.get('state') == 'ok' else []}


def _read_job(args):
    action = args.get('action') if isinstance(args, dict) else None
    if _executor is None or action not in ('pause', 'resume', 'cancel') or not isinstance(args.get('job'), str):
        return {'state': None, 'refused': 'invalid_request'}
    answer = getattr(_executor, action)({'job': args['job']})
    if answer.get('state') != 'ok':
        return {'state': None, 'refused': answer.get('code') or 'refused'}
    return {'state': answer['value'].get('state')}


def stop():
    global _instance, _executor
    if _executor is not None:
        _executor.wake.set()           # its runner sees "stopping" at once, not after its idle wait
        _executor.stop_streams()       # its cached sessions end: their ranges close, their memory is freed
    _instance = _executor = None
