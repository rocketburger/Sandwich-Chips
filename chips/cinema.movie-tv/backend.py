"""Movies & TV (cinema.movie-tv): a native Cinema video extension. It provides cinema.media-provider 1 and, over the same
implementation, 2, under the name "movie-tv": search and browse TMDB, open a film, a show or a season, choose a file
of the viewer's own folders or an openly licensed copy at the Internet Archive, and Cinema plays it. No Kodi or add-on code; off by default.

Written to the video template (core: templates/cinema.video-template) like the Anime extension: declared controls whose saved
defaults are manifest preferences, every network origin fixed in transport.py, server-held tokens only.

TMDB is reached with this extension's own token when the viewer connected one (connection.py; its Settings part is ui/main.mjs,
through the declared action read "connect"), else through the connection of Cinema's TMDB metadata extension (shared.py). Turning the extension off withdraws the provider, ends its searches and clears what it
held in memory; the sealed token stays until Disconnect."""
import importlib.util
import os

NAME = 'movie-tv'
CONTRACT, MAJOR = 'cinema.media-provider', 1
ORDER = ('transport', 'connection', 'shared', 'controls', 'catalog', 'archive', 'library', 'anime', 'provider')
NEEDS = dict(catalog=('transport',), archive=('transport',), library=('archive',),
             provider=('controls', 'catalog', 'archive', 'library', 'anime'))

_provider = _connection = _shared = None


def load(folder=None):
    """This extension's files, loaded afresh by path (as the host loads backend.py), each given the siblings it uses.
    Nothing is put in sys.modules, so two extensions with a file of the same name never share it."""
    folder = folder or os.path.dirname(os.path.abspath(__file__))
    loaded = {}
    for name in ORDER:
        spec = importlib.util.spec_from_file_location('cinema_movie_tv_%s_%x' % (name, id(loaded)), os.path.join(folder, name + '.py'))
        module = importlib.util.module_from_spec(spec)
        for need in NEEDS.get(name, ()):
            setattr(module, need, loaded[need])
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded


def build(ctx, transport=None, clock=None, sleep=None, today=None):
    """(provider, connection, parts) over a transport (the real fixed-origin one unless a test substitutes it)."""
    parts = load()
    net = transport or parts['transport'].Transport()
    times = {k: v for k, v in dict(clock=clock, sleep=sleep).items() if v is not None}
    connection = parts['connection'].TmdbConnection(ctx, net)
    language = lambda: parts['controls'].display(ctx.storage.get() or {}, 'language')
    shared = parts['shared'].Shared(lambda: ctx.services.get(*parts['shared'].CONTRACT))
    catalog = parts['catalog'].Catalog(net, connection, language, today=today, shared=shared, **({'clock': clock} if clock else {}))
    own = parts['library'].Library(lambda: ctx.services.get(*parts['library'].CONTRACT))
    entries = parts['anime'].Entries(lambda: ctx.services.get(*parts['anime'].CONTRACT))
    provider = parts['provider'].MovieTvProvider(catalog, parts['archive'].Archive(net), ctx.storage.get, spawn=lambda fn: ctx.spawn(fn), own=own,
                                                 entries=entries, **times)
    return provider, connection, parts


def start(ctx):
    global _provider, _connection, _shared
    _provider, _connection, _ = build(ctx)
    _shared = _provider.catalog.shared
    ctx.reads.provide('connect', _connection.act)          # reached only through Settings' action route
    ctx.reads.provide('catalogue', lambda args: dict(shared=_shared.state()))     # for its Settings part: one word
    ctx.services.provide(CONTRACT, MAJOR, NAME, _provider)
    import cinema_media_providers as contract
    ctx.services.provide(CONTRACT, contract.MAJOR2, NAME, contract.Over1(_provider))
    ctx.log('Movies & TV started (catalogue: TMDB; sources: the viewer\'s own folders and the Internet Archive)')


def stop():
    if _connection is not None:
        _connection.stop()
    if _provider is not None:
        _provider.stop()
