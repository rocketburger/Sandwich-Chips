"""Trakt (cinema.trakt): a separate provider for Accounts & Services. It registers cinema.accounts.provider 1 twice over
one connection, since a provider's list has one id namespace: "trakt" (shows, tmdb_tv) and "trakt-movies" (films,
tmdb_movie). Watchlists reads both through Accounts like any list provider.

Reading is opt-in: until "Read my Trakt lists" is On (default Off), no list operation is offered or answered, also with
an account connected. Nothing is ever written to Trakt: no such operation, method or path exists in this chip.

The account is this chip's own (connection.py), connected on its own Settings part. Accounts keeps owning who may ask:
it validates each request and answer, and no consumer sees a token."""
import importlib.util
import os

CONTRACT, MAJOR = 'cinema.accounts.provider', 1
PROVIDER = 'trakt'
NAMES = dict(tv='trakt', movie='trakt-movies')
PREFERENCE = 'read_lists'
ORDER = ('transport', 'connection', 'lists')
NEEDS = dict(connection=('transport',), lists=('connection',))

_connection = _lists = None


def load(folder=None):
    """This chip's files, loaded afresh by path, each given the siblings it uses (nothing is put in sys.modules)."""
    folder = folder or os.path.dirname(os.path.abspath(__file__))
    loaded = {}
    for name in ORDER:
        spec = importlib.util.spec_from_file_location('cinema_trakt_%s_%x' % (name, id(loaded)), os.path.join(folder, name + '.py'))
        module = importlib.util.module_from_spec(spec)
        for need in NEEDS.get(name, ()):
            setattr(module, need, loaded[need])
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded


class Provider(object):
    """One kind of Trakt list."""
    CONTRACT_OPERATIONS = ('describe', 'perform')

    def __init__(self, kind, parts, connection, lists, stored):
        self.kind, self.facts, self.connection, self.lists, self.stored = kind, parts['lists'].KINDS[kind], connection, lists, stored
        self.refused = parts['connection'].Refused

    def allowed(self):
        """The preference now: only the saved value "On" allows reading; anything else, or no answer, does not."""
        try:
            return (self.stored() or {}).get(PREFERENCE) == 'On'
        except Exception:
            return False

    def describe(self):
        out = dict(label=self.facts['label'], connection=self.connection.state(), operations=['account.status'])
        if self.allowed():
            out['operations'].append('watchlist.read')
            out['watchlist'] = dict(namespace=self.facts['namespace'], media_types=[self.kind], art=[])
        return out

    def perform(self, operation, args, cancelled):
        if operation == 'account.status' and args == {}:
            return dict(connection=self.connection.check(cancelled))
        if operation == 'watchlist.read' and isinstance(args, dict) and args.get('media_type') == self.kind:
            if not self.allowed():
                raise self.refused('permission_denied')          # turned off since it was described
            return self.lists.page(self.kind, args['status'], args['page'], cancelled)
        raise ValueError('not offered')


def settings(args):
    """The declared Settings action read (cinema.accounts.connect/1). "connect" carries the viewer's own Trakt client id;
    "authorize" uses Cinema's registered app. Both start the device sign-in; the code to type is the read "device"."""
    action, outcome = args.get('action'), None
    label = 'Trakt'
    if action == 'list':
        return dict(providers=[dict(provider=PROVIDER, label=label, sign_in=_connection.app() is not None)])
    if args.get('provider') != PROVIDER:
        raise ValueError('not this provider')
    if action == 'connect':
        outcome = _connection.begin(args.get('key') or '')
    elif action == 'authorize':
        outcome = _connection.begin()
        outcome = outcome if outcome != 'started' else 'browser_opened'      # the contract's word: the page opens once Trakt gave a code
    elif action == 'cancel':
        outcome = _connection.cancel()
    elif action == 'disconnect':
        outcome = _connection.disconnect()
        _lists.clear()
    elif action == 'refresh':
        outcome = _connection.begin_check()
    elif action != 'state':
        raise ValueError('not an action')
    return dict(provider=PROVIDER, label=label, connection=_connection.state(), entitlement='unknown', checking=_connection.checks > 0,
                attempt=_connection.progress(), outcome=outcome)


def start(ctx):
    global _connection, _lists
    parts = load()
    _connection = parts['connection'].Connection(ctx, parts['transport'].Transport())
    _lists = parts['lists'].Lists(_connection)
    ctx.reads.provide('connect', settings)                       # reached only through Settings' action route
    ctx.reads.provide('device', lambda args: _connection.waiting())
    for kind, name in NAMES.items():
        ctx.services.provide(CONTRACT, MAJOR, name, Provider(kind, parts, _connection, _lists, ctx.storage.get))
    ctx.log('Trakt started (read-only; lists are read only when that is turned on)')


def stop():
    if _connection is not None:
        _connection.stop()
        _lists.clear()
