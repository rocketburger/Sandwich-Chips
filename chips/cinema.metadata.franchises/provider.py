"""Cross-media franchises for Cinema (optional metadata plugin). Data from Wikidata (CC0).

3.0.0 (2026-11-30): the accepted franchise model (core research/FRANCHISE-MODEL-PROPOSAL-R3-2026-11-30.md and its
amendment A1; R2 where R3 does not change it). Every rule is a property, a class hierarchy, a rank or a qualifier: no
franchise, title or alias is named anywhere in this plugin or its data. What it says is what the source states, at the
strength it states it (a film class or a TMDB movie id is the source's classification and identity, not proven release
history).

  groups({"text"})  Search: the seeds Wikidata's search gives for the words, each resolved to its ANCHOR(S): itself when
                    it is a group (a franchise, a film series, a series of works, a canon), else the franchises it states
                    (P8345), else the groups it is part of (P179 / P361). One candidate per anchor; candidates are NEVER
                    merged (a crossover's seed states two franchises: two candidates, each saying it is `connected`).
                    3.1.2: when every seed is read and none leads to a candidate, the words once more among GROUPS of
                    works only (FALLBACK_HITS, within FALLBACK_REQUESTS of its own), each resolved as a seed.
  group({"ref", "progressive"?, "cursor"?})
                    One anchor's card. Identity is the anchor ({kind: franchise, key: q<anchor>}; a setting's own scope
                    q<id>-setting), never the words. Admission: a group node (class closure, never a television series
                    or a season) joins the scope by P8345 = the anchor, P361 = an admitted group or the anchor's / a
                    group's P527; a member is a film or series work stating P8345 = the anchor, P179 / P361 = an admitted
                    group, or listed in a group's P527. Episodes and seasons (class closure; part evidence first, A1) are
                    parts under their parent series; a missing parent is unresolved, never standalone; an explicit
                    "no value" series makes a standalone member. Retrieval is paged and resumable: each ask does a bounded
                    step over a retained frontier and says `continues` with an opaque `cursor`; coverage is stated; a
                    total safety ceiling ends it honestly.
  versions({media_type, ids})
                    A title's related works, each with its relation, direction and evidence (`related`, minor 3); the
                    legacy `versions` list holds ONLY works with explicit version / edition evidence (P629, P747, or a
                    P144 whose kind is a version by the vocabulary), so older readers' "Other editions" is true.

Every answer also carries a SAFE LEGACY representation for older readers (R3 section 1): `series` from an admitted
membership; `basis` for films (based on), for television series only with version evidence; `basis_of` only on the
original of stated versions; `part_of` for films only; `unidentified` counts what cannot be opened; `partial` while
coverage is incomplete.

Requests: HTTPS GET to www.wikidata.org only, through the host's fetch and ONE serial gate (the manifest's pace: one in
flight, at most 150 a minute, "gentle" 60), this plugin's own User-Agent; a 429 / 503 / maxlag cooldown kept in full
(cinema_host). Each call has its own request and time bound; a round of a card at most ROUND_REQUESTS.

Lifetime: each turn-on is an ACTIVATION; a withdrawn one makes no request, keeps nothing and answers nothing. Cursors
belong to the activation that made them (at most CURSORS_MAX, CURSOR_IDLE seconds idle).

Data kept: the facts this plugin uses of each item it read (label, the statements of the properties it uses with their
rank, qualifiers that matter and date precision), search pages, and last complete answers. No key, no account."""
import collections
import json
import os
import re
import threading
import time
import uuid

API = 'https://www.wikidata.org/w/api.php'
CONTACT = 'https://github.com/rocketburger'       # the maintainer's public profile (a reachable contact)


def _packaged_version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'manifest.json'), encoding='utf-8') as stream:
            return str(json.load(stream).get('version') or 'unknown')
    except (OSError, ValueError):
        return 'unknown'


VERSION = _packaged_version()
USER_AGENT = 'Sandwich-Franchises/%s (%s)' % (VERSION, CONTACT)
HEADERS = {'User-Agent': USER_AGENT}
RULE = 'franchise/3'

QID = re.compile(r'Q[1-9]\d{0,10}')
KEY = re.compile(r'(q[1-9]\d{0,10})(?:-(setting))?|q[1-9]\d{0,10}(?:\.q[1-9]\d{0,10}){1,4}')
CURSOR = re.compile(r'v3\.[0-9a-f]{32}')

# ---- what is read -------------------------------------------------------------------------------------------------------
IDS = {'tmdb': {'movie': 'P4947', 'tvshow': 'P4983'}, 'imdb': {'movie': 'P345', 'tvshow': 'P345'}, 'tvdb': {'tvshow': 'P4835'}}
KEPT = ('P31', 'P279', 'P8345', 'P179', 'P361', 'P527', 'P144', 'P4969', 'P2512', 'P629', 'P747', 'P5059', 'P155', 'P156', 'P1434',
        'P577', 'P580', 'P4947', 'P4983', 'P345', 'P4835', 'P495', 'P1476', 'P11805')
QUALIFIERS = ('P1545', 'P291', 'P2241', 'P3831', 'P1552')
TIMES = ('P577', 'P580')
COLLECTION = 'P11805'

# ---- the vocabulary (verified on Wikidata: core research/franchise-model-2026-11-30/probe5.json) ------------------------
FILM, TV_FILM, TV_SERIES, MINISERIES = 'Q11424', 'Q506240', 'Q5398426', 'Q1259759'
EPISODE, SEASONS = 'Q1983062', ('Q3464665', 'Q70990126')
SERIES_OF_WORKS, FRANCHISE, CANON = 'Q7725310', 'Q196600', 'Q53815'
UNIVERSE = 'Q559618'
UNFINISHED = ('Q18011171', 'Q2910675')       # unfinished or abandoned film project; unfinished creative work
FILM_PROJECT = 'Q18011172'
KIND_CLASSES = {'Q104840802': 'remake_of', 'Q240862': 'cut_of', 'Q1257444': 'adaptation_of', 'Q101716172': 'adaptation_of',
                'Q1213562': 'adaptation_of', 'Q1407219': 'version_of'}
SPINOFF_CLASS = 'Q1186399'
OBSOLETE = 'Q107356532'
# The verified superclass edges of the vocabulary classes (probe5): the closure needs no request for them.
EDGES = {TV_FILM: [FILM], 'Q21191270': [EPISODE], 'Q21664088': [EPISODE], 'Q1261214': [EPISODE], 'Q24856': [SERIES_OF_WORKS, FRANCHISE],
         'Q13593818': ['Q24856'], 'Q130371093': ['Q24856', FRANCHISE], CANON: [SERIES_OF_WORKS], 'Q867335': [SERIES_OF_WORKS],
         'Q47306921': [UNIVERSE], FILM_PROJECT: [FILM], 'Q18011171': [FILM_PROJECT], 'Q104840802': [FILM], 'Q240862': [FILM],
         'Q1257444': [FILM]}
# Where the closure stops: the role classes (nothing above them changes the role) and the general superclasses of the
# vocabulary roots (probe5: a class reaching one of them without a root cannot reach a root above it).
TERMINAL = {FILM, TV_SERIES, MINISERIES, EPISODE, SERIES_OF_WORKS, FRANCHISE, UNIVERSE, 'Q2910675'} | set(SEASONS)
STOPS = {'Q2431196', 'Q15416', 'Q11578774', 'Q17537576', 'Q17489659', 'Q20937557', 'Q15621286', 'Q108764372', 'Q7724161', 'Q10301427',
         'Q4502142', 'Q10688145', 'Q386724', 'Q35120', 'Q16887380'}
# 3.0.0 (2026-11-30, measured on public Wikidata, research/franchise-model-impl-2026-11-30): general classes the Search's
# seeds reach that are neither screen works nor groups of works and have no vocabulary root above them. Walking above
# them spent the Search's whole request limit ("Star Wars": a brand; "Alien": a video game, fictional entities):
# brand, intangible entity, video game, product, software, game, object, written work, literary work, work of art,
# artificial object, fictional entity, fictional object, collection.
STOPS |= {'Q431289', 'Q7048977', 'Q7889', 'Q2424752', 'Q7397', 'Q11410', 'Q488383', 'Q47461344', 'Q7725634', 'Q838948',
          'Q16686448', 'Q14897293', 'Q15706911', 'Q2668072'}
VOCAB_LABELS = {FILM: 'film', TV_FILM: 'television film', TV_SERIES: 'television series', MINISERIES: 'miniseries', EPISODE: 'episode',
                'Q3464665': 'television series season', 'Q70990126': 'creative work season', SERIES_OF_WORKS: 'series of creative works',
                'Q24856': 'film series', 'Q13593818': 'film trilogy', 'Q130371093': 'film franchise', FRANCHISE: 'media franchise',
                CANON: 'canon', 'Q867335': 'literary cycle', UNIVERSE: 'fictional universe', 'Q47306921': 'fictional parallel universe',
                FILM_PROJECT: 'film project', 'Q18011171': 'unfinished or abandoned film project', 'Q1261214': 'television special',
                'Q21191270': 'television series episode', 'Q21664088': 'two-part episode'}
FORMS = {'Q202866': 'animated film', TV_FILM: 'television film', MINISERIES: 'miniseries', 'Q336144': 'fan film', 'Q2297927': 'parody film',
         'Q581714': 'animated series', 'Q117467246': 'animated series', 'Q93204': 'short film', 'Q1261214': 'television special'}
# Retrieval prefilters (what a search can test: direct statements). Coverage says what they cannot find.
SCREEN = ' haswbstatement:P4947|P4983|P31=%s|P31=%s|P31=%s|P31=%s|P31=%s|P31=Q18011171' % (FILM, TV_SERIES, TV_FILM, FILM_PROJECT, MINISERIES)
GROUPISH = ' haswbstatement:' + '|'.join('P31=%s' % c for c in ('Q24856', SERIES_OF_WORKS, 'Q13593818', 'Q130371093', CANON, FRANCHISE, 'Q867335'))

# ---- bounds (initial; measured, not promised) ---------------------------------------------------------------------------
BATCH, LABEL_BATCH, PAGE, SEEDS = 5, 50, 50, 5
FIRST_REQUESTS, ROUND_REQUESTS, LEGACY_REQUESTS = 3, 8, 19
CEILING_REQUESTS, CEILING_ITEMS = 300, 2000
CURSORS_MAX, CURSOR_IDLE = 8, 600.0
NO_PROGRESS_ROUNDS = 3
# versions 40 (3.1.0, 2026-11-30 review): its related works' own classes are read too (5 entities a request: 40 targets
# are 8 requests, their classes a few more); still within its 30 s, at the declared pace.
CALLS = {'groups': (12, 20.0), 'group': (19, 40.0), 'versions': (40, 30.0)}
# 3.1.2 (2026-11-30, measured: core research/franchise-search-reach-2026-11-30): when a Search's seeds are read in full and
# lead to no franchise, the words are looked for among GROUPS of works only (one search with the group-class prefilter,
# at most FALLBACK_HITS hits), within this many requests of its own (the search, the hits' facts, a probe each). It is
# not spent when the seeds offer a candidate, or when they could not all be read.
FALLBACK_HITS, FALLBACK_REQUESTS = 3, 5

INTERVALS = {'standard': 0.4, 'gentle': 1.0}
RETRIES = 2
# Wikidata's JSON errors that ask a client to slow down: backed off through the shared gate (every caller waits), asked
# again within the call's budget, else answered rate_limited with its wait. 3.1.0 (2026-11-30 code review, measured on
# public Wikidata: research/franchise-model-impl-2026-11-30/review-1): the search backend answers
# "cirrussearch-too-busy-error" when it is overloaded; it was a hard failure (provider_failed), and a title card showed no
# related works for it.
TRANSIENT_CODES = ('maxlag', 'ratelimited', 'cirrussearch-too-busy-error')
FRESH = {'entity': 7 * 86400, 'query': 3600, 'groups': 86400, 'group': 21600, 'versions': 21600}
KEEP = 30 * 86400
LIMITS = {'entities': 6000, 'queries': 1200, 'answers': 300}
SCHEMA = 4                    # 3.0.0: statements keep rank, qualifiers and precision; older kept facts are read again
# The derived answers' model (their keys: group.<n>: / versions.<n>:). 4 (3.1.0, 2026-11-30 code review): related works
# by their own kind with via and coverage; a group kept WHOLE (bounded per answer), admitted counted once. An answer kept
# under an older key (truncated lists, double counts, refs of the asked title's kind) is never read, fresh or stale: it
# ages out of the store. The raw facts (entities, searches; SCHEMA) are unchanged and reused.
ANSWER_MODEL = 4
# The Search answers' own key (groups.<n>:), versioned apart from the group and related-works answers. 4 (3.1.2): a "no
# franchise" from before the reach fix is never served. 5 (3.1.3): the probe cap is said (partial or failed); a complete
# answer or a "no franchise" kept by 3.1.2 for words whose anchors the cap left unprobed is never served, fresh or stale.
# Older Search answers age out of the store; no other answer and no raw fact changes.
SEARCH_MODEL = 5
STALE_SECONDS = 120
_mono, _wall = time.monotonic, time.time
STATS = dict(requests=0, withdrawn=0, throttled=0, answer_hits=0, entity_hits=0, query_hits=0, coalesced=0, stale=0, refreshed=0, errors={})


class ServiceError(Exception):
    retry_after = 60


# ---- kept facts ----------------------------------------------------------------------------------------------------------
class Facts(object):
    """What ONE ACTIVATION keeps (in memory, and in Cinema's data store when it has one). Withdrawn: it keeps nothing."""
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
                return
            entry['t'] = _wall()
            self.items[name][key] = entry
            self.dirty.add(name)

    def entity(self, qid, claims=True):
        entry = self._get('entities', qid, FRESH['entity'])
        if entry is None or (claims and entry.get('s') is None and not entry.get('m')):
            return None
        return entry

    def put_entity(self, qid, raw, claims):
        if not isinstance(raw, dict) or 'missing' in raw:
            self._put('entities', qid, dict(m=1))
            return
        if not claims:
            if self.entity(qid, True) is not None:
                return
            self._put('entities', qid, dict(l=_label(raw), s=None))
            return
        kept = {}
        for prop in KEPT:
            out = [s for s in (_statement(prop, c) for c in (raw.get('claims') or {}).get(prop) or []) if s is not None]
            if out:
                kept[prop] = out[:60]
        self._put('entities', qid, dict(l=_label(raw), s=kept, r=raw.get('lastrevid') if type(raw.get('lastrevid')) is int else None))

    def query(self, key):
        entry = self._get('queries', key, FRESH['query'])
        return entry.get('v') if entry is not None else None

    def put_query(self, key, value):
        self._put('queries', key, dict(v=value))

    def answer(self, key):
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
            if store is not None:
                for name, blob in blobs.items():
                    try:
                        if not store.put(name, blob):
                            self.dirty.add(name)
                    except Exception:
                        pass


def _time(v):
    """A Wikidata time as 'YYYY' / 'YYYY-MM' / 'YYYY-MM-DD' at its own precision; None below a year."""
    if not isinstance(v, dict) or not isinstance(v.get('time'), str):
        return None
    m = re.match(r'([+-])(\d{4,})-(\d\d)-(\d\d)', v['time'])
    if not m or m.group(1) == '-':
        return None
    p = v.get('precision')
    year = m.group(2)[-4:]
    if p is None:                    # no precision stated (never from Wikidata itself): what the time string itself states
        p = 9 if m.group(3) == '00' else 10 if m.group(4) == '00' else 11
    if p == 9:
        return year
    if p == 10:
        return '%s-%s' % (year, m.group(3))
    if p == 11:
        return '%s-%s-%s' % (year, m.group(3), m.group(4))
    return None


def _snak_value(prop, snak):
    if not isinstance(snak, dict):
        return None
    if snak.get('snaktype') == 'novalue':
        return '!none'
    if snak.get('snaktype') == 'somevalue':
        return '!some'
    v = (snak.get('datavalue') or {}).get('value')
    if isinstance(v, dict) and 'id' in v:
        return v['id'] if QID.fullmatch(str(v['id'])) else None
    if prop in TIMES or (isinstance(v, dict) and 'time' in v):
        return _time(v)
    if isinstance(v, dict) and isinstance(v.get('text'), str):
        return v['text'][:200]
    return v if isinstance(v, (str, int)) else None


def _statement(prop, claim):
    """[value, rank, qualifiers?] with rank p (preferred) / n / d (deprecated)."""
    if not isinstance(claim, dict):
        return None
    value = _snak_value(prop, claim.get('mainsnak'))
    if value is None:
        return None
    rank = {'preferred': 'p', 'deprecated': 'd'}.get(claim.get('rank'), 'n')
    quals = {}
    for qp in QUALIFIERS:
        vals = [_snak_value(qp, s) for s in (claim.get('qualifiers') or {}).get(qp) or []]
        vals = [str(x) for x in vals if x is not None]
        if vals:
            quals[qp] = vals[:6]
    return [value, rank, quals] if quals else [value, rank]


def _label(entity):
    labels = (entity or {}).get('labels') or {}
    for lang in ('en', 'mul'):
        v = (labels.get(lang) or {}).get('value')
        if isinstance(v, str) and v.strip():
            return v.strip()[:120]
    return None


def _stmts(f, prop, deprecated=False):
    return [s for s in ((f or {}).get('s') or {}).get(prop) or [] if deprecated or s[1] != 'd']


def _vals(f, prop):
    return [s[0] for s in _stmts(f, prop) if s[0] not in ('!none', '!some')]


def _qids(f, prop):
    return [v for v in _vals(f, prop) if isinstance(v, str) and QID.fullmatch(v)]


def _novalue(f, prop):
    return any(s[0] == '!none' for s in _stmts(f, prop))


def _qual(s, qp):
    return (s[2] if len(s) > 2 else {}).get(qp) or []


# ---- lifetime ------------------------------------------------------------------------------------------------------------
_state = dict(current=None, latest_search=None)
_inflight, _refreshing, _inflight_lock = {}, set(), threading.Lock()
_cursors = collections.OrderedDict()        # (facts id, cursor id) -> State


def start(host):
    old = _state['current']
    if old is not None:
        old.withdraw()
    _state['current'] = host.local['facts'] = Facts(host.store)


def stop():
    old, _state['current'] = _state['current'], None
    if old is not None:
        old.withdraw()
        with _inflight_lock:
            for k in [k for k in _cursors if k[0] == old.id]:
                del _cursors[k]


def _facts(host):
    with _inflight_lock:
        kept = host.local.get('facts')
        if kept is None:
            kept = host.local['facts'] = Facts(host.store)
        return kept


def cursor_count():
    with _inflight_lock:
        return len(_cursors)


class Client(object):
    """One call's requests: its own count and deadline, through the host's gate."""

    def __init__(self, host, limit, budget, kept):
        self.host, self.limit, self.requests, self.kept = host, limit, 0, kept
        self.deadline = host.deadline = min(host.deadline, _mono() + budget)
        self.short = (host.BudgetExceeded, host.RateLimited)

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
                STATS['withdrawn'] += 1
                raise
            except self.host.RateLimited:
                STATS['throttled'] += 1
                raise
            except Exception as exc:
                status = getattr(exc, 'code', None)
                if not isinstance(status, str):
                    key = 'http-%d' % status if type(status) is int else type(exc).__name__[:40]
                    STATS['errors'][key] = STATS['errors'].get(key, 0) + 1
                raise
            error = data.get('error') if isinstance(data, dict) else None
            if not isinstance(error, dict):
                return data
            code = re.sub(r'[^a-z0-9_-]', '', str(error.get('code')).lower())[:60] or 'unknown'
            STATS['errors'][code] = STATS['errors'].get(code, 0) + 1
            if code not in TRANSIENT_CODES:
                raise ServiceError(code)
            if not self.host.alive:
                raise self.host.Withdrawn()
            seconds = self.host.gate.throttle()
            STATS['throttled'] += 1
            attempts += 1
            if attempts > RETRIES or self.host.priority == self.host.BACKGROUND or _mono() + seconds > self.deadline:
                raise self.host.RateLimited(seconds)

    def facts(self, ids, claims=True):
        need = [q for q in ids if self.kept.entity(q, claims) is None]
        STATS['entity_hits'] += len(ids) - len(need)
        size = BATCH if claims else LABEL_BATCH
        for i in range(0, len(need), size):
            chunk = need[i:i + size]
            data = self.get(action='wbgetentities', ids='|'.join(chunk), props='labels|claims|info' if claims else 'labels|info', languages='en|mul')
            if not isinstance(data, dict):
                raise ServiceError('not an answer')
            entities = data.get('entities') or {}
            for q in chunk:
                self.kept.put_entity(q, entities.get(q), claims)
        return {q: self.kept.entity(q, claims) for q in ids}

    def page(self, query, offset, limit=PAGE):
        """(hits, total) of one search page, kept."""
        key = json.dumps(['page', query, offset, limit])
        held = self.kept.query(key)
        if held is not None:
            STATS['query_hits'] += 1
            return held[0], held[1]
        params = dict(action='query', list='search', srsearch=query, srlimit=limit, srnamespace=0, srinfo='totalhits')
        if offset:
            params['sroffset'] = offset
        data = self.get(**params)
        if not isinstance(data, dict) or not isinstance(data.get('query'), dict):
            raise ServiceError('not a search answer')
        found = data['query']
        hits = [h.get('title') for h in found.get('search') or [] if isinstance(h, dict) and QID.fullmatch(str(h.get('title')))]
        total = (found.get('searchinfo') or {}).get('totalhits')
        total = total if type(total) is int else len(hits) + offset
        self.kept.put_query(key, [hits, total])
        return hits, total

    def seeds(self, text):
        key = json.dumps(['seeds', text.casefold()])
        held = self.kept.query(key)
        if held is not None:
            return held
        data = self.get(action='wbsearchentities', search=text, language='en', uselang='en', type='item', limit=SEEDS)
        seeds = [s.get('id') for s in (data or {}).get('search') or [] if isinstance(s, dict) and QID.fullmatch(str(s.get('id')))][:SEEDS]
        self.kept.put_query(key, seeds)
        return seeds


# ---- classes ------------------------------------------------------------------------------------------------------------
def _closure(kept, classes):
    """(markers reached, unread class ids) of these classes' superclass closure: the vocabulary edges, else kept facts."""
    reached, unread, seen = set(), [], set()
    frontier = list(classes)
    while frontier:
        c = frontier.pop()
        if c in seen:
            continue
        seen.add(c)
        if c in VOCAB_LABELS or c in KIND_CLASSES or c in UNFINISHED or c == SPINOFF_CLASS:
            reached.add(c)
        if c in TERMINAL or c in STOPS:
            continue
        if c in EDGES:
            frontier.extend(EDGES[c])
            continue
        f = kept.entity(c, True)
        if f is None:
            unread.append(c)
            continue
        frontier.extend(_qids(f, 'P279'))
    return reached, unread


def _role(kept, f):
    """A1: the role from ALL non-deprecated classes together, part evidence first. (role, kind, markers, unread)."""
    classes = _qids(f, 'P31')
    markers, unread = _closure(kept, classes)
    if unread:
        return 'unresolved_class', None, markers, unread
    if EPISODE in markers:
        return 'episode', None, markers, []
    if markers & set(SEASONS):
        return 'season', None, markers, []
    if TV_SERIES in markers or MINISERIES in markers:
        return 'series', None, markers, []
    if FILM in markers:
        return 'film', None, markers, []
    if CANON in markers:
        return 'group', 'canon', markers, []
    if SERIES_OF_WORKS in markers or FRANCHISE in markers:
        return 'group', 'franchise' if FRANCHISE in classes else 'series', markers, []
    if UNIVERSE in markers:
        return 'setting', None, markers, []
    return 'other', None, markers, []


def _class_label(kept, f):
    for c in _qids(f, 'P31'):
        if c in VOCAB_LABELS:
            return VOCAB_LABELS[c]
        e = kept.entity(c, False)
        if e and e.get('l'):
            return e['l'][:80]
    return None


# ---- dates and status ---------------------------------------------------------------------------------------------------
def _date_key(value):
    parts = value.split('-')
    return (int(parts[0]), int(parts[1]) if len(parts) > 1 else 13, int(parts[2]) if len(parts) > 2 else 32)


def _effective(f, prop):
    """(value, territory id or None) of the earliest date: contexts by territory (P291; unqualified its own), deprecated
    dropped and preferred over normal WITHIN a context, then the earliest across contexts. None when none."""
    contexts = {}
    for s in _stmts(f, prop):
        if not isinstance(s[0], str) or not re.fullmatch(r'\d{4}(-\d\d){0,2}', s[0]):
            continue
        ctx = tuple(sorted(_qual(s, 'P291')))
        contexts.setdefault(ctx, []).append(s)
    best = None
    for ctx, stmts in contexts.items():
        chosen = [s for s in stmts if s[1] == 'p'] or stmts
        for s in chosen:
            k = _date_key(s[0])
            if best is None or k < best[0]:
                best = (k, s[0], ctx[0] if ctx else None)
    return (best[1], best[2]) if best else (None, None)


def _date(f, role):
    order = ('P580', 'P577') if role == 'series' else ('P577', 'P580')
    for prop in order:
        value, territory = _effective(f, prop)
        if value:
            precision = {1: 'year', 2: 'month', 3: 'day'}[len(value.split('-'))]
            out = dict(value=value, precision=precision, basis='started' if prop == 'P580' else 'published')
            if territory:
                out['territory'] = dict(source='wikidata', id=territory)
            return out
    return None


def _past(date):
    today = time.gmtime(_wall())
    y, m, d = _date_key(date['value'])
    if date['precision'] == 'year':
        return y < today.tm_year
    if date['precision'] == 'month':
        return (y, m) < (today.tm_year, today.tm_mon)
    return (y, m, d) <= (today.tm_year, today.tm_mon, today.tm_mday)


def _status(f, date, markers):
    """(status, reasons): released only on a current past date; everything else unresolved, with each fact."""
    reasons = []
    if markers & set(UNFINISHED):
        reasons.append(dict(code='class_unfinished_project', text='the source classes it as unfinished or abandoned'))
    obsolete = [s for p in TIMES for s in _stmts(f, p, deprecated=True) if s[1] == 'd' and OBSOLETE in _qual(s, 'P2241')]
    if obsolete and not date:
        reasons.append(dict(code='date_obsolete', text='its stated release date (%s) is deprecated as obsolete' % obsolete[0][0],
                            evidence=dict(property='P577', rank='deprecated', qualifier='P2241')))
    if date and not _past(date):
        reasons.append(dict(code='future_date', text='a future date is stated: %s' % date['value']))
    if not date and not obsolete:
        reasons.append(dict(code='no_date', text='no date or status stated'))
    if date and _past(date) and not reasons:
        return 'released', []
    return 'unresolved', reasons


def _usable_id(f, kind):
    prop = IDS['tmdb'][kind]
    for v in _vals(f, prop):
        if isinstance(v, str) and v.isdigit() and 0 < int(v) < 10 ** 10:
            return int(v)
    return None


def _any_deprecated_id(f):
    return any(s[1] == 'd' for p in ('P4947', 'P4983') for s in _stmts(f, p, deprecated=True))


# ---- the card's traversal state ------------------------------------------------------------------------------------------
class State(object):
    """One card's retained frontier (R3 section 4): groups to expand, search pages, items to read, parents to look for;
    what is admitted and why. Kept per activation and cursor; rebuilt from kept facts after a restart."""

    def __init__(self, key, anchor, scope):
        self.key, self.anchor, self.scope, self.rule = key, anchor, scope, RULE
        self.groups = collections.OrderedDict()     # admitted group id -> depth
        self.group_queue = collections.deque()      # groups whose searches are not made yet
        self.searches = collections.deque()         # [query, offset, total or None, purpose]
        self.queue = collections.deque()            # item ids to read
        self.queued = set()
        self.classified = set()
        self.has_parts = {}                         # item id -> parent ids that list it in P527
        self.parent_search = collections.deque()    # episodes whose parent is searched by P527
        self.parent_searched = set()
        self.requests = 0
        self.candidates = 0
        self.no_progress = 0
        self.restarted = False
        self.stopped = None
        self.waiting = None
        self.waiting_exc = None
        self.used = _mono()
        self.rejected = collections.Counter()
        self.conflicts = []
        self.not_counted = {}

    def enqueue(self, q):
        if isinstance(q, str) and QID.fullmatch(q) and q not in self.queued:
            self.queued.add(q)
            self.queue.append(q)
            self.candidates += 1

    def admit_group(self, q, depth):
        if q in self.groups:
            return
        self.groups[q] = depth
        self.group_queue.append(q)


def _group_queries(state, g):
    """The searches that expand group g in this scope: its screen works, and its group nodes."""
    if state.scope == 'setting':
        return [('haswbstatement:P1434=%s' % g) + SCREEN] if g == state.anchor else []
    member = 'haswbstatement:' + '|'.join('%s=%s' % (p, g) for p in (('P8345', 'P179', 'P361') if g == state.anchor else ('P179', 'P361')))
    groupish = 'haswbstatement:' + '|'.join('%s=%s' % (p, g) for p in (('P8345', 'P361') if g == state.anchor else ('P361',)))
    return [member + SCREEN, groupish + GROUPISH]


def _new_state(kept, key, anchor, scope):
    st = State(key, anchor, scope)
    st.admit_group(anchor, 0)
    st.enqueue(anchor)
    return st


def _in_scope(state, f, q):
    """Which stated relation admits this item (None: none). Franchise / group scope: P8345 = the anchor, P179 / P361 = an
    admitted group, or a group's P527 lists it; a setting's scope: P1434 = the setting."""
    if state.scope == 'setting':
        return 'setting' if state.anchor in _qids(f, 'P1434') else None
    if state.anchor in _qids(f, 'P8345'):
        return 'franchise'
    if any(t in state.groups for t in _qids(f, 'P179')):
        return 'series'
    if any(t in state.groups for t in _qids(f, 'P361')):
        return 'part_of'
    if any(p in state.groups for p in state.has_parts.get(q, ())):
        return 'has_part'
    return None


def _step(state, client, kept):
    """One unit of work, or False when nothing is left. Order: classes of items in hand, items to read, searches,
    group expansion, parent searches."""
    # classes needed by items already read
    need = []
    for q in list(state.queued):
        f = kept.entity(q, True)
        if f is None or f.get('m') or q in state.classified:
            continue
        _, _, _, unread = _role(kept, f)
        need.extend(c for c in unread if c not in need)
        if len(need) >= BATCH:
            break
    if need:
        client.facts(need[:BATCH], True)
        return True
    unread = [q for q in state.queue if kept.entity(q, True) is None]
    if unread:
        batch = unread[:BATCH]
        client.facts(batch, True)
        for q in batch:
            try:
                state.queue.remove(q)
            except ValueError:
                pass
        return True
    state.queue.clear()
    if state.searches:
        spec = state.searches[0]
        hits, total = client.page(spec[0], spec[1])
        spec[2] = total
        for q in hits:
            state.enqueue(q)
        spec[1] += PAGE
        if spec[1] >= total or not hits:
            state.searches.popleft()
        return True
    if state.group_queue:
        g = state.group_queue.popleft()
        for query in _group_queries(state, g):
            state.searches.append([query, 0, None, g])
        gf = kept.entity(g, True)
        for part in _qids(gf, 'P527'):
            state.has_parts.setdefault(part, set()).add(g)
            state.enqueue(part)
        return 'free'
    if state.parent_search:
        chunk = [state.parent_search.popleft() for _ in range(min(10, len(state.parent_search)))]
        query = 'haswbstatement:' + '|'.join('P527=%s' % q for q in chunk)
        hits, _ = client.page(query, 0)
        for q in chunk:
            state.parent_searched.add(q)
        for h in hits:
            state.enqueue(h)
            hf = kept.entity(h, True)
            if hf:
                for part in _qids(hf, 'P527'):
                    state.has_parts.setdefault(part, set()).add(h)
        return True
    conn = _connection_needs(state, kept)
    if conn:
        client.facts(conn[:BATCH], True)
        return True
    labels = _label_needs(state, kept)
    if labels:
        client.facts(labels[:LABEL_BATCH], False)
        return True
    return False


CONNECTION_PROPS = (('P144', 'based_on', 'to'), ('P4969', 'derivative', 'from'), ('P2512', 'spin_off', 'from'), ('P629', 'version_of', 'to'),
                    ('P747', 'has_version', 'from'), ('P155', 'follows', 'to'), ('P156', 'followed_by', 'from'))
CONNECTIONS_MAX = 60


def _connection_needs(state, kept):
    """The members' one-hop targets outside this scope (the connections), and their classes, not read yet: read so a
    connected work says truthfully whether it opens as a title (its class and TMDB id). At most CONNECTIONS_MAX targets.
    3.1.3 (measured: core research/cold-read-2026-11-30): a target's own facts are always read (its label and ids), its
    class tree only when it states a usable TMDB id (`_candidate`, as for related works): a target without one never
    opens, whatever its classes, so they decide nothing in its row. A class a usable-id target needs is still read."""
    need, seen = [], set()
    for q in sorted(state.classified, key=_qnum):
        f = kept.entity(q, True)
        if not f or f.get('m') or not _in_scope(state, f, q):
            continue
        for prop, _, _ in CONNECTION_PROPS:
            for t in _qids(f, prop):
                if t in state.groups or t in state.classified or t in seen:
                    continue
                seen.add(t)
                if len(seen) > CONNECTIONS_MAX:
                    return need
                tf = kept.entity(t, True)
                if tf is None:
                    need.append(t)
                elif _candidate(tf):
                    need.extend(c for c in _role(kept, tf)[3] if c not in need)
    return need


def _label_needs(state, kept):
    """The names the card shows for its members' relation targets and countries, not read yet (labels only)."""
    need = []
    for q in sorted(state.classified, key=_qnum):
        f = kept.entity(q, True)
        if not f or f.get('m') or not _in_scope(state, f, q):
            continue
        for prop in ('P8345', 'P179', 'P361', 'P144', 'P629', 'P747', 'P1434', 'P155', 'P156', 'P495'):
            for t in _qids(f, prop):
                if t not in need and kept.entity(t, False) is None:
                    need.append(t)
    return need


def _classify(state, kept):
    """Every read item: admitted groups and settings join; parts' parents are looked for; P179 / P361 / P1434 targets of
    members are read (to admit, or to tell a conflict). Repeats until nothing new is admitted."""
    changed = True
    while changed:
        changed = False
        for q in list(state.queued):
            f = kept.entity(q, True)
            if f is None or f.get('m'):
                continue
            # a group's P527 makes its parts candidates (and their parent known)
            for part in _qids(f, 'P527'):
                state.has_parts.setdefault(part, set()).add(q)
            role, kind, _, unread = _role(kept, f)
            if unread:
                continue
            how = _in_scope(state, f, q) if q != state.anchor else 'anchor'
            if role == 'group' and how in ('anchor', 'franchise', 'part_of', 'has_part') and q not in state.groups:
                state.admit_group(q, state.groups.get(next(iter(_qids(f, 'P361')), state.anchor), 0) + 1)
                changed = True
            if q in state.classified:
                continue
            state.classified.add(q)
            if role in ('film', 'series', 'episode') and how:
                for t in _qids(f, 'P179') + _qids(f, 'P361') + _qids(f, 'P1434'):
                    state.enqueue(t)
                if role == 'episode' and not _novalue(f, 'P179') and not _qids(f, 'P179') and not _qids(f, 'P361') \
                        and not state.has_parts.get(q) and q not in state.parent_searched:
                    state.parent_search.append(q)


def _run(state, client, kept, budget):
    """A bounded round: work until the budget is spent or nothing is left. Progress (units done) is returned."""
    done = 0
    while True:
        if state.requests + client.requests >= CEILING_REQUESTS or state.candidates >= CEILING_ITEMS:
            if _pending(state, kept):
                state.stopped = 'safety_ceiling'
            break
        if client.requests >= budget:
            break
        before = client.requests
        try:
            step = _step(state, client, kept)
        except client.host.RateLimited as exc:
            state.waiting = getattr(exc, 'wait', None) or getattr(exc, 'seconds', None) or 5
            state.waiting_exc = exc
            break
        except client.host.BudgetExceeded:
            break
        _classify(state, kept)
        if step is False:
            break
        done += 1
    state.requests += client.requests
    return done


def _pending(state, kept):
    unread = sum(1 for q in state.queue if kept.entity(q, True) is None)
    classes = sum(1 for q in state.queued if kept.entity(q, True) and not kept.entity(q, True).get('m') and _role(kept, kept.entity(q, True))[3])
    return (unread + classes + len(state.searches) + len(state.group_queue) + len(state.parent_search) + len(_connection_needs(state, kept))
            + len(_label_needs(state, kept)))


# ---- the answer ---------------------------------------------------------------------------------------------------------
def _target(kept, q):
    out = dict(source='wikidata', id=q)
    e = kept.entity(q, False)
    if e and e.get('l'):
        out['label'] = e['l']
    return out


def _relations(state, kept, q, f, members):
    rel = []
    for t in _qids(f, 'P8345'):
        rel.append(dict(kind='franchise', target=_target(kept, t)))
    for s in _stmts(f, 'P179'):
        if isinstance(s[0], str) and QID.fullmatch(s[0]) and s[0] in state.groups:
            r = dict(kind='series', target=_target(kept, s[0]))
            ords = _qual(s, 'P1545')
            if ords:
                r['ordinal'] = ords[0][:16]
            rel.append(r)
    for t in _qids(f, 'P361'):
        if t in state.groups:
            rel.append(dict(kind='part_of', target=_target(kept, t)))
    for t in _qids(f, 'P144'):
        rel.append(dict(kind='based_on', target=_target(kept, t)))
    for t in _qids(f, 'P629'):
        rel.append(dict(kind='version_of', target=_target(kept, t)))
    for t in _qids(f, 'P747'):
        rel.append(dict(kind='has_version', target=_target(kept, t)))
    for t in _qids(f, 'P1434'):
        rel.append(dict(kind='setting', target=_target(kept, t)))
    for t in _qids(f, 'P155'):
        rel.append(dict(kind='follows', target=_target(kept, t)))
    for t in _qids(f, 'P156'):
        rel.append(dict(kind='followed_by', target=_target(kept, t)))
    # spin-off: stated by the original (P2512), read on it
    for o in members:
        of = kept.entity(o, True)
        if of and q in _qids(of, 'P2512'):
            rel.append(dict(kind='spin_off_of', target=_target(kept, o)))
    return rel[:24]


def _numbering(ordinals):
    """The validity of a parent's numbering from its members' ordinals (None: a member without one)."""
    if not ordinals:
        return 'none'
    values = [o for o in ordinals if o is not None]
    if not values:
        return 'none'
    if any(not re.fullmatch(r'\d+(\.\d+)?', o) for o in values):
        return 'non_numeric'
    if len(set(values)) != len(values):
        return 'conflicting'
    return 'numeric' if len(values) == len(ordinals) else 'partial'


def _qnum(q):
    return int(q[1:]) if isinstance(q, str) and q[1:].isdigit() else 0


def _build(state, kept):
    anchor = kept.entity(state.anchor, True) or {}
    members, parts, unresolved, unopenable, rejected = {}, [], [], [], collections.Counter(state.rejected)
    roles = {}
    for q in sorted(state.queued, key=_qnum):      # (sorted: the same answer whatever the process's hash order)
        f = kept.entity(q, True)
        if f is None or f.get('m') or q == state.anchor:
            continue
        role, kind, markers, unread = _role(kept, f)
        roles[q] = (role, markers, unread)
    member_ids = [q for q, (role, _, unread) in roles.items() if role in ('film', 'series') and _in_scope(state, kept.entity(q, True), q)]
    episode_ids = [q for q, (role, _, unread) in roles.items() if role == 'episode' and _in_scope(state, kept.entity(q, True), q)]
    standalone = [q for q in episode_ids if _novalue(kept.entity(q, True), 'P179')]          # explicit no series: first
    member_ids += standalone
    sections = {'movie': [], 'tvshow': []}
    for q in member_ids:
        f = kept.entity(q, True)
        role, markers, _ = roles[q]
        ekind = 'tvshow' if role == 'series' else 'movie'
        date = _date(f, role)
        status, reasons = _status(f, date, markers)
        tmdb = _usable_id(f, ekind)
        rel = _relations(state, kept, q, f, member_ids)
        if tmdb is None:
            why = list(reasons)
            if markers & set(UNFINISHED) and not any(r['code'] == 'class_unfinished_project' for r in why):
                why.append(dict(code='class_unfinished_project', text='the source classes it as unfinished or abandoned'))
            why.append(dict(code='no_usable_id', text='its TMDB ids are all deprecated' if _any_deprecated_id(f) else 'no TMDB id is stated'))
            why = [r for r in why if r['code'] not in ('no_date',)] or why
            row = dict(label=f.get('l') or q, target=dict(source='wikidata', id=q), status=status, reasons=why[:4])
            if rel:
                row['relations'] = rel
            if date:
                row['date'] = date
            unopenable.append(row)
            continue
        m = dict(title=f.get('l') or q, ref=dict(kind=ekind, tmdb=tmdb), wikidata=q,
                 role='series' if role == 'series' else ('standalone' if q in standalone else 'film'),
                 relations=rel, status=status)
        if date:
            m['date'] = date
            m['year'] = int(date['value'][:4])
        if reasons:
            m['reasons'] = reasons[:4]
        notes = []
        if q in standalone:
            notes.append('the source states it is part of no series')
        part_classes = [c for c in _qids(f, 'P31') if EPISODE in _closure(kept, [c])[0]]
        if part_classes:
            m['evidence'] = dict(classes=dict(part=part_classes, work=[c for c in _qids(f, 'P31') if c not in part_classes]))
        if notes:
            m['notes'] = notes
        form = next((FORMS[c] for c in _qids(f, 'P31') if c in FORMS), None)
        if form:
            m['form'] = form
        _legacy(state, kept, m, f, role, member_ids)
        _described(kept, m, f)
        sections[ekind].append(m)
    for q in episode_ids:
        if q in standalone:
            continue
        f = kept.entity(q, True)
        role, markers, _ = roles[q]
        parent = (_qids(f, 'P179') + _qids(f, 'P361') + sorted(state.has_parts.get(q, ())))[:1]
        tmdb = _usable_id(f, 'movie') or None
        date = _date(f, 'film')
        part_classes = [c for c in _qids(f, 'P31') if EPISODE in _closure(kept, [c])[0]]
        work_classes = [c for c in _qids(f, 'P31') if c not in part_classes]
        row = dict(title=f.get('l') or q, wikidata=q, evidence=dict(classes=dict(part=part_classes, work=work_classes)))
        if tmdb:
            row['ref'] = dict(kind='movie', tmdb=tmdb)
        if date:
            row['date'] = date
        notes = []
        film_classes = [c for c in work_classes if FILM in _closure(kept, [c])[0]]
        if film_classes:
            notes.append('the source also classes it as a %s' % (VOCAB_LABELS.get(film_classes[0]) or 'film'))
        if tmdb:
            notes.append('a TMDB movie id is recorded for it')
        if parent:
            row['parent'] = _target(kept, parent[0])
            if notes:
                row['notes'] = notes
            parts.append(row)
        else:
            pending = q not in state.parent_searched
            row['reasons'] = [dict(code='parent_not_stated', text='an episode-type work; its series is not stated by the source' +
                                   (' (still being looked for)' if pending else ''))]
            if notes:
                row['notes'] = notes
            if tmdb:
                unresolved.append(row)
            else:
                unopenable.append(dict(label=row['title'], target=dict(source='wikidata', id=q), status='unresolved', reasons=row['reasons']))
    for q, (role, markers, unread) in roles.items():
        f = kept.entity(q, True)
        if unread and _in_scope(state, f, q):
            row = dict(title=f.get('l') or q, wikidata=q, reasons=[dict(code='classification_unfinished', text='its classification is not finished yet')])
            unresolved.append(row)
        elif role in ('other',) and _in_scope(state, f, q):
            rejected['not_a_screen_work'] += 1
        elif role == 'season':
            rejected['season'] += 1
    # conflicts: a member's series target that is not a group
    conflicts = 0
    connections = []
    for q in member_ids:
        f = kept.entity(q, True)
        for t in _qids(f, 'P179'):
            tf = kept.entity(t, True)
            if tf and t not in state.groups and _role(kept, tf)[0] in ('film', 'series', 'episode'):
                conflicts += 1
                connections.append(dict(title=tf.get('l') or t, target=_target(kept, t), label=tf.get('l') or t,
                                        relation=dict(kind='conflict', direction='to', evidence=[dict(property='P179')]), via=dict(source='wikidata', id=q)))
    if conflicts:
        rejected['conflict'] += conflicts
    # groups a member states it belongs to that are NOT admitted to this scope (e.g. a studio's catalogue series): said
    not_counted = []
    for q in member_ids:
        f = kept.entity(q, True)
        for t in _qids(f, 'P179') + _qids(f, 'P361'):
            if t in state.groups:
                continue
            tf = kept.entity(t, True)
            if tf and not tf.get('m') and _role(kept, tf)[0] == 'group':
                label = '%s (states no relation to this franchise)' % (tf.get('l') or t)
                if label not in not_counted:
                    not_counted.append(label)
    # connections: one hop, out of scope
    in_scope = set(member_ids) | set(episode_ids) | set(state.groups)
    omitted_connections = 0
    for q in member_ids:
        f = kept.entity(q, True)
        for prop, kind, direction in CONNECTION_PROPS:
            for t in _qids(f, prop):
                if t in in_scope:
                    continue
                if len(connections) >= CONNECTIONS_MAX:        # beyond the bound: counted (coverage.omitted), never silent
                    omitted_connections += 1
                    continue
                tf = kept.entity(t, True)
                row = dict(target=_target(kept, t), label=(tf or kept.entity(t, False) or {}).get('l') or t,
                           relation=dict(kind=kind, direction=direction, evidence=[dict(property=prop)]), via=dict(source='wikidata', id=q))
                row['title'] = row['label']
                if tf:
                    r = _role(kept, tf)[0]
                    tid = _usable_id(tf, 'tvshow' if r == 'series' else 'movie') if r in ('film', 'series') else None
                    if tid:
                        row['ref'] = dict(kind='tvshow' if r == 'series' else 'movie', tmdb=tid)
                connections.append(row)
    # subgroups
    subgroups = []
    for g, depth in state.groups.items():
        if g == state.anchor:
            continue
        gf = kept.entity(g, True)
        if not gf:
            continue
        role, kind, _, _ = _role(kept, gf)
        ordinals = []
        for q in member_ids:
            for s in _stmts(kept.entity(q, True), 'P179'):
                if s[0] == g:
                    ords = _qual(s, 'P1545')
                    ordinals.append(ords[0] if ords else None)
        numbering = _numbering(ordinals)
        sg = dict(ref=dict(kind='franchise', key=g.lower()), target=_target(kept, g), title=gf.get('l') or g,
                  kind='canon' if kind == 'canon' else ('setting' if role == 'setting' else 'series'), class_label=_class_label(kept, gf) or 'group',
                  numbering=numbering)
        subgroups.append(sg)
    # settings stated by members (typed; a setting's own scope)
    for q in member_ids:
        for t in _qids(kept.entity(q, True), 'P1434'):
            tf = kept.entity(t, True)
            if not tf or t in state.groups or any(s['target']['id'] == t for s in subgroups):
                continue
            role = _role(kept, tf)[0]
            if role == 'setting' and (state.anchor in _qids(tf, 'P8345') or any(x in state.groups for x in _qids(tf, 'P361'))):
                subgroups.append(dict(ref=dict(kind='franchise', key=t.lower() + '-setting'), target=_target(kept, t), title=tf.get('l') or t,
                                      kind='setting', class_label=_class_label(kept, tf) or 'setting', numbering='none'))
    for items in sections.values():
        items.sort(key=lambda m: (_date_key(m['date']['value']) if m.get('date') else (9999, 13, 32), m['title']))
    pending = _pending(state, kept)
    complete = not pending and not state.stopped
    # admitted: the DISTINCT works this scope admits, by source id, wherever they are listed (openable members, parts,
    # unresolved, not openable). 2026-11-30 evidence review: a film or series without a usable id is a member id AND an
    # unopenable row; counting the lists' lengths counted it twice (Star Trek: 72 for 66 works).
    admitted_ids = {m['wikidata'] for items in sections.values() for m in items} | {r['wikidata'] for r in parts + unresolved} \
        | {r['target']['id'] for r in unopenable}
    coverage = dict(candidates=state.candidates, read=sum(1 for q in state.queued if kept.entity(q, True) is not None),
                    admitted=len(admitted_ids), rejected=dict(rejected), connections=len(connections) + omitted_connections, pending=pending,
                    complete=complete)
    if state.stopped:
        coverage['stopped'] = state.stopped
    if state.waiting:
        coverage['waiting'] = 'throttled'
        coverage['retry_after'] = int(state.waiting)
    if state.restarted:
        coverage['restarted'] = True
    title = anchor.get('l') or state.anchor
    # The lists whole (kept so; _bounded makes each answer's lists fit the contract's bounds and says what they leave)
    out = dict(kind='franchise', ref=dict(kind='franchise', key=state.key), title=title, sort='released', complete=False,
               scope=dict(anchor=_target(kept, state.anchor), scope=state.scope if state.scope != 'franchise' else 'franchise', rule=RULE),
               sections=[dict(id=k, items=v, page=1, pages=1, total=len(v)) for k, v in sections.items() if v],
               parts=parts, unresolved=unresolved, unopenable=unopenable, connections=connections,
               subgroups=subgroups, coverage=coverage, roots=[s['title'] for s in subgroups][:24], _final=complete)
    if not_counted:
        out['not_counted'] = not_counted[:12]
    if complete:      # the legacy whole-franchise counts only once the whole franchise was read (coverage says the rest)
        out.update(linked=state.candidates, unidentified=len(unopenable) + len([u for u in unresolved if 'ref' not in u]))
    else:
        out['partial'] = True
    return out


# The contract's list bounds (cinema.metadata/1 group output; the page reads the same): a section's page, parts, unresolved,
# not openable, connections, subgroups.
BOUNDS = dict(section=200, parts=200, unresolved=200, unopenable=50, connections=60, subgroups=40)


def _bounded(value, page=1, section=None):
    """One answer of a franchise, within the contract's bounds (2026-11-30 evidence review: the lists were cut silently and
    the answer still said complete). A section longer than a page is paged (page, pages, total: the page's "More" asks the
    next page of that section, from the kept answer); pages are offered only once the franchise is read to its end. Every
    other list's overflow is counted in coverage.omitted, and then coverage.complete is false and the answer partial (no
    Read more is offered: nothing is pending)."""
    value = dict(value)
    final = value.pop('_final', None)
    if final is None:
        final = bool((value.get('coverage') or {}).get('complete'))
    if not isinstance(value.get('sections'), list) or not isinstance(value.get('coverage'), dict):
        return value
    size = BOUNDS['section']
    omitted = {}
    if section in ('movie', 'tvshow') and page > 1:
        s = next((x for x in value['sections'] if x['id'] == section), None)
        items = (s or {}).get('items') or []
        pages = max(1, -(-len(items) // size)) if final else 1
        page = min(page, pages)
        return dict(kind=value.get('kind'), ref=value.get('ref'), title=value.get('title'), sort=value.get('sort'),
                    sections=[dict(id=section, items=items[(page - 1) * size:page * size], page=page, pages=pages, total=len(items))] if s else [])
    sections = []
    for s in value['sections']:
        items = s.get('items') or []
        if final:
            sections.append(dict(s, items=items[:size], page=1, pages=max(1, -(-len(items) // size)), total=len(items)))
        else:                   # still being read: the first page; what it leaves is counted (pages once it is read)
            sections.append(dict(s, items=items[:size], page=1, pages=1, total=None))
            if len(items) > size:
                omitted[s['id']] = len(items) - size
    value['sections'] = sections
    for key in ('parts', 'unresolved', 'unopenable', 'connections', 'subgroups'):
        rows = value.get(key) or []
        if len(rows) > BOUNDS[key]:
            omitted[key] = len(rows) - BOUNDS[key]
            value[key] = rows[:BOUNDS[key]]
    extra = (value['coverage'].get('connections') or 0) - len(value.get('connections') or [])
    if extra > 0 and 'connections' not in omitted:
        omitted['connections'] = extra
    coverage = dict(value['coverage'])
    if omitted:
        coverage['omitted'] = omitted
        coverage['complete'] = False
        value['partial'] = True
    value['coverage'] = coverage
    return value


def _legacy(state, kept, m, f, role, member_ids):
    """R3 section 1: the legacy fields, emitted only where the old readers' own rules make true statements."""
    for s in _stmts(f, 'P179'):
        if s[0] in state.groups:
            e = kept.entity(s[0], False)
            if e and e.get('l'):
                m['series'] = e['l']
                break
    if role == 'film':
        for t in _qids(f, 'P144'):
            e = kept.entity(t, False)
            if e and e.get('l'):
                m['basis'] = e['l']
                break
        for t in _qids(f, 'P361'):
            if t in state.groups:
                e = kept.entity(t, False)
                if e and e.get('l'):
                    m['part_of'] = e['l']
                    break
    else:
        for t in _qids(f, 'P629'):                     # a television series: basis ONLY with version evidence
            e = kept.entity(t, False)
            if e and e.get('l'):
                m['basis'] = e['l']
                break
    q = m.get('wikidata')
    if _qids(f, 'P747') or any(q in _qids(kept.entity(o, True), 'P629') for o in member_ids):
        m['basis_of'] = m['title']


def _described(kept, member, f):
    countries = [(kept.entity(q, False) or {}).get('l') for q in _qids(f, 'P495')][:2]
    countries = [c for c in countries if c]
    if countries:
        member['country'] = ', '.join(countries)
    original = next((t for t in _vals(f, 'P1476') if isinstance(t, str) and t.strip()), None)
    if original and original.strip().casefold() != str(member.get('title') or '').casefold():
        member['original'] = original.strip()[:120]
    return member


# ---- anchors and identity ------------------------------------------------------------------------------------------------
def _anchors(client, kept, q, unsettled=None):
    """The anchors a seed (or an old key's id) resolves to: itself when it is a group; else its franchises (P8345); else
    the groups it is part of (P179 / P361). [(id, scope)]; [] when none (no card). 3.1.2: an item whose role is still
    undecided after its class rounds is added to `unsettled` (when given): [] then means "not known", never "none"."""
    f = kept.entity(q, True) or client.facts([q], True).get(q)
    if not f or f.get('m'):
        return []
    franchises = _qids(f, 'P8345')[:4]
    # Its role, within a bound (3.0.0, measured: a seed that is a concept, a character or a game walks deep class trees
    # and spent a Search's whole request limit). A group's or setting's classes are the vocabulary's and read at once;
    # the full climb is made only when its role decides where it leads (a stated series or part-of, no franchise).
    rounds = 3 if (not franchises and (_qids(f, 'P179') or _qids(f, 'P361'))) else 1
    for _ in range(rounds):
        role, kind, _, unread = _role(kept, f)
        if not unread:
            break
        client.facts(unread[:BATCH], True)
    role, kind, _, unread = _role(kept, f)
    if unread and not franchises:
        if unsettled is not None:
            unsettled.add(q)
        return []       # its role not read within the bound, and it states no franchise: not admitted (and not known)
    if not unread and role == 'group':
        return [(q, 'franchise')]
    if not unread and role == 'setting':
        return [(q, 'setting')]
    if franchises:
        unread = [a for a in franchises if not kept.entity(a, True)]
        if unread:
            client.facts(unread, True)
        # a stated franchise the source cannot give (missing, deleted) is no anchor: nothing could be shown for it
        return [(a, 'franchise') for a in franchises if not (kept.entity(a, True) or {'m': 1}).get('m')]
    if role not in ('film', 'series', 'episode', 'season'):
        return []      # not a screen work (a character, a novel): only its stated franchise leads anywhere, never its "part of"
    targets = [t for t in _qids(f, 'P179') + _qids(f, 'P361')][:4]
    out = []
    if targets:
        client.facts(targets, True)
        for t in targets:
            tf = kept.entity(t, True)
            if not tf:
                continue
            for _ in range(3):
                r, _, _, unread = _role(kept, tf)
                if not unread:
                    break
                client.facts(unread[:BATCH], True)
            if r == 'group':
                out.append((t, 'franchise'))
            elif unread and unsettled is not None:
                unsettled.add(t)
    return out


def _key_of(anchor, scope):
    return anchor.lower() + ('-setting' if scope == 'setting' else '')


# ---- operations ----------------------------------------------------------------------------------------------------------
def _coalesce(kept, key, compute, deadline, expired):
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


def _keep(kept, key, value):
    if isinstance(value, dict) and not value.get('partial') and not value.get('continues'):
        kept.put_answer(key, value)


def _refresh(host, kept, key, kind, live):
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
            pass
        finally:
            with _inflight_lock:
                _refreshing.discard((kept.id, key))
    if not host.background(run, budget):
        with _inflight_lock:
            _refreshing.discard((kept.id, key))


def _shown(value):
    return {k: v for k, v in value.items() if k not in ('absent', 'reading')}


def _answer(host, key, kind, live):
    kept = _facts(host)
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
        raise host.Withdrawn()
    if value is None:
        return None
    if kind == 'groups' and value.get('reading'):
        # a Search left partial only by class work (3.1.2): never kept, never cached by the host; asked again, it reads on
        return host.ok(_shown(value), cache_seconds=0)
    if kind == 'versions' and (value.get('coverage') or {}).get('interrupted'):
        # cut short by this call's budget: never kept, never cached by the host (an ask again reads on from kept facts)
        return host.ok(_shown(value), cache_seconds=0)
    if kind == 'versions' and value.get('partial'):
        kept.put_answer(key, value)            # bounded, not interrupted: the same answer each time (its unread count said)
        kept.flush()
        return host.ok(_shown(value), cache_seconds=FRESH[kind])
    _keep(kept, key, value)
    kept.flush()
    return host.ok(_shown(value), cache_seconds=60 if value.get('partial') else FRESH[kind])


def _groups_live(text, client):
    kept = client.kept
    seeds = client.seeds(text)
    if seeds:          # 3.1.2: no entity hit is no early "no franchise": the groups-only search below is still made
        client.facts(seeds, True)
    # Within the Search's own request limit, seed by seed in the order the source ranks them: a seed's anchors are
    # resolved and offered (each probed once for a screen work) before the next seed is read, so the first seed's
    # candidate comes first. What the limit (or a throttle) leaves unread is not offered, and the answer says it is
    # partial (never kept, never "no franchise"); with nothing offered it fails.
    # 3.1.2 (its source review): what is NOT KNOWN is never a proved empty answer. `unsettled`: seeds or group hits whose role
    # their class rounds left undecided (not admitted, as before); `overflow`: the groups-only search states more matching
    # groups than its capped page. Either makes an answer with candidates partial, and one without them fail: never kept,
    # never "no franchise". A later ask reads on from the kept facts (one more class round each), within the same bounds.
    # 3.1.3: `capped`: recognized anchors left unprobed by the cap of 6 probes (kept): known, not read, so the same.
    out, by_seed, probed, short, unsettled, overflow, capped = [], {}, set(), None, set(), False, set()

    def offer(q):
        found = _anchors(client, kept, q, unsettled)
        by_seed[q] = found
        for a, scope in found:
            if (a, scope) in probed:
                continue
            if len(probed) >= 6:
                capped.add((a, scope))
                continue
            probed.add((a, scope))
            probe = ('haswbstatement:P1434=%s' % a) if scope == 'setting' else 'haswbstatement:P8345=%s|P179=%s|P361=%s' % (a, a, a)
            hits, total = client.page(probe + SCREEN, 0)
            if not total:
                continue
            if kept.entity(a, False) is None:
                client.facts([a], False)
            e = kept.entity(a, False) or {}
            out.append(dict(ref=dict(kind='franchise', key=_key_of(a, scope)), title=e.get('l') or a, _anchor=(a, scope)))
    for q in seeds:
        try:
            offer(q)
        except client.short as e:
            short = e
            break
    if not out and short is None and not capped:      # (3.1.3: anchors were recognized, only the cap left them unprobed)
        # (3.1.2) Every seed read, none leads to a franchise: the source may rank the group itself past the seeds
        # ("Predator": a game, an organism, spyware, a term, a person first; the franchise 6th). The words are looked for
        # among items whose own class is a group of works (GROUPISH), as a phrase, at most FALLBACK_HITS, in the source's
        # order; each is resolved exactly as a seed (a group is its own anchor; offered only with a screen work; never
        # merged), within FALLBACK_REQUESTS of its own. What that leaves unread is said partial; nothing found: no franchise.
        # Also with no entity hit at all; and a stated total beyond the capped page is known truncation (overflow).
        client.limit = client.requests + FALLBACK_REQUESTS
        try:
            words = ' '.join(re.sub(r'["\\]', ' ', text).split())
            page, total = client.page('"%s"' % words + GROUPISH, 0, FALLBACK_HITS) if words else ([], 0)
            overflow = total > len(page)
            hits = [q for q in page if q not in by_seed][:FALLBACK_HITS]
            client.facts(hits, True)
            for q in hits:
                offer(q)
        except client.short as e:
            short = e
    try:
        # the seeds' own series (one batch): a series that states its anchor (P8345) and an identified film collection says
        # the candidate includes that collection (the page then offers one card, not the franchise and its collection twice)
        series = [t for q in by_seed for t in _qids(kept.entity(q, True), 'P179') + _qids(kept.entity(q, True), 'P361')]
        series = list(dict.fromkeys(t for t in series if not kept.entity(t, True)))[:BATCH]
        if series and out:
            client.facts(series, True)
    except client.short as e:
        short = short or e
    for cand in out:
        a, scope = cand.pop('_anchor')
        connected = sorted({_key_of(b, s) for found in by_seed.values() if (a, scope) in found for b, s in found if (b, s) != (a, scope)})
        if connected:
            cand['connected'] = [dict(kind='franchise', key=k) for k in connected][:8]
        owners = [kept.entity(a, True)] + [kept.entity(t, True) for q in by_seed if (a, scope) in by_seed[q]
                                           for t in _qids(kept.entity(q, True), 'P179') + _qids(kept.entity(q, True), 'P361')
                                           if a in _qids(kept.entity(t, True), 'P8345')]
        ids = list(dict.fromkeys(int(v) for f in owners for v in _vals(f, COLLECTION)
                                 if isinstance(v, str) and v.isdigit() and 0 < int(v) < 10 ** 10))[:8]
        if ids:
            cand['includes'] = [dict(kind='collection', tmdb=v) for v in ids]
    if short is not None:
        if not out:
            raise short
        return dict(groups=out, partial=True)
    if unsettled or overflow or capped:
        if not out:
            raise client.host.BudgetExceeded()     # not known within this ask's bounds: the established failure, not "none"
        # `reading` (never shown): class work the next ask advances from kept facts, so the answer is not held by the host
        # (cache 0: the next explicit Search reads on). A capped page (overflow) or the probe cap cannot change by asking
        # again: held as any partial.
        return dict(groups=out, partial=True, reading=True) if unsettled else dict(groups=out, partial=True)
    return dict(groups=out) if out else dict(groups=[], absent=True)


def groups(query, host):
    text = query.get('text') if isinstance(query, dict) else None
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100:
        return None
    text = ' '.join(text.split())
    key = 'groups.%d:%s' % (SEARCH_MODEL, text.casefold())   # an answer kept by an earlier Search rule is never served
    _state['latest_search'] = key
    host.superseded = lambda: _state['latest_search'] != key
    try:
        return _answer(host, key, 'groups', lambda client: _groups_live(text, client))
    except host.Superseded:
        return host.ok(dict(groups=[], partial=True), cache_seconds=0)


def _resolve_key(client, kept, key):
    """(canonical key, anchor, scope) or ('alternatives', [(anchor, scope)]) or None."""
    m = KEY.fullmatch(key)
    if not m:
        return None
    if '.' in key:
        ids = [q.upper() for q in key.split('.')]
        found = []
        for q in ids:
            for a in _anchors(client, kept, q):
                if a not in found:
                    found.append(a)
        if len(found) == 1:
            return (_key_of(*found[0]),) + found[0]
        return ('alternatives', found) if found else None
    q = m.group(1).upper()
    if m.group(2) == 'setting':
        return (key, q, 'setting')
    f = kept.entity(q, True) or client.facts([q], True).get(q)
    if not f or f.get('m'):
        return None
    for _ in range(3):
        role, _, _, unread = _role(kept, f)
        if not unread:
            break
        client.facts(unread[:BATCH], True)
    if role == 'group':
        return (key, q, 'franchise')
    found = _anchors(client, kept, q)
    if len(found) == 1:
        return (_key_of(*found[0]),) + found[0]
    return ('alternatives', found) if found else None


def _cursor_state(kept, cursor, key):
    with _inflight_lock:
        now = _mono()
        for k in [k for k, st in _cursors.items() if now - st.used > CURSOR_IDLE]:
            del _cursors[k]
        st = _cursors.get((kept.id, cursor)) if cursor else None
    if st is None or st.key != key or st.rule != RULE:
        return None
    return st


def _store_cursor(kept, st):
    cid = 'v3.' + uuid.uuid4().hex
    with _inflight_lock:
        for k in [k for k, v in _cursors.items() if v is st]:
            del _cursors[k]
        _cursors[(kept.id, cid)] = st
        mine = [k for k in _cursors if k[0] == kept.id]
        while len(mine) > CURSORS_MAX:
            del _cursors[mine.pop(0)]
    st.used = _mono()
    return cid


def _group_full(key, anchor, scope, client):
    """A background re-read of a kept card (its last good answer stays shown meanwhile): one bounded pass; kept only when
    it completes (_keep never keeps a partial answer)."""
    st = _new_state(client.kept, key, anchor, scope)
    _run(st, client, client.kept, client.limit)
    return _build(st, client.kept)


def group(request, host):
    ref = request.get('ref') if isinstance(request, dict) else None
    if not (isinstance(ref, dict) and ref.get('kind') == 'franchise' and isinstance(ref.get('key'), str) and KEY.fullmatch(ref['key'])):
        return None
    kept = _facts(host)
    host.gate.spacing(INTERVALS.get(host.settings.get('pace'), INTERVALS['standard']))
    cursor = request.get('cursor') if isinstance(request.get('cursor'), str) and CURSOR.fullmatch(request.get('cursor') or '') else None
    progressive = request.get('progressive') is True
    # a section's next page (the page's "More": only offered once the franchise was read to its end; from its kept answer)
    page = request.get('page') if type(request.get('page')) is int and 1 <= request.get('page') <= 500 else 1
    section = request.get('section') if request.get('section') in ('movie', 'tvshow') else None
    limit, budget = CALLS['group']
    resolver = Client(host, limit, budget, kept)

    def compute():
        resolved = _resolve_key(resolver, kept, ref['key'])          # a throttle or a bound here is raised, never "nothing"
        if resolved is None:
            return None
        if resolved[0] == 'alternatives':                              # an old link naming several groups: never one picked
            alts = []
            for a, scope in resolved[1][:8]:
                e = kept.entity(a, False) or resolver.facts([a], False).get(a) or {}
                alts.append(dict(ref=dict(kind='franchise', key=_key_of(a, scope)), title=e.get('l') or a))
            return dict(kind='franchise', title='Several franchises', sections=[], alternatives=alts), 0
        key, anchor, scope = resolved
        answer_key = 'group.%d:%s' % (ANSWER_MODEL, key)
        held = kept.answer(answer_key)
        if held is not None and not (isinstance(held[0], dict) and held[0].get('_final') is True):
            held = None                    # only a whole result read to its end is kept and paged (_bounded); anything else is read anew
        if held is not None and not cursor:
            if held[1] < FRESH['group']:
                STATS['answer_hits'] += 1
                return _shown(held[0]), max(1, int(FRESH['group'] - held[1]))
            STATS['stale'] += 1
            _refresh(host, kept, answer_key, 'group', lambda c: _group_full(key, anchor, scope, c))
            out = _shown(held[0])
            out.update(stale=True, as_of=int(_wall() - held[1]))
            return out, STALE_SECONDS
        st = _cursor_state(kept, cursor, key)
        if st is None:
            st = _new_state(kept, key, anchor, scope)
            st.restarted = bool(cursor)
        else:
            st.restarted = False
        st.waiting, st.waiting_exc = None, None
        step = ROUND_REQUESTS if cursor else (FIRST_REQUESTS if progressive else LEGACY_REQUESTS)
        round_client = Client(host, step, budget, kept)
        done = _run(st, round_client, kept, step)
        st.requests += resolver.requests
        if done == 0 and _pending(st, kept) and not st.stopped and not st.waiting:
            st.no_progress += 1
            if st.no_progress >= NO_PROGRESS_ROUNDS:
                st.stopped = 'no_progress'
        else:
            st.no_progress = 0
        value = _build(st, kept)
        if value['_final']:                                            # read to its end: kept whole (_bounded pages it)
            value.pop('partial', None)
            _keep(kept, answer_key, value)
            return value, FRESH['group']
        if value['coverage'].get('stopped'):
            return value, 0
        if cursor or progressive:
            value = dict(value, continues=True, cursor=_store_cursor(kept, st))
            return value, 0
        if st.waiting_exc is not None and not value['coverage']['admitted']:
            raise st.waiting_exc                                       # a plain ask that learned nothing: the throttle, said
        return value, 60                                               # the bounded legacy pass: partial, never kept
    try:
        result = _coalesce(kept, 'group:%s:%s' % (ref['key'], cursor or ('first' if progressive else 'plain')), compute,
                           resolver.deadline, host.BudgetExceeded)
    finally:
        kept.flush()
    if not (kept.alive and host.alive):
        raise host.Withdrawn()
    if result is None:
        return None
    value, seconds = result
    return host.ok(_shown(_bounded(value, page, section)), cache_seconds=seconds)

# ---- versions ------------------------------------------------------------------------------------------------------------
def _find_item(client, kind, ids):
    for scheme in ('tmdb', 'imdb', 'tvdb'):
        prop, value = IDS[scheme].get(kind), ids.get(scheme)
        if not prop or not isinstance(value, str) or not re.fullmatch(r'tt\d{5,10}|\d{1,10}', value):
            continue
        found, _ = client.page('haswbstatement:%s=%s' % (prop, value), 0, 2)
        if len(found) == 1:
            return found[0], prop, value
        # none, or an id two items state (measured: a film and its recut both state one TMDB id): it names no one item,
        # so the title's next id is asked; never a guess between them
    return None, None, None


def _kind_of(kept, f, s=None):
    """The relation kind a work's own classes (or a P144 statement's role qualifiers) establish, else None."""
    classes = _qids(f, 'P31') + ((_qual(s, 'P3831') + _qual(s, 'P1552')) if s else [])
    for c in classes:
        if c in KIND_CLASSES:
            return KIND_CLASSES[c]
        markers, _ = _closure(kept, [c])
        for k, v in KIND_CLASSES.items():
            if k in markers:
                return v
    return None


VERSIONS_SEARCH = 40          # one page of each relation search (its total is read too: what it leaves unread is said)
VERSIONS_TARGETS = 40         # related works read and answered (the contract's bound); the rest is counted, never dropped silently
CLASS_ROUNDS = 3              # class-closure reads for related works' own classes (their roles), as the group model reads them


def _target_open(kept, f):
    """(role, ref or None) of a RELATED work from its OWN classes and ids (2026-11-30 review: never from the opened
    title's kind). The group model's rules: role from all non-deprecated classes, part evidence first (an episode is never
    a series; it opens only by a TMDB movie id, as the group's parts do); a series opens by its TMDB TV id, a film by its
    TMDB movie id; deprecated ids are never used. Anything else, or a class still unread, has no ref."""
    if not f or f.get('m'):
        return None, None
    role, _, _, unread = _role(kept, f)
    if unread:
        return 'unresolved_class', None
    ekind = {'episode': 'movie', 'film': 'movie', 'series': 'tvshow'}.get(role)
    tmdb = _usable_id(f, ekind) if ekind else None
    return role, (dict(kind=ekind, tmdb=tmdb) if tmdb else None)


def _read_classes(client, kept, roots):
    """Reads these classes' unread superclass closure, CLASS_ROUNDS at most. True only when the closure is fully read;
    False when a read was cut short OR the bound left classes unread (2026-11-30 review: a fourth unread level used to
    pass as read, and its work was answered as not openable in an answer called complete). Another ask reads on from the
    kept facts."""
    roots = list(dict.fromkeys(roots))
    for _ in range(CLASS_ROUNDS):
        need = _closure(kept, roots)[1]
        if not need:
            return True
        try:
            client.facts(sorted(set(need), key=_qnum)[:BATCH * 4], True)
        except client.short:
            return False
    return not _closure(kept, roots)[1]


def _candidate(f):
    """A related work that could open: it states a usable TMDB id in either namespace (deprecated ids are never used)."""
    return bool(f) and not f.get('m') and bool(_usable_id(f, 'movie') or _usable_id(f, 'tvshow'))


def _classes_of(kept, items):
    return [c for f in (kept.entity(t, True) for t in items) if f and not f.get('m') for c in _qids(f, 'P31')]


def _versions_live(kind, ids, client):
    """A title's related works, each by the relation the source states and opened by ITS OWN class and id. What was found
    but not read is counted (coverage.unread: a bound) or said (coverage.interrupted: this call's budget ran out, another
    ask may read more); never an apparently complete answer."""
    kept = client.kept
    qid, prop_used, value = _find_item(client, kind, ids)       # cut short here: nothing learned, raised (the page says so)
    if not qid:
        return dict(versions=[], absent=True)
    own = client.facts([qid], True).get(qid) or {}
    if value not in [str(v) for v in _vals(own, prop_used)]:
        raise ServiceError('another-item')
    rel = []                               # (target, kind, direction, evidence, via or None)
    sources = [s for s in _stmts(own, 'P144') if isinstance(s[0], str) and QID.fullmatch(s[0])][:6]
    interrupted, unread = False, 0
    # Its OWN classes (and its P144 statements' role qualifiers) read through their closure BEFORE a typed relation is
    # chosen (2026-11-30 review: a remake / adaptation subclass not yet kept made it a plain "based on").
    if not _read_classes(client, kept, _qids(own, 'P31') + [c for s in sources for c in _qual(s, 'P3831') + _qual(s, 'P1552')]):
        interrupted = True
    own_kind = _kind_of(kept, own)
    for s in sources:
        k = _kind_of(kept, own, s) or own_kind
        rel.append((s[0], k or 'based_on', 'to', dict(property='P144', **({'class': k} if k else {})), None))
    for t in _qids(own, 'P629'):
        rel.append((t, 'version_of', 'to', dict(property='P629'), None))
    for t in _qids(own, 'P747'):
        rel.append((t, 'has_version', 'from', dict(property='P747'), None))
    for t in _qids(own, 'P4969'):
        rel.append((t, 'derivative', 'from', dict(property='P4969'), None))
    for t in _qids(own, 'P2512'):
        rel.append((t, 'has_spin_off', 'from', dict(property='P2512'), None))
    # (term, kind, direction, property, via): via is the SHARED work a sibling or a co-derived work is related through.
    # A sibling edition (both state P629 to one parent) is never a version OF the other: it shares that parent (review 4).
    searches = [('P629=%s' % qid, 'has_version', 'from', 'P629', None), ('P2512=%s' % qid, 'spin_off_of', 'to', 'P2512', None),
                ('P144=%s' % qid, 'derivative', 'from', 'P144', None)]
    version_targets = _qids(own, 'P629')[:6]
    if version_targets:
        try:
            client.facts(version_targets, True)
        except client.short:
            interrupted = True
    for t in version_targets:
        searches.append(('P629=%s' % t, 'shares_source', 'to', 'P629', t))
        for v in _qids(kept.entity(t, True), 'P747'):
            if v != qid:
                rel.append((v, 'shares_source', 'to', dict(property='P747'), t))
    for s in sources:
        searches.append(('P144=%s' % s[0], 'shares_source', 'to', 'P144', s[0]))
    for n, (term, k, direction, prop, via) in enumerate(searches):
        try:
            hits, total = client.page('haswbstatement:' + term, 0, VERSIONS_SEARCH)
        except client.short:
            interrupted = True
            break
        # the source states more than one page: those are found but not read here (a bound, counted; review 3)
        unread += max(0, total - len(hits))
        for h in hits:
            if h != qid:
                rel.append((h, k, direction, dict(property=prop), via))
    targets = list(dict.fromkeys(t for t, _, _, _, _ in rel))
    unread += max(0, len(targets) - VERSIONS_TARGETS)
    targets = targets[:VERSIONS_TARGETS]
    try:
        client.facts(targets, True)
    except client.short:
        interrupted = True
    # their own classes' closure; still unread after the bound: interrupted (never a settled "not openable"). 3.1.1
    # (2026-11-30 review, the Andor shape: 40 targets needed 8 asks): only for the targets that CAN open, those stating a
    # usable (non-deprecated) TMDB id in either namespace; their role decides which id opens them, if any (episode first,
    # wrong namespace, unfinished classification). A target with no usable id cannot open whatever its classes are: its
    # classes are not climbed; it stays named with its relation and source, with no ref and no role claimed.
    if not _read_classes(client, kept, _classes_of(kept, [t for t in targets if _candidate(kept.entity(t, True))])):
        interrupted = True
    try:
        client.facts(sorted(set(q for t in targets for q in _qids(kept.entity(t, True), 'P495')), key=_qnum)[:LABEL_BATCH] +
                     _qids(own, 'P495') + [v for _, _, _, _, v in rel if v][:6], False)
    except client.short:
        interrupted = True
    legacy, related, seen = [], [], set()
    for t, k, direction, ev, via in rel:
        if t not in targets:
            continue
        if (t, k, via) in seen:
            continue
        seen.add((t, k, via))
        f = kept.entity(t, True)
        label = (f or kept.entity(t, False) or {}).get('l') or t
        role, ref = _target_open(kept, f)
        entry = dict(target=dict(source='wikidata', id=t), label=label, relation=dict(kind=k, direction=direction, evidence=[ev]))
        if via:
            entry['via'] = _target(kept, via)
        if ref:
            entry['title'], entry['ref'] = label, ref
        date = _date(f, 'series' if role == 'series' else 'film') if f and not f.get('m') else None
        if date:
            entry['year'] = int(date['value'][:4])
        if f and not f.get('m'):
            _described(kept, entry, f)
            entry.pop('original', None)
        related.append(entry)
        # The legacy "other editions" list (old readers): stated versions (P629 / P747, either direction, and editions of
        # the same parent) of the SAME kind as this title, by their own class and id; never a work of another kind.
        version = k in ('version_of', 'has_version') or (k == 'shares_source' and ev['property'] in ('P629', 'P747'))
        if version and ref and ref['kind'] == kind:
            row = dict(title=label, ref=ref, wikidata=t)
            if entry.get('year'):
                row['year'] = entry['year']
            if entry.get('country'):
                row['country'] = entry['country']
            if t in version_targets:
                row['original_work'] = True
            if not any(r['wikidata'] == t for r in legacy):
                legacy.append(row)
    unread += max(0, len(related) - VERSIONS_TARGETS)
    legacy.sort(key=lambda r: (not r.get('original_work'), r.get('year') or 9999, r['title']))
    answer = dict(kind=kind, versions=legacy, related=related[:VERSIONS_TARGETS], own=_described(kept, dict(title=own.get('l') or ''), own))
    if legacy:
        basis = next(((kept.entity(t, False) or {}).get('l') for t in version_targets if (kept.entity(t, False) or {}).get('l')), None) \
            or (own.get('l') if _qids(own, 'P747') else None)
        if basis:
            answer['basis'] = basis
    franchises = _qids(own, 'P8345')
    if franchises:
        try:
            e = client.facts(franchises[:1], False).get(franchises[0]) or {}
            answer['franchise'] = dict(ref=dict(kind='franchise', key=franchises[0].lower()), title=e.get('l') or 'Franchise')
        except client.short:
            interrupted = True
    answer['coverage'] = dict(read=len(answer['related']), unread=unread, complete=not (unread or interrupted), interrupted=interrupted)
    if unread or interrupted:
        answer['partial'] = True
    return answer


def versions(query, host):
    kind = query.get('media_type') if isinstance(query, dict) else None
    ids = query.get('ids') if isinstance(query, dict) and isinstance(query.get('ids'), dict) else {}
    ids = {k: str(v) for k, v in ids.items() if k in IDS and isinstance(v, (str, int))}
    if kind not in ('movie', 'tvshow') or not ids:
        return None
    key = 'versions.%d:%s:%s' % (ANSWER_MODEL, kind, json.dumps(ids, sort_keys=True))
    return _answer(host, key, 'versions', lambda client: _versions_live(kind, ids, client))
