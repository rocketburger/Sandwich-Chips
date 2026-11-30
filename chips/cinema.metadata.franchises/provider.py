"""Cross-media franchises for Cinema (optional metadata plugin). Data from Wikidata (CC0).

UNIVERSAL: no franchise, title, alias or membership is named anywhere in this plugin or its data. A franchise is
whatever Wikidata's relations connect, found from the viewer's own words and traversed the same way for every franchise:

  groups({"text"})  Wikidata's entity search for the text gives SEED items (at most five). Each seed's own relations
                    give ROOTS: itself, its media franchise (P8345), the series it is part of (P179), what it is based on
                    (P144), and the works it follows or is followed by (P155, P156). A
                    candidate is offered only when at least one film or series with a TMDB id states a relation to a root
                    (one counting search). Its title is the franchise item's label, else the source work's, else the
                    seed's: whatever the data names. ref {"kind": "franchise", "key": "<seed ids>"}.
  group({"ref"})    The same roots, then the SERIES and FRANCHISE items that state a relation to a root (film series,
                    novel series, series of works, media franchises) join them; then the MEMBERS: films and series with a
                    TMDB id (P4947 film, P4983 series) that state based on (P144), part of the series (P179) or media
                    franchise (P8345) with any root. Each member says how it is linked (its series, else what it is based
                    on) and its form; the number of ALL linked works (books, games, ...) is reported.

  group({"ref", "progressive": true})
                    (2.2.0, 2026-11-30, #4 cold-open latency; cinema.metadata/1 minor 2) The card's FIRST PART: the same
                    seeds, roots and member search (after a Search: that Search's own kept reads), then ONE facts read
                    for the first members in the card's member order; said as `continues`, never kept, never cached. The
                    follow-up plain ask answers the whole card exactly as before, reusing every fact read for the first
                    part, so no request is made twice. Nothing is dropped, cut or reordered to be fast: the first part is
                    the whole card's first members, listed as the whole card lists them.

  versions({media_type, ids})
                    (1.2.0) One title's other editions, found by its exact id: works of the same kind based on (P144) the
                    same original, and the original itself, each with its year, country of origin and original title.

Members and versions state their country of origin (P495) and original title (P1476): one format's national editions
share a name, and those facts are what tell them apart. A series counts as a work by its start time (P580).

Nothing here decides a viewing order (members are sorted by release date, said as a sorting), merges continuities or
claims completeness: Wikidata states what its editors linked; a relation it lacks is a coverage gap the card states.

Metadata api 2 (2.0.0, 2026-11-23, chip standards step 5c): groups, group and versions, each op(query, host). The host
keeps the gate, the cooldown and the activation; this plugin keeps what it reads (Facts) and its own rules.

Requests (1.1.0, 2026-11-18 reliability correction):
- HTTPS GET to www.wikidata.org only, through the host's fetch (same origin), with this plugin's own User-Agent: its
  name, its packaged version and the maintainer's public contact (Wikimedia's User-Agent policy). Nothing about the
  viewer.
- ONE serial gate for every search, open and refresh (the manifest's "pace": one request in flight, at most 150 a
  minute): request starts at most every 0.4 s (Settings "Request pace": 150 a minute, or 60, host.gate.spacing), below
  Wikimedia's published 200 a minute for an identified client without an account. A card the viewer opened goes before
  a search, a search before a refresh; a search the viewer replaced by another one stops waiting (host.superseded).
  Every wait is bounded by its call's own deadline.
- HTTP 429 or 503 (the host), or a JSON maxlag / ratelimited error (host.gate.throttle): nothing is asked again until
  the cooldown ends, for every caller and across a restart. A stated Retry-After (seconds or an HTTP date) is kept IN
  FULL; without one, 5 s, doubled per consecutive throttle (at most 300 s). A call that can wait within its deadline
  waits and asks again (twice at most); else it fails with the remaining time ("could not be read just now"), never
  "no franchise".
- groups at most 8 requests, group at most 18, versions at most 14; claims are read five items at a time (a film's item carries hundreds of
  claims and Cinema's fetch is bounded at 2 MB); labels fifty at a time.

Lifetime (1.1.1, Codex BM review; the host's since 2.0.0): each turn-on is a new ACTIVATION (start(host)); stop() and
the host withdraw it. A call works only through the activation it started under (its Facts in host.local). Once that is
withdrawn (turned off, on again, removed), the call makes no further request, applies no answer (also no throttle),
writes nothing anywhere, and returns no answer. No call of a newer activation joins its work. A request already on the
wire is not killed: it finishes, is counted (STATS withdrawn), and its answer is unused.

Data kept (Cinema's per-plugin data store, "data" in the manifest; in memory only without one): the facts this plugin
uses of each item it read (label, the relations above, dates, TMDB ids, revision, when read; never whole responses), its
searches' answers, and its last good answers. Facts are reused for a week, searches and search answers for a day, a
franchise card for six hours; afterwards the last good answer (at most 30 days old) is shown at once, said as such, while
it is read again in the background. Only an answer Wikidata gave is kept: "no franchise" only when the data says so, and
a throttled, failed or partial read is never stored as an answer. No key, no account."""
import json
import os
import re
import threading
import time

API = 'https://www.wikidata.org/w/api.php'
CONTACT = 'https://github.com/rocketburger'       # the maintainer's public profile (a reachable contact)


def _packaged_version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'manifest.json'), 'r', encoding='utf-8') as stream:
            value = json.load(stream).get('version')
        return value if isinstance(value, str) and re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}', value) else '0'
    except (OSError, ValueError, NameError):
        return '0'


VERSION = _packaged_version()
USER_AGENT = 'Sandwich-Franchises/%s (%s)' % (VERSION, CONTACT)
HEADERS = {'User-Agent': USER_AGENT}

QID = re.compile(r'Q[1-9]\d{0,10}')
KEY = re.compile(r'q[1-9]\d{0,10}(\.q[1-9]\d{0,10}){0,4}')
SEEDS, MAX_ROOTS, MAX_MEMBERS, BATCH = 5, 32, 40, 5
UP = ('P8345', 'P179', 'P144', 'P155', 'P156')      # a seed's own relations: its roots ('part of', P361, drifts: not used)
# A seed counts only when it is a WORK: it states a publication date or a start time (a television series states when it
# began airing, not a publication date: 1.2.0, 2026-11-22), an author or a director, or it is an identified film or series.
WORK = ('P577', 'P580', 'P50', 'P57', 'P4947', 'P4983')
# What a member states about a root: based on, part of the series, media franchise, and (1.2.0) part of: a spin-off of an
# identified series is "part of" it. A member must still be an identified film or series, so seasons and episodes (also
# "part of" their series) never are.
DOWN = ('P144', 'P179', 'P8345', 'P361')
# Identity and description (1.2.0): IMDb and TheTVDB ids (versions() finds a title by any id it is given), the country of
# origin and the original title (what tells same-named editions of one format apart).
IDS = {'tmdb': {'movie': 'P4947', 'tvshow': 'P4983'}, 'imdb': {'movie': 'P345', 'tvshow': 'P345'}, 'tvdb': {'tvshow': 'P4835'}}
DESCRIBE = ('P495', 'P1476', 'P345', 'P4835')
# 2.1.0: TMDB collection id (P11805): a series' own statement of which TMDB film collection it is, so a franchise can say
# it INCLUDES that collection (cinema.metadata/1 minor 1 `includes`) by exact id, never by name.
COLLECTION = 'P11805'
KEPT = tuple(sorted(set(UP + WORK + DOWN + DESCRIBE + ('P31', 'P4947', 'P4983', COLLECTION))))   # the only claims this plugin keeps
SERIES_CLASSES = ('Q24856', 'Q7725310', 'Q1667921', 'Q196600', 'Q20937557')   # film series, series of works, novel series, media franchise
# A small ontology vocabulary (classes of works), never titles: what kind of adaptation a member is.
# Items that are parts of a title, never titles themselves (a season's item may carry a TMDB id): never members.
PARTS = ('Q3464665', 'Q21191270', 'Q1983062', 'Q70990126')   # television season, television episode, episode, season
FORMS = {'Q202866': 'animated film', 'Q506240': 'television film', 'Q1259759': 'miniseries', 'Q336144': 'fan film',
         'Q2297927': 'parody film', 'Q581714': 'animated series', 'Q117467246': 'animated series', 'Q93204': 'short film'}

INTERVALS = {'standard': 0.4, 'gentle': 1.0}         # seconds between request starts (150 or 60 a minute)
RETRIES = 2                                          # a JSON maxlag / ratelimited answer: asked again at most twice
FRESH = {'entity': 7 * 86400, 'query': 3600, 'groups': 86400, 'group': 21600, 'versions': 21600}   # searches: an hour
KEEP = 30 * 86400                                    # the oldest last-good answer still shown (said as such)
LIMITS = {'entities': 4000, 'queries': 600, 'answers': 300}
SCHEMA = 3                                           # 2.1.0: items keep the TMDB collection id too; older kept facts are read again
STALE_SECONDS = 120                                  # how long Cinema keeps a last-good answer before asking again
_mono, _wall = time.monotonic, time.time             # tests substitute clocks
STATS = dict(requests=0, withdrawn=0, throttled=0, answer_hits=0, entity_hits=0, query_hits=0, coalesced=0, stale=0, refreshed=0, errors={})


class ServiceError(Exception):
    """An answer that is an error (not throttling)."""
    retry_after = 60


class Facts(object):
    """What ONE ACTIVATION of this plugin keeps: compact item facts, search answers and last-good answers, each with when
    it was read. In memory, and in Cinema's data store (host.store) when it has one. Bounded by LIMITS.

    Every call works only through the Facts of the activation it started under (host.local). stop() withdraws them
    (alive False) before the host withdraws the activation: from then on they write nothing (memory or store), and no
    new call joins their work."""
    _ids = [0]

    def __init__(self, store=None):
        self.lock = threading.RLock()
        self.store, self.dirty, self.alive = None, set(), True
        Facts._ids[0] += 1
        self.id = Facts._ids[0]
        self.items = {name: {} for name in LIMITS}
        if store is not None:
            self.attach(store)

    def withdraw(self):
        with self.lock:
            self.alive, self.store, self.dirty = False, None, set()

    def attach(self, store):
        with self.lock:
            self.store, self.dirty = store, set()
            self.items = {name: {} for name in LIMITS}
            for name in LIMITS:
                blob = store.get(name) if store is not None else None
                if isinstance(blob, dict) and blob.get('schema') == SCHEMA and isinstance(blob.get('items'), dict):
                    self.items[name] = blob['items']

    def _get(self, name, key, fresh):
        with self.lock:
            entry = self.items[name].get(key)
        if isinstance(entry, dict) and isinstance(entry.get('t'), (int, float)) and _wall() - entry['t'] < fresh:
            return entry
        return None

    def _put(self, name, key, entry):
        with self.lock:
            if not self.alive:
                return                       # a withdrawn activation keeps nothing
            entry['t'] = _wall()
            self.items[name][key] = entry
            self.dirty.add(name)

    def entity(self, qid, claims):
        entry = self._get('entities', qid, FRESH['entity'])
        if entry is None or (claims and entry.get('c') is None and not entry.get('m')):
            return None
        return entry

    def put_entity(self, qid, raw, claims):
        if not isinstance(raw, dict) or 'missing' in raw:
            self._put('entities', qid, dict(m=1))
            return
        if not claims:
            held = self.entity(qid, True)
            if held is not None:
                return                       # an item already kept with its claims (and label)
        kept = None
        if claims:
            kept = {}
            for prop in KEPT:
                values = [_compact(_value(c)) for c in (raw.get('claims') or {}).get(prop) or []]
                values = [v for v in values if v is not None]
                if values:
                    kept[prop] = values[:50]
        self._put('entities', qid, dict(l=_label(raw), c=kept, r=raw.get('lastrevid') if type(raw.get('lastrevid')) is int else None))

    def query(self, key):
        entry = self._get('queries', key, FRESH['query'])
        return entry.get('v') if entry is not None else None

    def put_query(self, key, value):
        self._put('queries', key, dict(v=value))

    def answer(self, key):
        """(value, age seconds) of a kept answer at most KEEP old, else None."""
        entry = self._get('answers', key, KEEP)
        return (entry['v'], _wall() - entry['t']) if entry is not None and isinstance(entry.get('v'), dict) else None

    def put_answer(self, key, value):
        self._put('answers', key, dict(v=value))

    def flush(self):
        with self.lock:
            if not self.alive:
                return
            store, names, self.dirty = self.store, sorted(self.dirty), set()
            blobs = {}
            for name in names:
                items = self.items[name]
                old = _wall() - KEEP
                for key in [k for k, v in items.items() if not isinstance(v, dict) or v.get('t', 0) < old]:
                    del items[key]
                if len(items) > LIMITS[name]:
                    for key in sorted(items, key=lambda k: items[k].get('t', 0))[:len(items) - LIMITS[name]]:
                        del items[key]
                blobs[name] = dict(schema=SCHEMA, source='www.wikidata.org', items=dict(items))
            if store is not None:                # still under the lock: a withdrawal waits for the write, then wins
                for name, blob in blobs.items():
                    try:
                        if not store.put(name, blob):
                            self.dirty.add(name)      # written at the next flush
                    except Exception:
                        pass                          # keeping facts never breaks an answer


_state = dict(current=None, latest_search=None)       # the current activation's Facts (start/stop)
_inflight, _refreshing, _inflight_lock = {}, set(), threading.Lock()


def start(host):
    """Turned on: a new activation over its kept files (host.store), after the previous one is withdrawn."""
    old = _state['current']
    if old is not None:
        old.withdraw()
    _state['current'] = host.local['facts'] = Facts(host.store)


def stop():
    """Turned off or removed: this activation's Facts keep nothing from now on (the host then withdraws it)."""
    old, _state['current'] = _state['current'], None
    if old is not None:
        old.withdraw()


def _facts(host):
    """The Facts of the activation this call belongs to (in memory when it was never started with a store)."""
    with _inflight_lock:
        kept = host.local.get('facts')
        if kept is None:
            kept = host.local['facts'] = Facts(host.store)
        return kept


class Client(object):
    """One call's requests: its own count and deadline, through the host's gate."""

    def __init__(self, host, limit, budget, kept):
        self.host, self.limit, self.requests, self.kept = host, limit, 0, kept
        self.deadline = host.deadline = min(host.deadline, _mono() + budget)     # its own budget, within the call's
        self.short = (host.BudgetExceeded, host.RateLimited)                     # what a partial read tolerates

    def get(self, **params):
        params['format'] = 'json'
        attempts = 0
        while True:
            if self.requests >= self.limit or _mono() > self.deadline:
                raise self.host.BudgetExceeded()
            self.requests += 1
            STATS['requests'] += 1
            try:
                data = self.host.fetch(API, dict(params), dict(HEADERS), same_origin=True)
            except self.host.Withdrawn:
                STATS['withdrawn'] += 1        # its activation ended: its answer, if any, unused
                raise
            except self.host.RateLimited:
                STATS['throttled'] += 1
                raise
            except Exception as exc:
                status = getattr(exc, 'code', None)
                if not isinstance(status, str):        # not the host's own (superseded, timed out)
                    key = 'http-%d' % status if type(status) is int else type(exc).__name__[:40]
                    STATS['errors'][key] = STATS['errors'].get(key, 0) + 1
                raise
            error = data.get('error') if isinstance(data, dict) else None
            if not isinstance(error, dict):
                return data
            code = re.sub(r'[^a-z0-9_-]', '', str(error.get('code')).lower())[:60] or 'unknown'
            STATS['errors'][code] = STATS['errors'].get(code, 0) + 1              # codes only, for diagnosis
            if code not in ('maxlag', 'ratelimited'):
                raise ServiceError(code)
            if not self.host.alive:
                raise self.host.Withdrawn()                                       # never applied for a withdrawn call
            seconds = self.host.gate.throttle()
            STATS['throttled'] += 1
            attempts += 1
            if attempts > RETRIES or self.host.priority == self.host.BACKGROUND or _mono() + seconds > self.deadline:
                raise self.host.RateLimited(seconds)
            # else: the host's gate waits out the cooldown (within this call's deadline) and the request is made again

    def cached(self, key, **params):
        held = self.kept.query(key)
        if held is not None:
            STATS['query_hits'] += 1
            return held
        data = self.get(**params)
        if not isinstance(data, dict):
            raise ServiceError('not an answer')
        return data

    def facts(self, ids, claims):
        """{qid: compact facts} for these items: kept ones reused, the others read (claims five at a time)."""
        need = [q for q in ids if self.kept.entity(q, claims) is None]
        STATS['entity_hits'] += len(ids) - len(need)
        size = BATCH if claims else 50
        for i in range(0, len(need), size):
            chunk = need[i:i + size]
            data = self.get(action='wbgetentities', ids='|'.join(chunk), props='labels|claims|info' if claims else 'labels|info',
                            languages='en|mul')
            if not isinstance(data, dict):
                raise ServiceError('not an answer')
            entities = data.get('entities') or {}
            for q in chunk:
                self.kept.put_entity(q, entities.get(q), claims)
        return {q: self.kept.entity(q, False) for q in ids}

    def search(self, query, limit, total=False):
        key = json.dumps(['search', query, limit, total])
        held = self.kept.query(key)
        if held is None and not total:
            # 2.2.0 (#4): the same search already asked WITH its total (Search's counting search is the card's member
            # search) answers it: the same hits, the same limit. Never the other way (a count is not invented).
            held = self.kept.query(json.dumps(['search', query, limit, True]))
        if held is not None:
            STATS['query_hits'] += 1
            return held[0], held[1]
        params = dict(action='query', list='search', srsearch=query, srlimit=limit, srnamespace=0)
        if total:
            params['srinfo'] = 'totalhits'
        data = self.get(**params)
        if not isinstance(data, dict) or not isinstance(data.get('query'), dict):
            STATS['errors']['no-search-answer'] = STATS['errors'].get('no-search-answer', 0) + 1
            raise ServiceError('not a search answer')
        found = data['query']
        hits = [h.get('title') for h in found.get('search') or [] if isinstance(h, dict) and QID.fullmatch(str(h.get('title')))]
        count = (found.get('searchinfo') or {}).get('totalhits')
        self.kept.put_query(key, [hits, count if type(count) is int else None])
        return hits, count if type(count) is int else None


def _value(claim):
    v = (claim.get('mainsnak') or {}).get('datavalue', {}).get('value') if isinstance(claim, dict) else None
    return v.get('id') if isinstance(v, dict) and 'id' in v else v


def _compact(v):
    if isinstance(v, dict):
        if isinstance(v.get('time'), str):
            return v['time']                                                 # a date: its time string only
        return v['text'][:200] if isinstance(v.get('text'), str) else None   # a title (monolingual text): its text
    return v if isinstance(v, (str, int)) else None


def _values(facts, prop):
    return list(((facts or {}).get('c') or {}).get(prop) or [])


def _label(entity):
    labels = (entity or {}).get('labels') or {}
    for lang in ('en', 'mul'):
        v = (labels.get(lang) or {}).get('value')
        if isinstance(v, str) and v.strip():
            return v.strip()[:120]
    return None


def _year(facts):
    for prop in ('P577', 'P580'):        # published, else began (a series)
        years = [int(m.group(1)) for m in (re.match(r'\+(\d{4})-', v) for v in _values(facts, prop) if isinstance(v, str)) if m]
        if years:
            return min(years)
    return None


def _is_work(facts):
    return any(_values(facts, p) for p in WORK)


def _is_series(facts):
    return any(v in SERIES_CLASSES for v in _values(facts, 'P31'))


def _described(member, facts, labels):
    """A member's country of origin (labels, at most two) and its original title when the label is not it."""
    countries = [labels.get(q) for q in _values(facts, 'P495') if isinstance(q, str) and labels.get(q)][:2]
    if countries:
        member['country'] = ', '.join(countries)
    original = next((t for t in _values(facts, 'P1476') if isinstance(t, str) and t.strip()), None)
    if original and original.strip().casefold() != str(member.get('title') or '').casefold():
        member['original'] = original.strip()[:120]
    return member


def _country_ids(facts_list):
    return list(dict.fromkeys(q for f in facts_list for q in _values(f, 'P495') if isinstance(q, str) and QID.fullmatch(q)))[:50]


def _relates(roots, props=DOWN):
    return 'haswbstatement:' + '|'.join('%s=%s' % (p, q) for q in roots for p in props)


def _anchors(f):
    """What a work or series states it belongs to as a story: its media franchise (P8345) and its source (P144)."""
    return {v for p in ('P8345', 'P144') for v in _values(f, p) if isinstance(v, str) and QID.fullmatch(v)}


def _series_verdicts(client, seed_facts, seeds):
    """(2.1.0, 2026-11-30; user report: a franchise card listed a studio's unrelated films; review R1: by stated relations
    only, never by size) Which "part of the series" (P179) targets of the seeds are counted as this franchise's series.
    A series is counted only on an explicit relation the data states:
    - it states a franchise or source (P8345, P144) shared with the seed's own (or the seed states none): its story;
    - it states none, but it is an identified film collection (its own TMDB collection id, P11805).
    Not counted, said with what the data said (an unresolved relation, never a confident claim about the series): it
    states ANOTHER franchise or source than the seed (a conflict); it states none of these (e.g. a series that collects a
    studio's works, or a real series whose data is incomplete: either way the franchise is not widened on it); its facts
    could not be read (partial). Size is never used: a large series with a shared franchise counts; a small one with no
    stated relation does not. {target: (counted, label, why or None)}, partial."""
    targets = list(dict.fromkeys(v for q in seeds for v in _values(seed_facts.get(q), 'P179') if isinstance(v, str) and QID.fullmatch(v)))
    if not targets:
        return {}, False
    partial = False
    try:
        held = client.facts(targets, True)
    except client.short:
        held, partial = {t: client.kept.entity(t, True) for t in targets}, True
    out = {}
    for t in targets:
        f = held.get(t)
        label = (f or {}).get('l')
        if not isinstance(f, dict) or f.get('m'):
            out[t] = (False, label, 'could not be read')
            partial = partial or not isinstance(f, dict)
            continue
        mine = _anchors(f)
        theirs = set()
        for q in seeds:
            if t in _values(seed_facts.get(q), 'P179'):
                theirs |= _anchors(seed_facts.get(q))
        if mine:
            # It states its story: the seed's own (or the seed states none): counted. Another one: a conflict, not counted.
            out[t] = (True, label, None) if not theirs or mine & theirs else (False, label, 'states another franchise or source')
        elif _values(f, COLLECTION):
            out[t] = (True, label, None)            # an identified film collection (its own TMDB collection id)
        else:
            out[t] = (False, label, 'states no franchise, source or film collection')   # unresolved: not widened
    return out, partial


def _seed_roots(f, q, verdicts=None):
    """One seed's roots: itself and what it states it belongs to, is based on or follows; [] when it is not a work. A
    "part of the series" target counts only when _series_verdicts admitted it (verdicts None: not judged, none counts)."""
    if not isinstance(f, dict) or f.get('m') or not (_is_work(f) or _is_series(f)):
        return []          # a character, a place, a concept: never a root (its own relations would drift)
    verdicts = verdicts or {}
    return list(dict.fromkeys([q] + [v for p in UP for v in _values(f, p) if isinstance(v, str) and QID.fullmatch(v)
                                     and (p != 'P179' or (verdicts.get(v) or (False,))[0])]))


def _not_counted(verdicts):
    """The series a seed is part of that were NOT counted, each with what the data said (or did not say) about it: an
    unresolved relation, not a claim about what the series is."""
    return ['%s (%s)' % (label, why) for admitted, label, why in verdicts.values() if not admitted and label and why][:12]


def _roots(client, seeds):
    """The seeds' facts and their roots (each seed and what it states it belongs to, is based on or follows), with the
    series verdicts and whether a verdict could not be read."""
    facts = client.facts(seeds, True)
    verdicts, partial = _series_verdicts(client, facts, seeds)
    roots = []
    for q in seeds:
        for r in _seed_roots(facts.get(q), q, verdicts):
            if r not in roots:
                roots.append(r)
    return facts, roots[:MAX_ROOTS], verdicts, partial


def _clusters(facts, seeds, verdicts=None):
    """The seeds that belong together (1.2.0, 2026-11-22): seeds whose roots meet are one franchise; a seed that shares
    nothing with the others is its own candidate (a search's words may also name an unrelated work, whose adaptations
    are another franchise). [(seeds, roots)] in the order of each cluster's first seed. A catalogue (2.1.0) is never a
    root, so it never joins two unrelated seeds."""
    groups = []
    for q in seeds:
        mine = _seed_roots(facts.get(q), q, verdicts)
        if not mine:
            continue
        joined = [g for g in groups if set(g[1]) & set(mine)]
        merged = ([q], list(mine))
        for g in joined:
            groups.remove(g)
            merged = (g[0] + merged[0], list(dict.fromkeys(g[1] + merged[1])))
        groups.append(merged)
    groups.sort(key=lambda g: min(seeds.index(q) for q in g[0]))
    return [(sorted(g[0], key=seeds.index), g[1][:MAX_ROOTS]) for g in groups]


def _title(seed_facts, seeds, labels):
    """The franchise's name, as the data states it: a seed that IS a franchise or series of works, else a seed's media
    franchise, else what it is based on, else the seed."""
    for q in seeds:
        f = seed_facts.get(q)
        if _is_series(f) and (labels.get(q) or (f or {}).get('l')):
            return labels.get(q) or f.get('l')
    for prop in ('P8345', 'P144'):
        for q in seeds:
            for v in _values(seed_facts.get(q), prop):
                if labels.get(v):
                    return labels[v]
    return next((labels.get(q) or (seed_facts.get(q) or {}).get('l') for q in seeds
                 if labels.get(q) or (seed_facts.get(q) or {}).get('l')), None)


def _labels(client, ids):
    return {q: (f or {}).get('l') for q, f in client.facts(ids, False).items()}


def _groups_live(text, client):
    found = client.cached(json.dumps(['seeds', text.casefold()]), action='wbsearchentities', search=text, language='en',
                          uselang='en', type='item', limit=SEEDS)
    seeds = [s.get('id') for s in found.get('search') or [] if isinstance(s, dict) and QID.fullmatch(str(s.get('id')))][:SEEDS]
    client.kept.put_query(json.dumps(['seeds', text.casefold()]), dict(search=[dict(id=q) for q in seeds]))
    if not seeds:
        return dict(groups=[], absent=True)
    seed_facts = client.facts(seeds, True)
    verdicts, _ = _series_verdicts(client, seed_facts, seeds)
    found = []
    for members, roots in _clusters(seed_facts, seeds, verdicts)[:4]:
        hits, total = client.search(_relates(roots) + ' haswbstatement:P4947|P4983', MAX_MEMBERS, total=True)
        if total:
            found.append((members, roots, set(hits)))
    # Candidates whose identified titles meet are one franchise too (a franchise item and the original format it names
    # are linked only through the editions that state both).
    offered = []
    for members, roots, hits in found:
        for other in [o for o in offered if o[2] & hits]:
            offered.remove(other)
            members, roots, hits = other[0] + members, list(dict.fromkeys(other[1] + roots)), other[2] | hits
        offered.append((members, roots, hits))
    offered = [(sorted(m, key=seeds.index), r[:MAX_ROOTS]) for m, r, _ in sorted(offered, key=lambda o: min(seeds.index(q) for q in o[0]))]
    if not offered:
        return dict(groups=[], absent=True)
    labels = _labels(client, list(dict.fromkeys(r for _, roots in offered for r in roots))[:50])
    out = []
    for members, roots in offered:
        title = _title(seed_facts, members, labels)
        if title:
            candidate = dict(ref=dict(kind='franchise', key='.'.join(q.lower() for q in members[:5])), title=title)
            # 2.1.0: the TMDB film collections this franchise's own seeds and admitted series state they ARE (P11805): by
            # exact id, from facts already read (no request). Search then shows one umbrella with them inside it.
            known = {q: seed_facts.get(q) or client.kept.entity(q, True) for q in roots}
            ids = list(dict.fromkeys(int(v) for f in known.values() for v in _values(f, COLLECTION)
                                     if isinstance(v, str) and v.isdigit() and 0 < int(v) < 10 ** 10))[:8]
            if ids:
                candidate['includes'] = [dict(kind='collection', tmdb=v) for v in ids]
            out.append(candidate)
    return dict(groups=out) if out else dict(groups=[], absent=True)


def _group_first(ref, client):
    """(2.2.0, 2026-11-30, #4 cold-open latency) A franchise card's FIRST PART, for a caller that asked progressively
    (cinema.metadata/1 minor 2): the same seeds, roots and member search as the whole card (after a Search, all of them
    are that Search's own kept reads), then ONE facts read for the first members in the card's own member order, at most
    BATCH. Those members are listed exactly as the whole card lists them (the same builder, the labels already kept);
    nothing about the whole franchise is stated yet (no linked count, no unidentified count, no section total), and the
    answer says it `continues`. It is never kept as an answer: the follow-up plain ask reads the rest (the series that
    join the roots, the remaining members, the counts), reusing every fact read here, so no request is made twice."""
    seeds = [q.upper() for q in ref['key'].split('.')]
    seed_facts, roots, verdicts, partial = _roots(client, seeds)
    if not roots:
        return None
    labels = _labels(client, roots)
    found, _ = client.search(_relates(roots) + ' haswbstatement:P4947|P4983', MAX_MEMBERS)
    known = {q: seed_facts.get(q) or client.kept.entity(q, True) for q in roots}
    order = list(dict.fromkeys([q for q in roots if _values(known.get(q), 'P4947') or _values(known.get(q), 'P4983')] + found))
    # The one read: a whole batch of the members the whole card reads first (not a root, not kept yet). The whole card
    # then reads the roots and the remaining members in its own batches, so the two parts never make more requests in
    # all than the whole card alone. (The first after-run read the first BATCH of the order instead, some kept or
    # roots: the whole card's batches came out one item short and Shrek made 8 requests where the plain card makes 7.)
    fresh = [q for q in order if q not in roots and client.kept.entity(q, True) is None][:BATCH]
    try:
        client.facts(fresh, True)                         # one request at most (BATCH items), none when all are kept
    except client.short:
        partial = True
    first = [q for q in order if client.kept.entity(q, True) is not None][:BATCH]     # the first members now known
    facts = {q: client.kept.entity(q, True) for q in first}
    countries = {q: (client.kept.entity(q, False) or {}).get('l') for q in _country_ids(facts.values())}
    labels.update({q: v for q, v in countries.items() if v and q not in labels})   # only names already kept: no request
    out = _card(ref, seeds, seed_facts, roots, labels, first, facts, verdicts, partial, None, first=True)
    out['continues'] = True
    return out


def _group_live(ref, client):
    seeds = [q.upper() for q in ref['key'].split('.')]
    seed_facts, roots, verdicts, partial = _roots(client, seeds)
    if not roots:
        return None
    # Series and franchise items linked to a root join the roots (e.g. a film series based on a source work).
    series, _ = client.search('haswbstatement:' + '|'.join('P31=%s' % c for c in SERIES_CLASSES) + ' ' + _relates(roots, DOWN), 20)
    for q in series:
        if q not in roots and len(roots) < MAX_ROOTS:
            roots.append(q)
    labels = _labels(client, roots)
    _, linked = client.search(_relates(roots), 1, total=True)
    members, _ = client.search(_relates(roots) + ' haswbstatement:P4947|P4983', MAX_MEMBERS)
    # A root that is itself an identified film or series is a member too (1.2.0: the original format the editions are
    # based on states no relation to itself, so it was missing from its own franchise).
    try:
        held = client.facts(roots, True)
    except client.short:
        held, partial = {q: client.kept.entity(q, True) for q in roots}, True
    members = list(dict.fromkeys([q for q in roots if _values(held.get(q), 'P4947') or _values(held.get(q), 'P4983')] + members))[:MAX_MEMBERS]
    try:
        facts = client.facts(members, True)
    except client.short:
        facts, partial = {q: client.kept.entity(q, True) for q in members}, True      # what is already kept, said as partial
    try:
        labels.update(_labels(client, [q for q in _country_ids(facts.values()) if q not in labels]))
    except client.short:
        partial = True
    return _card(ref, seeds, seed_facts, roots, labels, members, facts, verdicts, partial, linked)


def _card(ref, seeds, seed_facts, roots, labels, members, facts, verdicts, partial, linked, first=False):
    """The card, from what was read: the whole card, or (first) its first part, where a member not read yet is simply
    not listed yet (neither unidentified nor partial) and nothing about the whole franchise is counted."""
    sections, unidentified, claimed = {'movie': [], 'tvshow': []}, 0, {}
    based = {v for f in facts.values() for v in _values(f, 'P144')}        # the works members are based on
    for qid in members:      # which items claim each TMDB id (a season's item may carry its show's id)
        f = facts.get(qid)
        for prop in ('P4947', 'P4983'):
            for v in _values(f, prop)[:1]:
                claimed.setdefault((prop, v), []).append(qid)
    for qid in members:
        f = facts.get(qid)
        if not isinstance(f, dict):
            partial = partial or not first
            continue
        movie, show = (_values(f, 'P4947') or [None])[0], (_values(f, 'P4983') or [None])[0]
        tmdb, title = movie or show, f.get('l')
        if any(v in PARTS for v in _values(f, 'P31')):
            continue                      # a season or an episode: part of a title, never a member
        twins = claimed.get(('P4947', movie) if movie else ('P4983', show), [])
        if any(v in twins and v != qid for p in ('P179', 'P361') for v in _values(f, p)):
            continue                      # part of another item with the same TMDB id: that title, listed once
        if not (isinstance(tmdb, str) and tmdb.isdigit() and title):
            unidentified += 1
            continue
        kind = 'movie' if movie else 'tvshow'
        member = dict(title=title, ref=dict(kind=kind, tmdb=int(tmdb)), wikidata=qid)
        series_of = next((labels.get(v) for v in _values(f, 'P179') if v in roots and labels.get(v)), None)
        basis = next((labels.get(v) for v in _values(f, 'P144') if v in roots and labels.get(v)), None)
        part_of = next((labels.get(v) for v in _values(f, 'P361') if v in roots and labels.get(v)), None)
        form = next((FORMS[v] for v in _values(f, 'P31') if v in FORMS), None)
        basis_of = (labels.get(qid) or title) if qid in roots and qid in based else None   # the original the others adapt
        for k, v in (('year', _year(f)), ('series', series_of), ('basis', basis), ('basis_of', basis_of), ('part_of', part_of), ('form', form)):
            if v:
                member[k] = v
        sections[kind].append(_described(member, f, labels))
    for items in sections.values():
        items.sort(key=lambda m: (m.get('year') or 9999, m['title']))
    out = dict(kind='franchise', ref=dict(ref), title=_title(seed_facts, seeds, labels) or 'Franchise',
               sort='released', complete=False,
               sections=[dict(id=k, items=v, page=1, pages=1, total=None if first else len(v)) for k, v in sections.items() if v],
               roots=list(dict.fromkeys(labels[q] for q in roots if labels.get(q)))[:24])
    if not first:
        out.update(linked=linked if type(linked) is int else None, unidentified=unidentified)
    excluded = _not_counted(verdicts)
    if excluded:
        out['not_counted'] = excluded
    if partial:
        out['partial'] = True
    return out


def _coalesce(kept, key, compute, deadline, expired):
    """One computation per activation and key at a time: a second identical call OF THE SAME activation waits for the
    first one's answer (or its error). A call of a newer activation never joins an older one's work."""
    slot_key = (kept.id, key)
    with _inflight_lock:
        slot = _inflight.get(slot_key)
        owner = slot is None
        if owner:
            slot = _inflight[slot_key] = dict(event=threading.Event())
    if not owner:
        STATS['coalesced'] += 1
        if not slot['event'].wait(max(0.0, deadline - _mono())):
            raise expired()
        if 'error' in slot:
            raise slot['error']
        return slot['value']
    try:
        slot['value'] = compute()
        return slot['value']
    except Exception as exc:
        slot['error'] = exc
        raise
    finally:
        with _inflight_lock:
            _inflight.pop(slot_key, None)
        slot['event'].set()


# requests and seconds; priority: the contract's. 2.1.0: +1 for groups and group (the seeds' series facts). 2.2.0: a
# progressive first part has group's bound; the card's member search after a Search is that Search's (no request).
CALLS = {'groups': (9, 20.0), 'group': (19, 40.0), 'versions': (14, 30.0)}


def _keep(kept, key, value):
    """Only a whole answer Wikidata gave is kept as last good; a partial read never replaces one."""
    if isinstance(value, dict) and not value.get('partial'):
        kept.put_answer(key, value)


def _refresh(host, kept, key, kind, live):
    """Read a kept, no longer fresh answer again in the background (host.background: one at a time per activation and
    key, lowest priority). It belongs to the activation that started it: withdrawn, it stops and keeps nothing."""
    with _inflight_lock:
        if (kept.id, key) in _refreshing:
            return
        _refreshing.add((kept.id, key))
    limit, budget = CALLS[kind]

    def run(task):
        try:
            client = Client(task, limit, budget, kept)
            value = _coalesce(kept, key, lambda: live(client), client.deadline, task.BudgetExceeded)
            if kept.alive and task.alive:
                _keep(kept, key, value)
                kept.flush()
                STATS['refreshed'] += 1
        except Exception:
            pass                             # the kept answer stays; the next look asks again
        finally:
            with _inflight_lock:
                _refreshing.discard((kept.id, key))
    if not host.background(run, budget):
        with _inflight_lock:
            _refreshing.discard((kept.id, key))


def _answer(host, key, kind, live):
    kept = _facts(host)                      # this call's activation, fixed for all its work
    host.gate.spacing(INTERVALS.get(host.settings.get('pace'), INTERVALS['standard']))
    held = kept.answer(key)
    if held is not None and held[1] < FRESH[kind]:
        STATS['answer_hits'] += 1
        return host.ok(_shown(held[0]), cache_seconds=max(1, int(FRESH[kind] - held[1])))
    if held is not None:
        STATS['stale'] += 1
        _refresh(host, kept, key, kind, live)
        out = _shown(held[0])
        if kind == 'group':
            out.update(stale=True, as_of=int(_wall() - held[1]))
        return host.ok(out, cache_seconds=STALE_SECONDS)
    limit, budget = CALLS[kind]
    client = Client(host, limit, budget, kept)
    try:
        value = _coalesce(kept, key, lambda: live(client), client.deadline, host.BudgetExceeded)
    finally:
        kept.flush()
    if not (kept.alive and host.alive):
        raise host.Withdrawn()               # turned off or removed meanwhile: nothing answered from it
    if value is None:
        return None
    _keep(kept, key, value)
    kept.flush()
    return host.ok(_shown(value), cache_seconds=60 if value.get('partial') else FRESH[kind])


def _shown(value):
    """What is answered of a kept value ("absent" is kept, never said)."""
    return {k: v for k, v in value.items() if k != 'absent'}


def groups(query, host):
    text = query.get('text') if isinstance(query, dict) else None
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100:
        return None
    text = ' '.join(text.split())
    key = 'groups.2:' + text.casefold()          # 2.1.0: answers of the earlier membership rule are never shown again
    _state['latest_search'] = key            # a newer, different search makes this one stop waiting
    host.superseded = lambda: _state['latest_search'] != key
    try:
        return _answer(host, key, 'groups', lambda client: _groups_live(text, client))
    except host.Superseded:
        return host.ok(dict(groups=[], partial=True), cache_seconds=0)   # replaced: nothing said, nothing kept


def group(request, host):
    ref = request.get('ref') if isinstance(request, dict) else None
    if not (isinstance(ref, dict) and ref.get('kind') == 'franchise' and KEY.fullmatch(str(ref.get('key')))):
        return None
    key = 'group.2:' + ref['key']                                                                    # 2.1.0 rule
    if request.get('progressive') is True:
        return _first_answer(host, key, ref)
    return _answer(host, key, 'group', lambda client: _group_live(ref, client))


def _first_answer(host, key, ref):
    """(2.2.0, #4) A progressive ask: a kept card (fresh, or last good while it is read again) is answered whole, as to
    any ask; else the card's first part (_group_first), said as continuing, never kept and never cached (cache_seconds
    0: the follow-up ask must reach this plugin). Identical progressive asks of one activation share one read."""
    kept = _facts(host)
    if kept.answer(key) is not None:
        return _answer(host, key, 'group', lambda client: _group_live(ref, client))
    host.gate.spacing(INTERVALS.get(host.settings.get('pace'), INTERVALS['standard']))
    limit, budget = CALLS['group']
    client = Client(host, limit, budget, kept)
    try:
        value = _coalesce(kept, key + '#first', lambda: _group_first(ref, client), client.deadline, host.BudgetExceeded)
    finally:
        kept.flush()
    if not (kept.alive and host.alive):
        raise host.Withdrawn()
    if value is None:
        return None
    return host.ok(_shown(value), cache_seconds=0)


# Versions (1.2.0, 2026-11-22): the other editions of ONE title, found by its exact id. A format made in many countries,
# a remake and its original, a film and its foreign-language version: Wikidata states each as its own work "based on"
# (P144) the original. versions({media_type, ids}) finds the title's item by an exact id (TMDB, else IMDb, else TheTVDB;
# exactly one item), then every identified work of the same kind based on the same original, and the original itself:
# each with its year, its country of origin and its original title. A title based on nothing has no versions here. The
# title's franchise card (group) is named too, so the whole franchise (its spin-offs, its films) opens from the title.
def _find_item(client, kind, ids):
    for scheme in ('tmdb', 'imdb', 'tvdb'):
        prop, value = IDS[scheme].get(kind), ids.get(scheme)
        if not prop or not isinstance(value, str) or not re.fullmatch(r'tt\d{5,10}|\d{1,10}', value):
            continue
        found, _ = client.search('haswbstatement:%s=%s' % (prop, value), 2)
        return (found[0], prop, value) if len(found) == 1 else (None, None, None)   # several items claim the id: none is taken
    return None, None, None


def _versions_live(kind, ids, client):
    qid, prop_used, value = _find_item(client, kind, ids)
    if not qid:
        return dict(versions=[], absent=True)
    own = client.facts([qid], True).get(qid) or {}
    if value not in [str(v) for v in _values(own, prop_used)]:
        raise ServiceError('another-item')   # the search's item does not state the asked id: a failure, never its editions
    originals = [v for v in _values(own, 'P144') if isinstance(v, str) and QID.fullmatch(v)][:6]
    roots = [qid] + [q for q in originals if q != qid]
    prop = IDS['tmdb'][kind]
    found, _ = client.search(_relates(roots, ('P144',)) + ' haswbstatement:' + prop, MAX_MEMBERS)
    wanted = [q for q in list(dict.fromkeys(originals + found)) if q != qid][:MAX_MEMBERS]
    partial = False
    try:
        facts = client.facts(wanted, True)
    except client.short:
        facts, partial = {q: client.kept.entity(q, True) for q in wanted}, True
    labels = {}
    try:
        labels = _labels(client, list(dict.fromkeys(originals + _country_ids([own] + list(facts.values())))))
    except client.short:
        partial = True
    out = []
    for q in wanted:
        f = facts.get(q)
        tmdb = (_values(f, prop) or [None])[0] if isinstance(f, dict) else None
        if not (isinstance(tmdb, str) and tmdb.isdigit() and f.get('l')) or any(v in PARTS for v in _values(f, 'P31')):
            continue                      # not identified as a title of this kind: not listed
        member = dict(title=f['l'], ref=dict(kind=kind, tmdb=int(tmdb)), wikidata=q)
        if _year(f):
            member['year'] = _year(f)
        if q in originals:
            member['original_work'] = True    # the work the others are based on
        out.append(_described(member, f, labels))
    out.sort(key=lambda m: (not m.get('original_work'), m.get('year') or 9999, m['title']))
    basis = next((labels.get(q) for q in originals if labels.get(q)), None)
    answer = dict(kind=kind, versions=out, own=_described(dict(title=own.get('l') or ''), own, labels))
    if basis:
        answer['basis'] = basis
    if out:
        answer['franchise'] = dict(ref=dict(kind='franchise', key=qid.lower()), title=basis or own.get('l') or 'Franchise')
    if partial:
        answer['partial'] = True
    return answer


def versions(query, host):
    kind = query.get('media_type') if isinstance(query, dict) else None
    ids = query.get('ids') if isinstance(query, dict) and isinstance(query.get('ids'), dict) else {}
    ids = {k: str(v) for k, v in ids.items() if k in IDS and isinstance(v, (str, int))}
    if kind not in ('movie', 'tvshow') or not ids:
        return None
    key = 'versions:%s:%s' % (kind, json.dumps(ids, sort_keys=True))
    return _answer(host, key, 'versions', lambda client: _versions_live(kind, ids, client))
