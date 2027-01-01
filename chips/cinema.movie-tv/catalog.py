"""TMDB's public catalogue, read into plain records: titles, a show's seasons, a season's episodes. Read-only.

Every value is checked before it is used; what TMDB does not state stays None. Nothing is matched by title: every record
is addressed by the TMDB id TMDB gave. Answers are kept in memory for a short while (bounded); nothing is written.

Two ways to TMDB, one reader: this extension's own token when it has one (the viewer's deliberate choice), else the connection
of Cinema's TMDB metadata extension (shared.py). An own token TMDB refuses stays "needs attention": it never falls back unseen.

Sibling (given by backend.load()): transport."""
import re
import threading
import time
from collections import OrderedDict

IMAGE = 'https://image.tmdb.org/t/p/'
IMAGE_PATH = re.compile(r'/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png|webp)')
DATE = re.compile(r'(?:18|19|20|21)\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])')
IMDB = re.compile(r'tt[0-9]{5,10}')
MEMO_TTL, MEMO_MAX = 900.0, 256
MAX_PAGE = 50                    # catalogue pages this extension walks in one list
MAX_ID = 2 ** 31 - 1
SEARCH_PAGES = 3                 # TMDB pages one search page may read to find a title among people
# Genres TMDB lists under the SAME id for films and for TV, so one choice means one thing in both.
GENRES = OrderedDict((('animation', (16, 'Animation')), ('comedy', (35, 'Comedy')), ('crime', (80, 'Crime')), ('documentary', (99, 'Documentary')),
                      ('drama', (18, 'Drama')), ('family', (10751, 'Family')), ('mystery', (9648, 'Mystery')), ('western', (37, 'Western'))))
SECTIONS = {
    ('trending', 'movie'): 'trending/movie/week', ('trending', 'tv'): 'trending/tv/week',
    ('popular', 'movie'): 'movie/popular', ('popular', 'tv'): 'tv/popular',
    ('top', 'movie'): 'movie/top_rated', ('top', 'tv'): 'tv/top_rated',
    ('new', 'movie'): 'movie/now_playing', ('new', 'tv'): 'tv/on_the_air',
    ('genre', 'movie'): 'discover/movie', ('genre', 'tv'): 'discover/tv',
}
ENDED = ('Ended', 'Canceled')
KINDS = dict(movie='movie', tv='tvshow')                # this extension's word -> Cinema's
LISTS = dict(trending='trending', popular='popular', top='top_rated', new='current')
CODES = {'http_401': 'needs_attention', 'http_403': 'needs_attention', 'http_404': 'not_found', 'http_429': 'rate_limited',
         'network': 'unreachable', 'redirect': 'unreachable', 'http_500': 'unreachable', 'http_502': 'unreachable',
         'http_503': 'unreachable', 'http_504': 'unreachable'}


class CatalogError(Exception):
    """not_connected | needs_attention | shared_refused | unknown | not_found | rate_limited | unreachable | bad_response"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


# ---- values ------------------------------------------------------------------------------------------------------------
def _text(value, limit=300):
    value = ' '.join(value.split()) if isinstance(value, str) else ''
    return value[:limit] or None


def _int(value, low=1, high=MAX_ID):
    return value if type(value) is int and low <= value <= high else None


def _date(value):
    return value if isinstance(value, str) and DATE.fullmatch(value) else None


def _year(date):
    return int(date[:4]) if date else None


def _image(path, size):
    return IMAGE + size + path if isinstance(path, str) and IMAGE_PATH.fullmatch(path) else None


def _names(raw, limit=8):
    return [n for n in (_text(e.get('name'), 80) for e in raw if isinstance(e, dict)) if n][:limit] if isinstance(raw, list) else []


def _imdb(value):
    return value if isinstance(value, str) and IMDB.fullmatch(value) else None


def _list(value):
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def title(raw, kind):
    """One film or show as a listing states it, or None when it has no id or name."""
    ident = _int(raw.get('id'))
    name = _text(raw.get('title' if kind == 'movie' else 'name'), 200) or _text(raw.get('name' if kind == 'movie' else 'title'), 200)
    original = _text(raw.get('original_title' if kind == 'movie' else 'original_name'), 200)
    if ident is None or not (name or original):
        return None
    date = _date(raw.get('release_date' if kind == 'movie' else 'first_air_date'))
    score, votes = raw.get('vote_average'), _int(raw.get('vote_count'))
    return dict(kind=kind, id=ident, title=name or original, original=original, date=date, year=_year(date), overview=_text(raw.get('overview'), 2000),
                poster=_image(raw.get('poster_path'), 'w500'), backdrop=_image(raw.get('backdrop_path'), 'w1280'),
                score=round(float(score), 2) if isinstance(score, (int, float)) and not isinstance(score, bool) and 0 < score <= 10 and votes else None,
                votes=votes, spoken=_text(raw.get('original_language'), 3), origin=[c for c in raw.get('origin_country') or [] if isinstance(c, str)],
                animation=raw.get('animation') is True or any(g.get('id') == GENRES['animation'][0] for g in _list(raw.get('genres'))))


def _spot(raw):
    """(season, episode) of a stated last or next episode, or None."""
    raw = raw if isinstance(raw, dict) else {}
    season, number = _int(raw.get('season_number'), 0, 1000), _int(raw.get('episode_number'), 0, 100000)
    return (season, number) if season is not None and number is not None else None


class Catalog(object):
    def __init__(self, transport_, connection, language, clock=time.monotonic, today=None, shared=None):
        """language(): the TMDB language of titles now; today(): today's date as YYYY-MM-DD (UTC);
        shared: shared.Shared, or None."""
        self.shared = shared
        self.net, self.connection, self.language, self.clock = transport_, connection, language, clock
        self.today = today or (lambda: time.strftime('%Y-%m-%d', time.gmtime()))
        self.lock, self.memo = threading.Lock(), OrderedDict()

    def clear(self):
        with self.lock:
            self.memo.clear()

    def _get(self, path, params=(), timeout=10.0, ask=None):
        """TMDB's answer to one read. ask: the same read as the shared connection takes it, (name, values)."""
        params = [(k, v) for k, v in params if v is not None]
        key = (path, tuple(params))
        with self.lock:
            held = self.memo.get(key)
            if held is not None and held[0] > self.clock():
                self.memo.move_to_end(key)
                return held[1]
        try:
            token, version = self.connection.token()
        except Exception as exc:
            code = getattr(exc, 'code', 'unknown')
            if code != 'not_connected' or self.shared is None or ask is None:
                raise CatalogError(code)
            return self._ask_shared(*ask)
        try:
            value = self.net.get('tmdb', path, params=params, bearer=token, timeout=timeout)
        except transport.TransportError as exc:
            if exc.code == 'http_401':
                self.connection.answered(version, False)
            raise CatalogError(CODES.get(exc.code, 'bad_response'))
        finally:
            token = None
        self.connection.answered(version, True)
        with self.lock:
            self.memo[key] = (self.clock() + MEMO_TTL, value)
            self.memo.move_to_end(key)
            while len(self.memo) > MEMO_MAX:
                self.memo.popitem(last=False)
        return value

    def _ask_shared(self, name, values):
        """Not kept here: Cinema keeps the metadata extension's answers, and drops them when it is turned off or changed."""
        try:
            return self.shared.read(name, dict(values, language=self.language()))
        except Exception as exc:
            raise CatalogError(getattr(exc, 'code', 'bad_response'))

    # ---- lists ------------------------------------------------------------------------------------------------------
    @staticmethod
    def _more(answer, page):
        total = _int(answer.get('total_pages'), 0, 10 ** 6) or 0
        return page + 1 if page < total and page < MAX_PAGE else None

    def search(self, query, page, timeout, cancelled=lambda: False):
        """(titles, next page or None), in TMDB's own order. People are left out; a page holding only people is passed
        over (at most SEARCH_PAGES read)."""
        found = []
        for _ in range(SEARCH_PAGES):
            answer = self._get('search/multi', [('query', query), ('include_adult', 'false'), ('language', self.language()), ('page', page)], timeout,
                               ('search', dict(text=query[:200], page=page)))
            if not isinstance(answer.get('results'), list):
                raise CatalogError('bad_response')
            for raw in _list(answer['results']):
                record = title(raw, raw['media_type']) if raw.get('media_type') in ('movie', 'tv') and raw.get('adult') is not True else None
                if record:
                    found.append(record)
            page = self._more(answer, page)
            if found or page is None or cancelled():
                break
        return found, page

    def section(self, section, kind, genre, page, timeout):
        params = [('language', self.language()), ('page', page)]
        if section == 'genre':
            params += [('with_genres', GENRES[genre][0]), ('sort_by', 'popularity.desc'), ('include_adult', 'false')]
        answer = self._get(SECTIONS[section, kind], params, timeout,
                           ('list', dict(list=LISTS.get(section, genre), media_type=KINDS[kind], page=page)))
        if not isinstance(answer.get('results'), list):
            raise CatalogError('bad_response')
        return [r for r in (title(raw, kind) for raw in _list(answer['results']) if raw.get('adult') is not True) if r], self._more(answer, page)

    def find(self, source, value, timeout):
        """The titles TMDB lists for an IMDb or TVDB id: films and shows only (an episode's id names no title here)."""
        answer = self._get('find/' + value, [('external_source', source), ('language', self.language())], timeout, ('find', dict(id=value)))
        return [r for kind in ('movie', 'tv') for r in (title(raw, kind) for raw in _list(answer.get(kind + '_results'))) if r]

    # ---- one title --------------------------------------------------------------------------------------------------
    def movie(self, ident, timeout):
        raw = self._get('movie/%d' % ident, [('language', self.language())], timeout, ('title', dict(media_type='movie', tmdb=ident)))
        record = title(raw, 'movie')
        if record is None or record['id'] != ident:
            raise CatalogError('bad_response')
        collection = raw.get('belongs_to_collection') if isinstance(raw.get('belongs_to_collection'), dict) else {}
        status = _text(raw.get('status'), 40)
        record.update(imdb=_imdb(raw.get('imdb_id')), runtime=_int(raw.get('runtime'), 1, 1440), genres=_names(raw.get('genres')),
                      studios=_names(raw.get('production_companies'), 3), status=status,
                      released=status == 'Released' or (status is None and bool(record['date']) and record['date'] <= self.today()),
                      collection=_int(collection.get('id')))
        return record

    def collection(self, ident, timeout):
        """The films of one TMDB collection, oldest first; those with no stated date last."""
        raw = self._get('collection/%d' % ident, [('language', self.language())], timeout, ('collection', dict(tmdb=ident)))
        films = [r for r in (title(p, 'movie') for p in _list(raw.get('parts')) if p.get('adult') is not True) if r]
        return sorted(films, key=lambda r: r['date'] or '9999')

    def show(self, ident, timeout):
        raw = self._get('tv/%d' % ident, [('language', self.language()), ('append_to_response', 'external_ids')], timeout,
                        ('title', dict(media_type='tvshow', tmdb=ident)))
        record = title(raw, 'tv')
        if record is None or record['id'] != ident:
            raise CatalogError('bad_response')
        external = raw.get('external_ids') if isinstance(raw.get('external_ids'), dict) else {}
        status = _text(raw.get('status'), 40)
        last, following = _spot(raw.get('last_episode_to_air')), _spot(raw.get('next_episode_to_air'))
        runtimes = raw.get('episode_run_time') if isinstance(raw.get('episode_run_time'), list) else []
        record.update(imdb=_imdb(external.get('imdb_id')), tvdb=_int(external.get('tvdb_id')), status=status, ended=status in ENDED,
                      genres=_names(raw.get('genres')), studios=_names(raw.get('networks'), 3), runtime=_int(runtimes[0], 1, 1440) if runtimes else None,
                      last=last, next=following, seasons=[])
        seen = set()
        for entry in _list(raw.get('seasons')):
            number, season_id = _int(entry.get('season_number'), 0, 1000), _int(entry.get('id'))
            if number is None or season_id is None or number in seen:
                continue
            seen.add(number)
            date = _date(entry.get('air_date'))
            season = dict(number=number, id=season_id, name=_text(entry.get('name'), 120), episodes=_int(entry.get('episode_count'), 1, 100000),
                          date=date, year=_year(date), poster=_image(entry.get('poster_path'), 'w500'), overview=_text(entry.get('overview'), 2000))
            season.update(self._season_state(season, record))
            record['seasons'].append(season)
        record['seasons'].sort(key=lambda s: s['number'])
        return record

    def _season_state(self, season, show):
        """{aired, status, next_episode} of one season from what TMDB states of the SHOW's last and next episode. An
        episode number past the season's own count means the season is not numbered 1 to N: then nothing is claimed."""
        count, number, last, following = season['episodes'], season['number'], show['last'], show['next']
        coming = following[1] if following and following[0] == number else None
        unknown = dict(aired=None, status='unknown', next_episode=None, numbered=False)
        if count is None:
            return dict(aired=0, status='not_yet_released', next_episode=coming, numbered=True) if not show['ended'] else unknown
        if number == 0:                                  # specials air at any time: their own list says which did
            return dict(aired=None, status='unknown', next_episode=None, numbered=True)
        if last is None or last[0] == 0:
            started = bool(season['date']) and season['date'] <= self.today()
            return unknown if started else dict(aired=0, status='not_yet_released', next_episode=coming, numbered=True)
        if number < last[0]:
            return dict(aired=count, status='finished', next_episode=None, numbered=True)
        if number > last[0]:
            return dict(aired=0, status='not_yet_released', next_episode=coming, numbered=True)
        if last[1] > count:
            return unknown
        whole = last[1] == count and coming is None
        return dict(aired=last[1], status='finished' if whole else 'cancelled' if show['ended'] else 'releasing', next_episode=coming, numbered=True)

    def episodes(self, ident, number, ended, timeout):
        """One season's episodes in order: [{number, id, name, date, overview, still, runtime, aired}]. aired: its stated
        date has come; with no stated date, only when the show has ended."""
        raw = self._get('tv/%d/season/%d' % (ident, number), [('language', self.language())], timeout, ('season', dict(tmdb=ident, season=number)))
        if not isinstance(raw.get('episodes'), list):
            raise CatalogError('bad_response')
        out, seen = [], set()
        for entry in _list(raw['episodes']):
            at, episode_id = _int(entry.get('episode_number'), 0, 100000), _int(entry.get('id'))
            if at is None or episode_id is None or at in seen or _int(entry.get('season_number'), 0, 1000) not in (None, number):
                continue
            seen.add(at)
            date = _date(entry.get('air_date'))
            out.append(dict(number=at, id=episode_id, name=_text(entry.get('name'), 200), date=date, overview=_text(entry.get('overview'), 600),
                            still=_image(entry.get('still_path'), 'w300'), runtime=_int(entry.get('runtime'), 1, 1440),
                            aired=date <= self.today() if date else ended))
        return sorted(out, key=lambda e: e['number'])
