"""Watchlists' queue for trackers that keep PLAYS (0.18.0, 2026-12-21): one play per viewing, added to a history, where sync.py
raises one number per title. Same consent, same worker, same account rule; the queue is apart because a play cannot be read
back as "already so many": whether THIS viewing is there is asked by its time.

One viewing, one play. A film or an episode is one item, named by its own exact id. The same item finished again within SAME_S
is the same viewing (a Stop in the credits, then the end; another source; a second scope or provider of the same tracker), and
is not queued twice. Before anything is written the tracker is asked for plays of it around that time: one that is there, from
whatever app, is this one.

A write whose answer was lost may have been carried out. It is NEVER sent again by itself: the history is read after a minute,
five minutes, half an hour and two hours (a tracker may answer from a cache). Found: done. Still not there: the user is asked,
and only their "send" writes it again.

An item stands for the account it was finished under. While another account is connected, or the tracker is off, nothing is
sent and nothing is lost.

Catch-up (0.21.0): what was finished here before the tracker was chosen, or while nothing was sent, is in Cinema's viewing history.
`preview` compares it with the tracker's own history and queues what is missing as above, at the time it was watched. Only films and
episodes with their own exact id, and only those the user's choices send here. A viewing that was there or was sent once (`checked`), or
that the user chose not to send (`passed`), is never sent again by itself: removing it on the tracker stands. What was finished before
the user switched to another account is theirs to send.

`context`, `adapters` and `trackers` are given by backend.load()."""
import json
import zlib

SAME_S = 4 * 3600
CHECKS = (60, 300, 1800, 7200)                     # after a lost answer: when its history is read again
RETRY_S, RETRY_MAX_S, WAIT_S = 60, 3600, 15.0
MAX_ITEMS, MAX_BYTES, MAX_DONE, MAX_ROWS = 100, 14000, 60, 50     # MAX_ROWS: also what one look compares, and leaves waiting
MAX_CHECKED = 1000                                 # 8 characters each
IDLE_S = 900.0


class Plays(object):
    def __init__(self, sync):
        self.sync, self.stored, self.store, self.reader = sync, sync.stored, sync.store, sync.reader
        self.policy, self.trackers, self.lock = sync.policy, sync.policy.trackers, sync.lock
        data = self.stored() or {}
        self.queue = data.get('plays') if isinstance(data.get('plays'), dict) else {}
        self.done = data.get('played') if isinstance(data.get('played'), list) else []
        self.hold, self.problem, self.absent = {}, None, set()
        for item in [i for by in self.queue.values() for held in by.values() for i in held]:
            if item.get('sent'):                      # a write was under way when Cinema ended: read before anything
                item.update(state='unconfirmed', reason='unconfirmed', next=max(item.get('next') or 0, item['sent'] + CHECKS[0]))

    # ---- consent ------------------------------------------------------------------------------------------------------
    def settings(self):
        raw = (self.stored() or {}).get('reports')
        return {k: v for k, v in raw.items() if isinstance(v, dict) and isinstance(v.get('account'), str) and isinstance(v.get('scopes'), dict)} \
            if isinstance(raw, dict) else {}

    def providers(self, tracker):
        """{scope: {provider, ids}} the tracker takes plays in: as it states now, and for what did not answer just now as it was
        when it was turned on (whether it still takes that scope is Trackers.state's to say)."""
        t = self.trackers.table()['rows'].get(tracker) or dict(scopes={})
        now = {s: dict(provider=f['provider'], ids=f['ids']) for s, f in t['scopes'].items() if f['model'] == 'history'}
        return dict((self.settings().get(tracker) or {}).get('scopes') or {}, **now)

    def account(self, tracker, max_age=0, scope=None):
        scopes = self.providers(tracker)
        scope = scope if scope in scopes else next(iter(scopes), None)
        if scope is None:
            return None, 'not_available'
        return self.reader.binding(adapters.Provider(scopes[scope]['provider'], scope), max_age)

    def turn(self, tracker, on, account=None):
        settings = self.settings()
        if on:
            settings[tracker] = dict(on=True, account=account, since=int(self.sync.clock()), after=self.sync.after(settings.get(tracker), account), label=self.trackers.label(tracker), scopes=self.providers(tracker))
        elif tracker in settings:
            settings[tracker] = dict(settings[tracker], on=False)
        self.store('reports', settings)

    # ---- the queue ------------------------------------------------------------------------------------------------------
    def items(self, tracker, account):
        return self.queue.get(tracker, {}).get(account, [])

    def _save(self):
        with self.lock:
            self.queue = {t: by for t, by in ((t, {a: held for a, held in by.items() if held}) for t, by in self.queue.items()) if by}
            try:
                self.store('plays', self.queue)
                self.problem = None
                return True
            except Exception:
                self.problem = 'not_saved'
                return False

    def seen(self, tracker, account, item, at):
        """Whether this viewing is waiting or was sent already."""
        same = lambda i, when: i['n'] == item['namespace'] and i['id'] == item['id'] and abs(when - at) < SAME_S
        return any(same(i, i['at']) for i in self.items(tracker, account)) \
            or any(d.get('s') == tracker and d.get('a') == account and same(d, d.get('w') or 0) for d in self.done if isinstance(d, dict) and 'n' in d and 'id' in d)

    # ---- what is settled for good -------------------------------------------------------------------------------------------
    @staticmethod
    def _key(item, at):
        return '%08x' % zlib.crc32(('%s:%s@%d' % (item['namespace'], item['id'], at)).encode('utf-8'))

    def _checked(self, tracker, account):
        raw = (self.stored() or {}).get('checked')
        kept = ((raw.get(tracker) or {}).get(account) if isinstance(raw, dict) else None) or ''
        return [kept[i:i + 8] for i in range(0, len(kept), 8)]

    def _check(self, tracker, account, keys):
        """These viewings are settled for this account: the catch-up leaves them alone from now on."""
        with self.lock:
            kept = self._checked(tracker, account)
            fresh = [k for k in dict.fromkeys(keys) if k not in kept]
            if not fresh:
                return
            raw = (self.stored() or {}).get('checked')
            every = {t: dict(by) for t, by in raw.items()} if isinstance(raw, dict) else {}
            every.setdefault(tracker, {})[account] = ''.join((kept + fresh)[-MAX_CHECKED:])
            try:
                self.store('checked', every)
            except Exception:
                pass                                 # compared again next time

    def _passed(self, tracker, account, item, at):
        """Whether the user chose not to send this viewing."""
        raw = (self.stored() or {}).get('unsent')
        return any(d.get('s') == tracker and d.get('a') == account and d.get('n') == item['namespace'] and d.get('id') == item['id'] and abs((d.get('w') or 0) - at) < SAME_S
                   for d in (raw if isinstance(raw, list) else []) if isinstance(d, dict))

    def completed(self, ref, tracker):
        """A film or an episode was watched through and goes to `tracker`: the intent kept to show, or None when reporting to it is
        not on (the policy then says why nothing is sent)."""
        settings, scope = self.settings().get(tracker), context.scope_of(ref)
        if not ref or not settings or not settings.get('on'):
            return None
        held = lambda reason: dict(state='held', service=tracker, action='completed', reason=reason, message=REASON[reason])
        if self.trackers.blocked(tracker, scope):
            return None
        facts = self.providers(tracker).get(scope)
        item, _problem = trackers.item_of(ref, facts['ids']) if facts else (None, None)
        if item is None:
            return None
        account, chosen = self.account(tracker, 0, scope)[0], self.policy.account_of(tracker, ref)
        if (account or settings['account']) != settings['account'] or (chosen or settings['account']) != settings['account']:
            return held('account_changed')
        base, at = dict(service=tracker, action='completed', mapping=dict(item, scope=scope)), int(self.sync.clock())
        with self.lock:
            if self.seen(tracker, settings['account'], item, at):
                return dict(base, state='held', reason='already', message=REASON['already'])
            if not self.queue_play(tracker, settings['account'], ref, item, scope, at):
                return dict(base, state='held', reason='queue_full', message=REASON['queue_full'])
        return dict(base, state='queued', message='Waiting to be sent to %s.' % settings['label'])

    @staticmethod
    def title(ref):
        return ((ref.get('work') or {}).get('label') or (ref.get('installment') or {}).get('label') or ref.get('label') or '')[:80]

    def queue_play(self, tracker, account, ref, item, scope, at):
        """Put one viewing in the queue: False when it is full."""
        with self.lock:
            every = [i for by in self.queue.values() for h in by.values() for i in h]
            number, episode = (ref.get('episode') or {}).get('number'), ref.get('episode') or {}
            made = dict(k=max([i['k'] for i in every] or [0]) + 1, s=scope, n=item['namespace'], id=item['id'], at=at, t=self.title(ref), state='pending', reason=None,
                        next=0, tries=0)
            made.update({k: v for k, v in dict(e=number, z=episode.get('season'), w=context.work_key(ref)).items() if v is not None})
            mine = self.queue.setdefault(tracker, {}).setdefault(account, [])
            mine.append(made)
            if len(every) >= MAX_ITEMS or len(json.dumps(self.queue)) > MAX_BYTES:
                mine.remove(made)
                self.problem = 'queue_full'
                self.sync._changed()
                return False
            self._save()                              # not saved: kept in memory, said (`problem`), saved with the next change
            self.sync._changed(wake=True)
            return True

    # ---- the catch-up -----------------------------------------------------------------------------------------------------
    def _earlier(self, job, scopes):
        """([{ref, item, scope, at}] of what was finished here and goes to this tracker, newest first; [(title, why not)]). A title of
        a scope this tracker does not take, or that the user sends elsewhere, is not this tracker's to miss."""
        out, skipped, lookups = [], {}, [sync_words.MAX_LOOKUPS]
        others = {ns for a in self.sync.known.values() if getattr(a, 'writes', False) for ns in a.namespaces}
        for entry in self.sync.history() or []:
            at = entry.get('finished_at') or (entry.get('at') if entry['state'] == 'finished' else None)
            if not at and entry['state'] != 'finished' or entry.get('media') is None and others & set(entry['ids']):
                continue                              # not finished; or an older record another tracker's own id names
            ref = self.sync.media_of(entry, lookups)
            scope = context.scope_of(ref)
            if ref is None or scope not in scopes or job['service'] not in self.policy.destination(ref)['destinations']:
                continue
            item, _problem = trackers.item_of(ref, scopes[scope]['ids'])
            if entry['episode'] is not None and (ref.get('episode') or {}).get('number') != entry['episode']:
                item = None                           # an older record: its series is known, not this episode's own id
            if item is None or not at:
                skipped[(context.work_key(ref), item is None)] = (self.title(ref) or 'Untitled', 'mapping' if item is None else 'no_time')
            else:
                out.append(dict(ref=ref, item=item, scope=scope, at=at))
        return sorted(out, key=lambda one: -one['at']), list(skipped.values())

    def preview(self, job, end, wanted):
        """Compare what was finished here with the tracker's own history (one read each, MAX_ROWS a look) and queue what is missing."""
        tracker, account, halt = job['service'], job['account'], lambda: not wanted()
        current, code = self.account(tracker)
        if current != account:
            return end('failed', code or 'account_changed')
        found, skipped = self._earlier(job, self.providers(tracker))
        settled, left = set(self._checked(tracker, account)), []
        for one in found:
            key = self._key(one['item'], one['at'])
            if key in settled:
                continue
            if self._passed(tracker, account, one['item'], one['at']):
                self._check(tracker, account, [key])
            elif key in self.absent:
                skipped.append((self.title(one['ref']) or 'Untitled', 'not_found'))
            elif not self.seen(tracker, account, one['item'], one['at']):
                left.append((key, one))
        rows, there, compared, full = [], [], 0, False
        job['of'] = min(len(left), MAX_ROWS)
        for key, one in left[:MAX_ROWS]:
            job['done'] = compared
            self.sync._changed()
            facts = self.trackers.facts(tracker, one['scope'])
            if facts is None:
                return end('failed', 'not_available')
            if not self.sync._pace() or halt():
                return end('failed', 'stopped')
            # From this viewing on: a play added later (marked there by hand, say) is this one too. Earlier plays are other viewings.
            until = max(int(self.sync.clock()), one['at'] + SAME_S)
            outcome, value = self.reader.plays(facts['provider'], dict(scope=one['scope'], item=one['item'], since=max(1, one['at'] - SAME_S), until=until), halt)
            if outcome != 'ok' and value == 'not_found':
                self.absent.add(key)                 # not asked again until Cinema starts again
                skipped.append((self.title(one['ref']) or 'Untitled', 'not_found'))
                compared += 1
                continue
            if outcome != 'ok' or value['account'] != account:
                self._check(tracker, account, there)
                if value == 'rate_limited':
                    self._held(tracker, value)
                return end('failed', value if outcome != 'ok' else 'account_changed')
            if value['plays']:
                there.append(key)
                compared += 1
                continue
            if one['at'] <= job['after']:            # finished before the user switched to this account
                episode = one['ref'].get('episode') or {}
                rows.append(dict(one, id='r%d' % len(rows), title=self.title(one['ref']) or 'Untitled', season=episode.get('season'), episode=episode.get('number'),
                                 cautions=['account']))
                compared += 1
                continue
            with self.lock:
                if not self.sync.may_send(job):
                    return end('failed', 'stopped')
                full = len(self.items(tracker, account)) >= MAX_ROWS or not self.queue_play(tracker, account, one['ref'], one['item'], one['scope'], one['at'])
                if full:
                    self.problem = None              # not the user's to solve: looked for again when there is room
                    break
            compared += 1
        self._check(tracker, account, there)
        more = len(left) - compared
        with self.lock:
            # Rows the user has to choose are compared each time: with a whole look of them, what is behind them waits for the choice.
            job.update(rows=rows, more=more, done=compared, skipped=skipped,
                       again=None if not more else sync_words.FULL_S if full or len(rows) >= MAX_ROWS else sync_words.MORE_S)
        end('ready')

    def act(self, tracker, key, action):
        """The user's choice for one waiting play: retry (read again) | send (add it, though its first answer was lost) | discard."""
        with self.lock:
            held = self.items(tracker, (self.settings().get(tracker) or {}).get('account'))
            item = next((i for i in held if str(i['k']) == str(key)), None)
            if item is None or action not in ('retry', 'send', 'discard'):
                raise ValueError('not_found')
            if action == 'discard':
                held.remove(item)
                raw = (self.stored() or {}).get('unsent')
                self.store('unsent', ([dict(s=tracker, a=self.settings()[tracker]['account'], n=item['n'], id=item['id'], w=item['at'])]
                                      + (raw if isinstance(raw, list) else []))[:MAX_DONE])
            elif action == 'send':
                item.pop('sent', None)
                item.update(state='pending', reason=None, next=0, tries=0)
            elif item.get('sent'):
                item.update(state='unconfirmed', reason='unconfirmed', next=max(int(self.sync.clock()), item['sent'] + CHECKS[0]))
            else:
                item.update(state='pending', reason=None, next=0)
            self.hold.pop(tracker, None)
            self._save()
            self.sync._changed(wake=True)

    def discard_others(self, tracker):
        with self.lock:
            mine = (self.settings().get(tracker) or {}).get('account')
            self.queue[tracker] = {a: h for a, h in self.queue.get(tracker, {}).items() if a == mine}
            self._save()
            self.sync._changed()

    # ---- sending ----------------------------------------------------------------------------------------------------------
    def step(self):
        """One pass over every tracker reporting is on for. Seconds until the next."""
        delay = IDLE_S
        for tracker, settings in self.settings().items():
            if settings.get('on') and not self.sync.stopping.is_set():
                delay = min(delay, self._flush(tracker, settings))
        return delay

    def _stands(self, tracker, item):
        return self.policy.stands(tracker, item.get('w'), item['s'])

    def _flush(self, tracker, settings):
        account = settings['account']
        with self.lock:
            if self.problem == 'not_saved':
                self._save()
            waiting = [i for i in self.items(tracker, account) if i['state'] != 'review' and self._stands(tracker, i)]
        if not waiting:
            return IDLE_S
        now, hold = self.sync.clock(), self.hold.get(tracker)
        if hold and now < hold['until']:
            return hold['until'] - now
        due = [i for i in waiting if (i.get('next') or 0) <= now]
        if not due:
            return max(1.0, min(i['next'] for i in waiting) - now)
        table, sent = self.trackers.table(), 0
        for item in due:
            if self.trackers.state(tracker, item['s'], table) != 'ready':
                continue                              # signed out, off, or read-only: kept until it takes this again
            facts = self.trackers.facts(tracker, item['s'], table)
            if self.sync.stopping.is_set():
                return 1.0
            again = self._one(tracker, account, facts, item)
            sent += 1
            if again is not None:
                return again
        return 1.0 if sent else WAIT_S

    def _mark(self, item, state, reason=None, wait=0):
        item.update(state=state, reason=reason, next=int(self.sync.clock() + wait) if wait else 0)
        self._save()
        self.sync._changed()

    def _held(self, tracker, value):
        tries = (self.hold.get(tracker) or {}).get('tries', 0) + 1
        reason = 'rate_limited' if value == 'rate_limited' else 'network'
        wait = RETRY_S if reason == 'rate_limited' else min(RETRY_MAX_S, RETRY_S * 2 ** (tries - 1))
        self.hold[tracker] = dict(reason=reason, until=self.sync.clock() + wait, tries=tries)
        self.sync._changed()
        return wait

    def _refused(self, tracker, item, value):
        """What a refusal that wrote nothing means for this item: None to go on, or the seconds before anything else."""
        if value in ('rejected', 'not_found', 'invalid_arguments'):
            self._mark(item, 'review', 'not_found' if value == 'not_found' else 'rejected')
            return None
        if value in sync_words.SIGN_IN + ('account_changed', 'accounts_off', 'not_available', 'provider_unavailable', 'no_provider', 'not_supported', 'stopped', 'cancelled'):
            return WAIT_S
        if value in adapters.LOCAL_BUSY:
            return 5.0
        return self._held(tracker, value)

    def _one(self, tracker, account, facts, item):
        """One play: read its time first, always; then at most one write. None to go on, or the seconds to wait."""
        named, clock, halt = dict(namespace=item['n'], id=item['id']), self.sync.clock, self.sync.stopping.is_set
        if self.reader.binding(adapters.Provider(facts['provider'], item['s']))[0] != account:
            return WAIT_S                            # another account: its owner's plays wait for it
        if not self.sync._pace():
            return 1.0
        outcome, value = self.reader.plays(facts['provider'], dict(scope=item['s'], item=named, since=max(1, item['at'] - SAME_S), until=item['at'] + SAME_S), halt)
        if outcome != 'ok':
            return self._refused(tracker, item, value)
        if value['account'] != account:
            return WAIT_S
        self.hold.pop(tracker, None)
        with self.lock:
            if item not in self.items(tracker, account):
                return None                          # the user removed it meanwhile
            if value['plays']:
                return self._settle(tracker, account, item)
            if item.get('sent'):
                item['tries'] = item.get('tries', 0) + 1
                if item['tries'] >= len(CHECKS):
                    self._mark(item, 'review', 'unconfirmed')
                else:
                    self._mark(item, 'unconfirmed', 'unconfirmed', max(1, item['sent'] + CHECKS[item['tries']] - clock()))
                return None
            if not self._stands(tracker, item) or not (self.settings().get(tracker) or {}).get('on'):
                return None                          # chosen otherwise, or turned off, while it was read
            # Saved before it is sent: after a crash or a lost answer its history is read; it is never just sent again.
            item.update(state='sending', reason=None, sent=int(clock()), tries=0)
            if not self._save():
                item.pop('sent')
                item['state'] = 'pending'
                return RETRY_S
            self.sync._changed()
        if not self.sync._pace():
            with self.lock:
                item.pop('sent', None)
                self._mark(item, 'pending')
            return 1.0
        outcome, value = self.reader.add_play(facts['provider'], dict(account=account, scope=item['s'], item=named, at=item['at']), halt)
        with self.lock:
            if outcome == 'ok':
                return self._settle(tracker, account, item)
            if value not in sync_words.NOT_APPLIED:
                item['sent'] = int(clock())
                self._mark(item, 'unconfirmed', 'unconfirmed', CHECKS[0])
                return None
            item.pop('sent', None)
            self._mark(item, 'pending')
            return self._refused(tracker, item, value)

    def _settle(self, tracker, account, item):
        """The tracker has this play."""
        self.done = ([dict(s=tracker, a=account, n=item['n'], id=item['id'], w=item['at'], t=item.get('t'), e=item.get('e'), z=item.get('z'), at=int(self.sync.clock()))] + self.done)[:MAX_DONE]
        try:
            self.store('played', self.done)
        except Exception:
            pass                                     # the tracker itself is asked before anything is written
        self._check(tracker, account, [self._key(dict(namespace=item['n'], id=item['id']), item['at'])])
        held = self.items(tracker, account)
        if item in held:
            held.remove(item)
        self._save()
        self.sync._changed()

    # ---- what the page shows ------------------------------------------------------------------------------------------------
    def view(self, tracker):
        """As Sync.view, for a tracker of plays: what waits, and what is found to catch up on, is one row per viewing."""
        mine = self.settings().get(tracker) or {}
        account, code = self.account(tracker)
        scopes = self.providers(tracker)
        table = self.trackers.table()
        states = [self.trackers.state(tracker, s, table) for s in scopes] or [self.trackers.state(tracker, '', table)]
        state = 'ready' if 'ready' in states else states[0]
        with self.lock:
            held = self.items(tracker, mine.get('account')) if mine else []
            hold = self.hold.get(tracker)
            waiting = [dict(media=str(i['k']), title=i.get('t') or 'Untitled', state=i['state'] if self._stands(tracker, i) else 'held',
                            reason=i.get('reason') if self._stands(tracker, i) else 'not_chosen', at=i['at'], season=i.get('z'), episode=i.get('e')) for i in held]
            return dict(service=tracker, model='history', label=mine.get('label') or self.trackers.label(tracker), code=code, standing=state,
                        connection=next((f['connection'] for f in (self.trackers.facts(tracker, s, table) for s in scopes) if f), 'not_available'),
                        on=bool(mine.get('on')), since=mine.get('since'), other_account=bool(mine and account and account != mine['account']),
                        waiting=waiting, total=len(held), others=sum(len(h) for a, h in self.queue.get(tracker, {}).items() if a != mine.get('account')),
                        problem=self.problem, preview=self.sync.shown(tracker), hold=dict(reason=hold['reason'], until=int(hold['until'])) if hold and hold['until'] > self.sync.clock() else None,
                        recent=[dict(title=d.get('t'), season=d.get('z'), episode=d.get('e'), at=d.get('w')) for d in self.done if d.get('s') == tracker and d.get('a') == mine.get('account')][:12])


REASON = dict(account_changed='Another account is connected than the one you chose this tracker with.',
              already='This viewing is already reported or waiting.', queue_full='Too much is waiting to be sent; this one was not added.')
