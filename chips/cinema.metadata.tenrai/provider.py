"""Tenrai (MyAnimeList data): a Cinema metadata plugin (api 2: cinema.metadata 1, operations details and trailers,
"ids": ["mal"]).

What it does: for a title that STATES a MyAnimeList anime id, it asks Tenrai's public API (https://api.tenrai.org/v1,
beta; no account or key) for that exact entry and answers attributed facts, a cover and YouTube trailer ids. Nothing
else: no title search, no AniList or TMDB mapping, no user data, no writes.

    details(identity, host)   -> facts | host.none(no_record, cache_seconds=N) | None
    trailers(query, host)     -> {"trailers": [...]} | host.none(...) | None

Rules (research/TENRAI-ENRICHMENT-PLAN-2026-11-15.md, revision 6a9a6ad):
- Exact identity: ids.mal only, a positive integer; the answer is used only when data.mal_id equals it. A MyAnimeList
  entry is ONE installment (a season, film or special), so the facts describe that entry, never a whole series, and
  never an episode. Episode counts, relations and numbering stay the video provider's.
- Requests: GET /anime/{id}/full; GET /anime/{id}/videos only for trailers, when /full lists no usable trailer.
  Fixed origin: every request asks the host's fetch for same_origin=True.
- Pace (the manifest's "pace", kept by the host for every call of this chip): at most 3 requests a second and 90 a
  minute (Tenrai publishes 4 and 120 per IP). A request that cannot start within its call's time fails at once. A 429
  pauses every call of this chip for its Retry-After (else the host's backoff) without a request; the failure carries
  retry_after for the registry.
- Cache (host.cache, this activation's, bounded by the manifest's "cache": 256 entries, 4 MiB): normalized answers,
  keyed by endpoint and id, fresh for 24 h from retrieval, a "no record" (404) for 6 h. A 200 that is not the
  documented envelope (JSON null, no data object, no integer mal_id) or is about a different id is a transient
  failure, never cached. Every
  answer carries cache_seconds = what is left of that lifetime, so the registry's copy expires at the same moment.
- Attribution and provenance: the registry names the plugin as the source; each answer carries retrieved_at (the
  UTC date Cinema retrieved it: not a claim about how current MyAnimeList's data is) and the score's own source.
  Tenrai's terms appreciate attribution; it is kept regardless. Artwork and text remain their owners'.
- Pictures: only https://cdn.myanimelist.net/ covers are passed on (the core caches them; the page gets a handle).
- Trailers: an 11-character YouTube id only (Cinema builds its own official embed; the API's URLs are ignored).
  embeddable false: excluded; null: unknown, offered. A region restriction is judged only against the configured
  region (setting "region"); without one, or when the restriction cannot be read, availability is unknown and the
  official player decides. Cinema never geolocates.
"""
import re
import time

BASE = 'https://api.tenrai.org/v1'
SOURCE = 'MyAnimeList'                 # the score's own source (Tenrai serves MyAnimeList's figures)
LIFETIME = 24 * 3600
NO_RECORD = 6 * 3600
MAL = re.compile(r'[1-9][0-9]{0,9}')
YOUTUBE = re.compile(r'[A-Za-z0-9_-]{11}')
REGION = re.compile(r'[A-Z]{2}')
ART = re.compile(r'https://cdn\.myanimelist\.net/[A-Za-z0-9/_.%-]{1,300}')
BOILERPLATE = re.compile(r'\s*\[(Written by MAL Rewrite|Source:[^\]]{0,80})\]\s*$', re.I)

wall = time.time                       # the retrieval date's clock (a test may model it)


class ProviderError(Exception):
    pass


class Malformed(ProviderError):
    """A 200 whose JSON is not the documented envelope (null, a list, no data object, no integer mal_id). It is a
    transient failure (the registry keeps it briefly and asks again), NEVER a "no record": nothing says the entry is
    absent."""


_ABSENT = object()   # a 404: Tenrai states there is no such entry


# Requests ---------------------------------------------------------------------------------------------------------
def _get(host, path):
    """The JSON body of one GET to the fixed origin, or _ABSENT for 404; raises on anything transient (a JSON null
    included: it is not a statement of absence). The host paces it and owns a 429's pause."""
    try:
        body = host.fetch(BASE + path, None, {'Accept': 'application/json'}, same_origin=True)
    except Exception as exc:
        code = getattr(exc, 'code', None)
        if code == 404:
            return _ABSENT
        if isinstance(code, int):
            raise ProviderError('Tenrai answered %s' % code)   # the status only: never the URL or the body
        raise                                                  # the host's own (rate_limited, withdrawn, timed_out)
    if body is None:
        raise Malformed('Tenrai answered an empty document')
    return body


# Cache ------------------------------------------------------------------------------------------------------------
def _entry(host, endpoint, mal, normalize):
    """(value or None for "no record", retrieved date, seconds left)."""
    key = '%s:%s' % (endpoint, mal)
    held = host.cache.held(key)
    if held is not None:
        kept, left = held
        return kept['value'], kept['date'], max(1, int(left))
    body = _get(host, '/anime/%s/%s' % (mal, endpoint))
    # normalize raises for a body that is not the envelope or is about another entry (a different mal_id): a failure,
    # nothing is cached. Only a 404 is a stated "no record".
    value = normalize(body, mal) if body is not _ABSENT else None
    date = time.strftime('%Y-%m-%d', time.gmtime(wall()))
    lifetime = NO_RECORD if value is None else LIFETIME
    host.cache.put(key, dict(value=value, date=date), lifetime)
    return value, date, lifetime


# Normalizing (the documented and observed shape: research/tenrai-2026-11-15/live-check-observed.json) ---------------
def _text(value, limit):
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    return value[:limit] or None


def _names(rows, limit):
    out = []
    for row in rows if isinstance(rows, list) else []:
        name = _text(row.get('name'), 60) if isinstance(row, dict) else None
        if name and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def _date(prop):
    """YYYY-MM-DD only when the year, month and day are all stated; a partial date stays unknown."""
    if not isinstance(prop, dict):
        return None
    y, m, d = prop.get('year'), prop.get('month'), prop.get('day')
    if all(type(v) is int for v in (y, m, d)) and 1900 < y < 2200 and 1 <= m <= 12 and 1 <= d <= 31:
        return '%04d-%02d-%02d' % (y, m, d)
    return None


def _candidate(raw, title, category):
    """One trailer candidate from the API's trailer object: {video, title, category, embeddable, restriction}."""
    if not isinstance(raw, dict) or not isinstance(raw.get('youtube_id'), str) or not YOUTUBE.fullmatch(raw['youtube_id']):
        return None
    embeddable = raw.get('embeddable') if isinstance(raw.get('embeddable'), bool) else None
    return dict(video=raw['youtube_id'], title=_text(title, 120), category=category, embeddable=embeddable,
                restriction=raw.get('region_restriction') if isinstance(raw.get('region_restriction'), dict) else
                ('unknown' if raw.get('region_restriction') is not None else None))


def full(body, mal):
    """The normalized /full answer; raises ProviderError when it is ANOTHER entry (an integer mal_id that differs) and
    Malformed when the body is not the envelope at all: both failures, never cached."""
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, dict) or type(data.get('mal_id')) is not int:
        raise Malformed('Tenrai answered an unexpected document')
    if data['mal_id'] != int(mal):
        raise ProviderError('Tenrai answered about another entry')   # a failure (never cached), never "no record"
    info = {}
    synopsis = data.get('synopsis')
    if isinstance(synopsis, str) and synopsis.strip():
        info['overview'] = BOILERPLATE.sub('', synopsis.strip())[:2000].strip() or None
    names = []
    for value in [data.get('title_english'), data.get('title'), data.get('title_japanese')] + \
            (data.get('title_synonyms') if isinstance(data.get('title_synonyms'), list) else []):
        text = _text(value, 120)
        if text and text not in names:
            names.append(text)
    if names:
        info['aliases'] = names[:8]
    images = data.get('images') if isinstance(data.get('images'), dict) else {}
    for kind in ('webp', 'jpg'):
        url = (images.get(kind) or {}).get('large_image_url') if isinstance(images.get(kind), dict) else None
        if isinstance(url, str) and ART.fullmatch(url):
            info['poster'] = url
            break
    genres = _names(data.get('genres'), 8)
    genres += [n for n in _names(data.get('themes'), 8) if n not in genres]
    if genres:
        info['genres'] = genres[:8]
    studios = _names(data.get('studios'), 3)
    if studios:
        info['studio'] = studios
    for key, limit in (('rating', 160), ('status', 40)):
        text = _text(data.get(key), limit)
        if text:
            info['rated' if key == 'rating' else 'status'] = text
    premiered = _date(((data.get('aired') or {}).get('prop') or {}).get('from') if isinstance(data.get('aired'), dict) else None)
    if premiered:
        info['premiered'] = premiered
    score = data.get('score')
    if isinstance(score, (int, float)) and not isinstance(score, bool) and 0 < score <= 10:
        info['score'] = dict(value=float(score), source=SOURCE)
        if type(data.get('scored_by')) is int and data['scored_by'] > 0:
            info['score']['votes'] = data['scored_by']
    info = {k: v for k, v in info.items() if v}
    trailer = _candidate(data.get('trailer'), 'Trailer', 'Trailer')
    return dict(info=info, trailers=[trailer] if trailer else [])


def videos(body, mal):
    """The normalized /videos answer: promotional videos' trailer candidates (episodes and music videos ignored)."""
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise Malformed('Tenrai answered an unexpected document')
    out = []
    for promo in (data.get('promo') if isinstance(data.get('promo'), list) else [])[:16]:
        if isinstance(promo, dict):
            found = _candidate(promo.get('trailer'), promo.get('title'), 'Promo')
            if found and all(found['video'] != c['video'] for c in out):
                out.append(found)
    return dict(trailers=out)


# The operations ---------------------------------------------------------------------------------------------------
def _mal(identity):
    # The installment kinds (2026-11-16): a film, a series' season or cour, and a SPECIAL/OVA entry ("special": its own
    # installment with its own MyAnimeList id, never an episode of another one). An episode is never answered: a
    # MyAnimeList entry describes its installment, not an episode.
    if not isinstance(identity, dict) or identity.get('media_type') not in ('movie', 'tvshow', 'special'):
        return None
    value = (identity.get('ids') or {}).get('mal')
    value = str(value) if type(value) is int else value
    return value if isinstance(value, str) and MAL.fullmatch(value) else None


def details(identity, host):
    mal = _mal(identity)
    if mal is None:
        return None
    value, date, left = _entry(host, 'full', mal, full)
    if value is None or not value['info']:
        return host.none('no_record', cache_seconds=left)
    return host.ok(dict(value['info'], retrieved_at=date), cache_seconds=left)


def usable(candidate, region):
    """True when a candidate may be offered: never when not embeddable; a region restriction only with a region."""
    if candidate['embeddable'] is False:
        return False
    restriction = candidate['restriction']
    if not region or not isinstance(restriction, dict):
        return True   # no configured region, or nothing readable: unknown, the official player decides
    allowed, blocked = restriction.get('allowed'), restriction.get('blocked')
    if isinstance(allowed, list) and all(isinstance(c, str) for c in allowed):
        return region in allowed
    if isinstance(blocked, list) and all(isinstance(c, str) for c in blocked):
        return region not in blocked
    return True


def trailers(query, host):
    settings = host.settings
    if settings.get('trailers') == 'off':
        return None
    mal = _mal(query)
    if mal is None:
        return None
    region = settings.get('region') or ''
    region = region.strip().upper() if isinstance(region, str) and REGION.fullmatch(region.strip().upper()) else ''
    value, date, left = _entry(host, 'full', mal, full)
    if value is None:
        return host.none('no_record', cache_seconds=left)
    listed = [c for c in value['trailers'] if usable(c, region)]
    if not listed:   # only now, on demand: the entry's promotional videos
        more, _, more_left = _entry(host, 'videos', mal, videos)
        left = min(left, more_left)
        if more is not None:
            listed = [c for c in more['trailers'] if usable(c, region)]
    if not listed:
        return host.none('no_record', cache_seconds=left)
    return host.ok(dict(trailers=[dict(transport='youtube', video=c['video'], title=c['title'], categories=[c['category']])
                                  for c in listed[:8]], retrieved_at=date), cache_seconds=left)
