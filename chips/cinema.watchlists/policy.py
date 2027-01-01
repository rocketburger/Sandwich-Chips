"""Watchlists tracking policy: suggestions, explicit destinations, and tracking INTENTS. Pure apart from storage.

- A connection is never consent, nor is an installed tracker. Where a title goes, in this order:
  1. the user's choice on the title (trackers, or "none");
  2. the user's choice for its media scope (0.18.0, `tracking`: trackers, or none), made in that extension's settings;
  3. only while no choice was made for that scope: a rule from before 0.18.0, with the meaning it had.
  Nothing chosen -> no destination -> no intent.
- A title has ONE scope (cinema_media_context.scope_of): the one it was presented in, else the first it is stated to be. A
  title that is both anime and tv is therefore decided once, and a tracker is told once.
- A choice for a scope names the account that was connected when it was made. Another account needs a new choice.
- Bindings are keyed by the work's identity (cinema_media_context.work_key), never by provider, source or title.
- A destination that cannot take this fact (mapping missing or ambiguous, not connected, unavailable) gives NO intent and
  its reason. No other tracker is tried: no fallback, no broadcast. The choice stays as made.
- An intent here is "held": what would be sent, kept (bounded) to show. Sending is sync.py's (progress) and plays.py's
  (plays), only after the user turned it on for that tracker: then what is finished is "queued" there instead.

`context`, `adapters` and `trackers` are given by backend.load()."""

MAX_BINDINGS, MAX_RULES, MAX_INTENTS, MAX_SCOPES, MAX_CHOSEN = 300, 8, 20, 16, 16
HELD = 'Not sent: %s'
REASONS = dict(no_destination='No destination is chosen for this title.', none_chosen='Tracking is set to None for this title.',
               mapping_missing='This title has no identity this service needs.', mapping_ambiguous='Which entry of this service this is, is not certain.',
               not_connected='This service is not connected.', accounts_off='Accounts & Services is off.',
               not_available='This service is not available in Cinema now.', no_identity='This playback has no stated media identity.',
               needs_attention='This service connection needs attention.', not_installed='Its extension is not installed.', off='Its extension is off.',
               read_only='It can only be read as it is set up now.', incompatible='It does not take this kind of title.',
               ambiguous='Two extensions claim to be this tracker.', not_running='Its extension is not answering just now.',
               no_longer_chosen='You changed the tracking choice while it played.')


class Policy(object):
    def __init__(self, stored, store, reader, adapter_list, known=None):
        """stored(): the module storage dict; store(key, value); reader: adapters.AccountsReader; known: trackers.Trackers."""
        self.stored, self.store, self.reader = stored, store, reader
        # A live mapping (adapters.Known: what Accounts providers declare) or a fixed list of adapters.
        self.adapters = adapter_list if hasattr(adapter_list, 'get') else {a.id: a for a in adapter_list}
        self.trackers = known or trackers.Trackers(reader)

    # ---- the user's choices ---------------------------------------------------------------------------------------
    # The user's choices are kept as chosen (2026-11-18, R4): a destination is a tracker's id whether or not that tracker is
    # there right now (its extension may be off or start late); choosing one is only possible while it can be written.
    @staticmethod
    def _choice(value):
        one = lambda v: isinstance(v, str) and 0 < len(v) <= 40 and v.replace('.', '').replace('-', '').replace('_', '').isalnum()
        return one(value) or (isinstance(value, list) and 1 < len(value) <= MAX_CHOSEN and all(one(v) and v != 'none' for v in value) and len(set(value)) == len(value))

    @staticmethod
    def several(value):
        """A stored choice as a list of trackers ("none": [])."""
        return [] if value in (None, 'none') else list(value) if isinstance(value, list) else [value]

    def bindings(self):
        raw = (self.stored() or {}).get('bindings')
        return {k: v for k, v in raw.items() if isinstance(k, str) and self._choice(v)} if isinstance(raw, dict) else {}

    def rules(self):
        raw = (self.stored() or {}).get('rules')
        return [r for r in raw if isinstance(r, dict) and isinstance(r.get('classification'), str) and self._choice(r.get('destination'))] \
            if isinstance(raw, list) else []

    def rule(self, scope):
        return next((r['destination'] for r in self.rules() if r['classification'] == scope), None)

    def tracking(self):
        """{scope: {tracker: {account}}}: the scopes a choice was made for; {} is None, chosen."""
        raw, out = (self.stored() or {}).get('tracking'), {}
        for scope, entry in (raw.items() if isinstance(raw, dict) else ()):
            if isinstance(entry, dict) and isinstance(entry.get('t'), dict):
                out[scope] = {t: a for t, a in entry['t'].items() if self._choice(t) and t != 'none' and isinstance(a, dict)}
        return out

    def keep_tracking(self, scope, chosen):
        """The user's choice for one scope: {tracker: {account}}. It replaces a rule from before for that scope."""
        if not isinstance(scope, str) or not context.SCOPE.fullmatch(scope):
            raise ValueError('invalid_scope')
        now = self.tracking()
        if scope not in now and len(now) >= MAX_SCOPES:
            raise ValueError('invalid_scope')
        now[scope] = chosen
        self.store('tracking', {s: dict(t=t) for s, t in now.items()})
        if self.rule(scope) is not None:
            self.store('rules', [r for r in self.rules() if r['classification'] != scope])

    def _able(self, wanted, held, scope):
        """Refuses a NEW tracker that cannot be written now; one chosen before may stay whatever it is now."""
        table = self.trackers.table()
        for tracker in wanted:
            if tracker in held:
                continue
            scopes = [scope] if scope else list((table['rows'].get(tracker) or dict(scopes=())).get('scopes') or ())
            if tracker not in table['rows']:
                raise ValueError('unknown_service')
            if not any(self.trackers.state(tracker, s, table) in trackers.SELECTABLE for s in scopes):
                raise ValueError('tracker_unavailable')

    def _scope_for(self, ref, tracker):
        """The scope a title is reported to this tracker in: its own; a title of no known scope, or that another scope's
        tracker of progress names by an exact id, the tracker's progress scope."""
        scope, table = context.scope_of(ref), self.trackers.table()
        facts = (table['rows'].get(tracker) or {}).get('scopes') or {}
        if scope in facts:
            return scope
        writer = self.adapters.writer(tracker) if hasattr(self.adapters, 'writer') else None
        return writer.kind if writer is not None and writer.map(ref)[0] is not None else scope

    def bind(self, ref, destination):
        """The user's explicit choice for this work: a tracker, several (a list), "none", or None (forget the choice)."""
        key = context.work_key(ref)
        if key is None:
            raise ValueError('no_identity')
        if isinstance(destination, list):
            destination = [d for i, d in enumerate(destination) if d not in destination[:i]]
            destination = 'none' if not destination else destination[0] if len(destination) == 1 else destination
        if destination is not None and not self._choice(destination):
            raise ValueError('unknown_service')
        bound = self.bindings()
        held = self.several(bound.pop(key, None))
        for tracker in self.several(destination):
            self._able([tracker], held, self._scope_for(ref, tracker))
        if destination is not None:
            bound[key] = destination
        while len(bound) > MAX_BINDINGS:
            bound.pop(next(iter(bound)))
        self.store('bindings', bound)
        return self.destination(ref)

    def set_rule(self, classification, destination):
        """A rule as before 0.18.0 (a choice for the scope replaces it): works classified `classification` go to `destination`."""
        if not isinstance(classification, str) or not context.NAME.fullmatch(classification):
            raise ValueError('invalid_classification')
        if destination is not None and destination != 'none':
            if not self._choice(destination) or isinstance(destination, list):
                raise ValueError('unknown_service')
            self._able([destination], [self.rule(classification)], classification)
        rules = [r for r in self.rules() if r['classification'] != classification]
        if destination is not None:
            rules.append(dict(classification=classification, destination=destination))
        self.store('rules', rules[-MAX_RULES:])
        return self.rules()

    def destination(self, ref):
        """{destination: a tracker (the first) | 'none' | None, destinations: [trackers], scope, by: binding | scope | rule | None,
        explanation}."""
        key, scope = context.work_key(ref), context.scope_of(ref)
        said = lambda chosen, by, text: dict(destination=chosen[0] if chosen else 'none' if by else None, destinations=chosen, scope=scope, by=by, explanation=text)
        names = lambda chosen: ' and '.join(self.trackers.label(t) for t in chosen) or 'None'
        if key is None:
            return said([], None, REASONS['no_identity'])
        bound = self.bindings().get(key)
        if bound is not None:
            chosen = self.several(bound)
            return said(chosen, 'binding', 'You chose %s for this title.' % names(chosen))
        made = self.tracking().get(scope)
        if made is not None:
            return said(list(made), 'scope', 'Your choice for %s in its extension\'s settings: %s.' % (scope, names(list(made))))
        for rule in self.rules():
            if context.classified(ref, rule['classification']):
                chosen = self.several(rule['destination'])
                return said(chosen, 'rule', 'Your rule: %s titles go to %s.' % (rule['classification'], names(chosen)))
        return said([], None, REASONS['no_destination'])

    def renew(self, tracker, account):
        """The user turned reporting to a tracker on for the account connected now: each scope it was chosen for goes with it."""
        now = self.tracking()
        if any(tracker in chosen for chosen in now.values()):
            self.store('tracking', {s: dict(t={t: dict(account=account) if t == tracker else a for t, a in chosen.items()}) for s, chosen in now.items()})

    def account_of(self, tracker, ref):
        """The account a scope's choice names for this title, or None when the title goes there by another choice."""
        if self.destination(ref)['by'] != 'scope':
            return None
        return (self.tracking().get(context.scope_of(ref)) or {}).get(tracker, {}).get('account')

    def stands(self, tracker, work, scope):
        """Whether something already waiting for a tracker still may go there: not once the user chose otherwise for its title,
        or for its scope. Without a choice made since, it stands as it was made."""
        bound = self.bindings().get(work) if work else None
        if bound is not None:
            return tracker in self.several(bound)
        made = self.tracking().get(scope) if scope else None
        return made is None or tracker in made

    # ---- identity ---------------------------------------------------------------------------------------------------
    def mapping(self, tracker, ref, table=None):
        """(mapping, None) or (None, why): this title as the tracker names it, for the model it keeps."""
        facts = self.trackers.facts(tracker, context.scope_of(ref), table)
        if facts is not None and facts['model'] == 'history':
            item, problem = trackers.item_of(ref, facts['ids'])
            return (dict(item, scope=context.scope_of(ref)), None) if item else (None, problem)
        writer = self.adapters.writer(tracker) if hasattr(self.adapters, 'writer') else None
        if writer is not None:
            return writer.map(ref)
        return None, 'mapping_missing'

    # ---- suggestions (recommendations only) -------------------------------------------------------------------------
    def suggest(self, ref):
        """Each tracker, with whether it can take this media and why. Never a choice: the user picks, or picks None."""
        out, table = [], self.trackers.table()
        scope, current = context.scope_of(ref), self.destination(ref) if ref else None
        for tracker, t in table['rows'].items():
            mapping, problem = self.mapping(tracker, ref, table) if ref else (None, 'no_identity')
            facts, label = t['scopes'].get(scope), t['label']
            state = self.trackers.state(tracker, self._scope_for(ref, tracker) if ref else scope, table)
            able = state in trackers.SELECTABLE
            suited = next((c for c in (ref or {}).get('classifications', []) if c['name'] == scope and c['confidence'] != 'uncertain'), None) if facts else None
            if not able:
                reason = '%s cannot take this title: %s' % (label, REASONS.get(state, state))
            elif mapping is None:
                reason = '%s cannot take this title: %s' % (label, REASONS.get(problem, problem))
            elif suited:
                reason = '%s: this title is classified %s (%s by %s).' % (label, scope, suited['confidence'], suited['by'])
            else:
                reason = '%s can identify this title.' % label
            out.append(dict(service=tracker, label=label, compatible=able and mapping is not None, recommended=bool(able and mapping and facts), state=state,
                            connection=(facts or next(iter(t['scopes'].values()), {})).get('connection') or 'not_available', reason=reason))
        out.sort(key=lambda s: (not s['recommended'], not s['compatible'], s['label']))
        return dict(suggestions=out, current=current,
                    note='Choosing a tracker here sends nothing by itself: what you finish goes there only while reporting to it is on (Lists, Sync).')

    # ---- intents (never sent) ----------------------------------------------------------------------------------------
    def intent(self, ref, destination, completed):
        """What a playback fact would ask of ONE tracker (`destination`["destination"], snapshotted at session start)."""
        if ref is None:
            return dict(state='none', reason='no_identity', message=REASONS['no_identity'])
        target = destination.get('destination') if destination else None
        if target is None:
            return dict(state='none', reason='no_destination', message=REASONS['no_destination'])
        if target == 'none':
            return dict(state='none', reason='none_chosen', message=REASONS['none_chosen'])
        no = lambda reason: dict(state='none', reason=reason, service=target, message=REASONS[reason])
        table = self.trackers.table()
        if target not in table['rows']:   # chosen, but not there now: no intent, said honestly
            return no('not_installed' if table['installed'] else 'not_available' if table['accounts'] else 'accounts_off')
        state = self.trackers.state(target, self._scope_for(ref, target), table)
        if state == 'incompatible':
            return no(self.mapping(target, ref, table)[1] or state)
        if state not in trackers.SELECTABLE:
            return no(state)
        mapping, problem = self.mapping(target, ref, table)
        if mapping is None:
            return no(problem)
        label = self.trackers.label(target)
        return dict(state='held', service=target, action='completed' if completed else 'progress', mapping=mapping,
                    message=HELD % ('reporting to %s is off (Lists, Sync).' % label if completed else 'it was not finished.'))

    def keep(self, intent):
        log = [i for i in ((self.stored() or {}).get('intents') or []) if isinstance(i, dict)]
        log.append(intent)
        self.store('intents', log[-MAX_INTENTS:])


class Choices(object):
    """The user's trackers per media scope (contract minor 5: trackers, track). Choosing one is the user's consent to report
    what they finish in that scope to the account connected at that moment, and turns reporting to it on."""

    def __init__(self, policy, sync):
        self.policy, self.sync, self.trackers = policy, sync, policy.trackers

    def _account(self, tracker, scope, facts):
        return self.sync.account(tracker, 1.0, scope)[0] if facts else None

    def rows(self, scopes):
        if not isinstance(scopes, list) or not 0 < len(scopes) <= 8 or not all(isinstance(s, str) and context.SCOPE.fullmatch(s) for s in scopes):
            raise ValueError('invalid_request')
        table, tracking = self.trackers.table(), self.policy.tracking()
        return [self._row(scope, tracking.get(scope), table) for scope in scopes]

    def _row(self, scope, made, table):
        rule = self.policy.rule(scope) if made is None else None
        selected = made if made is not None else {t: {} for t in self.policy.several(rule)}
        there = [i for i, t in table['rows'].items() if scope in t['scopes'] or any(scope in c['scopes'] for c in t['claims'].values())]
        rows = []
        for ident in there + [t for t in selected if t not in there]:
            state, facts = self.trackers.state(ident, scope, table), self.trackers.facts(ident, scope, table)
            if state == 'ready' and ident in selected:
                consent, now = self.sync.consent(ident, scope), self._account(ident, scope, facts)
                if not (consent or {}).get('on'):
                    state = 'paused'
                elif now is not None and (now != consent['account'] or selected[ident].get('account') not in (None, now)):
                    state = 'other_account'
            claim = next(iter(sorted((table['rows'].get(ident) or dict(claims={}))['claims'].values(), key=lambda c: not c['enabled'])), None)
            rows.append(dict(id=ident, label=self.trackers.label(ident, table), chip=claim['name'] if claim else None, state=state, selected=ident in selected,
                             selectable=state in trackers.SELECTABLE, note=self.trackers.note(ident, state, facts) or (self._earlier(ident) if ident in selected else None)))
        rows.sort(key=lambda r: (r['label'].lower(), r['id']))
        return dict(scope=scope, chosen=made is not None, earlier=rule is not None, trackers=rows)

    def _earlier(self, ident):
        """What the catch-up leaves to the user, while there is any."""
        count = self.sync.earlier(ident)
        return '%d watched earlier %s your choice: Lists, Sync.' % (count, 'needs' if count == 1 else 'need') if count else None

    def track(self, scope, wanted, renew=None):
        """The trackers the user chose for one scope ([]: None). One chosen before stays as it was, whatever it is now; a new
        one, or `renew` (the account connected now, or reporting on again), must be there to be written. All or nothing."""
        if not isinstance(scope, str) or not context.SCOPE.fullmatch(scope) or not isinstance(wanted, list) or len(wanted) > MAX_CHOSEN \
                or not all(isinstance(t, str) for t in wanted) or len(set(wanted)) != len(wanted) or not (renew is None or renew in wanted):
            raise ValueError('invalid_request')
        table, made = self.trackers.table(), self.policy.tracking().get(scope)
        if made is None:                # a rule from before: its tracker stays with the account reporting was turned on for
            made = {t: dict(account=self.sync.consent(t, scope)['account']) for t in self.policy.several(self.policy.rule(scope)) if self.sync.consent(t, scope)}
        chosen, fresh = {}, []
        for tracker in wanted:
            if tracker in made and tracker != renew:
                chosen[tracker] = made[tracker]
                continue
            if self.trackers.state(tracker, scope, table) not in trackers.SELECTABLE:
                raise ValueError('tracker_unavailable')
            account = self.sync.account(tracker, 0, scope)[0]
            if account is None:
                raise ValueError('account_unknown')
            chosen[tracker] = dict(account=account)
            fresh.append((tracker, account))
        self.policy.keep_tracking(scope, chosen)
        for tracker, account in fresh:
            self.sync.turn(tracker, True, scope=scope, account=account)
        self.sync.rechosen()
        for tracker, _account in fresh:              # 0.21.0: what was finished before is looked for, and sent
            self.sync.look(tracker)
        return self.rows([scope])
