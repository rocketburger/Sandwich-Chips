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
INDEX_VERSION = 3          # 2: each target keeps its plain episode ranges (0.2.0); 3: `titles` beside it (0.5.0)
SEGMENT = re.compile(r'^([1-9][0-9]{0,3})(-([1-9][0-9]{0,3})?)?$')
LAST = 9999                # the contract's largest episode number: where an open range is written to end
ROW_MAX = 8                # ranges in one answered row (the contract's); more are answered as further rows of the same entry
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


class Ranges(list):
    """The mapped (source range, target range) pairs of one range map, as the dataset writes them."""


def _prune(pairs):
    """json object hook: a range map ({"1-12": "1-12"}) becomes its mapped pairs, or False when every range is explicitly
    unmapped."""
    if pairs and all(k[:1].isdigit() for k, _ in pairs):
        return Ranges((k, v) for k, v in pairs if v is not None) or False
    return dict(pairs)


def plain(mapped):
    """The plain ranges [[from, to, target_from], ...] of a range map (0.2.0), or None when one is not plain (open, uneven):
    mapped, with no episode correspondence. Bounded: at most 8 ranges are kept."""
    if not isinstance(mapped, Ranges) or len(mapped) > 8:
        return None
    ranges = []
    for k, v in mapped:
        src, dst = _span(k), _span(v)
        if not src or not dst or src[1] - src[0] != dst[1] - dst[0]:
            return None
        ranges.append([src[0], src[1], dst[0]])
    return sorted(ranges)


def _segment(text):
    """(from, to) of "5", "5-9" or "5-" (to: None, open), or None."""
    m = SEGMENT.match(text)
    if not m:
        return None
    start = int(m.group(1))
    end = start if m.group(2) is None else int(m.group(3)) if m.group(3) else None
    return None if end is not None and end < start else (start, end)


def numbers(mapped):
    """(episodes, spans, parts) of a range map against a season (0.5.0), or None when any of it is not certain:
    - episodes [[from, to, season_from], ...]: the entry's from..to are the season's from season_from on;
    - spans [[from, to, season_episode], ...]: ONE episode of the season holds the entry's from..to (a joined broadcast, a film cut);
    - parts [[season_from, season_to], ...]: episodes of the season that are a part of one of the entry's, and do not finish it.
    Read, all as the dataset states them: plain ranges; an open range against an open range ("1156-": "1156-"); several parts
    ("1-9": "10-12,15-20"), paired in order; and a "|n" suffix, one side holding n episodes of the other. The suffix's sign is
    described one way by the project's README and used the other way by every such range in its data, so WHICH side is the finer
    one is taken from the two counts, and the suffix only has to agree with them. Where an entry's episode is spread over several of
    the season's, it is finished with the last of them. Counts that do not fit: not certain."""
    if not isinstance(mapped, Ranges):
        return None
    pairs, spans, parted = [], [], []
    for key, value in mapped:
        if not isinstance(value, str):
            return None
        body, bar, suffix = value.partition('|')
        src, parts = _segment(key), [_segment(p) for p in body.split(',')]
        if src is None or None in parts or (bar and not re.fullmatch(r'-?[1-9][0-9]{0,3}', suffix)):
            return None
        if src[1] is None or any(p[1] is None for p in parts):
            if src[1] is not None or len(parts) != 1 or parts[0][1] is not None or bar:
                return None
            pairs.append([src[0], src[0] + LAST - max(src[0], parts[0][0]), parts[0][0]])
            continue
        season = [n for a, b in parts for n in range(a, b + 1)]
        mine, theirs, each = src[1] - src[0] + 1, len(season), abs(int(suffix)) if bar else 1
        if len(set(season)) != theirs or max(mine, theirs) != each * min(mine, theirs):
            return None
        if mine > theirs:
            spans += [[src[0] + i * each, src[0] + (i + 1) * each - 1, n] for i, n in enumerate(season)]
            continue
        for n in (n for i, n in enumerate(season) if (i + 1) % each):
            if parted and n == parted[-1][1] + 1:
                parted[-1][1] = n
            else:
                parted.append([n, n])
        for i, n in enumerate(season[each - 1::each]):
            last = pairs[-1] if i and pairs else None
            if last and n == last[2] + last[1] - last[0] + 1:
                last[1] += 1
            else:
                pairs.append([src[0] + i, src[0] + i, n])
    return sorted(pairs), sorted(spans), sorted(parted)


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
            kept[t] = plain(mapped) if d.group(1) in SEASONS and d.group(3) else None
            if len(kept) >= 32:
                break
        if kept:
            index[source] = kept
    return index


def build_titles(raw):
    """What `entries` answers, by the title's side (0.5.0): {"tmdb_show:<id>" | "tmdb_movie:<id>" | "imdb_movie:<id>": [{ids, season?,
    episodes? | spans? | parts?}], "tvdb_show:<id>": []}. No edge is inferred: each row is one mapping of the dataset, its numbers as
    numbers() reads them or absent. A TVDB show is only LISTED (it has a regular season there): TVDB numbers its seasons in its
    own way, so no row is given for it."""
    out = {}
    for source, targets in raw.items():
        m = DESCRIPTOR.match(source)
        if not m or m.group(1) not in SOURCES or m.group(3) or not isinstance(targets, dict):
            continue
        for target, mapped in targets.items():
            d = DESCRIPTOR.match(target)
            if not mapped or not d:
                continue
            provider, ident, scope = d.groups()
            season = re.fullmatch(r's([0-9]{1,3})', scope or '')
            row = dict(ids={m.group(1): m.group(2)})
            if provider in ('tmdb_movie', 'imdb_movie') and not scope:
                out.setdefault('%s:%s' % (provider, ident.lower()), []).append(row)
            elif provider == 'tvdb_show' and season and int(season.group(1)):
                out.setdefault('tvdb_show:%s' % ident, [])
            elif provider == 'tmdb_show' and season:
                row['season'] = int(season.group(1))
                rows = out.setdefault('tmdb_show:%s' % ident, [])
                read = numbers(mapped)
                if read is None:
                    rows.append(row)
                for name, ranges in zip(('episodes', 'spans', 'parts'), read or ()):
                    rows += [dict(row, **{name: ranges[i:i + ROW_MAX]}) for i in range(0, len(ranges), ROW_MAX)]
    return {key: rows for key, rows in out.items() if len(rows) <= 1000}


MIN_SOURCES = 1000      # the 2026-11-16 v3 build indexes 21,936 anilist/mal sources; far fewer means a broken payload


def _load(path):
    with open(path, 'r', encoding='utf-8') as stream:
        raw = json.load(stream, object_pairs_hook=_prune)
    meta = raw.get('$meta') if isinstance(raw, dict) else None
    version = meta.get('schema_version') if isinstance(meta, dict) else None
    if not (isinstance(version, str) and version.split('.')[0] == '3'):
        raise ValueError('not an AniBridge v3 dataset')
    return build_index(raw), build_titles(raw)


def validate_fetch(name, path, digest, derived, host):
    """Cinema's publication check of a staged copy: the WHOLE payload parses, states schema v3, and indexes enough sources;
    the index is written into `derived` (staged: visible only together with this data). False: nothing is published."""
    if name != FETCH:
        return False
    try:
        index, titles = _load(path)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    if len(index) < MIN_SOURCES:
        return False
    with open(os.path.join(derived, 'index.json'), 'w', encoding='utf-8') as stream:
        json.dump(dict(version=INDEX_VERSION, digest=digest, index=index, titles=titles), stream)
    return True


def _index(host, snapshot):
    """(index, titles) of the snapshot's generation: kept in this activation (host.local), else read from its committed derived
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
                index = kept['index'], kept['titles']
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


def stated(titles, query):
    """(rows, listed) for one film or show: by its TMDB id; a film the dataset names by its IMDb id only, by that; a show it names by
    its TVDB id only is listed, without a row (0.5.0)."""
    if query['media_type'] == 'movie':
        return titles.get('tmdb_movie:%d' % query['tmdb']) or titles.get('imdb_movie:%s' % query.get('imdb')) or [], False
    return titles.get('tmdb_show:%d' % query['tmdb']) or [], 'tvdb_show:%s' % query.get('tvdb') in titles


def entries(query, host):
    """cinema.metadata 1.6 "entries" (0.4.0): which AniList and MyAnimeList entries one exact film or show is. No data yet is
    a failure (not known), never "none" (the dataset was read and lists no entry)."""
    _keep_fresh(host)
    snapshot = host.fetched(FETCH)
    if snapshot is None:
        raise NoData()
    with snapshot:
        _by_entry, titles = _index(host, snapshot)
        meta = snapshot.meta
    found, listed = stated(titles, query)
    if not found and not listed:
        return host.none('no_record', cache_seconds=3600)
    return host.ok(dict(entries=found, **({} if found else dict(listed=True)), revision='%s (digest %s)' % (meta.get('generation'), (meta.get('digest') or '')[:12])), cache_seconds=3600)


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
        index, _titles = _index(host, snapshot)
        meta = snapshot.meta
    for key in keys:      # AniList first: the anime provider's own id
        found = relations(index.get(key) or [])
        if found:
            return host.ok(dict(relations=found, revision='%s (digest %s)' % (meta.get('generation'), (meta.get('digest') or '')[:12])),
                           cache_seconds=86400)
    return host.none('no_record', cache_seconds=86400)
