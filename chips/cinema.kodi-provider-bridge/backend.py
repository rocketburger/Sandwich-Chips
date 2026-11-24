"""Kodi Provider Bridge (cinema.kodi-provider-bridge): search and browse results from the Kodi add-ons installed in
Cinema, offered through the platform-neutral Media Provider Service (cinema.media-provider majors 1 and 2), as any
source chip offers its own.

It is a projection only (2026-11-24, bridge slice 2; its code moved here from Cinema's core kodi_media_provider.py, where
slice 1 had already made it one). Everything about Kodi itself stays Cinema's platform: the add-ons, their routes,
their prompts, the one-call-at-a-time execution lock and its bounded wait, "Use in search" (which add-ons are asked),
playback, the window and the renderer. Cinema offers that as the platform listing service, cinema.addon-listings/1,
which this chip CONSUMES, declared in its manifest: that declaration is the permission (a module that does not declare
it is refused the service), and Cinema's plan shows it before the chip is installed or turned on.

This module turns listing rows into cinema.media-provider items:
- search sources are the add-ons the platform lists as searchable; a failing source is a note and does not stop the
  others;
- locators are the platform's opaque action tokens, as it hands them over. "play" is the item's own Play or Run action;
  a consumer saves and plays it through Cinema's playback contract. Context, native and offer actions are not exposed;
- identities are only what each listing states (the platform reads the mapping-declared ids behind each row's own
  actions under the same lock): no identity call per row, and nothing is matched by title.

It is a LISTING provider: it does not offer the video operations (sources, resolve). Cinema's Search asks listing
providers and its video browsing asks video providers (a descriptor rule, never a name), so no provider is asked twice.

Cinema cannot know beforehand whether an add-on prompts or needs an account, so search and browse say interaction
"may_prompt" and auth "provider_managed". Credentials are never handled here.

Lifecycle: turned off or removed, its registrations go (the host ends its lease), and a listing still running for it is
answered provider_unavailable and commits nothing (alive() is this instance's lease)."""
from cinema_media_providers import CONTRACT, MAJOR, error
from cinema_services import OwnerEnded, ServiceUnavailable

NAME = 'kodi'
LISTINGS = ('cinema.addon-listings', 1, 'kodi')   # the platform listing service (contract, major, name)


class KodiMediaProvider(object):
    # What a consumer may call through its service handle: the contract's operations only.
    CONTRACT_OPERATIONS = ('describe', 'search', 'browse')

    def __init__(self, listings, alive=lambda: True):
        self.listings, self.alive = listings, alive  # listings: a cinema.addon-listings/1 handle

    def _call(self, operation, *args):
        try:
            return getattr(self.listings, operation)(*args)
        except (OwnerEnded, ServiceUnavailable):
            return error('provider_unavailable')

    # Descriptor ---------------------------------------------------------------------------
    def describe(self):
        try:
            sources = [dict(id=s['id'], label=s['label'], operations=['search']) for s in self.listings.sources()]
        except (OwnerEnded, ServiceUnavailable):
            sources = []
        search = dict(state='supported', interaction='may_prompt', auth='provider_managed') if sources else \
            dict(state='unsupported', reason='No installed addon has a verified search mapping.')
        return dict(label='Kodi addons', sources=sources,
                    operations=dict(search=search, browse=dict(state='supported', interaction='may_prompt', auth='provider_managed')))

    # Operations ---------------------------------------------------------------------------
    def search(self, request, cancelled):
        answer = self._call('search', request['query'], request.get('source'), cancelled, self.alive)
        if answer.get('status') != 'ok':
            return answer
        items, notes, following = [], [], None
        groups = answer['groups']
        for group in groups:
            source, name, label = group['source'], group['source_label'], group['label']
            if group['failed'] is not None:
                notes.append(dict(source=source, source_label=name, code='provider_failed', message=group['failed']))
                continue
            items.extend(self._items(group['items'], source, name, label))
            if group['next']:
                # The addon's own next page: one "More ... from ..." folder, as Cinema's Search
                # always showed it; with a single source it is also the result's next.
                more = group['next']
                items.append(dict(title='More %s from %s' % (label.lower(), name), kind='folder', media_type='unknown', source=source,
                                  detail='Next page',  # cinema_search_titles.NEXT_PAGE: such a folder goes last
                                  locator=dict(browse=more, play=None), interaction='unknown',
                                  presentation=dict(label='More %s from %s' % (label.lower(), name), detail='', metadata={},
                                                    actions=[dict(id=more, kind='browse')], source_label=name, source_detail=label)))
                if len(groups) == 1:
                    following = more
            if not group['items']:
                notes.append(dict(source=source, source_label=name, code='no_results', message='No %s results.' % label.lower()))
        return dict(status='ok', items=items, next=following, notes=notes)

    def browse(self, request, cancelled):
        answer = self._call('browse', request['locator'], cancelled, self.alive)
        if answer.get('status') != 'ok':
            return answer
        return dict(status='ok', items=self._items(answer['items'], answer['source'], None, None), next=answer['next'], notes=[])

    # Projection ---------------------------------------------------------------------------
    def _items(self, rows, source, name, label):
        """Normalized items, each with the listing's own presentation: exactly what Cinema's
        browsing shows for it (label, artwork handles, metadata, its own opaque actions: Play or
        Run first, Continue in Kodi, context entries, offers), so a listing consumer such as the
        page's Search shows it as before. Routes never leave: actions are action tokens."""
        out = []
        for entry in rows:
            own = [a for a in entry.get('actions') or [] if isinstance(a, dict) and not a.get('context')]
            browse_action = next((a for a in own if a.get('kind') == 'browse'), None)
            browse = browse_action['id'] if browse_action else None
            play = next((a for a in own if a.get('kind') == 'play' or (a.get('kind') == 'run' and a.get('play_intent'))), None)
            metadata = entry.get('metadata') or {}
            out.append(dict(
                title=metadata.get('title') if isinstance(metadata.get('title'), str) and metadata.get('title') else entry.get('label'),
                kind='folder' if entry.get('folder') else 'item', media_type=entry.get('media_type'), year=metadata.get('year'),
                season=metadata.get('season'), episode=metadata.get('episode'), show=metadata.get('showtitle'), edition=None,
                # A show is a folder: its ids are read from its browse row (the mapping must declare that media type).
                detail=entry.get('detail'), source=source, identity=self._identity(play or browse_action, entry),
                locator=dict(browse=browse, play=play['id'] if play else None),
                interaction='may_prompt' if play and play.get('kind') == 'run' else 'unknown',
                presentation=dict(label=entry.get('label'), detail=entry.get('detail'), artwork=entry.get('artwork'), detail_artwork=entry.get('detail_artwork'),
                                  metadata=entry.get('metadata') or {}, actions=entry.get('actions') or [], details=entry.get('details'),
                                  source_label=name, source_detail=label, notes=entry.get('offers_rejected') or [])))
        return out

    @staticmethod
    def _identity(action, entry):
        """Ids per level, only where an active mapping declares how this addon's listings state
        them (provenance): the platform reads them for each of the row's own actions."""
        if not action:
            return None
        ids = (entry.get('identities') or {}).get(action['id'])
        return dict(ids=ids) if ids else None


_provider = None


def start(ctx):
    """Registers the provider (majors 1 and 2) over this instance's own handle on the platform listing service. A Cinema
    that does not offer that service cannot run this chip: the start fails and says so (nothing else is tried)."""
    global _provider
    listings = ctx.services.get(*LISTINGS)
    if listings is None:
        raise RuntimeError('this Cinema offers no %s/%d service' % LISTINGS[:2])
    def alive():
        # This instance's lease, exactly: the host ends it (its services go) before it sets ctx.stopping, and a handle
        # whose consumer ended refuses every attribute (OwnerEnded).
        if ctx.stopping.is_set():
            return False
        try:
            getattr(listings, 'sources')
            return True
        except (OwnerEnded, ServiceUnavailable):
            return False
    _provider = KodiMediaProvider(listings, alive=alive)
    ctx.services.provide(CONTRACT, MAJOR, NAME, _provider)
    import cinema_media_providers as contract
    ctx.services.provide(CONTRACT, contract.MAJOR2, NAME, contract.Over1(_provider))   # major 2, beside 1
    ctx.log('Kodi Provider Bridge started (search and browse over the installed Kodi add-ons)')


def stop():
    global _provider
    _provider = None
