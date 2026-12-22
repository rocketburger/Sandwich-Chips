"""What the user's finished films and episodes can be reported to (0.18.0): the trackers that are INSTALLED (their chips'
manifests, through Cinema's cinema.tracking-directory) and what each RUNNING one states it takes (its provider, through
cinema.accounts). No tracker, scope or service is named here.

A tracker belongs to one chip. Its providers (one per list, say) are one tracker, told once. Two chips that claim one id are
ambiguous: neither is written. Finding a tracker, or its connection, chooses nothing: policy.py keeps what the user chose.

`context` and `adapters` are given by backend.load()."""

SELECTABLE = ('ready', 'paused', 'other_account')        # paused and other_account: chosen before; choosing it anew uses it as it is now
# Nothing that is finished waits for a tracker in one of these: it was turned off, removed or set not to be written.
BLOCKED = ('not_installed', 'off', 'ambiguous', 'incompatible', 'read_only')
NOTES = dict(paused='Reporting to {0} is paused. Nothing is sent.',
             other_account='Another {0} account is connected than the one you chose. Nothing is sent to it.',
             not_installed='{0} is not installed. Your choice is kept; nothing is sent.', off='{0} is turned off. Nothing is sent.',
             not_running='{0} is not answering just now.', not_connected='{0} is not connected. Connect it in its own settings.',
             needs_attention="{0}'s saved sign-in no longer works. Sign in again in its own settings.",
             read_only='{0} can only be read as it is set up now.', incompatible='{0} does not take this.',
             accounts_off='Accounts & Services is off, so {0} cannot be reached.', ambiguous='Two extensions say they are {0}, so neither is used.')


class Trackers(object):
    def __init__(self, reader, directory=lambda: None):
        """directory(): the installed trackers [{id, label, scopes, chip, name, enabled}], or None (a Cinema without it)."""
        self.reader, self.directory = reader, directory
        self.names = {}                       # id -> the last label known for it (a removed tracker is still named)

    def table(self):
        """{id: {label, claims: {chip: installed row}, owners: {chips running it}, scopes: {scope: facts}}} and whether the
        directory and Accounts answered."""
        installed, running, out = self.directory(), self.reader.trackers(), {}
        found = lambda ident, label: out.setdefault(ident, dict(id=ident, label=label or ident, claims={}, owners=set(), scopes={}, runs=False, silent=False))
        for row in installed or []:
            found(row['id'], row['label'])['claims'][row['chip']] = row
        for ident, chip, provider, label, connection, scopes in running or []:
            if ident is None:                 # one of this chip's providers did not answer just now
                for t in out.values():
                    t['silent'] = t['silent'] or chip in t['claims']
                continue
            t = found(ident, label)
            t['runs'] = True
            if chip:
                t['owners'].add(chip)
            for scope, facts in scopes.items():
                t['scopes'].setdefault(scope, dict(facts, provider=provider, connection=connection))
        for ident, t in out.items():
            self.names[ident] = t['label']
        return dict(rows=out, installed=installed is not None, accounts=running is not None)

    def label(self, ident, table=None):
        if ident not in self.names:
            table = table or self.table()
        return self.names.get(ident, ident)

    def state(self, ident, scope, table=None):
        """What this tracker is now for one scope (cinema_watchlists_contract.TRACKER_STATES), before the user's own choice."""
        table = table or self.table()
        t = table['rows'].get(ident)
        if t is None:
            return 'not_installed' if table['installed'] else 'not_running' if table['accounts'] else 'accounts_off'
        on = {chip for chip, row in t['claims'].items() if row['enabled']}
        if len(on | t['owners']) > 1:
            return 'ambiguous'
        if t['claims'] and not on and not t['runs']:
            return 'off'
        if on and scope not in t['claims'][next(iter(on))]['scopes']:
            return 'incompatible'
        if not table['accounts']:
            return 'accounts_off'
        facts = t['scopes'].get(scope)
        if facts is None:
            return 'incompatible' if t['runs'] and not t['silent'] else 'not_running'
        if facts['connection'] in ('not_connected', 'needs_attention'):
            return facts['connection']
        return 'ready' if facts['writes'] else 'read_only'

    def facts(self, ident, scope, table=None):
        """{provider, model, ids, writes, reason, connection} of a running tracker for one scope, or None."""
        t = (table or self.table())['rows'].get(ident)
        return t['scopes'].get(scope) if t else None

    def blocked(self, ident, scope):
        """Why nothing is to be kept for, or sent to, this tracker (one of BLOCKED), or None."""
        state = self.state(ident, scope)
        return state if state in BLOCKED else None

    def note(self, ident, state, facts=None):
        if state == 'read_only' and facts and facts.get('reason') == 'permission_denied':
            return '%s does not allow this account or app to be written.' % self.label(ident)
        return NOTES[state].format(self.label(ident)) if state in NOTES else None


def item_of(ref, namespaces):
    """({namespace, id}, None) or (None, why): the exact id of the THING played, as its media extension stated it on that very
    film or episode. Never its show's or season's id, never a number or a title: without its own id it is not reported."""
    if not ref or ref.get('kind') not in ('episode', 'special', 'movie'):
        return None, 'mapping_missing'
    for namespace in namespaces:
        if ref['ids'].get(namespace):
            return dict(namespace=namespace, id=ref['ids'][namespace]), None
    return None, 'mapping_missing'
