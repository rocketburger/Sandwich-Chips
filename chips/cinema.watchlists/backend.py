"""Watchlists (cinema.watchlists 0.3.0; 0.2.0 added continuity() for Home's rows, 0.3.0 following() to list and manage follows): list browsing, suggestions and tracking POLICY, as an optional module of its own.

It provides cinema.watchlists major 1 (service.Watchlists) and, from 0.10.0 (chip standards step 6b), major 2: the same
operations as one call each, answered with the envelope (the core's cinema_watchlists_contract.Over1 over this module's
own implementation). Accounts & Services keeps every connection and secret (this module reads through cinema.accounts
only); video providers stay watchlist-neutral (they state media references,
this module never asks them to choose a service). Read-only: no write capability exists, so every tracking intent is
held and shown, never sent. Independently enableable: without Accounts every service reads "accounts_off"; without
Cinema's selected-media service, suggest() needs its media passed in; Advanced Media is not needed.

Turning it off removes its service and its playback subscription; its stored choices (bindings, rules, follows, local
progress of followed works) stay in its own storage."""
import importlib.util
import os

CONTRACT, MAJOR, NAME = 'cinema.watchlists', 1, 'cinema.watchlists'
SELECTED = ('cinema.selected-media', 1, 'cinema')
ORDER = ('adapters', 'policy', 'service')
NEEDS = dict(policy=('context', 'adapters'), service=('context', 'adapters', 'policy'))

_service = None


def load(folder=None):
    """This module's files by path, each given the siblings it uses (and Cinema's cinema_media_context)."""
    import cinema_media_context
    folder = folder or os.path.dirname(os.path.abspath(__file__))
    loaded = dict(context=cinema_media_context)
    for name in ORDER:
        spec = importlib.util.spec_from_file_location('cinema_watchlists_%s_%x' % (name, id(loaded)), os.path.join(folder, name + '.py'))
        module = importlib.util.module_from_spec(spec)
        for need in NEEDS.get(name, ()):
            setattr(module, need, loaded[need])
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded


def build(services, stored, store, folder=None, clock=None, sleep=None):
    parts = load(folder)
    extra = {k: v for k, v in dict(clock=clock, sleep=sleep).items() if v is not None}
    reader = parts['adapters'].AccountsReader(services, **extra)

    def chooser():
        try:
            selection = services.get_one(*SELECTED[:2]) if hasattr(services, 'get_one') else services.get(*SELECTED)
            return selection.current()['media'] if selection is not None else None
        except Exception:
            return None
    return parts['service'].Watchlists(stored, store, reader, chooser), parts


class Announcer(object):
    """0.8.0: when an episode of a followed series starts, read that series from the video extension it was followed
    with (cinema.media-provider, its detail) and announce what comes next (signal cinema.next-episode 1) to whoever
    listens; this module never knows who. Once per playback request, in tracked work, one read bounded by READ_S; an
    unanswered or unplaceable read announces nothing."""
    SIGNAL, MAJOR, READ_S, SEEN = 'cinema.next-episode', 1, 12.0, 32

    def __init__(self, ctx, service, clean):
        import cinema_media_providers
        self.ctx, self.service, self.clean = ctx, service, clean
        self.providers = cinema_media_providers
        self.client = cinema_media_providers.Client(ctx.services)
        self.seen = []

    def on_playback(self, event):
        if not isinstance(event, dict) or event.get('type') not in ('started', 'av_started') or not isinstance(event.get('request'), str):
            return
        request = event['request']
        if request in self.seen:
            return
        self.seen = (self.seen + [request])[-self.SEEN:]
        ref = self.clean(event.get('media_ref'))
        plan = self.service.announceable(ref)
        if plan is not None:
            self.ctx.spawn(self.announce, request, ref, plan[1])

    def announce(self, request, ref, follow):
        cancel = self.providers.Cancel()
        try:
            answer = self.client.detail(follow['provider'], follow['locator'], cancel=cancel, deadline=self.READ_S)
        except Exception as exc:  # the provider went away, or this module is stopping
            answer = dict(status='error', code=type(exc).__name__)
        if self.ctx.stopping.is_set():
            return
        value = self.service.next_signal(request, ref, follow, answer)
        if value is not None:
            self.ctx.signals.emit(self.SIGNAL, self.MAJOR, value)


def start(ctx):
    global _service
    _service, parts = build(ctx.services, ctx.storage.get, ctx.storage.set)
    ctx.services.provide(CONTRACT, MAJOR, NAME, _service)
    try:
        import cinema_watchlists_contract as contract
    except ImportError:          # a Cinema without it: major 1 only
        contract = None
    if contract is not None and hasattr(contract, 'Over1'):
        ctx.services.provide(CONTRACT, contract.MAJOR2, NAME, contract.Over1(_service))   # major 2, beside 1
    ctx.playback.subscribe(_service.on_playback)
    if getattr(ctx, 'has', lambda capability: False)('signals'):   # an older Cinema, or a host without signals
        ctx.playback.subscribe(Announcer(ctx, _service, parts['context'].clean).on_playback)
    ctx.log('Watchlists started (read-only; tracking intents are held, never sent)')


def stop():
    pass
