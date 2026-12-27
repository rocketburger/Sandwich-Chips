"""AniBridge mappings as a Cinema identity chip: metadata api 2, the "identity" operation of cinema.metadata 1
(0.3.0, 2026-11-24; api 1 until 0.2.0). See NOTICE.md.

How it gets its data (0.3.0). Its manifest declares ONE fetch ("mappings": the URL, its three hosts, 12 MiB, kind
dataset) and consumes cinema.datasets/1. It never downloads: on a lookup it asks whichever chip provides
cinema.datasets/1 (if any; none is named) to keep that fetch at most a day old, with a grant from Cinema for exactly that
fetch, and answers from its own last good published copy (host.fetched), which Cinema keeps whether or not a provider is
installed. Cinema runs validate_fetch on every new copy before publishing it: the index is built there, into the staged
derived folder, and becomes visible only WITH that data. Its earlier api 1 copy is adopted by Cinema (copied and checked)
without a download; the api 1 files stay for a rollback to 0.2.0.

Dataset (v3, mappings.schema.json): {"$meta": {...}, "$schema": ..., "$includes": [...], "<source>": {"<target>":
{"<source range>": "<target range>" | null}}}, descriptors "provider:id[:scope]". Mappings are DIRECTIONAL: only the
entries whose SOURCE is anilist:<id> or mal:<id> are read (never a reverse edge; `entries`, 0.4.0, finds those same entries by their target). "$includes" is never followed.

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
FETCH = 'mappings'
DATASETS = ('cinema.datasets', 1)
MAX_AGE_S = 86400          # a day, as its api 1 dataset's max_age_hours (24)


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


def validate_fetch(name, path, digest, derived, host):
    """Cinema's publication check of a staged copy: the WHOLE payload parses, states schema v3, and indexes enough sources;
    the index is written into `derived` (staged: visible only together with this data). False: nothing is published."""
    if name != FETCH:
        return False
    try:
        index = _load(path)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    if len(index) < MIN_SOURCES:
        return False
    with open(os.path.join(derived, 'index.json'), 'w', encoding='utf-8') as stream:
        json.dump(dict(version=INDEX_VERSION, digest=digest, index=index), stream)
    return True


def _index(host, snapshot):
    """The index of the snapshot's generation: kept in this activation (host.local), else read from its committed derived
    file, else (a copy published without one) built from the data."""
    digest = snapshot.meta.get('digest')
    held = host.local.get('index')
    if held is not None and held[0] == digest:
        return held[1]
    index = None
    if snapshot.derived:
        try:
            with open(os.path.join(snapshot.derived, 'index.json'), 'r', encoding='utf-8') as stream:
                kept = json.load(stream)
            if kept.get('version') == INDEX_VERSION and kept.get('digest') == digest:
                index = kept['index']
        except (OSError, ValueError, KeyError, AttributeError):
            index = None
    if index is None:
        index = _load(snapshot.path)
    host.local['index'] = (digest, index)
    return index


def _keep_fresh(host):
    """Ask the refresh provider (any chip providing cinema.datasets/1; none is named) to keep the fetch fresh. Never waits
    for a download and never fails a lookup: without a provider it answers from what it has."""
    try:
        services = host.services
        provider = services.get_one(*DATASETS) if services is not None else None
        if provider is None:
            return
        provider.ensure({'grant': host.grant(FETCH, provider), 'max_age_s': MAX_AGE_S, 'priority': 'background'})
    except Exception as exc:          # a provider that is stopping, or refuses: the lookup goes on with what is published
        host.log('refresh not asked: %s' % type(exc).__name__)


def start(host):
    _keep_fresh(host)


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


def reverse(index):
    """{"tmdb_show:<id>" | "tmdb_movie:<id>": [{ids, season?, episodes?}]}: the same stated entries, found from their TMDB side.
    No edge is inferred: each row is one mapping of the dataset, and its ranges are the dataset's own plain ones or absent."""
    out = {}
    for source, targets in index.items():
        namespace, ident = source.split(':')
        for target, ranges in targets.items():
            provider, tmdb, scope = DESCRIPTOR.match(target).groups()
            if provider not in ('tmdb_show', 'tmdb_movie') or not tmdb.isdigit():
                continue
            row = dict(ids={namespace: ident})
            if provider == 'tmdb_show':
                season = re.fullmatch(r's([0-9]{1,4})', scope or '')
                if not season:
                    continue
                row['season'] = int(season.group(1))
                if isinstance(ranges, list):
                    row['episodes'] = [list(r) for r in ranges]
            out.setdefault('%s:%d' % (provider, int(tmdb)), []).append(row)
    return out


def entries(query, host):
    """cinema.metadata 1.5 "entries" (0.4.0): which AniList and MyAnimeList entries one exact TMDB film or show is. No data yet is
    a failure (not known), never "none" (the dataset was read and lists no entry)."""
    _keep_fresh(host)
    snapshot = host.fetched(FETCH)
    if snapshot is None:
        raise NoData()
    with snapshot:
        index = _index(host, snapshot)
        meta = snapshot.meta
    held = host.local.get('reverse')
    if held is None or held[0] != meta.get('digest'):
        held = (meta.get('digest'), reverse(index))
        host.local['reverse'] = held
    found = held[1].get('%s:%d' % ('tmdb_movie' if query['media_type'] == 'movie' else 'tmdb_show', query['tmdb']))
    if not found:
        return host.none('no_record', cache_seconds=3600)
    return host.ok(dict(entries=found, revision='%s (digest %s)' % (meta.get('generation'), (meta.get('digest') or '')[:12])), cache_seconds=3600)


def identity(query, host):
    """cinema.metadata 1 "identity" (api 2): the same answers as 0.2.0's lookup, from the held last good copy."""
    ids = query.get('ids') or {}
    keys = ['%s:%s' % (ns, ids[ns]) for ns in SOURCES if isinstance(ids.get(ns), str) and ids[ns].isdigit()]
    if not keys:
        return None
    _keep_fresh(host)
    snapshot = host.fetched(FETCH)
    if snapshot is None:
        raise NoData()
    with snapshot:
        index = _index(host, snapshot)
        meta = snapshot.meta
    for key in keys:      # AniList first: the anime provider's own id
        found = relations(index.get(key) or [])
        if found:
            return host.ok(dict(relations=found, revision='%s (digest %s)' % (meta.get('generation'), (meta.get('digest') or '')[:12])),
                           cache_seconds=86400)
    return host.none('no_record', cache_seconds=86400)
