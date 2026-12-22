"""Watchlists (cinema.watchlists): list browsing, suggestions, tracking POLICY, local follows and their next episodes,
as an optional module of its own.

It provides cinema.watchlists major 1 (service.Watchlists) and, from 0.10.0 (chip standards step 6b), major 2: the same
operations as one call each, answered with the envelope (the core's cinema_watchlists_contract.Over1 over this module's
own implementation). Accounts & Services keeps every connection and secret (this module reads through cinema.accounts
only); video providers stay watchlist-neutral (they state media references,
this module never asks them to choose a service). What the user finishes is reported only to the trackers they chose, on the
title or for its media scope in that extension's settings (0.18.0, policy.py): sync.py raises a tracker's count, plays.py adds
a play to one that keeps a history. Every other intent is held and shown, never sent. Independently enableable: without Accounts every service reads "accounts_off"; without
Cinema's selected-media service, suggest() needs its media passed in; Advanced Media is not needed.

Turning it off removes its service and its playback subscription; its stored choices (bindings, rules, follows, local
progress of followed works) stay in its own storage."""
import importlib.util
import os

CONTRACT, MAJOR, NAME = 'cinema.watchlists', 1, 'cinema.watchlists'
SELECTED = ('cinema.selected-media', 1, 'cinema')
HISTORY = ('cinema.viewing-history', 1, 'cinema')
DIRECTORY = ('cinema.tracking-directory', 1, 'cinema')
ORDER = ('adapters', 'trackers', 'policy', 'plays', 'sync', 'service')
NEEDS = dict(trackers=('context', 'adapters'), policy=('context', 'adapters', 'trackers'), plays=('context', 'adapters', 'trackers'),
             sync=('context', 'adapters', 'plays'), service=('context', 'adapters', 'trackers', 'policy', 'sync'))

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


def build(services, stored, store, folder=None, clock=None, sleep=None, resolver=None, **timing):
    parts = load(folder)
    extra = {k: v for k, v in dict(clock=clock, sleep=sleep).items() if v is not None}
    reader = parts['adapters'].AccountsReader(services, **extra)

    def chooser():
        try:
            selection = services.get_one(*SELECTED[:2]) if hasattr(services, 'get_one') else services.get(*SELECTED)
            return selection.current()['media'] if selection is not None else None
        except Exception:
            return None

    def history():
        """Cinema's own viewing history (what was finished here, by ids), or None when this Cinema has none."""
        try:
            found = services.get_one(*HISTORY[:2]) if hasattr(services, 'get_one') else services.get(*HISTORY)
            return found.entries() if found is not None else None
        except Exception:
            return None

    def installed():
        """The trackers the installed extensions declare, or None when this Cinema does not say."""
        try:
            found = services.get_one(*DIRECTORY[:2]) if hasattr(services, 'get_one') else services.get(*DIRECTORY)
            return found.installed()['trackers'] if found is not None else None
        except Exception:
            return None
    return parts['service'].Watchlists(stored, store, reader, chooser, history, resolver, installed, **timing), parts


def series_of(services, clean, deadline=8.0):
    """resolver(ids) for sync: the media reference (with its series) that a video extension states for exactly these ids:
    its lookup by id, then its detail; never a title search."""
    import cinema_media_providers
    client = cinema_media_providers.Client(services)

    def resolve(ids):
        for entry in client.providers():
            described = entry['descriptor']
            if described['operations']['lookup']['state'] != 'supported' or not set(described['identities']) & set(ids):
                continue
            try:
                found = client.lookup(entry['name'], ids, deadline=deadline)
                items = [i for i in (found.get('items') or []) if i['locator']['browse']] if found.get('status') == 'ok' else []
                answer = client.detail(entry['name'], items[0]['locator']['browse'], deadline=deadline) if items else {}
            except Exception:
                continue
            ref = clean(answer.get('media')) if answer.get('status') == 'ok' else None
            stated = ((ref or {}).get('installment') or ref or {}).get('ids') or {}
            if ref and any(stated.get(k) == v for k, v in ids.items()) and all(stated.get(k, v) == v for k, v in ids.items()):
                return ref
        return None
    return resolve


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
    import cinema_media_context
    _service, parts = build(ctx.services, ctx.storage.get, ctx.storage.set, resolver=series_of(ctx.services, cinema_media_context.clean))
    if getattr(ctx, 'has', lambda capability: False)('cache'):
        _service.cache = ctx.cache                         # the last list read, for when the service cannot be reached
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
    if getattr(ctx, 'has', lambda capability: False)('backend.reads'):
        ctx.reads.provide('sync', _service.sync.read)      # Lists, Sync: the user's switch, what waits, and the catch-up
    ctx.spawn(_service.sync.run, ctx.stopping)
    ctx.log('Watchlists started (progress is sent only where the user turned sync on)')


def stop():
    pass
