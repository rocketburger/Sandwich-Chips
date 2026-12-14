"""Trakt's lists as cinema.accounts.provider watchlist.read pages. Read-only.

Identity. An entry's media id is the TMDB id TRAKT states for it: `tmdb_movie` for films, `tmdb_tv` for shows, the ids
the Movies & TV extension looks up. An entry Trakt gives no TMDB id is left out: it is never matched by name.

Progress. Trakt counts watched episodes over the WHOLE show, while Cinema's episodes are numbered per season. So a show's
`progress` is that count, and its total and aired count are left out: stating them would make Cinema offer "episode 14"
of a season that has ten. What comes next is Trakt's own answer instead: the season and number it states
(progress.next_episode), with the TMDB id it gives that episode. One it does not state is left unsaid, never counted."""
import threading
import time
from collections import OrderedDict

PER_PAGE, MAX_PAGES = 50, 20             # the contract's page and depth
MAX_ID = 2 ** 31 - 1
WHOLE_TTL = 300.0                        # the watched films come as one set: kept this long, in memory
KINDS = OrderedDict((('tv', dict(key='show', namespace='tmdb_tv', label='Trakt shows')), ('movie', dict(key='movie', namespace='tmdb_movie', label='Trakt films'))))
PROGRESS = [('sort_by', 'watched'), ('sort_how', 'desc')]
# (media type, list status) -> (path, its own parameters, whether Trakt pages it). A status with no entry here has no
# equivalent at Trakt, and is answered as an empty list.
READS = {
    ('tv', 'planning'): ('sync/watchlist/shows/rank/asc', [], True),
    ('tv', 'current'): ('sync/progress/watched', PROGRESS + [('hide_completed', 'true')], True),
    ('tv', 'completed'): ('sync/progress/watched', PROGRESS + [('hide_not_completed', 'true')], True),
    ('tv', 'repeating'): ('sync/progress/watched', PROGRESS + [('only_rewatching', 'true')], True),
    ('tv', 'dropped'): ('users/hidden/dropped', [], True),
    ('movie', 'planning'): ('sync/watchlist/movies/rank/asc', [], True),
    ('movie', 'current'): ('sync/playback/movies', [], True),
    ('movie', 'completed'): ('sync/watched/movies', [], False),
}


def _int(value, low, high):
    return value if type(value) is int and low <= value <= high else None


def next_episode(progress):
    """The next episode Trakt states for a show, as the accounts contract carries it, or None."""
    raw = progress.get('next_episode')
    season, number = (_int(raw.get('season'), 0, 1000), _int(raw.get('number'), 1, 100000)) if isinstance(raw, dict) else (None, None)
    if season is None or number is None:
        return None
    ident = _int(raw['ids'].get('tmdb'), 1, MAX_ID) if isinstance(raw.get('ids'), dict) else None
    return dict(season=season, number=number, ids={'tmdb_episode': str(ident)} if ident else {})


def entry(raw, kind, status):
    """One Trakt row as a list entry, or None when it names no title with a TMDB id."""
    media = raw.get(KINDS[kind]['key']) if isinstance(raw, dict) else None
    ids = media.get('ids') if isinstance(media, dict) and isinstance(media.get('ids'), dict) else {}
    ident = _int(ids.get('tmdb'), 1, MAX_ID)
    if ident is None:
        return None
    title = media.get('title')
    title = ' '.join(''.join(c if c.isprintable() else ' ' for c in title).split())[:200] if isinstance(title, str) else ''
    out = dict(media_id=ident, media_type=kind, status=status, progress=0, title=title or None, total=None, format=kind, year=_int(media.get('year'), 1901, 2199))
    if kind == 'movie':
        out.update(progress=1 if status == 'completed' else 0, total=1)
    elif isinstance(raw.get('progress'), dict):
        out['progress'] = _int(raw['progress'].get('completed'), 0, 100000) or 0
        following = next_episode(raw['progress'])
        if following:
            out['next_episode'] = following
    return out


def entries(rows, kind, status):
    out, seen = [], set()
    for raw in rows:
        found = entry(raw, kind, status)
        if found and found['media_id'] not in seen:
            seen.add(found['media_id'])
            out.append(found)
    return out


class Lists(object):
    def __init__(self, connection_, clock=time.monotonic):
        self.connection, self.clock = connection_, clock
        self.lock, self.whole = threading.Lock(), None       # (connection version, until, entries)

    def clear(self):
        with self.lock:
            self.whole = None

    def page(self, kind, status, page, cancelled=None):
        """{entries, has_next, truncated}. Raises connection.Refused."""
        if (kind, status) not in READS:
            self.connection.read('sync/last_activities', cancelled=cancelled)        # an empty list only from a working account
            return dict(entries=[], has_next=False, truncated=False)
        path, params, paged = READS[kind, status]
        if paged:
            rows, pages = self.connection.read(path, params + [('page', page), ('limit', PER_PAGE)], cancelled)
            if not isinstance(rows, list) or len(rows) > PER_PAGE:
                raise connection.Refused('bad_response')
            more = page < pages if pages is not None else len(rows) == PER_PAGE
            found = entries(rows, kind, status)
        else:
            everything = self._everything(path, kind, status, cancelled)
            start = (page - 1) * PER_PAGE
            found, more = everything[start:start + PER_PAGE], start + PER_PAGE < len(everything)
        return dict(entries=found, has_next=more and page < MAX_PAGES, truncated=more and page >= MAX_PAGES)

    def _everything(self, path, kind, status, cancelled):
        version = self.connection.version
        with self.lock:
            held = self.whole
        if held is not None and held[0] == version and self.clock() < held[1]:
            self.connection.admit(cancelled)
            return held[2]
        rows, _ = self.connection.read(path, [], cancelled)
        if not isinstance(rows, list):
            raise connection.Refused('bad_response')
        rows = sorted((r for r in rows if isinstance(r, dict)), key=lambda r: r['last_watched_at'] if isinstance(r.get('last_watched_at'), str) else '', reverse=True)
        found = entries(rows, kind, status)
        with self.lock:
            self.whole = (version, self.clock() + WHOLE_TTL, found)
        return found
