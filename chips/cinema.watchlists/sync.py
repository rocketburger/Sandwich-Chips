"""Watchlists progress sync (0.17.0, 2026-12-21): the user's opt-in, what the service last said, a durable queue of finished
episodes, and the catch-up of what was finished earlier (by itself since 0.21.0). Accounts & Services holds the token, the fixed requests
and the verified viewer; this module decides WHETHER, WHAT and WHEN, and never sees a token or a user id.

Consent. Nothing is written unless the user turned sync on for that service here (bound to the account connected at that
moment) AND the title's destination is that service (their choice on the title, or their rule). The account is known by
Accounts' opaque binding. Everything queued names it; while another account is connected nothing is queued or sent, and
what waits for the first account stays for it.

Identity. A title is the service's own id as the video extension stated it on the INSTALLMENT (a season or cour entry), with
that installment's own episode numbers. A title without that id is never matched by name, nor by another catalogue's
numbering.

What may be written: the entry's progress raised along an unbroken run of episodes finished here. An episode finished out of
order waits ("gap") for the ones between; the next catch-up sends it as it is. A lower or equal number is never written. A planned title
moves to watching; a paused, dropped or completed one only when the user chooses it.

Catch-up (0.21.0; the user's decision of 2027-01-01: what a tracker is missing is sent by itself). `tend` looks when Cinema starts, when
a tracker is chosen, and once a day; what is missing goes to the queue, over episodes not recorded between (the number is the last
one finished). Left to the user: a paused, dropped or completed title (`status`) and what was finished before they switched to another
account (`account`). What they chose not to send (`passed`) or set back there is never sent again.

What the service said (`seen`), per account and title: [progress, updated, status, floor, reset]. `updated` is the service's
time of its last change, so an older answer never replaces a newer one. A progress that went DOWN (or a rewatch begun, or
an entry removed) is the user's own reset: `floor` is its time and only episodes finished after it count. The first time a
title is seen, `floor` is its last change there: an episode finished before that edit is asked about, never assumed.

Sending. Read first, always (one read for up to BATCH titles), then one write per title with what was read as its
condition; the intent is saved BEFORE the write. An answer that never came is "unconfirmed": at least UNCONFIRMED_S later
the title is read again, and written again only if the read shows it was not applied and nobody changed it meanwhile.

0.18.0: `service` here is a TRACKER's id (adapters.Known.writer: the list service whose progress it takes). A tracker that keeps
plays instead of a number has its queue in plays.py; the switch, the worker, the clock and the page's read are shared here.

`context`, `adapters` and `plays` are given by backend.load()."""
import json
import threading
import time

BATCH, SPACING_S = 10, 2.1             # titles read at once; between two requests (AniList states 30 a minute when degraded)
RETRY_S, RETRY_MAX_S, UNCONFIRMED_S = 60, 3600, 60
GAP_S, AIRS_S, REFRESH_S = 6 * 3600, 3600, 300
MAX_ITEMS, MAX_EPISODES, MAX_QUEUE = 300, 400, 36000        # the queue's own share of this module's 64 KB
MAX_SEEN, MAX_RECENT, MAX_ROWS, MAX_LOOKUPS = 250, 12, 100, 20
MOVES = ('paused', 'dropped', 'completed')                 # statuses a write would contradict: the user is asked
LOOK_S, MORE_S, FULL_S, LOCAL_S = 86400, 30, 600, 15       # the next look: a day later; more to compare; no room; not connected
# Refusals of a write that mean it was never applied. Anything else leaves the outcome unknown.
NOT_APPLIED = ('rate_limited', 'network', 'not_connected', 'needs_attention', 'authentication_failed', 'permission_denied', 'token_expired',
               'account_changed', 'changed_since_read', 'changed', 'not_found', 'rejected', 'service_error', 'bad_response', 'busy', 'stopped',
               'not_supported', 'provider_unavailable', 'no_provider', 'unknown_operation', 'invalid_arguments')
SIGN_IN = ('not_connected', 'needs_attention', 'authentication_failed', 'permission_denied', 'token_expired')


class SignIn(object):
    """What plays.py shares of this file."""
    SIGN_IN, NOT_APPLIED, MAX_LOOKUPS, MORE_S, FULL_S = SIGN_IN, NOT_APPLIED, MAX_LOOKUPS, MORE_S, FULL_S


def extend(base, episodes):
    """The last episode of the unbroken run that continues `base` (base itself when the next one is not there)."""
    while base + 1 in episodes:
        base += 1
    return base


def place(have, episodes):
    """The episode a series was watched up to on this device: continuing what is known (`have`); with nothing known, the
    run from episode 1, or the latest finished one when the viewer began in the middle. None when nothing is known."""
    if have:
        return extend(have, episodes)
    return extend(0, episodes) or (max(episodes) if episodes else None)


class Sync(object):
    def __init__(self, stored, store, reader, known, policy, history=lambda: None, resolver=None, clock=time.time, monotonic=time.monotonic):
        """history(): Cinema's cinema.viewing-history entries, or None (an older Cinema). resolver(ids) -> the media
        reference a video extension states for exactly these ids, or None."""
        self.stored, self.store, self.reader, self.known, self.policy = stored, store, reader, known, policy
        self.history, self.resolver, self.clock, self.monotonic = history, resolver, clock, monotonic
        self.lock = threading.RLock()                 # memory and storage only: never held over a request
        self.stopping, self.wait = threading.Event(), None
        self.awake, self.due, self.last, self.busy = threading.Event(), 0.0, None, False
        self.revision, self.problem, self.hold = 0, None, {}
        self.wanted, self.read_at = {}, {}            # titles Home follows, to be read again now and then
        self.jobs, self.previews, self.asked = {}, 0, []        # the catch-up: one look per tracker, and those not begun
        self.looks, self.failures = {}, {}                      # when each tracker is looked at next; looks failed in a row
        plays.sync_words = SignIn
        self.plays = plays.Plays(self)
        data = self.stored() or {}
        raw = data.get('queue')
        self.queue = raw if isinstance(raw, dict) else {}
        raw = data.get('seen')
        self.seen = raw if isinstance(raw, dict) else {}
        raw = data.get('synced')
        self.recent = raw if isinstance(raw, list) else []
        for item in [i for by in self.queue.values() for held in by.values() for i in held.values()]:
            if item.get('sent'):                      # a write was under way when Cinema ended: read before anything
                item.update(state='unconfirmed', next=max(item.get('next') or 0, item['sent'][1] + UNCONFIRMED_S))

    # ---- the user's choice -------------------------------------------------------------------------------------------
    def settings(self):
        raw = (self.stored() or {}).get('sync')
        return {k: v for k, v in raw.items() if isinstance(v, dict) and isinstance(v.get('account'), str)} if isinstance(raw, dict) else {}

    def adapter(self, service):
        """The service as Accounts declares it now, or (Accounts off, starting or signed out) as it was when turned on."""
        found = self.known.writer(service)
        if found is not None:
            return found
        kept = self.settings().get(service)
        return adapters.Declared(service, kept['label'], dict(namespace=kept['ns'], media_types=[kept['kind']], writes=True)) if kept else None

    def keeps_plays(self, service, scope=None):
        """Whether this tracker (for this scope) keeps plays: as it states now, else as when it was turned on."""
        scopes = (self.policy.trackers.table()['rows'].get(service) or {}).get('scopes') or {}
        facts = scopes.get(scope) or next(iter(scopes.values()), None)
        return facts['model'] == 'history' if facts else service in self.plays.settings() and service not in self.settings()

    def consent(self, service, scope=None):
        """{on, account, ...} of the user's switch for this tracker, or None: never turned on."""
        return (self.plays.settings() if self.keeps_plays(service, scope) else self.settings()).get(service)

    def rechosen(self):
        """The user changed where a scope goes: what waits is looked at again."""
        before, self.jobs = list(self.jobs), {}
        for service in before:                    # a look made under the earlier choice is worth nothing: made again
            self.look(service)
        self._changed(wake=True)

    def account(self, service, max_age=0, scope=None):
        if self.keeps_plays(service, scope):
            return self.plays.account(service, max_age, scope)
        adapter = self.adapter(service)
        return self.reader.binding(adapter, max_age) if adapter is not None else (None, 'not_available')

    def turn(self, service, on, scope=None, account=None):
        """The switch. With `scope`, from the choice for that scope (`account`: the one it was made with); without, from Lists,
        Sync: then every scope this tracker was chosen for goes with the account connected now."""
        if on and account is None:
            if self.consent(service) is None and service not in self.policy.trackers.table()['rows']:
                raise ValueError('unknown_service')
            account, code = self.account(service, 0, scope)
            if account is None:
                raise ValueError(code)
            self.policy.renew(service, account)
        if self.keeps_plays(service, scope):
            self.plays.turn(service, on, account)
            return self.rechosen()
        adapter = self.adapter(service)
        if adapter is None:
            raise ValueError('unknown_service')
        settings = self.settings()
        if on:
            settings[service] = dict(on=True, account=account, since=int(self.clock()), after=self.after(settings.get(service), account), ns=adapter.namespaces[0],
                                     kind=adapter.kind, label=adapter.label)
        elif service in settings:
            settings[service] = dict(settings[service], on=False)
        self.store('sync', settings)
        self.rechosen()

    def after(self, before, account):
        """What was finished up to this time is sent to `account` only by the user: 0, or when they switched to it from another one."""
        return 0 if before is None else before.get('after') or 0 if before['account'] == account else int(self.clock())

    # ---- memory and storage --------------------------------------------------------------------------------------------
    def _changed(self, wake=False):
        self.revision += 1
        if wake:
            self.awake.set()

    def items(self, service, account):
        return self.queue.get(service, {}).get(account, {})

    def _save_queue(self):
        """Persist the queue; True when it is saved. A full store first gives up remembered answers (`seen`: a read brings
        them back), never a waiting episode."""
        with self.lock:
            for service in list(self.queue):
                self.queue[service] = {a: held for a, held in self.queue[service].items() if held}
                if not self.queue[service]:
                    del self.queue[service]
            for attempt in (0, 1):
                try:
                    self.store('queue', self.queue)
                    self.problem = None
                    return True
                except Exception:
                    if attempt:
                        break
                    self._trim_seen(0)
                    try:
                        self.store('seen', self.seen)
                    except Exception:
                        break
            self.problem = 'not_saved'
            return False

    def _trim_seen(self, limit):
        for service, accounts in self.seen.items():
            for account, rows in accounts.items():
                held = self.items(service, account)
                loose = [m for m in rows if m not in held and not rows[m][4]]       # a reset the user made is kept longest
                for media in loose[:max(0, len(rows) - limit)]:
                    del rows[media]
                for media in [m for m in rows if m not in held][:max(0, len(rows) - max(limit, 60))]:
                    del rows[media]

    # ---- what the service said -----------------------------------------------------------------------------------------
    def row(self, service, account, media):
        with self.lock:
            found = self.seen.get(service, {}).get(account, {}).get(str(media))
            return list(found) if found else None

    def observe(self, service, account, facts, save=True):
        """One answer about one title ({media_id, listed, status, progress, updated}): the row that now stands. An answer
        older than the last one changes nothing (the last one is returned)."""
        media, updated = str(facts['media_id']), facts.get('updated') or 0
        progress, status = facts['progress'], facts.get('status') or ''
        with self.lock:
            rows = self.seen.setdefault(service, {}).setdefault(account, {})
            old = rows.get(media)
            if old and status and old[2] and (updated < old[1] or (updated == old[1] and progress < old[0])):
                return list(old)
            if old is None:
                new = [progress, updated, status, updated, 1 if status == 'repeating' else 0]
            elif progress < old[0] or (status == 'repeating' and old[2] != 'repeating') or (not status and old[2]):
                new = [progress, updated, status, updated or int(self.clock()), 1]
            else:
                new = [progress, updated, status, old[3], old[4]]
            if new != old:
                rows.pop(media, None)
                rows[media] = new
                self._changed()
                if save:
                    self.save_seen()
            return list(new)

    def save_seen(self):
        with self.lock:
            self._trim_seen(MAX_SEEN)
            try:
                self.store('seen', self.seen)
            except Exception:
                pass                                 # only remembered answers: the next read brings them back

    # ---- finished here -------------------------------------------------------------------------------------------------
    def finished(self):
        """{"namespace:id": {episode: time (0: not recorded)}} of the episodes finished in Cinema, from its own viewing
        history; {} when the user turned local progress off, None when this Cinema has no such history."""
        entries = self.history()
        if entries is None:
            return None
        out = {}
        if (self.stored() or {}).get('local_progress', 'followed') != 'followed':
            return out
        for entry in entries:
            if entry.get('state') == 'finished' and type(entry.get('episode')) is int:
                for pair in entry['ids'].items():
                    out.setdefault('%s:%s' % pair, {})[entry['episode']] = entry.get('at') or 0
        return out

    def _known(self, service, ids, finished):
        """(row or None, {episode: time} that counts after it) for one installment on `service`."""
        adapter = self.adapter(service)
        media = (ids or {}).get(adapter.namespaces[0]) if adapter is not None else None
        episodes = {}
        for pair in (ids or {}).items():
            episodes.update((finished or {}).get('%s:%s' % pair) or {})
        if media is None:
            return None, episodes
        account = self.account(service, 1.0)[0] or (self.settings().get(service) or {}).get('account')
        row = self.row(service, account, media) if account else None
        with self.lock:
            waiting = {n: at for n, at in (self.items(service, account).get(str(media)) or {}).get('e', [])} if account else {}
        if row and row[4]:
            episodes = {n: at for n, at in episodes.items() if at > row[3]}
            waiting = {n: at for n, at in waiting.items() if at > row[3]}
        episodes = dict(episodes)
        episodes.update(waiting)
        return row, episodes

    def watched(self, ids, have, finished):
        """How far one installment was watched, from what this device kept (`have`), its finished episodes and what the
        service said, whichever is further; after a reset on the service, from that reset on."""
        row, episodes = None, {}
        for adapter in self.known.values():
            if getattr(adapter, 'writes', False) and adapter.namespaces[0] in (ids or {}):
                row, episodes = self._known(adapter.tracker, ids, finished)
                break
        else:
            for pair in (ids or {}).items():
                episodes.update((finished or {}).get('%s:%s' % pair) or {})
        if row and row[4]:
            have = None
        return place(max(have or 0, row[0] if row else 0), episodes)

    def run_of(self, ids, finished):
        """The unbroken run of one installment: from what the service confirmed (or its start), nothing skipped."""
        for adapter in self.known.values():
            if getattr(adapter, 'writes', False) and adapter.namespaces[0] in (ids or {}):
                row, episodes = self._known(adapter.tracker, ids, finished)
                return extend(row[0] if row else 0, episodes)
        return extend(0, (finished or {}).get(next(('%s:%s' % p for p in (ids or {}).items()), ''), {}))

    def overlay(self, service, entry, finished):
        """A list entry the service just answered -> (its progress, never an answer older than one already seen; that number
        continued by the episodes finished here since; the waiting item's word or None)."""
        progress, media = entry['progress'], str(entry['media_id'])
        adapter = self.known.get(service)
        if adapter is None:
            return progress, progress, None
        if getattr(adapter, 'writes', False):
            service = adapter.tracker                # asked by the list service's name; kept under its tracker's
            account = self.account(service, 1.0)[0]
            if account is not None:
                row = self.observe(service, account, dict(entry, listed=True), save=False)
                if row[2]:
                    progress = row[0]
                _, episodes = self._known(service, {adapter.namespaces[0]: media}, finished)
                floor = row[3]
                with self.lock:
                    item = self.items(service, account).get(media)
                    waiting = {n for n, _ in item['e']} if item else set()
                    word = item['state'] if item else None
                return progress, extend(progress, {n for n, at in episodes.items() if at > floor or n in waiting}), word
        if type(entry.get('updated')) is not int:
            return progress, progress, None          # without the service's own time an earlier viewing is not told from a later one
        local = (finished or {}).get('%s:%s' % (adapter.namespaces[0], media)) or {}
        return progress, extend(progress, {n for n, at in local.items() if at > entry['updated']}), None

    # ---- the queue -----------------------------------------------------------------------------------------------------
    def completed(self, ref, destination):
        """An episode was watched through, in a session whose destination was the tracker `destination`["destination"]. The intent
        kept to show when reporting to it is on ({state: queued | held ...}), else None (the policy says why nothing is sent)."""
        service = (destination or {}).get('destination')
        if not isinstance(service, str) or service == 'none' or not ref:
            return None
        if self.keeps_plays(service, context.scope_of(ref)):
            return self.plays.completed(ref, service)
        settings = self.settings().get(service)
        if not settings or not settings.get('on') or self.policy.trackers.blocked(service, settings['kind']):
            return None
        mapping, _problem = self.adapter(service).map(ref)
        if mapping is None:
            return None
        base = dict(service=service, action='completed', mapping=mapping)
        film = mapping['episode'] is None and ref['kind'] == 'movie'
        number = 1 if film else mapping['episode']
        # 0.20.0: a special counts too. The number is that of the exact entry the mapping names (an installment's own numbering, or a
        # counterpart's), never a special's place in a series; and an entry with fewer episodes there is a question, not a write.
        if not number:
            return dict(base, state='held', reason='numbering', message=REASON['numbering'])
        account = self.account(service)[0] or self.reader.last_account.get(self.adapter(service).id)
        chosen = self.policy.account_of(service, ref)
        if (account or settings['account']) != settings['account'] or (chosen or settings['account']) != settings['account']:
            return dict(base, state='held', reason='account_changed', message=REASON['account_changed'])
        part = ref.get('installment') or {}
        title = part.get('label') or (ref.get('work') or {}).get('label') or ref.get('label')
        # w, s: the title and scope it was finished in, so a choice the user makes since is respected before it is sent
        asked = {k: v for k, v in dict(w=context.work_key(ref), s=context.scope_of(ref)).items() if v}
        if not self._add(service, settings['account'], mapping['media_id'], {n: int(self.clock()) for n in range(mapping.get('first') or number, number + 1)}, title=title, film=film, **asked):
            return dict(base, state='held', reason='queue_full', message=REASON['queue_full'])
        return dict(base, state='queued', message='Waiting to be sent to %s.' % settings['label'])

    def _add(self, service, account, media, episodes, title=None, film=False, **more):
        with self.lock:
            held = self.queue.setdefault(service, {}).setdefault(account, {})
            old = held.get(str(media))
            before = dict(old) if old else None
            item = old if old is not None else dict(e=[], tries=0)      # the SAME item: a write of it may be under way
            item.update(state='pending', reason=None, next=0)
            merged = {n: at for n, at in item['e']}
            for n, at in episodes.items():
                merged[n] = max(at, merged.get(n) or 0)
            item['e'] = [[n, merged[n]] for n in sorted(merged)]
            if title:
                item['t'] = title[:120]
            if film:
                item['film'] = True
            item.update(more)
            if item.get('sent'):
                item.update(state='unconfirmed', next=item['sent'][1] + UNCONFIRMED_S)
            total = sum(len(h) for by in self.queue.values() for h in by.values()) + (0 if old else 1)
            held[str(media)] = item
            if total > MAX_ITEMS or len(item['e']) > MAX_EPISODES or len(json.dumps(self.queue)) > MAX_QUEUE:
                if before:
                    item.clear()
                    item.update(before)
                else:
                    del held[str(media)]
                self.problem = 'queue_full'
                self._changed()
                return False
            self._save_queue()                       # not saved: kept in memory, said (`problem`), saved with the next change
            self._changed(wake=True)
            return True

    def act(self, service, media, action):
        """The user's choice for one waiting title: retry | send (despite an edit there) | start (move it to watching) |
        discard."""
        with self.lock:
            settings = self.settings().get(service) or {}
            held = self.items(service, settings.get('account'))
            item = held.get(str(media))
            if item is None:
                raise ValueError('not_found')
            if action == 'discard':
                del held[str(media)]
                passed = self._passed()          # the catch-up must not bring it back
                mine = passed.setdefault(service, {}).setdefault(settings['account'], {})
                mine[str(media)] = max([mine.get(str(media)) or 0] + [n for n, _ in item['e']])
                self.store('passed', passed)
            else:
                item.update(state='pending', next=0, reason=None)
                if item.get('sent') and action == 'retry':
                    item.update(state='unconfirmed', next=item['sent'][1] + UNCONFIRMED_S)
                if action in ('send', 'start'):
                    item['force'] = True
                    item.pop('expect', None)
                    item.pop('sent', None)
                if action == 'start':
                    item['start'] = True
            self.hold.pop(service, None)
            self._save_queue()
            self._changed(wake=True)

    def _passed(self):
        """{service: {account: {media: the last episode the user chose not to send}}}"""
        raw = (self.stored() or {}).get('passed')
        return json.loads(json.dumps(raw)) if isinstance(raw, dict) else {}

    def discard_others(self, service):
        """Forget what waits for accounts other than the one sync is on for (the user's own choice)."""
        with self.lock:
            mine = (self.settings().get(service) or {}).get('account')
            by = self.queue.get(service, {})
            for account in [a for a in by if a != mine]:
                del by[account]
            self._save_queue()
            self._changed()

    # ---- one title's decision (pure) ---------------------------------------------------------------------------------------
    @staticmethod
    def decide(item, remote, row):
        """What to do for one waiting title, given the service's answer now and its row: (done | drop | wait | review |
        write, reason or target)."""
        episodes = {n: at for n, at in item['e']}
        base = row[0]
        if row[4]:
            episodes = {n: at for n, at in episodes.items() if at > row[3]}
            if not episodes:
                return 'drop', 'reset'
        ahead = {n: at for n, at in episodes.items() if n > base}
        if not ahead:
            return 'done', base
        sent = item.get('sent')
        if sent and (remote['updated'] or 0) != sent[2]:
            return 'review', 'edited_after'          # the entry changed after our unanswered write, and not to what it asked
        expect = item.get('expect')
        if expect and expect != [remote['progress'], remote['updated'] or 0, remote['status'] or '']:
            return 'review', 'changed'
        if item.get('film') and remote['total'] not in (None, 1):
            return 'review', 'numbering'
        target = extend(base, ahead)
        if target == base:
            return 'wait', 'gap'
        if not item.get('force') and any(at <= row[3] for n, at in ahead.items() if n <= target):
            return 'review', 'edited_after'
        if remote['total'] and max(ahead) > remote['total']:
            return 'review', 'numbering'
        if remote['aired'] is not None and target > remote['aired']:
            return 'wait', 'not_aired'
        if remote['status'] in MOVES and not item.get('start'):
            return 'review', 'status'
        return 'write', target

    # ---- the worker --------------------------------------------------------------------------------------------------------
    def run(self, stopping):
        self.stopping = stopping
        self.awake.set()
        while not stopping.is_set():
            if self.awake.is_set() or self.clock() >= self.due:
                self.busy = True
                self.awake.clear()
                try:
                    delay = min(self.step(), self.tend())
                except Exception:                    # never the end of the worker: what waits is stored
                    delay = RETRY_S
                self.due = self.clock() + delay
                self.busy = False
            stopping.wait(0.25)

    def working(self):
        """A pass is running or about to."""
        return self.busy or self.awake.is_set() or bool(self.asked)

    def _pace(self):
        """At least SPACING_S between two requests of this module. False when it is stopping."""
        left = SPACING_S - (self.monotonic() - self.last) if self.last is not None else 0
        if left > 0:
            (self.wait or self.stopping.wait)(left)
        self.last = self.monotonic()
        return not self.stopping.is_set()

    def step(self):
        """One pass: an asked-for preview, what is due, then a refresh of what Home follows. Seconds until the next pass."""
        while self.asked and not self.stopping.is_set():
            job = self.asked.pop(0)
            try:
                self._preview(job)
            except Exception:                        # said, never left looking; what waits is sent as always
                self.begin(job)[0]('failed', 'internal')
        delay = self.plays.step()
        for service, settings in self.settings().items():
            if settings.get('on'):
                delay = min(delay, self._flush(service, settings))
        self._refresh()
        return max(1.0, delay)

    def tend(self):
        """Begin the looks that are due, for each tracker that is on and answers for its account. Seconds until the next."""
        now, delay = self.clock(), 900.0
        for service in list(self.settings()) + list(self.plays.settings()):
            consent = self.consent(service) or {}
            if not consent.get('on') or (self.jobs.get(service) or {}).get('state') == 'running':
                continue
            hold = (self.plays if self.keeps_plays(service) else self).hold.get(service)
            due = max(self.looks.get(service, 0), hold['until'] if hold else 0)
            if due > now:
                delay = min(delay, due - now)
            elif self.account(service)[0] != consent['account']:
                delay = min(delay, LOCAL_S)          # signed out, starting, or another account: nothing to compare with
            else:
                self.look(service)
        return max(1.0, delay)

    def _held(self, service, reason, code):
        """No request is of use now: say why, and when it is tried again."""
        tries = (self.hold.get(service) or {}).get('tries', 0) + 1
        wait = RETRY_S if reason == 'rate_limited' else min(RETRY_MAX_S, RETRY_S * 2 ** (tries - 1))
        self.hold[service] = dict(reason=reason, code=code, until=self.clock() + wait, tries=tries)
        self._changed()
        return wait

    def _stands(self, service, item):
        return self.policy.stands(service, item.get('w'), item.get('s'))

    def _flush(self, service, settings):
        account = settings['account']
        if self.policy.trackers.blocked(service, settings['kind']):
            return 15.0                              # turned off, removed, or two that claim to be it: kept, not sent
        with self.lock:
            if self.problem == 'not_saved':
                self._save_queue()
            items = self.items(service, account)
            if not items:
                return 900.0
        now = self.clock()
        hold = self.hold.get(service)
        if hold and now < hold['until']:
            return hold['until'] - now
        adapter = self.adapter(service)
        if self.reader.connection(adapter) not in adapters.USABLE:
            return 15.0                              # signed out, or Accounts off: local questions only, nothing is sent
        current, _code = self.reader.binding(adapter)
        if current != account:
            return 15.0                              # another account: its owner's episodes wait for it
        with self.lock:
            open_ = {m: i for m, i in items.items() if i['state'] != 'review' and self._stands(service, i)}
            due = [m for m, i in open_.items() if (i.get('next') or 0) <= now][:BATCH]
            later = [i.get('next') or 0 for m, i in open_.items() if m not in due]
        if not due:
            return max(1.0, min(later) - now) if later else 900.0
        if not self._pace():
            return 1.0
        outcome, value = self.reader.progress(adapter, adapter.kind, [int(m) for m in due], self.stopping.is_set)
        if outcome != 'ok':
            if value in SIGN_IN:
                self._changed()
                return 15.0                          # Accounts now says so itself (connection): kept, not retried
            if value in adapters.LOCAL_BUSY:
                return 5.0                           # Accounts itself is occupied: nothing was asked of the service
            return self._held(service, 'rate_limited' if value == 'rate_limited' else 'network', value)
        if value['account'] != account:
            return 15.0
        self.hold.pop(service, None)
        found = {str(e['media_id']): e for e in value['entries']}
        for media in due:
            if self.stopping.is_set():
                return 1.0
            again = self._one(service, account, adapter, media, found.get(media))
            if again is not None:
                return again                         # the service or the connection stopped answering: the rest wait
        return 1.0

    def _mark(self, item, state, reason=None, wait=0):
        item.update(state=state, reason=reason, next=int(self.clock() + wait) if wait else 0)
        self._save_queue()
        self._changed()

    def _one(self, service, account, adapter, media, remote):
        """One title of a read batch. None to go on, or the seconds to wait before anything else is sent."""
        with self.lock:
            item = self.items(service, account).get(media)
            if item is None or item['state'] == 'review':
                return None
            if remote is None:
                self._mark(item, 'review', 'not_found')
                return None
            row = self.observe(service, account, remote, save=False)
            if not item.get('t') and remote.get('title'):
                item['t'] = remote['title'][:120]
            step, what = self.decide(item, remote, row)
            if step in ('done', 'drop'):
                self._settle(service, account, media, item, row, dropped=step == 'drop')
                return None
            if step == 'wait':
                self._mark(item, 'gap' if what == 'gap' else 'waiting', what, GAP_S if what == 'gap' else AIRS_S)
                return None
            if step == 'review':
                item.pop('sent', None)
                self._mark(item, 'review', what)
                return None
            if not self._stands(service, item) or not (self.settings().get(service) or {}).get('on'):
                return None                          # chosen otherwise, or turned off, while it was read
            # Saved before it is sent: after a crash or a lost answer the title is read before it could be sent again.
            item.update(state='sending', reason=None, sent=[what, int(self.clock()), remote['updated'] or 0])
            if not self._save_queue():
                item.pop('sent')
                item['state'] = 'pending'
                return RETRY_S
            args = dict(account=account, media_type=adapter.kind, media_id=int(media), progress=what, start=remote['status'] == 'planning' or bool(item.get('start')) and remote['status'] in MOVES,
                        expect={k: remote[k] for k in ('listed', 'status', 'progress', 'updated')})
            self._changed()
        if not self._pace():
            with self.lock:
                item.pop('sent', None)
                self._mark(item, 'pending')
            return 1.0
        outcome, value = self.reader.write(adapter, args, self.stopping.is_set)
        with self.lock:
            if outcome == 'ok':
                item.pop('sent', None)
                row = self.observe(service, account, dict(value, listed=True), save=False)
                self._settle(service, account, media, item, row)
                return None
            if value not in NOT_APPLIED:
                item['tries'] = item.get('tries', 0) + 1
                item['sent'] = [what, int(self.clock()), remote['updated'] or 0]
                self._mark(item, 'unconfirmed', 'unconfirmed', min(RETRY_MAX_S, UNCONFIRMED_S * 2 ** (item['tries'] - 1)))
                return None
            item.pop('sent', None)
            if value == 'rejected':
                self._mark(item, 'review', 'rejected')
                return None
            if value == 'not_found':
                self._mark(item, 'review', 'not_found')
                return None
            item['tries'] = item.get('tries', 0) + 1
            if value == 'changed_since_read':
                self._mark(item, 'retry', 'changed', 5)      # read again; if the user edited it, the next decision says so
                return None
            self._mark(item, 'pending')
            if value in SIGN_IN + ('account_changed', 'changed'):
                return 15.0
            if value in adapters.LOCAL_BUSY:
                return 5.0
            item['state'] = 'retry'
            return self._held(service, 'rate_limited' if value == 'rate_limited' else 'network', value)

    def _settle(self, service, account, media, item, row, dropped=False):
        """The service has this many now: what it covers is done (or the user's reset stands); a later run keeps waiting."""
        floor = row[3] if row[4] else 0
        left = [[n, at] for n, at in item['e'] if n > row[0] and (not row[4] or at > floor)]
        if not dropped:
            self.recent = ([dict(s=service, t=item.get('t'), p=row[0], at=int(self.clock()))] + self.recent)[:MAX_RECENT]
            try:
                self.store('synced', self.recent)
            except Exception:
                pass
        for key in ('sent', 'expect', 'force', 'start'):
            item.pop(key, None)
        item.update(e=left, tries=0)
        if left and extend(row[0], {n for n, _ in left}) > row[0]:
            self._mark(item, 'pending')              # finished while the last one was being sent: next in turn
        elif left:
            self._mark(item, 'gap', 'gap', GAP_S)
        else:
            self.items(service, account).pop(media, None)
            self._save_queue()
            self._changed()
        self.save_seen()

    def want(self, ids_list):
        """The installments of what Home follows: read again now and then, so progress made elsewhere moves Home too."""
        for adapter in self.known.values():
            if getattr(adapter, 'writes', False):
                media = [i[adapter.namespaces[0]] for i in ids_list if (i.get(adapter.namespaces[0]) or '').isdigit()]
                with self.lock:
                    self.wanted.setdefault(adapter.tracker, {}).update((m, True) for m in media)
                if any(self.clock() - self.read_at.get((adapter.tracker, m), 0) > REFRESH_S for m in media):
                    self.awake.set()

    def _refresh(self):
        for service in list(self.wanted):
            adapter = self.known.writer(service)
            with self.lock:
                stale = [m for m in self.wanted[service] if self.clock() - self.read_at.get((service, m), 0) > REFRESH_S][:50]
                self.wanted[service] = {}
            hold = self.hold.get(service)
            if not stale or adapter is None or (hold and self.clock() < hold['until']) or self.reader.connection(adapter) not in adapters.USABLE or not self._pace():
                continue
            for m in stale:
                self.read_at[(service, m)] = self.clock()     # asked: not again for REFRESH_S, whatever the answer
            outcome, value = self.reader.progress(adapter, adapter.kind, [int(m) for m in stale], self.stopping.is_set)
            if outcome == 'ok':
                before = self.revision
                for entry in value['entries']:
                    self.observe(service, value['account'], entry, save=False)
                if self.revision != before:
                    self.save_seen()
            elif value == 'rate_limited':
                self._held(service, 'rate_limited', value)

    # ---- catch-up: what was finished earlier and is missing there --------------------------------------------------------------
    def ask_preview(self, service):
        """Look for what was finished here and this tracker does not have: it is queued, except what is the user's to choose."""
        settings = self.consent(service) or {}
        if not settings.get('on'):
            raise ValueError('sync_off')
        with self.lock:
            self.previews += 1
            job = self.jobs[service] = dict(id='p%d' % self.previews, service=service, account=settings['account'], state='running', rows=[], skipped=[], code=None,
                                            done=0, of=0, plays=self.keeps_plays(service), after=settings.get('after') or 0)
            self.asked = [j for j in self.asked if j['service'] != service] + [job]
            self._changed(wake=True)
        return job['id']

    def look(self, service):
        """The same, by itself: when the user just chose a tracker, and when it is due."""
        try:
            self.ask_preview(service)
        except ValueError:
            pass

    def begin(self, job):
        """(how a look ends, whether it still is wanted)"""
        def end(state, code=None):
            with self.lock:
                if self.jobs.get(job['service']) is job:
                    job.update(state=state, code=code)
                    failed = self.failures[job['service']] = 0 if state == 'ready' else self.failures.get(job['service'], 0) + 1
                    wait = min(RETRY_MAX_S, RETRY_S * 2 ** min(failed - 1, 6)) if failed else job.get('again') or LOOK_S
                    self.looks[job['service']] = self.clock() + wait
                    self._changed()
        return end, lambda: self.jobs.get(job['service']) is job and not self.stopping.is_set()

    def may_send(self, job):
        """Whether what this look found still may be queued: it is wanted, on, and for the account it was made for."""
        consent = self.consent(job['service']) or {}
        return self.jobs.get(job['service']) is job and bool(consent.get('on')) and consent['account'] == job['account']

    def media_of(self, entry, lookups):
        """The media reference of one viewing-history entry: as it was recorded, or (an older one) as the video extension that has
        exactly these ids states it. lookups: [how many may still be asked]."""
        if entry.get('media') is not None or self.resolver is None or not lookups[0] or self.stopping.is_set():
            return entry.get('media')
        lookups[0] -= 1
        return self.resolver(entry['ids'])

    def _candidates(self, adapter):
        """{media id: {e: {episode: time or 0}, works, title, unfinished}} of everything finished here that names a title of
        this service, and [(title, reason)] of what does not. From Cinema's viewing history, Watchlists' own older record of
        followed series (its highest finished episode, without a time) and older intents ("completed" only)."""
        ns, out, skipped = adapter.namespaces[0], {}, {}
        labels = {k: f.get('label') for k, f in ((self.stored() or {}).get('follows') or {}).items() if isinstance(f, dict)}
        found = lambda media: out.setdefault(str(media), dict(e={}, works=set(), title=None, unfinished=False, film=False, ids={}))
        for entry in self.history() or []:
            media, scope = entry.get('media'), context.scope_of(entry.get('media'))
            finished = entry.get('finished_at') or (entry.get('at') or 0 if entry['state'] == 'finished' else None)
            label = labels.get(entry.get('work')) or ((media or {}).get('work') or {}).get('label') or (media or {}).get('label')
            mapping = adapter.map(media)[0] if media else None
            if not (entry['ids'].get(ns) or '').isdigit() and not (mapping and str(mapping['media_id']).isdigit()):
                key = entry.get('work') or context.key(entry['ids'])
                if finished is not None and scope in (None, adapter.kind):      # another kind of title is not this tracker's to miss
                    skipped[key] = (label or key, 'mapping')
                continue
            if not (entry['ids'].get(ns) or '').isdigit():                      # another catalogue's: by the exact entry it states
                one = found(mapping['media_id'])
                one['title'], one['ref'] = one['title'] or label, media
                if finished is None:
                    one['unfinished'] = True
                    continue
                one['film'] = mapping['episode'] is None
                for number in range(mapping.get('first') or mapping['episode'] or 1, (mapping['episode'] or 1) + 1):
                    one['e'][number] = finished
                continue
            one = found(entry['ids'][ns])
            one['ids'] = dict(entry['ids'])
            if media:
                one['ref'] = media
            one['title'] = one['title'] or label
            if entry.get('work'):
                one['works'].add(entry['work'])
            if finished is None:
                one['unfinished'] = True
            else:
                one['film'] = entry['episode'] is None
                one['e'][entry['episode'] or 1] = finished
        for work, per in ((self.stored() or {}).get('progress') or {}).items():
            for part, number in (per.items() if isinstance(per, dict) else ()):
                ids = dict(p.split(':', 1) for p in str(part).split('|') if ':' in p)
                if type(number) is not int or number < 1:
                    continue
                if not (ids.get(ns) or '').isdigit():
                    skipped.setdefault(work, (labels.get(work) or work, 'mapping'))
                    continue
                one = found(ids[ns])
                one['works'].add(work)
                one['ids'] = one['ids'] or ids
                one['title'] = one['title'] or labels.get(work)
                one['e'].setdefault(number, 0)
        for intent in (self.stored() or {}).get('intents') or []:
            mapping = intent.get('mapping') if isinstance(intent, dict) and intent.get('state') == 'held' and intent.get('service') == adapter.tracker \
                and intent.get('action') == 'completed' else None
            if isinstance(mapping, dict) and str(mapping.get('media_id') or '').isdigit() and type(mapping.get('episode')) is int and mapping['episode'] > 0:
                one = found(mapping['media_id'])
                one['ids'] = one['ids'] or {ns: str(mapping['media_id'])}
                for number in range(mapping.get('first') or mapping['episode'], mapping['episode'] + 1):
                    one['e'].setdefault(number, 0)
        return out, list(skipped.values())

    def _allowed(self, adapter, one):
        """None when the user's choices send this title here, else the reason: excluded | other_destination | no_opt_in |
        series_unknown (a choice exists for some series, and which series this belongs to is not known)."""
        bindings = self.policy.bindings()
        keys = one['works'] | ({context.key(one['ids'])} if one['ids'] else set())
        if one.get('ref'):
            keys = keys | {context.work_key(one['ref'])}
        bound = [self.policy.several(bindings[k]) for k in keys if k in bindings]
        if [] in bound:
            return 'excluded'
        if bound:
            return None if all(adapter.tracker in b for b in bound) else 'other_destination'
        unknown = not one['works'] and not one.get('ref') and bool(bindings)
        if unknown and any(adapter.tracker not in self.policy.several(b) for b in bindings.values()):
            return 'series_unknown'                  # it may be one the user sends elsewhere, or nowhere
        # The scope it was presented in; an older record is read as that kind by its id.
        scope = context.scope_of(one.get('ref')) or adapter.kind
        made = self.policy.tracking().get(scope)
        if made is not None:
            reason = None if adapter.tracker in made else 'other_destination' if made else 'excluded'
        else:
            rules = [r['destination'] for r in self.policy.rules() if r['classification'] == scope]
            reason = None if adapter.tracker in rules else 'excluded' if 'none' in rules else 'other_destination' if rules else 'no_opt_in'
        return 'series_unknown' if reason and unknown else reason       # it may be one the user sends here

    def _preview(self, job):
        end, wanted = self.begin(job)
        if not wanted():
            return None
        if job['plays']:
            return self.plays.preview(job, end, wanted)
        adapter = self.adapter(job['service'])
        current, code = self.reader.binding(adapter)
        if current != job['account']:
            return end('failed', code or 'account_changed')
        candidates, skipped = self._candidates(adapter)
        skip = lambda one, reason: skipped.append((one['title'] or '%s #%s' % (adapter.label, one['media']), reason))
        lookups, chosen = 0, []
        for media, one in candidates.items():
            one['media'] = media
            if not one['e']:
                skip(one, 'no_completion')
                continue
            reason = self._allowed(adapter, one)
            if reason == 'series_unknown' and self.resolver is not None and lookups < MAX_LOOKUPS and not self.stopping.is_set():
                lookups += 1
                one['ref'] = self.resolver(one['ids'])
                one['title'] = one['title'] or ((one['ref'] or {}).get('label'))
                reason = self._allowed(adapter, one)
            if reason:
                skip(one, reason)
            else:
                chosen.append(one)
        rows = []
        for start in range(0, len(chosen), 50):
            part = chosen[start:start + 50]
            if self.stopping.is_set() or not self._pace():
                return end('failed', 'stopped')
            outcome, value = self.reader.progress(adapter, adapter.kind, [int(o['media']) for o in part], self.stopping.is_set)
            if outcome != 'ok' or value['account'] != job['account']:
                if value == 'rate_limited':
                    self._held(job['service'], 'rate_limited', value)
                return end('failed', value if outcome != 'ok' else 'account_changed')
            found = {str(e['media_id']): e for e in value['entries']}
            for one in part:
                remote = found.get(one['media'])
                if remote is None:
                    skip(one, 'not_found')
                    continue
                one['title'] = remote['title'] or one['title']
                row = self.observe(job['service'], job['account'], remote, save=False)
                made = self._row(job, one, remote, row)
                if isinstance(made, str):
                    skip(one, made)
                else:
                    rows.append(made)
        self.save_seen()
        rows.sort(key=lambda r: (r['title'] or '').lower())
        with self.lock:
            if not self.may_send(job):
                return end('failed', 'stopped')
            asked, more = [], 0
            for made in rows:
                if set(made['cautions']) & {'status', 'account'}:
                    asked.append(dict(made, id='r%d' % len(asked)))
                elif more or not self._add(job['service'], job['account'], made['media'], made['run'], title=made['title'], film=made['film'], force=True,
                                           **{k: v for k, v in dict(w=made['work'], s=made['scope']).items() if v}):
                    more += 1                    # no room now: looked for again
            job.update(rows=asked[:MAX_ROWS], more=more, skipped=skipped, again=FULL_S if more else None)
            if more:
                self.problem = None              # not the user's to solve: these are not lost, only later
        end('ready')

    def _row(self, job, one, remote, row):
        """One previewed title, or why it is not offered."""
        with self.lock:
            held = self.items(job['service'], job['account']).get(one['media']) or {}
            waiting = {n for n, _ in held.get('e', [])} if held.get('state') != 'gap' else set()      # one waiting for those between goes now
        episodes = {n: at for n, at in one['e'].items() if n not in waiting}
        if not episodes:
            return 'queued'
        passed = self._passed().get(job['service'], {}).get(job['account'], {}).get(one['media']) or 0
        episodes = {n: at for n, at in episodes.items() if n > passed}
        if not episodes:
            return 'passed'
        if row[4]:
            episodes = {n: at for n, at in episodes.items() if at > row[3]}
            if not episodes:
                return 'reset'
        base = row[0]
        ahead = {n: at for n, at in episodes.items() if n > base}
        if not ahead:
            return 'up_to_date'
        if remote['total'] and max(ahead) > remote['total'] or one['film'] and remote['total'] not in (None, 1):
            return 'numbering'
        target = max(ahead)                      # as the user's own list is kept: the last one finished, also over ones not recorded
        missing = [n for n in range(base + 1, target) if n not in ahead]
        if target - base > MAX_EPISODES:
            return 'gap'
        if remote['aired'] is not None and target > remote['aired']:
            return 'numbering'
        run = {n: ahead.get(n, ahead[target]) for n in set(missing) | set(ahead)}
        cautions = [c for c, on in (('status', remote['status'] in MOVES), ('account', any(at <= job['after'] for at in run.values()) if job['after'] else False),
                                    ('gap', missing)) if on]
        return dict(media=one['media'], title=one['title'] or 'Title %s' % one['media'], frm=base, to=target, status=remote['status'], listed=remote['listed'],
                    total=remote['total'], cautions=cautions, missing=missing[:60], run=run, film=one['film'], scope=context.scope_of(one.get('ref')),
                    work=context.work_key(one.get('ref')),
                    expect=[remote['progress'], remote['updated'] or 0, remote['status'] or ''])

    def apply(self, service, preview, picks):
        """Queue exactly the rows the user chose, for the account the preview was made for and only while each title still is
        as it was shown (the queue reads it again before it writes)."""
        with self.lock:
            job = self.jobs.get(service) or next((j for j in self.jobs.values() if j['id'] == preview), None)
            if job is None or job['id'] != preview or job['state'] != 'ready':
                raise ValueError('preview_gone')
            settings = self.consent(job['service']) or {}
            if not settings.get('on') or settings.get('account') != job['account'] or self.account(job['service'])[0] != job['account']:
                raise ValueError('account_changed')
            rows = {r['id']: r for r in job['rows']}
            if not picks or not all(p in rows for p in picks):
                raise ValueError('invalid_request')
            queued = 0
            for pick in picks:
                r = rows[pick]
                if job['plays']:
                    if self.plays.seen(service, job['account'], r['item'], r['at']):
                        continue             # finished again, or sent, since it was listed
                    if not self.plays.queue_play(job['service'], job['account'], r['ref'], r['item'], r['scope'], r['at']):
                        break
                    queued += 1
                    continue
                if not self._add(job['service'], job['account'], r['media'], r['run'], title=r['title'], film=r['film'], force=True,
                                 start='status' in r['cautions'], expect=r['expect']):
                    break
                queued += 1
            del self.jobs[job['service']]
            self.looks.pop(job['service'], None)  # what is left is looked for again
            self._changed(wake=True)
            return queued

    def shown(self, service):
        """The tracker's look as the page draws it, or None."""
        job = self.jobs.get(service)
        if job is None:
            return None
        keys = ('id', 'title', 'season', 'episode', 'at', 'cautions') if job['plays'] else ('id', 'title', 'frm', 'to', 'status', 'listed', 'cautions', 'missing')
        return dict(id=job['id'], state=job['state'], code=job['code'], more=job.get('more', 0), done=job['done'], of=job['of'],
                    rows=[{k: r[k] for k in keys} for r in job['rows']],
                    skipped=[dict(title=str(t)[:120], reason=r) for t, r in job['skipped'][:100]], skipped_total=len(job['skipped']))

    def earlier(self, service):
        """How many earlier viewings (or titles) wait for the user's choice, or None while nothing is known."""
        job = self.jobs.get(service)
        return len(job['rows']) if job and job['state'] == 'ready' else None

    # ---- what the page shows --------------------------------------------------------------------------------------------------
    def view(self, service=None):
        """The Sync screen's facts: words are the page's. No account binding, id of a person or token is in it."""
        settings, reports = self.settings(), self.plays.settings()
        rows = self.policy.trackers.table()['rows']
        running = [i for i, t in rows.items() if any(f['writes'] for f in t['scopes'].values())]
        ids = running + [s for s in list(settings) + list(reports) if s not in running]
        named = self.known.get(service)              # asked by a list service's name: its tracker
        service = named.tracker if named is not None and service not in ids else service
        first = [s for s in ids if (self.consent(s) or {}).get('on')] + ids
        service = service if service in ids else (first[0] if first else None)
        if service is None:
            return dict(service=None, services=[], revision=self.revision)
        label = lambda s: (settings.get(s) or reports.get(s) or {}).get('label') or self.policy.trackers.label(s)
        services = [dict(id=s, label=label(s), on=bool((self.consent(s) or {}).get('on'))) for s in ids]
        if self.keeps_plays(service):
            return dict(self.plays.view(service), services=services, revision=self.revision, working=self.working())
        adapter, mine = self.adapter(service), settings.get(service) or {}
        account, code = self.reader.binding(adapter)
        connection = self.reader.connection(adapter)
        with self.lock:
            held = self.items(service, mine.get('account')) if mine else {}
            others = sum(len(h) for a, h in self.queue.get(service, {}).items() if a != mine.get('account'))
            hold = self.hold.get(service)
            stands = {m: self._stands(service, i) for m, i in held.items()}
            waiting = [dict(media=m, title=i.get('t') or 'Title %s' % m, state=i['state'] if stands[m] else 'held', reason=i.get('reason') if stands[m] else 'not_chosen', episodes=[n for n, _ in i['e']][:60],
                            count=len(i['e'])) for m, i in list(held.items())[:100]]
            return dict(service=service, model='progress', label=adapter.label, services=services, connection=connection, code=code,
                        standing=self.policy.trackers.state(service, adapter.kind),
                        on=bool(mine.get('on')), since=mine.get('since'), other_account=bool(mine and account and account != mine['account']),
                        waiting=waiting, total=len(held), others=others, problem=self.problem, preview=self.shown(service), revision=self.revision,
                        hold=dict(reason=hold['reason'], until=int(hold['until'])) if hold and hold['until'] > self.clock() else None,
                        recent=[dict(title=r.get('t'), progress=r.get('p'), at=r.get('at')) for r in self.recent if r.get('s') == service],
                        working=self.working())

    def read(self, args):
        """The page's one named read, `sync`: {action, service?, media?, preview?, picks?} -> the view after it, or a fixed
        refusal word."""
        args = args if isinstance(args, dict) else {}
        action, service, error, queued = args.get('action', 'state'), args.get('service'), None, None
        try:
            if action in ('on', 'off'):
                self.turn(service, action == 'on')
                if action == 'on':
                    self.look(service)
            elif action == 'preview':
                self.ask_preview(service)
            elif action == 'close_preview':
                self.jobs.pop(service, None)
            elif action == 'apply':
                queued = self.apply(service, args.get('preview'), args.get('picks') if isinstance(args.get('picks'), list) else [])
            elif action in ('retry', 'send', 'start', 'discard'):
                (self.plays if self.keeps_plays(service) else self).act(service, args.get('media'), action)
            elif action == 'retry_all':
                self.hold.pop(service, None)
                self.plays.hold.pop(service, None)
                self._changed(wake=True)
            elif action == 'discard_others':
                (self.plays if self.keeps_plays(service) else self).discard_others(service)
            elif action == 'revision':
                return dict(revision=self.revision, working=self.working())
            elif action != 'state':
                raise ValueError('invalid_request')
        except ValueError as exc:
            error = str(exc)
        return dict(self.view(service), error=error, queued=queued)


REASON = dict(numbering='This episode has no plain number of its own on the service.',
              account_changed='Another account is connected than the one sync was turned on for.',
              queue_full='Too many episodes are waiting; this one was not added.')
