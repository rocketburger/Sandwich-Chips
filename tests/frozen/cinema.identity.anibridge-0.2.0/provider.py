"""AniBridge mappings as a Cinema identity plugin (provides "identity"; cinema_identity). See NOTICE.md.

Dataset (v3, mappings.schema.json): {"$meta": {...}, "$schema": ..., "$includes": [...], "<source>": {"<target>":
{"<source range>": "<target range>" | null}}}, descriptors "provider:id[:scope]". Mappings are DIRECTIONAL: only the
entries whose SOURCE is anilist:<id> or mal:<id> are read (never a reverse edge). "$includes" is never followed.

For one AniList/MAL entry this answers, typed (display grouping only):
- work: the one TMDB / TVDB / IMDb SHOW it maps to, only when every show target of that provider names the same series
  and a regular season (s1+, never s0 specials) - "an explicit unambiguous normal-series mapping";
- installment: that show's season ("<id>:s<n>"), only when the entry maps to exactly one season of it;
- item: the one TMDB / IMDb MOVIE it maps to, only when exactly one.
Ranges skip explicit unmappings (null). Since 0.2.0 (2026-11-21) the installment relation also states the EXPLICIT
episode correspondence of that one season ("episodes": {"tmdb.tv.season": [[from, to, target_from]]}), only for ranges
written as plain numbers of equal length ("1-12": "1-12", "13-24": "1-12", "5": "5"); an open or uneven range is
never guessed. Cinema uses it only to fill an episode's missing title, date, overview and still."""
import json
import os
import re

DESCRIPTOR = re.compile(r'^(\w+):(\w+)(?::(\w+))?$')
SOURCES = ('anilist', 'mal')
SHOWS = {'tmdb_show': 'tmdb.tv', 'tvdb_show': 'tvdb', 'imdb_show': 'imdb'}
SEASONS = {'tmdb_show': 'tmdb.tv.season', 'tvdb_show': 'tvdb.season'}
MOVIES = {'tmdb_movie': 'tmdb.movie', 'imdb_movie': 'imdb'}
INDEX_VERSION = 2          # 2: each target keeps its plain episode ranges (0.2.0)
RANGE = re.compile(r'^([1-9][0-9]{0,3})(?:-([1-9][0-9]{0,3}))?$')
_held = {'digest': None, 'index': None}


class NoData(Exception):
    """The dataset is not here yet (first use, offline): declined. Cinema keys identity answers on the dataset generation,
    so the first answer after the data arrives is a fresh lookup (this short memory only spares the plugin meanwhile)."""
    retry_after = 5


def _span(text):
    m = RANGE.match(text) if isinstance(text, str) else None
    if not m:
        return None
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else start
    return (start, end) if end >= start else None


def _prune(pairs):
    """json object hook: a range map ({"1-12": "1-12"}) is reduced to False when every range is explicitly unmapped, else
    to its plain ranges [[from, to, target_from], ...] (0.2.0), or True when something stays mapped but a range is not
    plain (open, uneven): mapped, with no episode correspondence. Bounded: at most 8 ranges are kept."""
    if pairs and all(k[:1].isdigit() for k, _ in pairs):
        mapped = [(k, v) for k, v in pairs if v is not None]
        if not mapped:
            return False
        ranges = []
        for k, v in mapped[:8]:
            src, dst = _span(k), _span(v)
            if not src or not dst or src[1] - src[0] != dst[1] - dst[0]:
                return True
            ranges.append([src[0], src[1], dst[0]])
        return sorted(ranges) if len(mapped) <= 8 else True
    return dict(pairs)


def build_index(raw):
    """{"anilist:<id>" | "mal:<id>": {target descriptor still mapped: its plain ranges or None}} from a parsed (pruned)
    dataset. Ranges are kept for SEASON targets only (the episode correspondence the installment relation states)."""
    index = {}
    for source, targets in raw.items():
        if source.startswith('$') or not isinstance(targets, dict):
            continue
        m = DESCRIPTOR.match(source)
        if not m or m.group(1) not in SOURCES or m.group(3):
            continue
        kept = {}
        for t, mapped in sorted(targets.items()):
            d = DESCRIPTOR.match(t)
            if not mapped or not d or d.group(1) not in set(SHOWS) | set(MOVIES):
                continue
            kept[t] = mapped if isinstance(mapped, list) and d.group(1) in SEASONS and d.group(3) else None
            if len(kept) >= 32:
                break
        if kept:
            index[source] = kept
    return index


MIN_SOURCES = 1000      # the 2026-11-16 v3 build indexes 21,936 anilist/mal sources; far fewer means a broken payload


def _load(path):
    with open(path, 'r', encoding='utf-8') as stream:
        raw = json.load(stream, object_pairs_hook=_prune)
    meta = raw.get('$meta') if isinstance(raw, dict) else None
    version = meta.get('schema_version') if isinstance(meta, dict) else None
    if not (isinstance(version, str) and version.split('.')[0] == '3'):
        raise ValueError('not an AniBridge v3 dataset')
    return build_index(raw)


def _save(cache_dir, digest, index):
    os.makedirs(cache_dir, exist_ok=True)
    cached = os.path.join(cache_dir, 'index-%s.json' % digest[:16])
    tmp = cached + '.part'
    with open(tmp, 'w', encoding='utf-8') as stream:
        json.dump(dict(version=INDEX_VERSION, index=index), stream)
    os.replace(tmp, cached)


def validate_dataset(path, digest, cache_dir):
    """Cinema's publication check (cinema_identity.Dataset): the WHOLE payload parses, states schema v3, and indexes
    enough sources; its index is built now (so the first search after a refresh does not build it). False: not published."""
    try:
        index = _load(path)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    if len(index) < MIN_SOURCES:
        return False
    _save(cache_dir, digest, index)
    return True


def _index(fetch, path, meta):
    digest = meta.get('digest')
    if _held['digest'] == digest and _held['index'] is not None:
        return _held['index']
    cached = os.path.join(fetch.cache_dir, 'index-%s.json' % digest[:16]) if fetch.cache_dir and digest else None
    index = None
    if cached and os.path.isfile(cached):
        try:
            with open(cached, 'r', encoding='utf-8') as stream:
                held = json.load(stream)
            if held.get('version') == INDEX_VERSION:
                index = held['index']
        except (OSError, ValueError, KeyError):
            index = None
    if index is None:            # a dataset published before indexes existed, or a lost index file
        index = _load(path)
        if fetch.cache_dir and digest:
            _save(fetch.cache_dir, digest, index)
    _held.update(digest=digest, index=index)
    return index


def relations(targets):
    """Typed relations for one source entry's mapped targets ({descriptor: plain ranges or None}; a list of descriptors
    is read as having no ranges) (see the module text)."""
    ranges = dict(targets) if isinstance(targets, dict) else {t: None for t in targets}
    shows, movies = {}, {}
    for target in ranges:
        provider, ident, scope = DESCRIPTOR.match(target).groups()
        if provider in SHOWS:
            shows.setdefault(provider, set()).add((ident.lower(), scope or ''))
        elif provider in MOVIES and not scope:
            movies.setdefault(provider, set()).add(ident.lower())
    out, work, seasons, episodes = [], {}, {}, {}
    for provider, found in shows.items():
        series = {i for i, _ in found}
        scopes = {s for _, s in found}
        regular = all(re.fullmatch(r's([1-9]\d*)', s or '') for s in scopes) if provider != 'imdb_show' else True
        if len(series) == 1 and regular:
            (ident,) = series
            work[SHOWS[provider]] = ident
            if provider in SEASONS and len(scopes) == 1:
                scope = next(iter(scopes))
                seasons[SEASONS[provider]] = '%s:%s' % (ident, scope)
                # The one season's explicit episode correspondence, as the dataset writes it (descriptor case kept).
                stated = next((r for t, r in ranges.items() if isinstance(r, list) and DESCRIPTOR.match(t).group(1) == provider
                               and DESCRIPTOR.match(t).group(2).lower() == ident and (DESCRIPTOR.match(t).group(3) or '') == scope), None)
                if stated:
                    episodes[SEASONS[provider]] = [list(r) for r in stated]
    if work:
        out.append(dict(level='work', ids=work))
    if seasons:
        out.append(dict(level='installment', ids=seasons, **({'episodes': episodes} if episodes else {})))
    item = {MOVIES[p]: next(iter(ids)) for p, ids in movies.items() if len(ids) == 1}
    if item:
        out.append(dict(level='item', ids=item))
    return out


def lookup(identity, settings, fetch):
    ids = identity.get('ids') or {}
    keys = ['%s:%s' % (ns, ids[ns]) for ns in SOURCES if isinstance(ids.get(ns), str) and ids[ns].isdigit()]
    if not keys:
        return None
    path, meta = fetch.dataset()
    if path is None:
        raise NoData()
    index = _index(fetch, path, meta)
    for key in keys:      # AniList first: the anime provider's own id
        found = relations(index.get(key) or [])
        if found:
            return dict(relations=found, revision='%s (digest %s)' % (meta.get('generation'), (meta.get('digest') or '')[:12]), cache_seconds=86400)
    return {'no_record': True, 'cache_seconds': 86400}
