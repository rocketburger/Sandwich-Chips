"""The Movies & TV extension's cinema.media-provider implementation (major 1; backend.py serves major 2 over it).

Cinema owns the screens, Settings and playback; this provider owns the data and the logic. Flow: search or browse
(TMDB) -> detail (a film, a show, or one season of it) -> episodes (one season, in its own numbering) -> sources (the
viewer's own files, library.py; and openly licensed copies on the Internet Archive, archive.py) -> resolve (a file core
opens itself, or one https address Cinema's playback opens).

Locators: mv:<film>, tv:<show>, se:<show>:<season>, ep:<show>:<season>:<episode>, ms:<film> (a film's sources),
pg:<n> (a page), sq:<token>:<page> (a search's next page) and src:<token> (a chosen source). Tokens are held in this
instance's memory only, bounded and expiring; a stale one answers locator_expired.

Identity. A film states `tmdb_movie` and a show `tmdb_tv`: TMDB numbers the two separately, so the bare number means
nothing without its kind. The SEASON is the installment, named by TMDB's own season id (`tmdb_season`) and by
`tmdb.tv.season` ("<show>:s<n>"), never by an id of the show: Cinema keys progress and resume by the installment and the
episode number, so a show-level id there would make season 2 episode 1 the same as season 1 episode 1. The show is
the work (`tmdb.tv`), and an episode carries the show's ids as `tvshow.*`, Cinema's show-level form.

Anime (0.6.0). An opened title that is anime carries the scope "anime" and, where an explicit mapping states it, the entry and
episode it is there (`counterpart`), unless the viewer set "Anime opened here" to a film or show (anime.py). Its ids stay TMDB's.

Siblings (given by backend.load()): controls, catalog, archive, library, anime."""
import secrets
import threading
import time
from collections import OrderedDict

PAGE = 100                             # episodes in one answer
TOKEN_TTL, TOKENS_MAX = 1800.0, 512
FOUND_TTL, FOUND_MAX = 300.0, 16       # one title's complete source search, reused by a filter change
MAX_SOURCES = 200
MESSAGES = OrderedDict((
    ('tmdb_not_connected', 'Movies & TV finds titles through TMDB. Set up and turn on the TMDB extension in Settings, or add your own TMDB token in Settings, Extensions, Movies & TV.'),
    ('tmdb_needs_attention', 'TMDB no longer accepts the saved token. Add a new one in Settings, Extensions, Movies & TV.'),
    ('tmdb_shared_refused', 'TMDB does not accept the key saved in the TMDB extension. Enter a new one there in Settings, or add your own TMDB token under Movies & TV.'),
    ('tmdb_unreachable', 'TMDB could not be reached.'),
    ('tmdb_rate_limited', 'TMDB is limiting requests just now; try again shortly.'),
    ('tmdb_bad_response', 'TMDB answered something this extension could not read.'),
    ('tmdb_not_found', 'TMDB has no such title.'),
    ('no_such_episode', 'This season has no such episode.'),
    ('not_aired', 'This episode has not aired yet.'),
    ('not_released', 'TMDB does not list this film as released yet.'),
))
# A catalogue failure -> (contract code, declared message).
FAILURES = dict(not_connected=('needs_connection', 'tmdb_not_connected'), needs_attention=('needs_connection', 'tmdb_needs_attention'),
                shared_refused=('needs_connection', 'tmdb_shared_refused'),
                unknown=('provider_unavailable', 'tmdb_unreachable'), unreachable=('provider_unavailable', 'tmdb_unreachable'),
                rate_limited=('busy', 'tmdb_rate_limited'), bad_response=('provider_failed', 'tmdb_bad_response'),
                not_found=('provider_failed', 'tmdb_not_found'))
NOTE = dict(rate_limited=('busy', '%s is limiting searches just now; try again shortly.'), unreachable=('provider_unavailable', '%s could not be reached.'),
            bad_response=('provider_failed', '%s answered something this extension could not read.'),
            timed_out=('timed_out', '%s had not finished answering at the time limit; what it did answer is listed.'))
LICENCE_NOTE = ('Each licence is as the uploader states it at the Internet Archive; Cinema cannot verify it. Only copies stated to be public '
                'domain or Creative Commons are listed.')
NOTHING_NOTE = 'No openly licensed copy of this was found at the Internet Archive. Most films and shows have none.'
OFF_NOTE = 'Switched off, so not searched: %s.'
FALLBACK_TEXT = 'No sources match your filters. Showing available sources for this search.'
FORMATS = dict(movie='Movie', tv='TV')


def fail(code, reason=None):
    out = dict(status='error', code=code)
    if reason:
        out.update(reason=reason, message=MESSAGES[reason])
    return out


class Held(object):
    """A bounded, expiring map of server-held values (oldest dropped first)."""

    def __init__(self, ttl, limit, clock):
        self.ttl, self.limit, self.clock = ttl, limit, clock
        self.lock, self.items = threading.Lock(), OrderedDict()

    def put(self, key, value):
        with self.lock:
            self.items[key] = (self.clock() + self.ttl, value)
            self.items.move_to_end(key)
            while len(self.items) > self.limit:
                self.items.popitem(last=False)

    def get(self, key):
        with self.lock:
            found = self.items.get(key)
            if found is None or found[0] <= self.clock():
                self.items.pop(key, None)
                return None
            return found[1]

    def clear(self):
        with self.lock:
            self.items.clear()


def numbers(locator, prefix, count):
    """The numbers of a locator of this shape, or None."""
    head, _, rest = locator.partition(':')
    parts = rest.split(':')
    if head != prefix or len(parts) != count or not all(p.isdigit() and len(p) <= 10 and p.isascii() for p in parts):
        return None
    return [int(p) for p in parts]


def stated(**values):
    return {k: v for k, v in values.items() if v is not None}


class MovieTvProvider(object):
    CONTRACT_OPERATIONS = ('describe', 'search', 'browse', 'detail', 'episodes', 'sources', 'resolve', 'lookup')

    def __init__(self, catalog_, reader, stored, spawn=None, clock=time.monotonic, sleep=time.sleep, own=None, entries=None):
        """catalog_: catalog.Catalog; reader: archive.Archive; stored(): the saved preferences; spawn(fn): tracked work; own:
        library.Library, the viewer's own files."""
        self.own = own or library.Library(lambda: None)
        self.entries = entries or anime.Entries()
        self.catalog, self.reader, self.stored = catalog_, reader, stored
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.clock, self.sleep = clock, sleep
        self.tokens, self.found = Held(TOKEN_TTL, TOKENS_MAX, clock), Held(FOUND_TTL, FOUND_MAX, clock)
        self.stopped = False

    def stop(self):
        self.stopped = True
        for held in (self.tokens, self.found, self.catalog):
            held.clear()

    # ---- descriptor -------------------------------------------------------------------------------------------------
    def describe(self):
        on = lambda **more: dict(state='supported', interaction='none', auth='none', **more)
        kind = dict(key='type', label='Type', kind='choice', choices=['movie', 'tv'], default='movie', labels=dict(movie='Movies', tv='TV shows'))
        genre = dict(key='genre', label='Genre', kind='choice', choices=list(catalog.GENRES), default='drama',
                     labels={k: label for k, (_, label) in catalog.GENRES.items()})
        sections = [dict(id='trending', label='Trending this week', filters=['type']), dict(id='popular', label='Popular', filters=['type']),
                    dict(id='new', label='In cinemas and on the air', filters=['type']), dict(id='top', label='Top rated', filters=['type']),
                    dict(id='genre', label='By genre', filters=['type', 'genre'])]
        # auth: titles need a TMDB connection: this extension's own token (connection.py), or the TMDB extension's (shared.py).
        mine = lambda **more: dict(on(**more), auth='provider_managed')
        return dict(label='Movies & TV', operations=dict(search=mine(), detail=mine(), episodes=mine(), sources=mine(), resolve=on(), lookup=mine(),
                                                         browse=mine(sections=sections, filters=[kind, genre])),
                    sources=[dict(id='tmdb', label='TMDB', operations=['search', 'browse', 'detail', 'episodes']),
                             dict(id='library', label=self.own.label, operations=['sources']),
                             dict(id='archive', label=self.reader.label, operations=['sources'])],
                    controls=controls.CONTROLS, identities=['tmdb_movie', 'tmdb_tv', 'tmdb.movie', 'tmdb.tv', 'imdb', 'tvdb'], messages=dict(MESSAGES))

    def _values(self, per_call=None):
        try:
            saved = self.stored() or {}
        except Exception:
            saved = {}
        return controls.effective(saved, per_call)

    def _refused(self, cancelled):
        return fail('provider_unavailable') if self.stopped else fail('cancelled') if cancelled() else None

    def _ask(self, cancelled, work):
        """work()'s answer; a catalogue failure as its refusal; nothing for a withdrawn call or a stopped provider."""
        refused = self._refused(cancelled)
        if refused:
            return refused
        try:
            answer = work()
        except catalog.CatalogError as exc:
            code, reason = FAILURES.get(exc.code, FAILURES['bad_response'])
            return self._refused(cancelled) or fail(code, reason)
        return self._refused(cancelled) or answer

    # ---- what a thing is ----------------------------------------------------------------------------------------------
    @staticmethod
    def _ids(record):
        """A film's or show's own ids, as far as TMDB stated them."""
        number = str(record['id'])
        out = {'tmdb': number, 'tmdb_movie' if record['kind'] == 'movie' else 'tmdb_tv': number}
        if record.get('imdb'):
            out['imdb'] = record['imdb']
        if record.get('tvdb'):
            out['tvdb'] = str(record['tvdb'])
        return out

    @staticmethod
    def _season_ids(show, season):
        return {'tmdb_season': str(season['id']), 'tmdb.tv.season': '%d:s%d' % (show['id'], season['number'])}

    @staticmethod
    def _season_label(show, season):
        return '%s: %s' % (show['title'], 'Specials' if season['number'] == 0 else season['name'] or 'Season %d' % season['number'])

    @staticmethod
    def _stated_by(kind, what):
        return dict(classifications=[dict(name='movie' if kind == 'movie' else 'tv', by='catalog:tmdb', confidence='stated')],
                    provenance=[dict(by='catalog:tmdb', what=what)])

    def _ref(self, record):
        """The reference of a film or a show."""
        movie = record['kind'] == 'movie'
        return dict(kind='movie' if movie else 'series', ids=self._ids(record), label=record['title'], installment=None, episode=None,
                    work=None if movie else dict(ids={'tmdb.tv': str(record['id'])}, label=record['title']),
                    **self._stated_by(record['kind'], 'TMDB %s %d' % ('film' if movie else 'show', record['id'])))

    def _season_ref(self, show, season, episode=None):
        """The reference of a season, or of one of its episodes."""
        ids = self._season_ids(show, season)
        own = dict(ids)
        if episode is not None:
            own = {'tmdb_episode': str(episode['id'])}
            own.update({'tvshow.' + k: v for k, v in self._ids(show).items() if k != 'tmdb_tv'})
        return dict(kind='installment' if episode is None else 'episode', ids=own, label=self._season_label(show, season) if episode is None else episode['name'],
                    installment=dict(ids=ids, label=self._season_label(show, season)), work=dict(ids={'tmdb.tv': str(show['id'])}, label=show['title']),
                    episode=dict(number=episode['number'], season=season['number'], special=season['number'] == 0) if episode is not None else None,
                    **self._stated_by('tv', 'TMDB show %d, season %d' % (show['id'], season['number'])))

    def _anime(self, record):
        """What Entries.of says of the title when anime is to be reported as anime, else None."""
        try:
            stored = self.stored() or {}
        except Exception:
            stored = {}
        return self.entries.of(record) if controls.display(stored, 'anime_as') == 'anime' else None

    @staticmethod
    def _as_anime(ref, rows, season=None, episode=None):
        if rows is None:
            return ref
        rows, whole = rows
        entry = anime.counterpart(rows, season, episode)
        if not whole and not anime.covered(rows, season, episode):
            return ref                          # an ordinary show with an anime special: only that special is anime
        return dict(ref, scope=anime.SCOPE, **(dict(counterpart=entry) if entry else {}))

    def _item(self, record):
        movie = record['kind'] == 'movie'
        facts = [str(record['year'])] if record['year'] else []
        return dict(title=record['title'], kind='item', media_type='movie' if movie else 'tvshow', year=record['year'],
                    detail=' · '.join(facts + [FORMATS[record['kind']]]), source='tmdb', identity=dict(ids={'movie' if movie else 'show': self._ids(record)}),
                    locator=dict(browse='%s:%d' % ('mv' if movie else 'tv', record['id']), play=None), interaction='none',
                    art=stated(poster=record['poster']), media=self._ref(record))

    @staticmethod
    def _info(record):
        out = stated(overview=record.get('overview'), genres=record.get('genres') or None, studio=record.get('studios') or None,
                     premiered=record.get('date'), runtime=record.get('runtime'))
        if record.get('score'):
            out['score'] = stated(value=record['score'], source='TMDB', votes=record.get('votes'))
        return dict(out, source='TMDB') if out else {}

    # ---- lists --------------------------------------------------------------------------------------------------------
    def _listed(self, found, following, nothing):
        notes = [] if found else [dict(source='tmdb', code='no_results', message=nothing)]
        return dict(status='ok', items=[self._item(r) for r in found], next=following, notes=notes)

    def _search(self, query, page, cancelled):
        found, more = self.catalog.search(query, page, self._values()['timeout'], cancelled)
        following = None
        if more:
            token = secrets.token_urlsafe(9)
            self.tokens.put('sq:' + token, query)
            following = 'sq:%s:%d' % (token, more)
        return self._listed(found, following, 'TMDB found no film or show by that name.')

    def search(self, request, cancelled):
        return self._ask(cancelled, lambda: self._search(request['query'], 1, cancelled))

    def browse(self, request, cancelled):
        if 'locator' in request:                    # a search's next page
            token, _, page = request['locator'].rpartition(':')
            query = self.tokens.get(token) if token.startswith('sq:') else None
            if query is None or not (page.isdigit() and page.isascii() and 1 < int(page[:4]) <= catalog.MAX_PAGE):
                return fail('locator_expired')
            return self._ask(cancelled, lambda: self._search(query, int(page), cancelled))
        section, values = request.get('section'), request.get('filters') or {}
        kind, genre = values.get('type', 'movie'), values.get('genre', 'drama')
        page = numbers(request['next'], 'pg', 1) if request.get('next') else [1]
        if (section, kind) not in catalog.SECTIONS or genre not in catalog.GENRES or not page or not 1 <= page[0] <= catalog.MAX_PAGE:
            return fail('invalid_request')

        def work():
            found, more = self.catalog.section(section, kind, genre, page[0], self._values()['timeout'])
            return self._listed(found, 'pg:%d' % more if more else None, 'TMDB lists nothing here.')
        return self._ask(cancelled, work)

    def lookup(self, request, cancelled):
        """Titles by stated ids (a list entry opening here). `tmdb` alone is not taken: it does not say film or show."""
        ids, timeout = request['ids'], self._values()['timeout']
        number = lambda *names: next((int(ids[n]) for n in names if ids.get(n, '').isdigit() and 0 < int(ids[n]) <= catalog.MAX_ID), None)
        film, show = number('tmdb_movie', 'tmdb.movie'), number('tmdb_tv', 'tmdb.tv')

        def work():
            found = []
            try:
                if film is not None:
                    found = [self.catalog.movie(film, timeout)]
                elif show is not None:
                    found = [self.catalog.show(show, timeout)]
                elif catalog.IMDB.fullmatch(ids.get('imdb', '')):
                    found = self.catalog.find('imdb_id', ids['imdb'], timeout)
                elif number('tvdb') is not None:
                    found = self.catalog.find('tvdb_id', str(number('tvdb')), timeout)
            except catalog.CatalogError as exc:
                if exc.code != 'not_found':
                    raise
            # Every other stated id must agree with what TMDB states of the title; a conflict is no match.
            found = [r for r in found if all(self._ids(r).get(k, v) == v for k, v in ids.items())]
            return self._listed(found, None, 'TMDB states no film or show with these ids.')
        return self._ask(cancelled, work)

    # ---- one title -----------------------------------------------------------------------------------------------------
    def detail(self, request, cancelled):
        locator, timeout = request['locator'], self._values()['timeout']
        film, show, season = numbers(locator, 'mv', 1), numbers(locator, 'tv', 1), numbers(locator, 'se', 2)
        if film:
            return self._ask(cancelled, lambda: self._film(self.catalog.movie(film[0], timeout), timeout))
        if show or season:
            return self._ask(cancelled, lambda: self._show(self.catalog.show((show or season)[0], timeout), season[1] if season else None))
        return fail('invalid_request')

    def _film(self, film, timeout):
        parts = []
        if film['collection']:
            try:
                parts = [dict(label=r['title'] + (' (%d)' % r['year'] if r['year'] else ''), relation='movie', locator='mv:%d' % r['id'], art=stated(poster=r['poster']))
                         for r in self.catalog.collection(film['collection'], timeout) if r['id'] != film['id']]
            except catalog.CatalogError:
                pass                                # the film itself was read; its collection is extra
        return dict(status='ok', item=self._item(film), facts=self._facts(film), parts=parts, episodes=None, sources='ms:%d' % film['id'],
                    media=self._as_anime(self._ref(film), self._anime(film)), work=None, info=self._info(film), art=stated(poster=film['poster'], backdrop=film['backdrop']))

    @staticmethod
    def _facts(record, **more):
        aliases = [record['original']] if record.get('original') and record['original'] != record['title'] else None
        return stated(format=FORMATS[record['kind']], status=record.get('status'), year=record['year'], aliases=aliases, **more)

    def _show(self, show, number):
        """A show (its card lists every season, and the first one's episodes), or one season of it."""
        regular = [s for s in show['seasons'] if s['number'] > 0]
        season = next((s for s in show['seasons'] if s['number'] == number), None) if number is not None else None
        if number is not None and season is None:
            raise catalog.CatalogError('not_found')
        shown = season or next((s for s in regular if s['episodes']), None) or next((s for s in show['seasons'] if s['episodes']), None)
        rows = self._anime(show)
        item, media, art, info = self._item(show), self._as_anime(self._ref(show), rows), stated(poster=show['poster'], backdrop=show['backdrop']), self._info(show)
        facts = self._facts(show, season_count=len(regular) or None)
        if season is not None:
            media = self._as_anime(self._season_ref(show, season), rows, season['number'])
            item.update(title=self._season_label(show, season), year=season['year'] or show['year'], media=media, season=season['number'],
                        identity=dict(ids=dict(season=self._season_ids(show, season))), locator=dict(browse='se:%d:%d' % (show['id'], season['number']), play=None))
            # Only what TMDB states of THIS season: the show's score and dates are not the season's.
            info = dict(info, **stated(overview=season['overview'], premiered=season['date']))
            info.pop('score', None)
            if not season['date']:
                info.pop('premiered', None)
            art = stated(poster=season['poster'] or show['poster'], backdrop=show['backdrop'])
            facts = stated(format='TV', season=season['number'], year=season['year'], episode_count=season['episodes'], aired_count=season['aired'])
        return dict(status='ok', item=item, facts=facts, parts=[], episodes='se:%d:%d' % (show['id'], shown['number']) if shown else None, media=media,
                    work=self._work(show, regular), franchise=self._seasons(show), info=info, art=art)

    def _work(self, show, regular):
        """The show as the series a viewer follows: its regular seasons in order. Specials are never part of the order."""
        if not regular:
            return None
        certain = all(s['numbered'] for s in regular)
        installments = [dict(locator='se:%d:%d' % (show['id'], s['number']), ids=self._season_ids(show, s), label=self._season_label(show, s),
                             order=place if certain else None, season=s['number'], status=s['status'], episodes=s['episodes'], aired=s['aired'],
                             next_airing=dict(episode=s['next_episode'], at=None) if s['next_episode'] else None, relation='season')
                        for place, s in enumerate(regular, 1)]
        notes = [] if certain else ['TMDB does not number every season of this show from episode 1, so Cinema does not say which episode comes next.']
        return dict(ids={'tmdb.tv': str(show['id'])} if certain else {}, identity='established' if certain else 'unestablished', complete=True,
                    label=show['title'], order='linear' if certain else 'unknown', installments=installments, related=[], notes=notes,
                    provenance=[dict(by='catalog:tmdb', what='TMDB show %d: its numbered seasons' % show['id'])])

    def _seasons(self, show):
        entry = lambda s: dict(locator='se:%d:%d' % (show['id'], s['number']), label='Specials' if s['number'] == 0 else s['name'] or 'Season %d' % s['number'],
                               ids=self._season_ids(show, s), format='TV', year=s['year'], status=s['status'], episodes=s['episodes'], aired=s['aired'],
                               order=s['number'] or None, art=stated(poster=s['poster'] or show['poster']))
        sections = [dict(id=ident, label=label, items=[entry(s) for s in show['seasons'] if (s['number'] == 0) is special])
                    for ident, label, special in (('seasons', 'Seasons', False), ('specials', 'Specials', True))]
        return dict(state='complete', label=show['title'], ids={'tmdb.tv': str(show['id'])}, sections=[s for s in sections if s['items']])

    # ---- episodes ------------------------------------------------------------------------------------------------------
    def _season(self, ident, number, timeout):
        show = self.catalog.show(ident, timeout)
        season = next((s for s in show['seasons'] if s['number'] == number), None)
        if season is None:
            raise catalog.CatalogError('not_found')
        return show, season, self.catalog.episodes(ident, number, show['ended'], timeout)

    def episodes(self, request, cancelled):
        at = numbers(request['locator'], 'se', 2)
        page = numbers(request['next'], 'pg', 1) if request.get('next') else [1]
        if not at or not page or not 1 <= page[0] <= 1000:
            return fail('invalid_request')

        def work():
            show, season, listed = self._season(at[0], at[1], self._values()['timeout'])
            aired = [e for e in listed if e['aired']]
            start = (page[0] - 1) * PAGE
            notes = []
            if not aired:
                notes.append(dict(source='tmdb', code='no_results', message='TMDB lists no aired episode of this season yet.'))
            elif len(aired) < len(listed):
                notes.append(dict(source='tmdb', code='info', message='Only aired episodes are listed; %d more are announced.' % (len(listed) - len(aired))))
            rows = self._anime(show)
            return dict(status='ok', items=[self._episode(show, season, e, rows) for e in aired[start:start + PAGE]],
                        next='pg:%d' % (page[0] + 1) if start + PAGE < len(aired) else None, notes=notes)
        return self._ask(cancelled, work)

    def _episode(self, show, season, episode, rows=None):
        special = season['number'] == 0
        item = dict(title=episode['name'] or '%s %d' % ('Special' if special else 'Episode', episode['number']), kind='item', media_type='episode',
                    season=season['number'], episode=episode['number'], show=show['title'], source='tmdb', interaction='none', number=episode['number'],
                    special=special, aired=True, media=self._as_anime(self._season_ref(show, season, episode), rows, season['number'], episode['number']),
                    locator=dict(browse='ep:%d:%d:%d' % (show['id'], season['number'], episode['number']), play=None))
        facts = stated(name=episode['name'], still=episode['still'], aired_on=episode['date'], overview=episode['overview'])
        return dict(item, facts_source='TMDB', **facts) if facts else item

    # ---- sources -------------------------------------------------------------------------------------------------------
    def _wanted(self, locator, timeout):
        """(what to look for, None) or (None, the refusal)."""
        film, at = numbers(locator, 'ms', 1), numbers(locator, 'ep', 3)
        if film:
            record = self.catalog.movie(film[0], timeout)
            if not record['released']:
                return None, fail('invalid_request', 'not_released')
            return dict(tmdb=record['id'], names=self._names(record), year=record['year'], imdb=record['imdb'], runtime=record['runtime']), None
        if not at:
            return None, fail('invalid_request')
        show, season, listed = self._season(at[0], at[1], timeout)
        episode = next((e for e in listed if e['number'] == at[2]), None)
        if episode is None or not episode['aired']:
            return None, fail('invalid_request', 'not_aired' if episode else 'no_such_episode')
        # show_imdb, not imdb: an id of the show never names the episode.
        return dict(tmdb=show['id'], names=self._names(show), year=show['year'], season=at[1], episode=at[2], title=episode['name'],
                    runtime=episode['runtime'] or show['runtime'], show_imdb=show['imdb'], counts={s['number']: s['episodes'] for s in show['seasons'] if s['episodes']},
                    season_done=season['status'] == 'finished', ended=show['ended']), None

    @staticmethod
    def _names(record):
        return list(dict.fromkeys(n for n in (record['title'], record['original']) if n))

    def sources(self, request, cancelled):
        values = self._values(request.get('controls'))

        def work():
            wanted, refused = self._wanted(request['locator'], values['timeout'])
            if refused:
                return refused
            key = (request['locator'], values['timeout']) + tuple(values[k] for k in sorted(values) if k.startswith('source_'))
            held = self.found.get(key)
            if held is None:
                rows, notes, complete = self._discover(wanted, values, cancelled)
                held = (rows, notes)
                if complete and not cancelled():
                    self.found.put(key, held)               # a filter change compares like with like; a partial one is searched again
            return self._answer([dict(r) for r in held[0]], held[1], values, request)
        return self._ask(cancelled, work)

    def _discover(self, wanted, values, cancelled):
        """(rows, notes, complete): every source found for this title, unfiltered. The time limit covers the whole search."""
        until = self.clock() + values['timeout']
        rows, notes, complete = self._own(wanted, cancelled, until) if values['source_library'] == 'on' else ([], [], True)
        if values['source_archive'] == 'on':
            more, said, whole = self._open(wanted, cancelled, until)
            rows, notes, complete = rows + more, notes + said, complete and whole
        off = [c['label'] for c in controls.CONTROLS if c['key'].startswith('source_') and values[c['key']] == 'off']
        if len(off) == 2:
            return [], [dict(code='no_results', message='Every place to search is switched off in this search\'s controls.')], False
        if off:
            notes = notes + [dict(code='info', message=OFF_NOTE % ', '.join(off))]
        return rows, notes, complete

    def _own(self, wanted, cancelled, until):
        """The viewer's own files of this title. Kept for a filter change only when some were found and everything was read."""
        got, code = self._gather([lambda left: self.own.files(wanted, cancelled)], cancelled, until)
        records, message = got[0] or ([], library.MESSAGES['partial'] if code else None)
        notes = [dict(source='library', source_label=self.own.label, code='info' if records else 'no_results', message=message)] if message else []
        return [self._own_row(r) for r in records], notes, not message and not code

    def _open(self, wanted, cancelled, until):
        """The openly licensed copies at the Internet Archive."""
        items, code = self._gather([lambda left: self.reader.items(wanted, left)], cancelled, until)
        records = []
        if items and items[0]:
            fits = items[0]
            files, code = self._gather([lambda left, i=i: self.reader.files(i, wanted, left) for i in fits], cancelled, until)
            records = [r for got in files for r in got or ()]
        notes = []
        if code:
            kind, text = NOTE[code]
            notes.append(dict(source='archive', source_label=self.reader.label, code=kind, message=text % ('The ' + self.reader.label)))
        if records:
            notes.append(dict(source='archive', source_label=self.reader.label, code='info', message=LICENCE_NOTE))
        elif not code:
            notes.append(dict(source='archive', source_label=self.reader.label, code='no_results', message=NOTHING_NOTE))
        return [self._row(r) for r in records], notes, not code

    def _gather(self, jobs, cancelled, until):
        """([each job's answer or None], the first failure's code or None), in parallel, bounded by `until`."""
        got = self._finish(self._start(jobs, until), cancelled, until)
        return [answer for answer, _ in got], next((code for _, code in got if code and code != 'timed_out'), None) or next((code for _, code in got if code), None)

    def _start(self, jobs, until):
        """The jobs, begun in parallel. A late answer is dropped (Python cannot stop a running request; its result is not used)."""
        state = dict(lock=threading.Lock(), open=True, left=len(jobs), got=[(None, 'timed_out')] * len(jobs))

        def run(place, job):
            def task():
                got = code = None
                try:
                    got = job(max(1.0, until - self.clock()))
                except archive.SourceError as exc:
                    code = exc.code
                except Exception:
                    code = 'bad_response'
                with state['lock']:
                    if state['open']:
                        state['got'][place] = (got, code)
                    state['left'] -= 1
            return task
        for place, job in enumerate(jobs):
            try:
                self.spawn(run(place, job))
            except Exception:
                with state['lock']:
                    state['left'] -= 1
                    state['got'][place] = (None, 'unreachable')
        return state

    def _finish(self, state, cancelled, until):
        """[(answer or None, failure code or None)] of started jobs, once all ended, the time is up or the call is withdrawn."""
        while True:
            with state['lock']:
                if state['left'] <= 0 or cancelled() or self.stopped or self.clock() >= until:
                    state['open'] = False
                    return list(state['got'])
            self.sleep(0.02)

    def _own_row(self, record):
        named = record['state'] == 'named'
        message = None if named else 'Not verified: this file\'s name is this title\'s, but it states neither the year nor TMDB\'s number. Cinema will not play it by itself.'
        return dict(_held=dict(file=record['token'], label=record['file'][:300]), _original=True, label='%s · %s' % (record['file'][:200], record['container']), kind='direct',
                    origin='library', origin_label=self.own.label, quality=record['quality'], size=record['size'], seeders=None, release='%s (in %s)' % (record['file'][:200], record['folder']),
                    tags=record['tags'], audio=[], subtitles=[], pack=False, range=None, cached=None, via=None, identity=dict(state=record['state'], message=message))

    def _row(self, record):
        named = record['state'] == 'named'
        message = None if named else 'Not verified: this item\'s name fits, but it does not say clearly enough that it is this title. Cinema will not play it by itself.'
        return dict(_held=dict(url=record['url']), _original=record['original'], label='%s · %s · %s' % (record['item'], record['container'], record['licence']),
                    kind='direct', origin='archive', origin_label=self.reader.label, quality=record['quality'], size=record['size'], seeders=None,
                    release='%s (%s)' % (record['file'], 'uploaded file' if record['original'] else 'converted copy'), tags=record['tags'], audio=[],
                    subtitles=[], pack=False, range=None, cached=None, via=None, identity=dict(state=record['state'] if named else 'unverified', message=message))

    def _answer(self, rows, notes, values, request):
        notes = list(notes)
        shown, fallback = controls.order([r for r in rows if not controls.rejections(r, values)], values), None
        if rows and not shown:
            # Nothing passes the controls: what this search already found is shown, with what each does not meet (or, when
            # the viewer asked for matching sources only, it is said). Nothing is fetched again and no setting changes.
            relaxed = [dict(key=k, label=controls.said(k, values), count=n) for k, n in sorted(controls.left_out(rows, values).items(), key=lambda kv: -kv[1])]
            fallback = dict(active=request.get('strict') is not True, available=len(rows), relaxed=relaxed)
            if fallback['active']:
                fallback['message'] = FALLBACK_TEXT
                shown = controls.order(rows, values)
                for row in shown:
                    row['mismatch'] = [dict(key=k, label=controls.said(k, values)) for k in controls.rejections(row, values)]
            else:
                notes.append(dict(code='no_results', message='%d sources were found; none passes this search\'s controls. Change them under Filters.' % len(rows)))
        out = []
        for row in shown[:MAX_SOURCES]:
            token = 'src:' + secrets.token_hex(8)
            self.tokens.put(token, dict(dict(label=row['label']), **row.pop('_held')))
            out.append(dict({k: v for k, v in row.items() if not k.startswith('_')}, locator=token))
        answer = dict(status='ok', sources=out, applied=values, notes=notes)
        if fallback:
            answer['fallback'] = fallback
        return answer

    def resolve(self, request, cancelled):
        refused = self._refused(cancelled)
        if refused:
            return refused
        if not request['locator'].startswith('src:'):
            return fail('invalid_request')
        held = self.tokens.get(request['locator'])
        if held is None:
            return fail('locator_expired')
        if 'file' in held:                          # core opens it: this extension never sees a path or a byte
            return dict(status='ok', request=dict(transport='library'), reference=held['file'])
        return dict(status='ok', stream=dict(url=held['url'], label=held['label'], mime=None))
