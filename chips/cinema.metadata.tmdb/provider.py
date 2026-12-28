"""TMDB metadata plugin for Cinema (optional; installed separately, see README.md).

Metadata api 2 (2.0.0, 2026-11-23; chip standards step 5): each operation of contracts/cinema.metadata/1.json it
implements is a function of that name called as op(query, host): details (a title's facts: api 1's lookup), resolve,
trailers, episodes, groups, group and standing. The host gives its settings and its fetch, paces its requests (manifest
"pace"), keeps a 429's Retry-After for every call and answers rate_limited meanwhile, and bounds each call by its
budget; this plugin keeps only its own rules (four requests a lookup, at most 12 s of it).

Resolves an item conservatively, by stable ids first:
  movie   ids.tmdb -> /movie/{id}; else ids.imdb -> /find (one movie result);
          else a search that must give exactly one exact-title match (and year, if known)
  tvshow  ids.tmdb -> /tv/{id}; else ids.tvdb / ids.imdb -> /find (one tv result);
          else the same strict search on the show title
  episode the show is found from ids.tvshow.tmdb, else ids.tvshow.tvdb / .imdb via /find,
          else the episode's own ids.imdb / ids.tvdb via /find (tv_episode_results, which
          must agree on season and episode), else a strict search on the show title.
          A bare ids.tmdb on an episode is ignored (addons use it for either the show or
          the episode). Season and episode numbers are required and checked.
Anything ambiguous or unmatched returns None. Returned: overview, backdrop, cast,
director, studio, country, a content rating for the configured country (certification,
not a review score), premiered. Never: scores or stream availability.
Standing (1.6): standing(query, host) answers Search's relevance order by exact id: TMDB's vote count,
popularity and video flag as stated (never shown as a score), one request, cached a week.
Editions (1.7): standing() and the title hub also state `edition` (origin countries, original language and title,
network, seasons, years; `home` when it is from the configured region) and a show's hub its `seasons` (TMDB's season
list, with each season's own name when it has one, such as a spin-off folded in as a numbered season). From the record
already read; no request is added.

Trailers (1.2; 1.3 ranking): trailers(query, host) answers Cinema's trailer lookups (cinema_trailers) by
exact id only ({media_type: movie | tvshow, ids: {tmdb | imdb}, season?}; an IMDb id through /find): the YouTube
trailers and teasers TMDB lists, as {"trailers": [{transport: "youtube", video: <key>, title, language, categories}]}.
With a season (an episode's), that season's own videos (/tv/{id}/season/{n}/videos) come first, the show's after.
Ranking: TMDB's official flag and type, then the name: a spoof, parody, fan trailer, reaction or review is dropped; a
special's, recap's or clip's ranks low; "Official Trailer" and the matching season's name rank high; newest first among
equals. Cinema plays them in YouTube's official embedded player, as KinoCheck's.

The title hub (1.1): also title, year, poster, tagline, genres, runtime (minutes), crew
(directors, writers, creators), related (TMDB recommendations), collection (the other
films of a movie's collection) and a `ref` on the title, on every cast and crew entry and
on every related title: {"kind": "movie" | "tvshow" | "person", "tmdb": <id>}. Cinema
keeps a ref behind an opaque token and later asks resolve(ref, host) for that
identity's own hub: a title (the same fields) or a person (name, biography, birthday,
deathday, place, department, image, known_for).

Requests: HTTPS through the host's fetch (bounded size and time, paced), at most four per lookup and 12 s of it (or
the call's own deadline when sooner). A 429 is the host's: no requests for the stated Retry-After, for every call.
The API Read Access Token is sent as a bearer header (never in a URL); a v3 API key is
sent as the api_key parameter. Errors are raised without the key; Cinema logs only the
exception type.
"""
import re
import time
import unicodedata

API = 'https://api.themoviedb.org/3'
IMAGE = 'https://image.tmdb.org/t/p/'
BUDGET = 12.0
MAX_REQUESTS = 4


class BudgetExceeded(Exception):
    pass


class ProviderError(Exception):
    def __init__(self, message, status=None):
        Exception.__init__(self, message)
        self.status = status          # TMDB's HTTP status, when it answered one


class Client(object):
    def __init__(self, key, fetch, language, deadline=None):
        self.key, self.fetch, self.language = key, fetch, language
        self.deadline = min(time.monotonic() + BUDGET, deadline if isinstance(deadline, (int, float)) else float('inf'))
        self.requests = 0

    def get(self, path, **params):
        if time.monotonic() > self.deadline or self.requests >= MAX_REQUESTS:
            raise BudgetExceeded()
        self.requests += 1
        params = {k: v for k, v in params.items() if v not in (None, '')}
        params.setdefault('language', self.language)
        headers = {}
        # A Read Access Token (a JWT: three dot-separated parts) goes in a header; a v3
        # API key can only be a query parameter.
        if self.key.count('.') == 2 and len(self.key) > 60:
            headers['Authorization'] = 'Bearer ' + self.key
        else:
            params['api_key'] = self.key
        try:
            data = self.fetch(API + path, params, headers)
            if not isinstance(data, dict):
                raise ProviderError('TMDB answered an unexpected document')   # a failure, never "no record"
            return data
        except ProviderError:
            raise
        except Exception as exc:
            code = getattr(exc, 'code', None)
            if code == 404:
                return None
            if isinstance(code, str):
                raise            # the host's own (rate_limited, timed_out, withdrawn): already an answer
            if code:
                raise ProviderError('TMDB answered %s' % code, code)  # Status only, never the URL.
            raise


def _norm(text):
    text = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def _year(date):
    return int(date[:4]) if isinstance(date, str) and re.match(r'\d{4}-', date) else None


def _date(value):
    return value if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\d', value) else None


def _image(path, size):
    return IMAGE + size + path if isinstance(path, str) and re.fullmatch(r'/[A-Za-z0-9_.-]+', path) else None


def _int(value):
    return int(value) if isinstance(value, int) or (isinstance(value, str) and value.isdigit()) else None


def _unique(results, title, year, title_keys, date_key):
    """Exactly one result whose title equals ours (and year, when known)."""
    want = _norm(title)
    if not want:
        return None
    exact = [r for r in results or [] if isinstance(r, dict) and want in {_norm(r.get(k)) for k in title_keys}]
    if year:
        exact = [r for r in exact if _year(r.get(date_key)) == year]
    return exact[0] if len(exact) == 1 else None


def _same(data, ident):
    """A record TMDB answered for `ident`: an empty one, or one that states another id, is a failure (never "no
    record", never this title's facts)."""
    if not data or _int(data.get('id')) not in (None, ident):
        raise ProviderError('TMDB answered about another title')
    return data


def _find(client, external_id, source):
    return client.get('/find/' + external_id, external_source=source) or {}


def _ref(kind, value):
    ident = _int(value)
    return dict(kind=kind, tmdb=ident) if ident and ident > 0 else None


def _entry(person, role):
    entry = dict(name=person['name'])
    if isinstance(role, str) and role.strip():
        entry['role'] = role.strip()[:80]
    image = _image(person.get('profile_path'), 'w185')
    if image:
        entry['image'] = image
    ref = _ref('person', person.get('id'))
    if ref:
        entry['ref'] = ref
    return entry


def _cast(people, limit=20):
    out, seen = [], set()
    for person in people or []:
        if not isinstance(person, dict) or not isinstance(person.get('name'), str) or not person['name'] or person['name'] in seen:
            continue
        seen.add(person['name'])
        role = person.get('character')
        if not role and isinstance(person.get('roles'), list) and person['roles'] and isinstance(person['roles'][0], dict):
            role = person['roles'][0].get('character')  # TV aggregate credits
        out.append(_entry(person, role))
        if len(out) >= limit:
            break
    return out


CREW_JOBS = ('Director', 'Screenplay', 'Writer', 'Story', 'Novel', 'Creator')


def _crew(crew, creators=(), limit=8):
    """Directors, writers and (shows) creators, in that order, one entry per person and job."""
    out, seen = [], set()
    rows = [dict(p, job='Creator') for p in creators or [] if isinstance(p, dict)] + [p for p in crew or [] if isinstance(p, dict)]
    for job in CREW_JOBS:
        for person in rows:
            if person.get('job') != job or not isinstance(person.get('name'), str) or not person['name'] or person['name'] in seen:
                continue
            seen.add(person['name'])
            out.append(_entry(person, job))
            if len(out) >= limit:
                return out
    return out


def _titles(results, kind=None, limit=20, exclude=None):
    """Title cards: title, year, poster and a ref. kind: the kind of every row, else each row's media_type."""
    out, seen = [], set()
    for row in results or []:
        if not isinstance(row, dict):
            continue
        row_kind = kind or {'movie': 'movie', 'tv': 'tvshow'}.get(row.get('media_type'))
        ref = _ref(row_kind, row.get('id')) if row_kind else None
        title = row.get('title') or row.get('name')
        if not ref or not isinstance(title, str) or not title.strip() or (row_kind, ref['tmdb']) in seen or ref['tmdb'] == exclude:
            continue
        seen.add((row_kind, ref['tmdb']))
        entry = dict(title=title.strip()[:120], ref=ref)
        year = _year(row.get('release_date') or row.get('first_air_date'))
        if year:
            entry['year'] = year
        image = _image(row.get('poster_path'), 'w342')
        if image:
            entry['image'] = image
        if isinstance(row.get('character'), str) and row['character'].strip():
            entry['role'] = row['character'].strip()[:80]
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def _names(rows, limit=3):
    return [r['name'] for r in rows or [] if isinstance(r, dict) and isinstance(r.get('name'), str) and r['name']][:limit]


def _directors(crew):
    return [p['name'] for p in crew or [] if isinstance(p, dict) and p.get('job') == 'Director' and p.get('name')][:3]


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def _minutes(value):
    if isinstance(value, list):
        value = next((v for v in value if isinstance(v, int)), None)
    return value if isinstance(value, int) and 0 < value < 1000 else None


def _hub(data, kind, title_key, date_key):
    """The title hub fields common to movies and shows."""
    return dict(title=_text(data.get(title_key), 200), year=_year(data.get(date_key)), ref=_ref(kind, data.get('id')),
                poster=_image(data.get('poster_path'), 'w342'), tagline=_text(data.get('tagline'), 200),
                genres=_names(data.get('genres'), 3),
                related=_titles((data.get('recommendations') or {}).get('results'), kind, exclude=_int(data.get('id'))))


def _imdb(value):
    """The title's IMDb id as TMDB states it (tt + digits), or None: lets Cinema find it in add-ons that state only IMDb."""
    return value if isinstance(value, str) and re.fullmatch(r'tt\d{5,10}', value) else None


def _clean(record):
    return {k: v for k, v in record.items() if v not in (None, '', [], {})}


# Edition facts (1.7.0, 2026-11-22): what tells apart works that share a name. A format made in many countries (one
# reality format has some forty national versions, a dozen of them titled the same in English), a remake, a same-named
# film of another year: TMDB keeps each as its own title and its search shows only a name and a year. These are TMDB's
# own fields of the record already read (no request is added): the countries the work is from, its original language
# and title, its network(s), its seasons and the years it ran. `home`: it is from the region set in this plugin's
# settings (Cinema puts that edition first among same-named ones). Nothing is inferred from the name.
LANGUAGE = re.compile(r'[a-z]{2}')
ENDED = ('Ended', 'Canceled')


def _countries(data):
    codes = data.get('origin_country')
    codes = [c for c in codes if isinstance(c, str) and COUNTRY.fullmatch(c)] if isinstance(codes, list) else []
    if not codes:   # a film's record without origin_country: its production countries' codes
        codes = [r.get('iso_3166_1') for r in data.get('production_countries') or [] if isinstance(r, dict)
                 and isinstance(r.get('iso_3166_1'), str) and COUNTRY.fullmatch(r['iso_3166_1'])]
    return list(dict.fromkeys(codes))[:4]


def _season_names(data):
    """TMDB's own season list: number, name (when it is not just "Season N" / "Series N" / "Specials"), episodes, year."""
    out = []
    for s in data.get('seasons') or []:
        if not isinstance(s, dict) or type(s.get('season_number')) is not int or not 0 <= s['season_number'] <= 500:
            continue
        name = _text(s.get('name'), 80)
        generic = not name or re.fullmatch(r'(season|series|staffel|saison|temporada|seizoen|kausi|säsong|sesong)\s*0*%d|specials?'
                                            % s['season_number'], name.strip(), re.I)
        row = dict(number=s['season_number'], name=None if generic else name, episodes=_int(s.get('episode_count')),
                   year=_year(s.get('air_date')))
        out.append(_clean(row))
    return out[:60]


def _edition(data, kind, region=None):
    if not isinstance(data, dict):
        return None
    name = data.get('name' if kind == 'tvshow' else 'title')
    original = _text(data.get('original_name' if kind == 'tvshow' else 'original_title'), 200)
    language = data.get('original_language')
    origin = _countries(data)
    out = dict(origin=origin, language=language if isinstance(language, str) and LANGUAGE.fullmatch(language) else None,
               original_title=original if original and _norm(original) != _norm(name) else None)
    if kind == 'tvshow':
        first, last = _year(data.get('first_air_date')), _year(data.get('last_air_date'))
        status = data.get('status') if isinstance(data.get('status'), str) else None
        out.update(network=_names(data.get('networks'), 2), seasons=_int(data.get('number_of_seasons')),
                   years=[first, last if status in ENDED else None] if first else None)
    if region and region in origin:
        out['home'] = True
    out = _clean(out)
    return out or None


# Movies ------------------------------------------------------------------------------
def _movie_id(client, identity, ids):
    if _int(ids.get('tmdb')):
        return _int(ids.get('tmdb'))
    imdb = ids.get('imdb')
    if isinstance(imdb, str) and re.fullmatch(r'tt\d{5,10}', imdb):
        found = _find(client, imdb, 'imdb_id').get('movie_results') or []
        return found[0].get('id') if len(found) == 1 else None
    if not _norm(identity.get('title')):
        return None                  # no id it reads and no title: nothing to look up, nothing asked
    year = identity.get('year')
    search = client.get('/search/movie', query=identity.get('title'), year=year) or {}
    match = _unique(search.get('results'), identity.get('title'), year, ('title', 'original_title'), 'release_date')
    return match.get('id') if match else None


def _certification(data, region):
    for country in (data.get('release_dates') or {}).get('results') or []:
        if country.get('iso_3166_1') == region:
            dates = sorted(country.get('release_dates') or [], key=lambda r: (r.get('type') != 3, r.get('type') or 9))
            for entry in dates:
                if entry.get('certification'):
                    return entry['certification']
    return None


def movie(client, identity, ids, region):
    ident = _movie_id(client, identity, ids)
    if not ident:
        return None
    data = client.get('/movie/%d' % ident, append_to_response='credits,release_dates,recommendations')
    if data is None:
        return None                  # 404: TMDB states there is no such film
    _same(data, _int(ident))
    credits = data.get('credits') or {}
    out = dict(
        imdb=_imdb(data.get('imdb_id')),
        overview=data.get('overview'), backdrop=_image(data.get('backdrop_path'), 'w1280'),
        cast=_cast(credits.get('cast')), director=_directors(credits.get('crew')), crew=_crew(credits.get('crew')),
        studio=_names(data.get('production_companies')), country=_names(data.get('production_countries'), 2),
        rated=_certification(data, region), premiered=_date(data.get('release_date')), runtime=_minutes(data.get('runtime')),
        edition=_edition(data, 'movie', region), **_hub(data, 'movie', 'title', 'release_date'))
    out['collection'] = _collection(client, data.get('belongs_to_collection'), _int(data.get('id')))
    return _clean(out)


def _collection(client, collection, current):
    """The other films of the movie's collection, in release order. Optional: a failure here keeps the rest."""
    ident = _int(collection.get('id')) if isinstance(collection, dict) else None
    if not ident:
        return None
    try:
        data = client.get('/collection/%d' % ident) or {}
    except (BudgetExceeded, ProviderError, OSError, ValueError):
        return None
    parts = sorted([p for p in data.get('parts') or [] if isinstance(p, dict)], key=lambda p: p.get('release_date') or '9999')
    items = _titles(parts, 'movie', exclude=current)
    name = _text(data.get('name') or collection.get('name'), 120)
    return dict(name=name, items=items) if name and items else None


# Series and episodes -------------------------------------------------------------------
def _show_from_find(client, ids, prefix):
    for key, source in ((prefix + 'tvdb', 'tvdb_id'), (prefix + 'imdb', 'imdb_id')):
        value = ids.get(key)
        if isinstance(value, str) and (value.isdigit() or re.fullmatch(r'tt\d{5,10}', value)):
            found = _find(client, value, source).get('tv_results') or []
            if len(found) == 1:
                return found[0].get('id')
            return None  # Ambiguous or unknown: do not try weaker evidence on top.
    return None


def _show_search(client, title, year=None):
    if not _norm(title):
        return None                  # no title: nothing to search for, nothing asked
    search = client.get('/search/tv', query=title, first_air_date_year=year) or {}
    match = _unique(search.get('results'), title, year, ('name', 'original_name'), 'first_air_date')
    return match.get('id') if match else None


def _rating(show, region):
    for row in (show.get('content_ratings') or {}).get('results') or []:
        if row.get('iso_3166_1') == region and row.get('rating'):
            return row['rating']
    return None


def tvshow(client, identity, ids, region):
    ident = _int(ids.get('tmdb')) or _show_from_find(client, ids, '') or \
        (None if ids.get('tvdb') or ids.get('imdb') else _show_search(client, identity.get('title'), identity.get('year')))
    if not ident:
        return None
    data = client.get('/tv/%d' % ident, append_to_response='credits,content_ratings,recommendations,external_ids')
    if not data:
        return None
    credits = data.get('credits') or {}
    return _clean(dict(
        imdb=_imdb((data.get('external_ids') or {}).get('imdb_id')),
        overview=data.get('overview'), backdrop=_image(data.get('backdrop_path'), 'w1280'),
        cast=_cast(credits.get('cast')), crew=_crew(credits.get('crew'), data.get('created_by')),
        studio=_names(data.get('production_companies')),
        country=_names(data.get('production_countries'), 2), rated=_rating(data, region),
        premiered=_date(data.get('first_air_date')), runtime=_minutes(data.get('episode_run_time')),
        edition=_edition(data, 'tvshow', region), seasons=_season_names(data),
        **_hub(data, 'tvshow', 'name', 'first_air_date')))


def episode(client, identity, ids, region):
    season, number = identity.get('season'), identity.get('episode')
    if not (isinstance(season, int) and season >= 0 and isinstance(number, int) and number >= 1):
        return None
    show = _int(ids.get('tvshow.tmdb')) or _show_from_find(client, ids, 'tvshow.')
    if not show:
        for key, source in (('imdb', 'imdb_id'), ('tvdb', 'tvdb_id')):
            value = ids.get(key)
            if isinstance(value, str) and (value.isdigit() or re.fullmatch(r'tt\d{5,10}', value)):
                found = _find(client, value, source).get('tv_episode_results') or []
                found = [r for r in found if isinstance(r, dict) and r.get('season_number') == season and r.get('episode_number') == number]
                show = _int(found[0].get('show_id')) if len(found) == 1 else None
                break
    if not show and identity.get('showtitle') and not any(ids.get(k) for k in ('tvshow.tvdb', 'tvshow.imdb', 'imdb', 'tvdb')):
        show = _show_search(client, identity.get('showtitle'))
    if not show:
        return None
    data = client.get('/tv/%d/season/%d/episode/%d' % (show, season, number), append_to_response='credits')
    if not data or data.get('season_number') != season or data.get('episode_number') != number:
        return None
    series = client.get('/tv/%d' % show, append_to_response='content_ratings') or {}
    credits = data.get('credits') or {}
    crew = data.get('crew') or credits.get('crew')
    # 2.x (2026-11-30, user report: an episode card showed no episode name and a blank show tile): the episode's own name
    # (TMDB's "Episode 8" placeholder is no name: none is said) and its series' cover, for the card's way to its show.
    name = _text(data.get('name'), 200)
    name = None if name and PLACEHOLDER.fullmatch(name.strip()) else name
    return _clean(dict(
        title=name, poster=_image(series.get('poster_path'), 'w342'),
        overview=data.get('overview'), backdrop=_image(data.get('still_path'), 'w780'),
        cast=_cast(list(credits.get('cast') or []) + list(data.get('guest_stars') or credits.get('guest_stars') or [])),
        director=_directors(crew), crew=_crew(crew), studio=_names(series.get('production_companies')),
        country=_names(series.get('production_countries'), 2), rated=_rating(series, region),
        premiered=_date(data.get('air_date')), runtime=_minutes(data.get('runtime')),
        show=_ref('tvshow', show), genres=_names(series.get('genres'), 3)))


# People ------------------------------------------------------------------------------
# Talk and news shows, and appearances as oneself, are not what a person is known for.
NOT_KNOWN_FOR_GENRES = {10763, 10767}
SELF = re.compile(r'^(self|himself|herself|themselves|narrator \(voice\))$', re.I)


def person(client, ident):
    data = client.get('/person/%d' % ident, append_to_response='combined_credits')
    if not data or not isinstance(data.get('name'), str) or not data['name'].strip():
        return None
    cast = [c for c in ((data.get('combined_credits') or {}).get('cast') or []) if isinstance(c, dict)
            and not NOT_KNOWN_FOR_GENRES & set(c.get('genre_ids') or []) and not SELF.match(str(c.get('character') or '').strip())]
    crew = [c for c in ((data.get('combined_credits') or {}).get('crew') or []) if isinstance(c, dict) and c.get('job') in CREW_JOBS]
    rank = lambda c: -(c.get('vote_count') if isinstance(c.get('vote_count'), (int, float)) else 0)
    known = sorted(cast + [dict(c, character=c.get('job')) for c in crew], key=rank)
    return _clean(dict(
        kind='person', name=data['name'].strip()[:120], ref=_ref('person', data.get('id')),
        biography=_text(data.get('biography'), 4000), birthday=_date(data.get('birthday')), deathday=_date(data.get('deathday')),
        place=_text(data.get('place_of_birth'), 120), department=_text(data.get('known_for_department'), 40),
        image=_image(data.get('profile_path'), 'h632'), known_for=_titles(known)))


def _client(host):
    settings = host.settings
    key = (settings.get('api_key') or '').strip()
    if not key:
        return None, None
    language = (settings.get('language') or 'en-US').strip()
    language = language if re.fullmatch(r'[a-z]{2}(-[A-Z]{2})?', language) else 'en-US'
    region = (settings.get('region') or 'US').strip().upper()
    region = region if re.fullmatch(r'[A-Z]{2}', region) else 'US'
    return Client(key, host.fetch, language, getattr(host, 'deadline', None)), region


def resolve(ref, host):
    """The hub of one TMDB identity a lookup returned (a ref): a title or a person, or None."""
    if not isinstance(ref, dict):
        return None
    kind, ident = ref.get('kind'), ref.get('tmdb')
    if kind not in ('movie', 'tvshow', 'person') or type(ident) is not int or ident <= 0:
        return None
    client, region = _client(host)
    if client is None:
        return None
    if kind == 'person':
        return person(client, ident)
    found = (movie if kind == 'movie' else tvshow)(client, dict(media_type=kind), {'tmdb': str(ident)}, region)
    return dict(found, kind=kind) if found else None


SEASON_ID = re.compile(r'([1-9][0-9]{0,9}):s([0-9]{1,4})')
PLACEHOLDER = re.compile(r'(?:episode|ep\.?)\s*\d+', re.I)


def episodes(query, host):
    """One season's episodes by its exact TMDB id (1.5.0, 2026-11-21; Cinema's episode details): query {"media_type":
    "season", "ids": {"tmdb.tv.season": "<show>:s<n>"}} as an identity plugin stated it. One request. Each episode's own
    title (TMDB's "Episode 8" placeholder is no title), overview, air date and still. Kept six hours while any listed
    episode lacks a title or still or has not aired, else a week. None when TMDB has no such season."""
    if not isinstance(query, dict) or query.get('media_type') != 'season':
        return None
    m = SEASON_ID.fullmatch(str((query.get('ids') or {}).get('tmdb.tv.season') or ''))
    if not m:
        return None
    client, _ = _client(host)
    if client is None:
        return None
    show, season = int(m.group(1)), int(m.group(2))
    data = client.get('/tv/%d/season/%d' % (show, season))
    if data is None:
        return host.none('no_record', cache_seconds=21600)      # 404: TMDB states there is no such season
    if data.get('season_number') != season or not isinstance(data.get('episodes'), list):
        raise ProviderError('TMDB answered about another season')  # a failure, never "no record"
    today = time.strftime('%Y-%m-%d', time.gmtime())
    out, settled = [], True
    for e in data['episodes'][:500]:
        if not isinstance(e, dict) or type(e.get('episode_number')) is not int or e['episode_number'] < 1:
            continue
        title = _text(e.get('name'), 200)
        title = None if title and PLACEHOLDER.fullmatch(title.strip()) else title
        aired, still = _date(e.get('air_date')), _image(e.get('still_path'), 'w300')
        settled = settled and bool(title and still and aired and aired <= today)
        out.append(_clean(dict(number=e['episode_number'], title=title, overview=_text(e.get('overview'), 2000), aired=aired, still=still)))
    if not out:
        return host.none('no_record', cache_seconds=21600)
    return host.ok(dict(episodes=out), cache_seconds=7 * 86400 if settled else 21600)


VIDEO_KEY = re.compile(r'[A-Za-z0-9_-]{11}')
VIDEO_TYPES = ('Trailer', 'Teaser')
# Names that mark a video as something other than the title's own trailer (a spoof, a special's or a recap), and names
# that mark the real one. Words only; TMDB's own type and "official" flag count for more.
NOT_TRAILER = re.compile(r'\b(spoof|parody|horror trailer|fan[- ]?made|fan trailer|reaction|unboxing|review)\b', re.I)  # dropped
OFF_NAME = re.compile(r'\b(recap|blooper|behind the scenes|christmas|holiday|special|reunion|interview|clip)\b', re.I)  # ranked low
REAL_NAME = re.compile(r'\b(official (main |final )?trailer|main trailer|final trailer)\b', re.I)
SEASON_NAME = re.compile(r'\b(season|series|s)\s*0*(\d{1,3})\b', re.I)


def _video_score(video, season=None):
    """How likely a video is the title's (or, with season, that season's) own trailer. Higher is better."""
    name = video.get('name') if isinstance(video.get('name'), str) else ''
    score = 0
    score += 40 if video.get('_season') else 0                 # listed under the episode's own season
    score += 20 if video.get('official') else 0
    score += 10 if video.get('type') == 'Trailer' else 0
    score += 8 if REAL_NAME.search(name) else 0
    score -= 30 if OFF_NAME.search(name) else 0
    named = SEASON_NAME.search(name)
    if season is not None and named:
        score += 12 if int(named.group(2)) == season else -6     # "Season 4 Trailer" for a season-4 episode, or another season's
    return score


def trailers(query, host):
    """Title-level YouTube trailers TMDB lists for one exact id, best first; None when there are none."""
    if not isinstance(query, dict) or query.get('media_type') not in ('movie', 'tvshow'):
        return None
    client, _ = _client(host)
    if client is None:
        return None
    kind, ids = query['media_type'], query.get('ids') or {}
    ident = _int(ids.get('tmdb'))
    if not ident and isinstance(ids.get('imdb'), str):
        found = _find(client, ids['imdb'], 'imdb_id').get('movie_results' if kind == 'movie' else 'tv_results') or []
        ident = _int(found[0].get('id')) if len(found) == 1 and isinstance(found[0], dict) else None
    if not ident or ident <= 0:
        return None
    language = client.language.split('-')[0] if getattr(client, 'language', None) else 'en'
    langs = '%s,en,null' % language
    season = query.get('season') if kind == 'tvshow' and type(query.get('season')) is int and 0 <= query['season'] <= 200 else None
    usable = lambda data: [v for v in (data or {}).get('results') or [] if isinstance(v, dict) and v.get('site') == 'YouTube'
                           and v.get('type') in VIDEO_TYPES and isinstance(v.get('key'), str) and VIDEO_KEY.fullmatch(v['key'])
                           and not NOT_TRAILER.search(v.get('name') if isinstance(v.get('name'), str) else '')]
    rows = []
    if season is not None:
        # An episode's season: that season's own trailers first (TMDB lists them per season), the show's after.
        rows = [dict(v, _season=True) for v in usable(client.get('/tv/%d/season/%d/videos' % (ident, season), include_video_language=langs))]
    listed = client.get('/%s/%d/videos' % ('movie' if kind == 'movie' else 'tv', ident), include_video_language=langs)
    if listed is not None and _int(listed.get('id')) not in (None, ident):
        raise ProviderError('TMDB answered about another title')   # another title's videos: a failure
    rows += usable(listed)
    seen, unique = set(), []
    for v in rows:
        if v['key'] not in seen:
            seen.add(v['key'])
            unique.append(v)
    unique.sort(key=lambda v: str(v.get('published_at') or ''), reverse=True)
    unique.sort(key=lambda v: -_video_score(v, season))  # stable: newest first among equals
    out = []
    for v in unique[:6]:
        lang = v.get('iso_639_1') if isinstance(v.get('iso_639_1'), str) and re.fullmatch(r'[a-z]{2}', v['iso_639_1']) else None
        out.append(dict(transport='youtube', video=v['key'], title=_text(v.get('name'), 160), language=lang, categories=[v['type']]))
    return dict(trailers=out) if out else None


# Groups (1.4, 2026-11-18): identified relationship facts, never a title's identity and never playable ------------------
# groups({"text"}) -> candidates of three DIFFERENT meanings, each TMDB's own entity, labelled as such:
#   collection  a film collection TMDB lists (/search/collection; members from /collection/{id})
#   company     a production company (/search/company): titles crediting it (discover with_companies). A production
#               credit is not ownership, distribution, a parent company's catalogue or a canon.
#   topic       a keyword (/search/keyword): titles TMDB tags with it (discover with_keywords). Tagging is incomplete
#               and is not a canon or a complete brand catalogue.
# One page of each search (three requests, inside the four-request budget), at most GROUP_CANDIDATES of each, in TMDB's
# order. A failed search of one kind leaves the others ("partial"). Nothing is merged: similarly named companies stay
# apart, subsidiaries are not inferred, and no group is named after another (e.g. a keyword is never "the MCU").
# group({"ref", "page", "section", "sort"}) -> one group's facts and ONE page of members per section ("movie", "tvshow");
# with "section", only that section's next page. sort "released": by release date (a sorting, not a viewing order);
# "popular" (default for companies and topics): TMDB's popularity. Members are titles by exact id (ref {kind, tmdb}); a
# movie and a show with the same number are different titles.
GROUP_CANDIDATES = 6
GROUP_KINDS = ('collection', 'company', 'topic')
MAX_PAGE = 500     # TMDB's discover limit
COUNTRY = re.compile(r'[A-Z]{2}')


def _candidate(kind, row):
    ident = _int(row.get('id')) if isinstance(row, dict) else None
    name = _text(row.get('name'), 120) if isinstance(row, dict) else None
    if not ident or ident <= 0 or not name:
        return None
    out = dict(ref=dict(kind=kind, tmdb=ident), title=name)
    image = _image(row.get('poster_path') or row.get('logo_path'), 'w342' if kind == 'collection' else 'w185')
    if image:
        out['image'] = image
    country = row.get('origin_country')
    if kind == 'company' and isinstance(country, str) and COUNTRY.fullmatch(country):
        out['country'] = country     # tells same-named companies apart
    return out


def _relevant(name, words):
    """TMDB's company and keyword searches are fuzzy ("marcel" for another word). A candidate is kept only when every word
    of the query begins a word of its name (accents folded; a query with no Latin letters or digits keeps everything).
    Words only: no name is special."""
    if not words:
        return True
    have = _norm(name).split()
    return all(any(w.startswith(q) for w in have) for q in words)


def groups(query, host):
    text = query.get('text') if isinstance(query, dict) else None
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100:
        return None
    words = _norm(text).split()
    client, _ = _client(host)
    if client is None:
        return None
    out, failed = [], 0
    for kind, path in (('collection', '/search/collection'), ('company', '/search/company'), ('topic', '/search/keyword')):
        try:
            data = client.get(path, query=text.strip(), page=1) or {}
        except (BudgetExceeded, host.BudgetExceeded, ProviderError, OSError, ValueError):
            failed += 1
            continue
        found = [c for c in (_candidate(kind, r) for r in (data.get('results') or [])) if c and _relevant(c['title'], words)][:GROUP_CANDIDATES]
        out.extend(found)
    if failed == 3:
        raise ProviderError('TMDB group search failed')
    return host.ok(dict(groups=out, partial=failed > 0), cache_seconds=3600)


def _members(rows, kind):
    out = []
    for entry in _titles(rows, kind, limit=20):
        out.append(entry)
    return out


def _page_of(data, kind):
    page, pages = _int((data or {}).get('page')) or 1, min(MAX_PAGE, _int((data or {}).get('total_pages')) or 1)
    return dict(id=kind, items=_members((data or {}).get('results'), kind), page=page, pages=pages,
                total=_int((data or {}).get('total_results')))


def group(request, host):
    if not isinstance(request, dict) or not isinstance(request.get('ref'), dict):
        return None
    kind, ident = request['ref'].get('kind'), request['ref'].get('tmdb')
    if kind not in GROUP_KINDS or type(ident) is not int or ident <= 0:
        return None
    page = request.get('page') if type(request.get('page')) is int and 1 <= request['page'] <= MAX_PAGE else 1
    section = request.get('section') if request.get('section') in ('movie', 'tvshow') else None
    sort = request.get('sort') if request.get('sort') in ('popular', 'released') else ('released' if kind == 'collection' else 'popular')
    client, _ = _client(host)
    if client is None:
        return None
    if kind == 'collection':
        data = client.get('/collection/%d' % ident)
        if not data:
            return None
        parts = [p for p in data.get('parts') or [] if isinstance(p, dict)]
        if sort == 'released':
            parts.sort(key=lambda p: p.get('release_date') or '9999')
        else:
            parts.sort(key=lambda p: -(p.get('popularity') if isinstance(p.get('popularity'), (int, float)) else 0))
        items = _titles(parts, 'movie', limit=60)
        return _clean(dict(kind=kind, ref=dict(kind=kind, tmdb=ident), title=_text(data.get('name'), 120), overview=_text(data.get('overview'), 2000),
                           image=_image(data.get('poster_path'), 'w342'), backdrop=_image(data.get('backdrop_path'), 'w1280'), sort=sort,
                           complete=True, sections=[dict(id='movie', items=items, page=1, pages=1, total=len(items))]))
    order = {'movie': 'popularity.desc' if sort == 'popular' else 'primary_release_date.asc',
             'tvshow': 'popularity.desc' if sort == 'popular' else 'first_air_date.asc'}
    flt = {'company': 'with_companies', 'topic': 'with_keywords'}[kind]
    facts = {}
    if section is None:
        about = client.get('/company/%d' % ident if kind == 'company' else '/keyword/%d' % ident)
        if not about:
            return None
        facts = dict(title=_text(about.get('name'), 120), overview=_text(about.get('description'), 2000), image=_image(about.get('logo_path'), 'w185'))
        if kind == 'company':
            country = about.get('origin_country')
            facts['country'] = country if isinstance(country, str) and COUNTRY.fullmatch(country) else None
            parent = about.get('parent_company')
            facts['parent'] = _text(parent.get('name'), 120) if isinstance(parent, dict) else None   # a stated fact, never merged
    sections, partial = [], False
    for media in ([section] if section else ['movie', 'tvshow']):
        try:
            data = client.get('/discover/%s' % ('movie' if media == 'movie' else 'tv'), **{flt: str(ident), 'page': page, 'sort_by': order[media],
                                                                                        'include_adult': 'false'})
        except (BudgetExceeded, host.BudgetExceeded, ProviderError, OSError, ValueError):
            partial = True
            continue
        sections.append(_page_of(data, media))
    if not sections:
        raise ProviderError('TMDB group members could not be read')
    return _clean(dict(kind=kind, ref=dict(kind=kind, tmdb=ident), sort=sort, complete=False, partial=partial or None,
                       sections=sections, **facts))


# Standing (1.6, 2026-11-22): how known a title is, for the order of Cinema's Search results. By exact id only, ONE
# request, cached a week: TMDB's own counts as it states them. Nothing here is shown as a score, and nothing is found by
# title.
IMDB_ID = re.compile(r'tt[0-9]{5,10}')


def standing(query, host):
    """{votes, popularity?, video?, released?, edition?} for {media_type: movie | tvshow, ids: {tmdb | imdb}}: /movie/{id} or
    /tv/{id} by TMDB id, else /find by IMDb id (exactly one result of that kind). votes: how many ratings TMDB holds;
    popularity: TMDB's popularity figure; video (films): TMDB lists the release as a video (a compilation, a concert, a
    music video); released: its first release or air date; edition: what tells it apart from same-named works (_edition).
    A missing title answers no_record (kept a day)."""
    client, region = _client(host)
    kind = query.get('media_type') if isinstance(query, dict) else None
    if client is None or kind not in ('movie', 'tvshow'):
        return None
    ids = {str(k).lower(): str(v) for k, v in (query.get('ids') or {}).items()}
    ident, data = _int(ids.get('tmdb')), None
    if ident and ident > 0:
        data = client.get('/%s/%d' % ('movie' if kind == 'movie' else 'tv', ident))
        if data is not None:
            _same(data, ident)       # another title's (or an empty) record: a failure, never its counts
    elif IMDB_ID.fullmatch(ids.get('imdb', '')):
        found = _find(client, ids['imdb'], 'imdb_id').get('movie_results' if kind == 'movie' else 'tv_results') or []
        data = found[0] if len(found) == 1 else None
    if not isinstance(data, dict) or not data:
        return host.none('no_record', cache_seconds=86400)
    votes, popularity = data.get('vote_count'), data.get('popularity')
    out = dict(votes=votes if type(votes) is int and votes >= 0 else 0)
    if isinstance(popularity, (int, float)) and not isinstance(popularity, bool) and popularity >= 0:
        out['popularity'] = round(float(popularity), 3)
    if kind == 'movie' and data.get('video') is True:
        out['video'] = True
    released = _date(data.get('release_date' if kind == 'movie' else 'first_air_date'))
    if released:
        out['released'] = released
    edition = _edition(data, kind, region)      # the same record: no request added
    if edition:
        out['edition'] = edition
    return host.ok(out, cache_seconds=7 * 86400)


# Catalogue reads (2.2.0, 2026-12-13): what a source chip may ask through Cinema (cinema.metadata-catalog/1), so the viewer
# connects TMDB once, here. Six fixed reads; every path below is built from a checked number or one of these lists, never
# from a caller's text (which is only ever the "query" parameter). The key stays here; a picture is answered as TMDB's file name.
LISTS = {('trending', 'movie'): '/trending/movie/week', ('trending', 'tvshow'): '/trending/tv/week',
         ('popular', 'movie'): '/movie/popular', ('popular', 'tvshow'): '/tv/popular',
         ('top_rated', 'movie'): '/movie/top_rated', ('top_rated', 'tvshow'): '/tv/top_rated',
         ('current', 'movie'): '/movie/now_playing', ('current', 'tvshow'): '/tv/on_the_air'}
# Genres TMDB lists under the same id for films and for shows.
GENRES = dict(animation=16, comedy=35, crime=80, documentary=99, drama=18, family=10751, mystery=9648, western=37)
PICTURE = re.compile(r'/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png|webp)')


class KeyRefused(Exception):
    """TMDB answered 401 or 403: the key set here is not accepted (refused/not_connected)."""
    code = 'not_connected'


class Unreachable(Exception):
    code = 'network'


def _catalog(host, path, language, **params):
    """One catalogue request's answer, or None when TMDB has no such record."""
    client, _ = _client(host)
    if client is None:
        raise KeyRefused()
    try:
        return client.get(path, language=language, **params)
    except ProviderError as exc:
        if exc.status in (401, 403):
            raise KeyRefused()
        if type(exc.status) is int and exc.status >= 500:
            raise Unreachable()
        raise


def _whole(value, low=1, high=2 ** 31 - 1):
    return value if type(value) is int and low <= value <= high else None


def _rows(value):
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _picture(value):
    return value if isinstance(value, str) and PICTURE.fullmatch(value) else None


def _listed(raw, kind):
    """One film or show as TMDB lists it, or None without an id or a name, or when TMDB marks it adult."""
    movie = kind == 'movie'
    ident, name, original = _whole(raw.get('id')), _text(raw.get('title' if movie else 'name'), 200), _text(raw.get('original_title' if movie else 'original_name'), 200)
    if ident is None or not (name or original) or raw.get('adult') is True:
        return None
    score, votes = raw.get('vote_average'), _whole(raw.get('vote_count'))
    return _clean(dict(media_type=kind, tmdb=ident, title=name or original, original_title=original,
                       date=_date(raw.get('release_date' if movie else 'first_air_date')), overview=_text(raw.get('overview'), 2000),
                       poster=_picture(raw.get('poster_path')), backdrop=_picture(raw.get('backdrop_path')), votes=votes,
                       score=round(float(score), 2) if votes and isinstance(score, (int, float)) and not isinstance(score, bool) and 0 < score <= 10 else None))


def _catalog_page(data, page, rows):
    if data is None or not isinstance(data.get('results'), list):
        raise ProviderError('TMDB answered no list')
    out, pages = dict(titles=[t for t in rows if t]), _whole(data.get('total_pages'), 0) or 0
    if page < min(pages, MAX_PAGE):
        out['next'] = page + 1
    return out


def catalog_search(query, host):
    data = _catalog(host, '/search/multi', query['language'], query=query['text'], page=query['page'], include_adult='false')
    kinds = dict(movie='movie', tv='tvshow')              # a person is no title
    return _catalog_page(data, query['page'], [_listed(r, kinds[r['media_type']]) for r in _rows((data or {}).get('results')) if r.get('media_type') in ('movie', 'tv')])


def catalog_list(query, host):
    kind, genre = query['media_type'], GENRES.get(query['list'])
    if genre:
        data = _catalog(host, '/discover/' + ('movie' if kind == 'movie' else 'tv'), query['language'], page=query['page'], with_genres=genre,
                        sort_by='popularity.desc', include_adult='false')
    else:
        data = _catalog(host, LISTS[query['list'], kind], query['language'], page=query['page'])
    return _catalog_page(data, query['page'], [_listed(r, kind) for r in _rows((data or {}).get('results'))])


def catalog_find(query, host):
    data = _catalog(host, '/find/' + query['id'], query['language'], external_source='imdb_id' if query['id'].startswith('tt') else 'tvdb_id') or {}
    return dict(titles=[t for t in [_listed(r, kind) for kind, key in (('movie', 'movie_results'), ('tvshow', 'tv_results')) for r in _rows(data.get(key))] if t])


def catalog_collection(query, host):
    data = _catalog(host, '/collection/%d' % query['tmdb'], query['language'])
    if data is None:
        return host.none('no_record', cache_seconds=900)
    return dict(titles=[t for t in [_listed(r, 'movie') for r in _rows(_same(data, query['tmdb']).get('parts'))] if t])


def _spot(raw):
    raw = raw if isinstance(raw, dict) else {}
    season, number = _whole(raw.get('season_number'), 0, 1000), _whole(raw.get('episode_number'), 0, 100000)
    return dict(season=season, number=number) if season is not None and number is not None else None


def _named(raw, limit):
    return [n for n in (_text(r.get('name'), 80) for r in _rows(raw)) if n][:limit]


def catalog_title(query, host):
    ident, movie = query['tmdb'], query['media_type'] == 'movie'
    data = _catalog(host, '/movie/%d' % ident, query['language']) if movie \
        else _catalog(host, '/tv/%d' % ident, query['language'], append_to_response='external_ids')
    if data is None:
        return host.none('no_record', cache_seconds=900)
    listed = _listed(data, query['media_type'])
    if data.get('adult') is True:
        return host.none('no_record', cache_seconds=900)
    if listed is None or listed['tmdb'] != ident:
        raise ProviderError('TMDB answered about another title')
    external = data if movie else data.get('external_ids') if isinstance(data.get('external_ids'), dict) else {}
    out = dict(title=listed, imdb=external.get('imdb_id') if IMDB_ID.fullmatch(str(external.get('imdb_id') or '')) else None,
               status=_text(data.get('status'), 40), genres=_named(data.get('genres'), 8), animation=any(g.get('id') == GENRES['animation'] for g in _rows(data.get('genres'))),
               original_language=data.get('original_language') if re.fullmatch(r'[a-z]{2,3}', str(data.get('original_language') or '')) else None,
               countries=[c for c in data.get('origin_country') or [] if isinstance(c, str) and re.fullmatch(r'[A-Z]{2}', c)][:20] or None)
    if movie:
        collection = data.get('belongs_to_collection') if isinstance(data.get('belongs_to_collection'), dict) else {}
        out.update(runtime=_whole(data.get('runtime'), 1, 1440), studios=_named(data.get('production_companies'), 3), collection=_whole(collection.get('id')))
        return _clean(out)
    runtimes = data.get('episode_run_time') if isinstance(data.get('episode_run_time'), list) else []
    out.update(tvdb=_whole(external.get('tvdb_id')), runtime=_whole(runtimes[0], 1, 1440) if runtimes else None, studios=_named(data.get('networks'), 3),
               last_episode=_spot(data.get('last_episode_to_air')), next_episode=_spot(data.get('next_episode_to_air')),
               seasons=[_clean(dict(number=s['season_number'], tmdb=s['id'], name=_text(s.get('name'), 120), episodes=_whole(s.get('episode_count'), 1, 100000),
                                    date=_date(s.get('air_date')), overview=_text(s.get('overview'), 2000), poster=_picture(s.get('poster_path'))))
                        for s in _rows(data.get('seasons')) if _whole(s.get('season_number'), 0, 1000) is not None and _whole(s.get('id')) is not None])
    return _clean(out)


def catalog_season(query, host):
    number = query['season']
    data = _catalog(host, '/tv/%d/season/%d' % (query['tmdb'], number), query['language'])
    if data is None:
        return host.none('no_record', cache_seconds=900)
    if data.get('season_number') != number or not isinstance(data.get('episodes'), list):
        raise ProviderError('TMDB answered about another season')
    return dict(episodes=[_clean(dict(number=e['episode_number'], tmdb=e['id'], name=_text(e.get('name'), 200), date=_date(e.get('air_date')),
                                      overview=_text(e.get('overview'), 600), still=_picture(e.get('still_path')), runtime=_whole(e.get('runtime'), 1, 1440)))
                          for e in _rows(data['episodes']) if _whole(e.get('episode_number'), 0, 100000) is not None and _whole(e.get('id')) is not None
                          and e.get('season_number') in (None, number)])


def details(identity, host):
    """A title's facts (api 1's lookup): a movie, a show or an episode, by its ids as the module header says."""
    client, region = _client(host)
    if client is None:
        return None
    ids = {str(k).lower(): str(v) for k, v in (identity.get('ids') or {}).items()}
    kind = identity.get('media_type')
    if kind == 'movie':
        return movie(client, identity, ids, region)
    if kind == 'tvshow':
        return tvshow(client, identity, ids, region)
    if kind == 'episode':
        return episode(client, identity, ids, region)
    return None
