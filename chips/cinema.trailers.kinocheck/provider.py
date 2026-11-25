"""KinoCheck trailer provider: a Cinema metadata chip of api 2 implementing the "title_trailers" operation of
cinema.metadata 1 (2.0.0, 2026-11-24: migrated from api 1; same requests, rules and answers).

API (https://api.kinocheck.com/, read 2026-11-12):
    GET https://api.kinocheck.com/movies?tmdb_id=<id> | imdb_id=<tt...>  [&language=en|de]
    GET https://api.kinocheck.com/shows?tmdb_id=<id>  | imdb_id=<tt...>  [&language=en|de]
        Exactly one id per request. /shows has no season or episode filter: a show's trailer is the show's.
    200: {id, tmdb_id, imdb_id, title, language, trailer: video | null, videos: [video], ...}
         video: {youtube_video_id, title, language, categories: [..], thumbnail, url, ...}
         An unknown id answers {error, message, ...} (no match).
    The documented video resource names a YouTube id; it documents no direct MP4/HLS URL. Its web `url` is a
    KinoCheck page, not media: never returned, followed or scraped.
    Free client limit documented as 1000 requests per day; an optional X-Api-Key (and X-Api-Host) raises it.

Returned: {trailers: [{transport: "youtube", video, title, language, categories}]}, KinoCheck's own selected
trailer first (when it is in the requested language), then other Trailer-category videos in that language.
None when there is none. Raises on transient trouble (rate limit, network, server error): Cinema's registry
remembers a failure briefly and retries later. TLS is verified (Cinema's fetch); the key is a header, never in a
URL; errors carry no key.

api 2: title_trailers(query, host) reads through host.fetch, the host's paced gate (the manifest's "pace": the free
limit is per day, so requests are spaced well apart). A 429 or 503 is the host's pause for every caller of this chip,
its Retry-After in full (or 5 s doubled, at most 300 s), kept when the chip is turned off and on; this replaces api 1's
own module-level back-off. The key is a sealed secret the host unseals into host.settings. read() is the same logic over
any fetch (the core's recorded-response test stages call it).
"""
import re

BASE = 'https://api.kinocheck.com'
LANGUAGES = ('en', 'de')
VIDEO = re.compile(r'[A-Za-z0-9_-]{11}')
IMDB = re.compile(r'tt[0-9]{5,10}')
TMDB = re.compile(r'[1-9][0-9]{0,9}')
MAX_TRAILERS = 4


class ProviderError(Exception):
    pass


def request(identity):
    """(path, params) for an identity, or None when it cannot be asked exactly (no title guesses, no episodes)."""
    kind = identity.get('media_type')
    path = {'movie': '/movies', 'tvshow': '/shows'}.get(kind)
    if path is None:
        return None
    ids = {str(k).lower(): str(v) for k, v in (identity.get('ids') or {}).items()}
    if TMDB.fullmatch(ids.get('tmdb', '')):
        return path, {'tmdb_id': ids['tmdb']}
    if IMDB.fullmatch(ids.get('imdb', '')):
        return path, {'imdb_id': ids['imdb']}
    return None


def _video(raw, language):
    if not isinstance(raw, dict) or not isinstance(raw.get('youtube_video_id'), str) or not VIDEO.fullmatch(raw['youtube_video_id']):
        return None
    lang = raw.get('language') if isinstance(raw.get('language'), str) else None
    if lang and lang.lower()[:2] != language:
        return None
    categories = [c for c in raw.get('categories') or [] if isinstance(c, str)][:4] if isinstance(raw.get('categories'), list) else []
    title = raw.get('title') if isinstance(raw.get('title'), str) else None
    video = dict(transport='youtube', video=raw['youtube_video_id'], title=(title or '').strip()[:160] or None,
                 categories=categories)
    if lang:
        video['language'] = lang.lower()[:2]  # only a language the service states (none is never filled in)
    return video


def trailer_list(body, language):
    """The trailer list for one answer: the selected trailer, then Trailer-category videos, in that language."""
    if not isinstance(body, dict) or body.get('error'):
        return []
    out, seen = [], set()
    first = _video(body.get('trailer'), language)
    videos = body.get('videos') if isinstance(body.get('videos'), list) else []
    candidates = ([first] if first else []) + [v for v in (_video(x, language) for x in videos) if v and 'Trailer' in v['categories']]
    for video in candidates:
        if video['video'] not in seen:
            seen.add(video['video'])
            out.append(video)
        if len(out) >= MAX_TRAILERS:
            break
    return out


def read(identity, settings, fetch):
    """The trailers of one movie or show (by exact TMDB or IMDb id), or None."""
    asked = request(identity)
    if asked is None:
        return None
    path, params = asked
    language = (settings.get('language') or 'en').strip().lower()
    language = language if language in LANGUAGES else 'en'
    params = dict(params, language=language)
    headers = {}
    key = (settings.get('api_key') or '').strip()
    if key:
        headers['X-Api-Key'] = key
        host = (settings.get('api_host') or '').strip()
        if host and re.fullmatch(r'[A-Za-z0-9.-]{1,120}', host):
            headers['X-Api-Host'] = host
    try:
        body = fetch(BASE + path, params, headers)
    except Exception as exc:
        code = getattr(exc, 'code', None)
        if code == 404:
            return None
        if type(code) is int:
            raise ProviderError('KinoCheck answered %s' % code)  # an HTTP status only, never the URL or key
        raise  # the host's own answers (rate_limited with its retry_after, withdrawn, timed_out) and network trouble
    if not isinstance(body, dict):
        raise ProviderError('KinoCheck answered an unreadable body')
    if body.get('error'):
        return None  # documented: an unknown id (no match)
    asked_key, asked_id = next(iter(asked[1].items()))
    if str(body.get(asked_key)) != asked_id:
        raise ProviderError('KinoCheck answered another title')  # the asked id must be echoed
    found = trailer_list(body, language)
    return dict(trailers=found) if found else None


def title_trailers(query, host):
    """cinema.metadata 1 "title_trailers" (api 2)."""
    return read(query, host.settings, host.fetch)
