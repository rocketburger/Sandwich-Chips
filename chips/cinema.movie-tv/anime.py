"""Anime among TMDB's films and shows (0.6.0): whether a title is anime, and which entry and episode of an anime catalogue it is,
so what the viewer finishes goes to the tracker they set for it (Settings, "Anime opened here"). Pure apart from one read.

The entries come from core's cinema.media-entries/1: an explicit mapping by exact id (an identity extension's). A title is anime
when that mapping lists it (0.7.0: also a film by its IMDb id, a show by its TVDB id), or TMDB states it is animation in Japanese
or from Japan alone. A show of which it lists only specials is not anime for that: those specials are (0.7.0). While the mapping
cannot be read, animation in a language anime catalogues list (or in none stated) is held as anime too, so it is never told to a
film and show tracker by mistake.

Which entry an episode is, is said only when every row of the season states its numbers and exactly one entry covers it.
Nothing is matched by title, and no number is worked out where one is missing: such an episode has no entry here."""
CONTRACT = ('cinema.media-entries', 1, 'cinema-media-entries')
UNREAD = ('ja', 'zh', 'ko', 'cn', None)
SCOPE = 'anime'


class Entries(object):
    def __init__(self, service=lambda: None):
        """service(): core's service now, or None (no such service)."""
        self.service = service

    def read(self, record):
        """(the rows of one film or show, whether the mapping lists it); None when that is not known now."""
        film = record['kind'] == 'movie'
        query = dict(media_type='movie' if film else 'tvshow', tmdb=record['id'])
        other = 'imdb' if film else 'tvdb'
        if record.get(other):
            query[other] = record[other]
        try:
            service = self.service()
            answer = service.entries(query) if service is not None else {}
        except Exception:                        # the service went while it was asked
            return None
        if answer.get('state') == 'ok':
            rows = [r for r in answer['value']['entries'] if r.get('ids')]
            return rows, answer['value'].get('listed') is True or any(r.get('season') != 0 for r in rows)
        return ([], False) if answer.get('state') == 'none' and answer.get('code') == 'no_record' else None

    def of(self, record):
        """(rows, whole) when some of this title is anime (whole: all of it is; else only the specials the rows name), else None."""
        found = self.read(record)
        rows, listed = found or ([], False)
        japanese = record.get('animation') and (record.get('spoken') == 'ja' or record.get('origin') == ['JP'])
        unread = found is None and record.get('animation') and record.get('spoken') in UNREAD
        whole = bool(listed or japanese or unread)
        return (rows, whole) if whole or rows else None


def _open(row):
    return not (row.get('episodes') or row.get('spans') or row.get('parts'))


def _numbers(row, episode):
    """[(first, last)] of the entry's own episodes this season episode is, by one row; None: a part of one, which it does not finish."""
    found = [(first + episode - start,) * 2 for first, last, start in row.get('episodes') or () if start <= episode <= start + last - first]
    found += [(first, last) for first, last, at in row.get('spans') or () if at == episode]
    return found + [None for start, end in row.get('parts') or () if start <= episode <= end]


def covered(rows, season, episode):
    """A row names this very episode, or may (it states no numbers)."""
    return episode is not None and any(r.get('season') == season and (_open(r) or _numbers(r, episode)) for r in rows)


def counterpart(rows, season=None, episode=None):
    """{ids, episode, first?}: the entry this is (a film: no season; a season: no episode, when the whole of it is one entry), or None.
    first: it holds the entry's episodes first..episode."""
    found, open_ = {}, set()
    for row in rows or ():
        if row.get('season') != season:
            continue
        for ns, ident in row['ids'].items():
            if episode is None:
                found.setdefault(ns, set()).add((ident, None))
            elif _open(row):
                open_.add(ns)                    # it may cover any episode of the season
            else:
                found.setdefault(ns, set()).update((ident, n) for n in _numbers(row, episode))
    said = {ns: next(iter(v)) for ns, v in found.items() if len(v) == 1 and ns not in open_}
    if episode is not None:
        said = {ns: v for ns, v in said.items() if v[1] is not None}
    # One number for all: namespaces that count differently are not merged (AniList's own first).
    number = next((said[ns][1] for ns in sorted(said)), None)
    ids = {ns: ident for ns, (ident, n) in said.items() if n == number}
    if not ids:
        return None
    first, last = number or (None, None)
    return dict(ids=ids, episode=last, **(dict(first=first) if first != last else {}))
