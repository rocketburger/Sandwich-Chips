"""Watchlists service adapters: what each list/tracking service suits, which ids it needs, how a media reference maps to
it, and (where Accounts offers it) reading a list. Connections and secrets stay in Accounts & Services: everything here
goes through cinema.accounts/2. 0.17.0: a provider that also offers progress_read and progress_write can be sent the
user's progress (`writes`); whether anything is sent is sync.py's, after the user turns it on.

No list service is pinned here (2026-11-18, audit R4): a list service is any Accounts provider that DECLARES its list in
cinema.accounts/1 (describe()["watchlist"]: the id namespace of its media ids, the kinds it lists, where its covers are),
and Watchlists reads it through the same contract. Each such provider is a chip's own; a second one needs no
Watchlists code. Nothing is written to know them (reading writes nothing): the user's bindings and rules keep the
service's id whatever is declared at the moment, and a choice of one not declared now gives no intent, honestly
("accounts_off" or "not_available"), and is never dropped.

0.18.0: what can be REPORTED to is a tracker (trackers.py), stated by the provider beside its lists: a list service whose
tracker takes progress carries that tracker's id (`tracker`) and scope (`kind`); sync.py keeps its queue under that id."""
import re
import threading
import time

ACCOUNTS = ('cinema.accounts', 2, 'cinema.accounts')   # major 2 (0.9.0, chip standards step 6a-2): one call, the envelope
STATUSES = ('current', 'planning', 'completed', 'dropped', 'paused', 'repeating')
LOCAL_BUSY = ('busy', 'not_supported', 'provider_unavailable')   # Accounts' own calls are all in use, or its provider did not answer it in time
USABLE = ('connected', 'unknown')   # connections a read may be tried with (unknown: stored, not verified since start)


class Adapter(object):
    id = label = None
    namespaces = ()          # ids it can map (an episode needs its installment's id in one of these)
    suits = ()               # classifications it is built for (a recommendation reason, never an authorization)
    kinds = ()               # media kinds it lists
    accounts_provider = None  # the Accounts provider holding its connection, or None (no connection exists)
    writes = False            # the user's progress can be read by title and raised there (never by itself: sync.py)
    tracker = kind = None     # the tracker it reports to as, and the one kind whose progress it takes

    def info(self):
        return dict(id=self.id, label=self.label, namespaces=list(self.namespaces), suits=list(self.suits), kinds=list(self.kinds),
                    reads=self.accounts_provider is not None, writes=self.writes)

    def map(self, ref):
        """(mapping, None) or (None, reason): the service-specific identity a progress fact would need."""
        raise NotImplementedError


TOKEN = re.compile(r'[a-z][a-z0-9_]{0,23}')
PROVIDER = re.compile(r'[a-z][a-z0-9_.-]{0,39}')
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._&()+-]{0,59}')
MAX_SERVICES = 16


def declaration(raw):
    """A provider's declared list as Watchlists uses it ({namespace, media_types}), or None (Accounts already validated
    it against the contract; this keeps only what is used, and only in that shape)."""
    if not isinstance(raw, dict):
        return None
    ns, kinds = raw.get('namespace'), raw.get('media_types')
    if not (isinstance(ns, str) and TOKEN.fullmatch(ns)) or not isinstance(kinds, list) or not 0 < len(kinds) <= 8 \
            or not all(isinstance(k, str) and TOKEN.fullmatch(k) for k in kinds):
        return None
    return dict(namespace=ns, media_types=list(kinds))


class Declared(Adapter):
    """A list service an Accounts provider declared: its id is the provider's, its media ids are in its declared namespace,
    and the kinds it lists are what it suits (a recommendation reason, never an authorization)."""

    def __init__(self, provider, label, scope):
        self.id, self.label, self.accounts_provider = provider, label, provider
        self.namespaces = (scope['namespace'],)
        self.kinds = self.suits = tuple(scope['media_types'])
        self.writes = scope.get('writes') is True
        self.tracker, self.kind = scope.get('tracker') or provider, scope.get('kind') or self.kinds[0]

    def map(self, ref):
        ns = self.namespaces[0]
        inst = (ref.get('installment') or {}).get('ids') or {}
        own = ref.get('ids') or {}
        media = inst.get(ns) or (own.get(ns) if ref['kind'] != 'episode' else None)
        other = ref.get('counterpart') or {}     # 0.19.0: the entry an explicit mapping states this very thing is, in its own numbering
        if media is None and (other.get('ids') or {}).get(ns) and (ref['kind'] != 'episode' or other.get('episode')):
            out = dict(media_id=other['ids'][ns], episode=other['episode'] if ref['kind'] == 'episode' else None)
            return dict(out, first=other['first']) if out['episode'] and other.get('first') else out, None    # 0.20.0: it holds first..episode there
        if media is None:
            if (ref.get('work') or {}).get('ids'):
                return None, 'mapping_ambiguous'    # only the series is known: which of its entries is not
            return None, 'mapping_missing'
        if ref['kind'] == 'episode':
            if not ref.get('episode') or ref['episode']['number'] is None:
                return None, 'mapping_missing'
            return dict(media_id=media, episode=ref['episode']['number']), None
        return dict(media_id=media, episode=None), None


def stated(entry):
    """The tracker one provider row of Accounts' status is, as {id, scopes}, or None. One that offers progress for its list
    without stating a tracker (an Accounts & Services before 0.17.0) is the tracker of its own name, for its first kind."""
    operations, found = set(entry.get('operations') or ()), entry.get('tracker')
    if isinstance(found, dict) and isinstance(found.get('id'), str) and isinstance(found.get('scopes'), dict):
        return found
    scope = declaration(entry.get('watchlist'))
    if scope is None or not {'progress_read', 'progress_write'} <= operations:
        return None
    return dict(id=entry['provider'], scopes={scope['media_types'][0]: dict(model='progress', ids=[scope['namespace']], writes=True, reason=None)})


class Known(object):
    """The list services Watchlists knows NOW: every Accounts provider declaring a list (refreshed at most every REFRESH
    seconds; while Accounts does not answer, the ones it declared earlier in this run). In memory only: nothing is written. Read like a dict: id -> adapter."""
    REFRESH = 2.0

    def __init__(self, reader, stored=None, store=None, clock=time.monotonic):
        self.reader, self.clock = reader, clock
        self.at, self.table, self.seen = None, {}, {}
        self.lock = threading.Lock()

    def _now(self):
        with self.lock:                     # 0.17.0: the sync worker asks too; nobody is answered from a table being read
            return self._read()

    def _read(self):
        # Nothing declared yet (Cinema is starting: Accounts' providers come one after another): asked again at once.
        if self.at is not None and self.clock() - self.at < (self.REFRESH if self.seen else 0.1):
            return self.table
        for _attempt in range(3):
            silent = []            # 0.17.0: providers Accounts lists that did not answer it just now (busy): not known, not gone
            declared = self.reader.declared(silent)
            if declared is None or not [p for p in silent if p not in self.seen]:
                break
            self.reader.sleep(0.1)
        self.at = self.clock()
        if declared is not None:   # Accounts answered: what it declares now is what exists (a provider gone is forgotten)
            kept = {p: self.seen[p] for p in silent if p in self.seen}
            self.seen = dict(kept, **{p: dict(scope, label=label) for p, label, scope in declared[:MAX_SERVICES]})
        table = {p: Declared(p, info['label'], info) for p, info in self.seen.items()}
        self.table = table
        return table

    def get(self, key, default=None):
        return self._now().get(key, default)

    def __contains__(self, key):
        return key in self._now()

    def __getitem__(self, key):
        return self._now()[key]

    def values(self):
        return list(self._now().values())

    def writer(self, tracker):
        """The list service whose progress the tracker of this id takes now, or None."""
        return next((a for a in self.values() if getattr(a, 'writes', False) and a.tracker == tracker), None)

    def __iter__(self):
        return iter(list(self._now()))


class Provider(object):
    """One Accounts provider asked for plays (history.read, history.write) of one scope."""

    def __init__(self, provider, scope=None):
        self.id = self.accounts_provider = provider
        self.kind = scope


class AccountsReader(object):
    """Reads through Accounts & Services only (cinema.accounts/2: one call per operation, answered with the
    cinema.answer/1 envelope). Never sees a token."""

    def __init__(self, services, clock=time.monotonic, sleep=time.sleep):
        self.services, self.clock, self.sleep = services, clock, sleep
        self.bound = {}          # provider -> (when, binding answer): binding(max_age)
        self.last_account = {}   # provider -> the last binding it stated in this run (None: it said nothing is connected)

    def _accounts(self):
        try:
            if hasattr(self.services, 'get_one'):            # by contract (Cinema 2026-11-17+, D5): any one implementation
                return self.services.get_one(*ACCOUNTS[:2])
            return self.services.get(*ACCOUNTS)
        except Exception:
            return None

    def declared(self, silent=None):
        """[(provider, label, {namespace, media_types})] for every Accounts provider declaring a list it reads, or None when
        Accounts is off or does not answer (then nothing is concluded about what exists). `silent` (a list) is given the
        providers that are there but did not answer Accounts just now."""
        accounts = self._accounts()
        if accounts is None:
            return None
        status = self._status(accounts)
        if status is None:
            return None
        out = []
        for entry in status.get('providers', []):
            if silent is not None and isinstance(entry, dict) and entry.get('state', 'ok') != 'ok' and isinstance(entry.get('provider'), str):
                silent.append(entry['provider'])
            if not isinstance(entry, dict) or entry.get('state', 'ok') != 'ok' or 'watchlist_read' not in (entry.get('operations') or ()):
                continue
            provider, label, scope = entry.get('provider'), entry.get('label'), declaration(entry.get('watchlist'))
            if isinstance(provider, str) and PROVIDER.fullmatch(provider) and isinstance(label, str) and LABEL.fullmatch(label) and scope:
                said = stated(entry)
                kind = next((k for k in scope['media_types'] if ((said or {}).get('scopes') or {}).get(k, {}).get('model') == 'progress'), None)
                out.append((provider, label, dict(scope, writes=kind is not None and said['scopes'][kind].get('writes') is True, tracker=said and said['id'], kind=kind)))
        return out

    def trackers(self):
        """[(tracker id, its chip or None, provider, label, connection, {scope: facts})] of what Accounts' providers state now, or
        None when Accounts is off or does not answer. A provider that did not answer just now (occupied, slow) is not one that
        is gone: (None, its chip, ...), so nothing is concluded from what it did not say."""
        accounts = self._accounts()
        status = self._status(accounts) if accounts is not None else None
        if status is None:
            return None
        out = []
        for entry in status.get('providers', []):
            if not isinstance(entry, dict) or not isinstance(entry.get('provider'), str):
                continue
            if entry.get('state', 'ok') != 'ok':
                out.append((None, entry.get('chip'), entry['provider'], None, None, {}))
                continue
            said = stated(entry)
            if said is not None:
                out.append((said['id'], entry.get('chip') if isinstance(entry.get('chip'), str) else None, entry['provider'], entry.get('label'),
                            entry.get('connection'), said['scopes']))
        return out

    @staticmethod
    def _status(accounts):
        """Accounts' status value, or None when it is off or does not answer."""
        try:
            answer = accounts.status()
        except Exception:
            return None
        value = answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None
        return value if isinstance(value, dict) else None

    def connection(self, adapter):
        """connected | unknown | not_connected | needs_attention | accounts_off | not_available (no such connection exists).

        "unknown" (2026-11-16, restart fix) is Accounts' own word for a stored connection not verified since Cinema
        started: it is NOT "not_connected". It stays usable: a read is tried and Accounts' answer decides."""
        if adapter.accounts_provider is None:
            return 'not_available'
        accounts = self._accounts()
        if accounts is None:
            return 'accounts_off'
        status = self._status(accounts)
        if status is None:
            return 'accounts_off'
        for entry in status.get('providers', []):
            if isinstance(entry, dict) and entry.get('provider') == adapter.accounts_provider:
                if entry.get('state', 'ok') != 'ok':
                    return 'unknown'          # the provider did not answer describe() just now: not known, not absent
                return entry.get('connection') if entry.get('connection') in USABLE + ('not_connected', 'needs_attention') else 'unknown'
        return 'not_available'

    def read_list(self, adapter, media_type, status, page, cancelled=lambda: False, limit=15.0):
        """('ok', page) | ('refused', code). The page is Accounts' validated watchlist.read answer."""
        accounts = self._accounts()
        if adapter.accounts_provider is None or accounts is None:
            return 'refused', 'not_available' if adapter.accounts_provider is None else 'accounts_off'
        import cinema_accounts_contract as contract
        until = self.clock() + limit
        try:
            # Accounts may be turned off (or this module may end) mid-read (2026-11-17 modularity audit): that is an honest
            # refusal from THIS module ("accounts_off"), never an exception that the core would report as Watchlists off.
            got = accounts.watchlist_read(dict(media_type=media_type, status=status, page=page), adapter.accounts_provider,
                                          lambda: cancelled() or self.clock() >= until)
        except Exception:
            return 'refused', 'accounts_off'
        if not isinstance(got, dict) or got.get('state') not in ('ok', 'none', 'refused', 'failed'):
            return 'refused', 'refused'
        if got['state'] == 'ok':
            return 'ok', got.get('value')
        if got['state'] == 'refused' and got.get('code') == 'cancelled':
            return 'refused', 'cancelled' if cancelled() else 'timed_out'
        return 'refused', contract.v1_code(got)

    # Progress (0.17.0) ---------------------------------------------------------------------------------------------------
    def _progress(self, adapter, operation, args, cancelled, limit):
        """('ok', value) | ('refused', the provider's own reason, else the contract's code)."""
        accounts = self._accounts()
        if adapter is None or adapter.accounts_provider is None or accounts is None:
            return 'refused', 'accounts_off' if accounts is None else 'not_available'
        import cinema_accounts_contract as contract
        until = self.clock() + limit
        try:
            got = getattr(accounts, operation)(args, adapter.accounts_provider, lambda: cancelled() or self.clock() >= until)
        except AttributeError:
            return 'refused', 'not_supported'        # an older Accounts
        except Exception:
            return 'refused', 'accounts_off'
        if not isinstance(got, dict) or got.get('state') not in ('ok', 'none', 'refused', 'failed'):
            return 'refused', 'invalid_result'
        if got['state'] == 'ok':
            return 'ok', got.get('value')
        return 'refused', contract.reason(got) or contract.v1_code(got)

    def plays(self, provider, args, cancelled=lambda: False):
        """When one exact item was played, for the connected user: {account (an opaque binding), plays}. No item: the account."""
        return self._progress(Provider(provider), 'history_read', args, cancelled, 20.0)

    def add_play(self, provider, args, cancelled=lambda: False):
        return self._progress(Provider(provider), 'history_write', args, cancelled, 30.0)

    def progress(self, adapter, media_type, media_ids, cancelled=lambda: False):
        """The connected user's own entries for these titles: {account (an opaque binding), entries}."""
        return self._progress(adapter, 'progress_read', dict(media_type=media_type, media_ids=media_ids), cancelled, 15.0)

    def write(self, adapter, args, cancelled=lambda: False):
        return self._progress(adapter, 'progress_write', args, cancelled, 30.0)

    def binding(self, adapter, max_age=0):
        """(the stored connection's opaque account binding, None) or (None, why not). Nothing is sent to the service.
        max_age: an answer this many seconds old will do (drawing a list); a decision to queue or send always asks."""
        kept = self.bound.get(adapter.id)
        if kept and max_age and self.clock() - kept[0] < max_age:
            return kept[1]
        for _attempt in range(3):
            if isinstance(adapter, Provider):
                now = max(1, int(time.time()))
                outcome, value = self.plays(adapter.id, dict(scope=adapter.kind, item=None, since=now, until=now))
            else:
                outcome, value = self.progress(adapter, adapter.kind, [])
            if outcome == 'ok' or value not in LOCAL_BUSY:
                break
            self.sleep(0.1)
        if outcome == 'ok':
            self.last_account[adapter.id] = value['account']
        elif value == 'not_connected':
            self.last_account[adapter.id] = None
        answer = (value['account'], None) if outcome == 'ok' else (None, value)
        self.bound[adapter.id] = (self.clock(), answer)
        return answer
