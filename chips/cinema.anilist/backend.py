"""AniList (cinema.anilist): an optional tracker and list for Accounts & Services and Watchlists.

It registers one cinema.accounts.provider 1, "anilist" (anilist.py): the user's own AniList lists, their progress on titles named
by AniList id, and raising that progress. Its manifest and describe() state the tracker "anilist" for the scope anime. WHETHER
anything is reported is never decided here: the user chooses AniList for a scope (a media extension's Settings screen, or a
title), and Watchlists asks. Connecting is not a choice to report.

Until 2026-12-21 this provider was part of Accounts & Services. The sign-in kept there stays there, sealed for that extension
only; this chip has its own and asks for a new one. Which account that is, Accounts can still say (anilist.py, Continuity), so
the user's choices and what waited to be sent go on for the same AniList user."""
import importlib.util
import os

CONTRACT, MAJOR, PROVIDER = 'cinema.accounts.provider', 1, 'anilist'

_provider = None


def _file(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + '.py')
    spec = importlib.util.spec_from_file_location('cinema_anilist_%s_%x' % (name, id(path)), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings(args):
    """The declared Settings action read (cinema.accounts.connect/1). A token arrives only with "connect", goes to the provider's
    connect seam, and is not kept, logged or returned here."""
    action, outcome, p = args.get('action'), None, _provider
    if action == 'list':
        return dict(providers=[dict(provider=PROVIDER, label=p.LABEL, sign_in=p.client_id() is not None)])
    if args.get('provider') != PROVIDER:
        raise ValueError('not this provider')
    if action == 'connect':
        try:
            p.begin_connect(args.get('key'))
            outcome = 'started'
        except Exception as exc:
            code = getattr(exc, 'code', None)
            outcome = code if code in ('invalid_key', 'already_pending', 'stopped') else 'unsupported'
        finally:
            args = None
    elif action == 'authorize':
        outcome = p.begin_authorize()
    elif action == 'cancel':
        outcome = 'cancelled' if p.cancel_connect() else 'nothing_pending'
    elif action == 'disconnect':
        outcome = p.disconnect()
    elif action == 'refresh':
        outcome = p.begin_check()
    elif action != 'state':
        raise ValueError('not an action')
    state, attempt = p.connection_state(), p.connect_state()
    shown = dict(state=attempt['state'], code=attempt.get('code'))
    detail = p.connect_detail()
    if detail:                       # what kind of answer a failed check got: never its content
        shown['detail'] = dict(detail)
    return dict(provider=PROVIDER, label=p.LABEL, connection=state['connection'], entitlement=state['entitlement'], checking=p.checking(),
                attempt=shown, outcome=outcome)


def start(ctx):
    global _provider
    _provider = _file('anilist').AniListProvider(ctx)
    ctx.reads.provide('connect', settings)                       # reached only through Settings' action route
    ctx.services.provide(CONTRACT, MAJOR, PROVIDER, _provider)
    ctx.log('AniList started')


def stop():
    if _provider is not None:
        _provider.stop()             # an unfinished sign-in ends here; nothing it fetched is stored afterwards
