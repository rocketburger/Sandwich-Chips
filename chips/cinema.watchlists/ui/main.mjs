// Watchlists' own screens (2026-11-17, D1 of the modularity audit). This module owns its words and its policy: which
// lists exist and what they are called, which service a Lists screen starts on, how the account's and this device's next
// episodes are merged, what an unread or partly read list means, and its title actions (Follow, Stop following,
// Tracking). It publishes them as SEMANTIC surfaces (cinema.surface/1) and title actions; the active skin draws them; the
// page ROUTES what it asks (lists.read, titles.call/open) and owns focus, keys and Back. Moved here unchanged in meaning
// from the page core (web/app.js Lists and title-card.mjs follow/tracking, alpha bf), which no longer knows any of it.

// ---- Words (owned here) -----------------------------------------------------------------------------------------------
// 0.12.0 (2026-11-24, user report: "Continue watching and Next up are pretty much the same thing"): Next up is part of
// Continue watching (each title of the list says its next episode), and Upcoming lists what airs from Continue watching
// and Plan to watch. Both are poster tiles, as every other list is.
export const LIST_SECTIONS = [['current', 'Continue watching'], ['upcoming', 'Upcoming'], ['planning', 'Plan to watch'],
  ['completed', 'Completed'], ['paused', 'On hold'], ['dropped', 'Dropped'], ['repeating', 'Rewatching'], ['following', 'Following']];
const SECTION_LABEL = Object.fromEntries(LIST_SECTIONS);
const LOCAL_SECTIONS = ['current', 'upcoming'];   // also from the series followed on this device, no account needed
// 0.13.1 (2026-11-24, user report: Upcoming "should only show upcoming shows that have been completed prior"): the new
// episodes of what you are watching, and the new seasons of what you completed; nothing from Plan to watch, and no new
// season of a title you are still watching.
const UPCOMING_FROM = ['current'];    // the account lists whose airing titles Upcoming lists (first page)
// 0.13.0 (2026-11-24, user report: "it should pick up new seasons too, but display the first episode of that season"):
// the lists whose titles' unaired next parts Upcoming lists, and how many pages of Completed it reads for them.
const SEASONS_FROM = ['completed'];
const COMPLETED_PAGES = 5;
// Following (2026-11-17, moved from the page core's "Manage following" screen): every local follow, to open or stop.
export const STOP_NOTE = 'Only the follow on this device goes. Your lists on any list service, your tracking choice, where you stopped watching and the episodes you watched stay as they are.';
// A connection a read may be tried with: "connected", or "unknown" (a stored connection not verified since Cinema
// started; never the same as not connected). The read's own answer then decides.
export const usableConnection = connection => connection === 'connected' || connection === 'unknown';
const LIST_PROBLEM = {
  not_connected: s => `${s} is not connected. Connect it in Settings › Extensions › Accounts & Services.`,
  needs_attention: s => `${s}'s saved sign-in no longer works. Check it in Settings › Extensions › Accounts & Services.`,
  accounts_off: () => 'Accounts & Services is off, so your list could not be read.',
  not_available: s => `${s} has no connection available in Cinema.`,
  timed_out: s => `${s} took too long to answer. Try again.`,
  busy: () => 'Accounts & Services is busy. Try again in a moment.',
  cancelled: () => 'The read was cancelled.',
  provider_failed: s => `${s} could not give your list just now (a network problem, a rate limit or a sign-in that no longer works).`,
};
// Why an account list was NOT read: said as what happened, never as an empty list.
export function listProblemText(serviceLabel, code) {
  const s = serviceLabel || 'The service';
  return (LIST_PROBLEM[code] || (x => `Your ${x} list could not be read just now.`))(s);
}
export function listCaption(entry, serviceLabel) {
  const remote = `${serviceLabel}: ${entry.progress}${entry.total ? ' of ' + entry.total : ''} watched`;
  // Cinema's own record for the same installment, kept apart from the service's count (never merged into it).
  return entry.local != null ? `${remote} · On this device: episode ${entry.local} finished` : remote;
}
export function nextCaption(i, section, origin) {
  const what = section === 'next' ? `Episode ${i.episode}${i.part && i.part !== i.label ? ' · ' + i.part : ''}${i.returning ? ' (next part)' : ''}`
    : (i.at ? `Episode ${i.episode} airs ${new Date(i.at * 1000).toISOString().slice(0, 10)}` : `Episode ${i.episode} · not aired yet`);
  const from = origin === 'account' ? `From your ${i.service_label || 'list'}: ${i.remote?.progress ?? 0}${i.remote?.total ? ' of ' + i.remote.total : ''} watched` : 'Followed on this device';
  return `${what} · ${from}`;
}

// Where a list comes from, said with its heading (0.11.1): the service and the media type it lists (the first kind the
// service declares, the one this screen reads), or this device for what is followed here.
const KIND_WORDS = {anime: 'anime', manga: 'manga', movies: 'films', shows: 'series', movie: 'films', tv: 'series'};
export function listSource(section, service) {
  if (section === 'following') return 'Followed on this device';
  const kind = (service?.kinds || [])[0];
  const account = service && usableConnection(service.connection) ? [service.label, KIND_WORDS[kind] || kind].filter(Boolean).join(' ') : '';
  if (LOCAL_SECTIONS.includes(section)) return account ? `${account} and series followed on this device` : 'Series followed on this device';
  return account || null;
}

// ---- Continue watching and Upcoming tiles (0.12.0) -----------------------------------------------------------------------
const day = at => new Date(at * 1000).toISOString().slice(0, 10);
// The stated ids of a list entry or a next-episode row ("ns:value"), and an installment locator when one is stated.
export const pairsOf = i => new Set(Object.entries(i?.ids || i?.media?.ids || {}).map(([k, v]) => `${k}:${v}`).concat(i?.installment ? [`@${i.installment}`] : []));
const shares = (a, b) => [...a].some(p => b.has(p));
const AHEAD = {next_aired: 2, upcoming: 1};
// Of the account's row and this device's row for one title, the one further along (a later episode; at the same
// episode, an aired one): an episode finished in Cinema counts even though the service was never told.
export function furthest(account, local) {
  const rank = r => r && AHEAD[r.state] ? [r.episode || 0, AHEAD[r.state]] : null;
  const a = rank(account), l = rank(local);
  if (!l) return account || null;
  if (!a) return local;
  return l[0] > a[0] || (l[0] === a[0] && l[1] > a[1]) ? local : account;
}
// A Continue watching tile: the list entry (title, cover, the service's count) and what comes next for it.
// 0.14.0 (2026-11-30, user report: "Mixed between shows to continue and next episodes. It should all be the next
// episode in the series"): EVERY tile is about the series' next episode: which one and whether it can be watched, or,
// when that is not known, that it is not known and why. No tile is a bare show. Nothing is computed here beyond what
// Watchlists placed (progress + 1 of an aired part, the order rules of account_next): an unaired episode is never
// offered as watchable and an unknown one is never guessed. Only an aired next episode opens that episode; the others
// open the title, where its episodes are.
export function continueTile(entry, row, serviceLabel, followed = false) {
  const base = {title: entry.title || 'Untitled', meta: [entry.format, entry.year].filter(Boolean).join(' · ') || null, art: entry.poster || null,
    ids: entry.media?.ids || null};
  const count = listCaption(entry, serviceLabel) + (followed && entry.local == null ? ' · also followed on this device' : '');
  const state = row?.state;
  if (state === 'next_aired') return {...base, badge: `Episode ${row.episode}`, subtitle: `Next to watch${row.returning ? ' (next part)' : ''} · ${count}`, row, open: 'next'};
  if (state === 'upcoming') return {...base, badge: `Episode ${row.episode}`, subtitle: `${row.at ? 'Airs ' + day(row.at) : 'Not aired yet'} · ${count}`};
  if (state === 'caught_up') return {...base, badge: 'Caught up', subtitle: `No next episode yet · ${count}`};
  const why = state === 'uncertain' && row.reason ? row.reason.replace(/\.$/, '') : 'What comes next was not read just now';
  return {...base, badge: 'Next episode unknown', subtitle: `${why} · ${count}`};
}
// A series followed on this device that is not on the account's list: its next aired episode.
export const followedTile = row => ({title: row.label || 'Untitled', badge: `Episode ${row.episode}`,
  subtitle: `Next to watch${row.part && row.part !== row.label ? ' · ' + row.part : ''} · Followed on this device`, row, open: 'next'});
// Upcoming's words (0.13.2, 2026-11-24, user report: the Upcoming labels were hard to read). A tile's title is the
// title alone (no badge: the skin joins a badge into the title line, which wrapped), and ONE short caption says what
// and when: "Episode 10 · Sun, Nov 29", "Season premiere · April 2027", "Film · Date not announced". The date is the
// viewer's own calendar day (an air time late in the evening is not shown as the next day's UTC date), with the year
// only when it is not this year, and "Today"/"Tomorrow" when it is that close. Where a tile comes from is said only when
// it is not the account's list: "Followed on this device". No raw format codes ("tv", "movie") and no repeated parent title.
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
export function airDate(at, now = Date.now()) {
  const d = new Date(at * 1000), today = new Date(now);
  const days = Math.round((midnight(d) - midnight(today)) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Tomorrow';
  const opts = {weekday: 'short', month: 'short', day: 'numeric', ...(d.getFullYear() !== today.getFullYear() ? {year: 'numeric'} : {})};
  return d.toLocaleDateString('en-US', opts);
}
// A stated start: "2027", "2027-04" -> "April 2027", "2027-04-05" -> "Apr 5, 2027" (or this year's "Mon, Apr 5").
export function startDate(starts, now = Date.now()) {
  const [y, m, d] = String(starts).split('-').map(Number);
  if (!m) return String(y);
  if (!d) return `${MONTHS[m - 1]} ${y}`;
  return airDate(new Date(y, m - 1, d, 12).getTime() / 1000, now);
}
const when = (at, starts, now) => at ? airDate(at, now) : starts ? startDate(starts, now) : 'Date not announced';
// An Upcoming tile: a title on Continue watching that still airs, its next episode and when.
export function upcomingTile(entry, status, now = Date.now()) {
  const nxt = entry.next_airing || null;
  return {title: entry.title || 'Untitled', badge: null, art: entry.poster || null, meta: null, ids: entry.media?.ids || null, at: nxt?.at || null,
    subtitle: [nxt?.episode ? `Episode ${nxt.episode}` : null, when(nxt?.at, null, now)].filter(Boolean).join(' · ')};
}
export const followedUpcomingTile = (row, now = Date.now()) => ({title: row.label || 'Untitled', badge: null, at: row.at || null,
  subtitle: `Episode ${row.episode} · ${when(row.at, null, now)}`, meta: 'Followed on this device', row, open: 'title'});
// A new season (0.13.0): the next part of a title on the list that has not aired yet, said as its premiere (its first
// episode), with its date when the service states one (the first episode's air time, else its stated start: a year,
// month or day). A film is said as a film, not as a season or an episode.
export function seasonTile(entry, part, now = Date.now()) {
  const first = part.next_airing || null;
  const what = part.format === 'movie' ? 'Film' : (first?.episode || 1) > 1 ? `Episode ${first.episode}` : 'Season premiere';
  return {title: part.title || `${entry.title || 'Untitled'}: next season`, badge: null, art: part.poster || null, meta: null,
    ids: part.ids || null, at: first?.at || null, starts: first ? null : part.starts || null,
    subtitle: `${what} · ${when(first?.at, part.starts, now)}`};
}
// What airs soonest first: a dated episode by its time, then a stated start (year, month or day), then no date (in
// list order).
export const bySoonest = tiles => tiles.map((t, i) => [t, i]).sort(([a, i], [b, j]) => (a.at || Infinity) - (b.at || Infinity)
  || (a.at || b.at ? 0 : startOrder(a.starts, b.starts)) || i - j).map(([t]) => t);
// A stated start before none; two stated starts in date order (YYYY < YYYY-MM < YYYY-MM-DD of the same year compare as text).
const startOrder = (a, b) => a && b ? (a < b ? -1 : a > b ? 1 : 0) : a ? -1 : b ? 1 : 0;

// ---- The Lists screen ---------------------------------------------------------------------------------------------------
const callId = () => { const b = new Uint8Array(12);globalThis.crypto.getRandomValues(b);return Array.from(b, x => x.toString(16).padStart(2, '0')).join(''); };
export class ListsScreen {
  constructor(lists, titles, onChange = () => {}) {
    Object.assign(this, {lists, titles, onChange});
    this.state = {services: [], service: null, section: null, page: 1, items: [], hasNext: false, message: '', loading: false, opened: false};
    this.generation = 0;this.calls = [];this.closed = false;
    this.now = () => Date.now();   // the clock Upcoming's dates are said against ("Today", this year's dates without a year)
  }
  // Every read this screen has in flight is withdrawn (both legs of Next up, or a list page).
  withdraw() { for (const call of this.calls) this.lists.cancel(call);this.calls = []; }
  async open(hint = null) {
    // The initial service lookup belongs to THIS opening: answered (or failed) after close or another open, it changes
    // nothing and reads nothing (review of bg).
    const gen = ++this.generation, mine = () => !this.closed && gen === this.generation;
    let services = [];
    try { services = ((await this.lists.read('watchlists', {})).services || []).filter(s => s.reads); }
    catch (error) { if (!mine()) return;this.state = {...this.state, opened: true, message: error.message || 'Lists could not be read.'};return this.onChange(); }
    if (!mine()) return;
    const service = services.find(s => s.connection === 'connected') || services.find(s => usableConnection(s.connection)) || services[0] || null;
    this.state = {...this.state, opened: true, services, service: service?.id || null, page: 1, confirm: null,
      section: hint === 'following' ? 'following' : 'current'};
    return this.load(false);
  }
  choose(section) { if (!SECTION_LABEL[section]) return;this.state.section = section;return this.load(false); }
  chooseService(id) { if (!this.state.services.some(s => s.id === id)) return;this.state.service = id;return this.load(false); }
  more() { return this.load(true); }
  close() { this.closed = true;this.generation++;this.withdraw(); }
  async load(more = false) {
    if (this.closed) return;
    const st = this.state;
    if (more && (st.loading || !st.hasNext)) return;          // one More at a time, and only when there is a next page
    // A request generation: a tab, service or page change supersedes every earlier read; what each read asked for is
    // captured BEFORE it waits, and a stale answer (success or error) changes nothing.
    const gen = ++this.generation;
    this.withdraw();
    const want = {service: st.service, section: st.section, page: more ? st.page + 1 : 1};
    const current = () => !this.closed && gen === this.generation && st === this.state && st.service === want.service && st.section === want.section;
    st.loading = true;if (!more) { st.items = [];st.hasNext = false; }
    st.message = 'Loading…';this.onChange();
    const service = st.services.find(s => s.id === want.service);
    let items = [], message = '', hasNext = false;
    try {
      if (want.section === 'following') {
        const r = await this.lists.read('followed', {page: want.page});
        if (!current()) return;
        items = (r.items || []).map(f => ({title: f.label || 'Untitled', subtitle: f.available ? `Opens in ${f.provider_label || 'its video extension'}` : 'Its video extension is off or not installed',
          follow: f}));
        hasNext = (r.page || 1) < (r.pages || 1);
        if (!items.length && !more) message = 'You follow no series on this device. Follow one from its card.';
        else if (!more) message = `${r.total} ${r.total === 1 ? 'series' : 'series'} on this device. Choose one to open it or stop following it.`;
      } else if (want.section === 'current') {
        // Continue watching (0.12.0): the account's list as poster tiles, each saying what comes next for it (the
        // account's next episode, or this device's when it is further along), then the series followed on this device
        // that are not on the list. A later page decorates its titles with the rows read for the first.
        const asked = usableConnection(service?.connection);
        const call = callId(), call2 = callId();
        if (!more) this.calls = [call, call2];
        const listRead = asked ? this.lists.read('list', {service: service.id, kind: (service.kinds || [])[0] || null, status: 'current', page: want.page})
          .catch(error => ({state: 'refused', code: null, error: error.message, entries: []})) : Promise.resolve(null);
        const nextRead = more ? Promise.resolve(st.next || {account: {items: []}, local: {items: []}}) : Promise.all([
          asked ? this.lists.read('accountnext', {service: service.id, call: call2}).catch(error => ({items: [], error: error.message})) : Promise.resolve({items: []}),
          this.lists.read('upnext', {call}).catch(error => ({items: [], error: error.message}))]).then(([account, local]) => ({account, local}));
        const [page, next] = await Promise.all([listRead, nextRead]);
        if (!current()) return;
        st.next = next;
        const accountRows = next.account.items || [], localRows = next.local.items || [];
        const placed = new Set();
        for (const e of (page?.state === 'ok' ? page.entries : [])) {
          const mine = pairsOf(e.media);
          // 0.14.0: an account row is matched to the entry it was decided FOR (entry_ids), never by the installment it points
          // to (a next part's ids would land it on that part's own entry; caught up / uncertain rows name no installment).
          const account = accountRows.find(r => shares(r.entry_ids ? pairsOf({ids: r.entry_ids}) : pairsOf(r), mine)), local = localRows.find(r => shares(pairsOf(r), mine));
          if (local) placed.add(local);
          items.push(continueTile(e, furthest(account, local), service.label, !!local));
        }
        if (!more) for (const r of localRows) if (!placed.has(r) && r.state === 'next_aired' && !items.some(t => t.row && shares(pairsOf(t.row), pairsOf(r)))) items.push(followedTile(r));
        hasNext = page?.state === 'ok' && !!page.has_next;
        const uncertain = accountRows.filter(i => i.state === 'uncertain' || i.state === 'unavailable').length;
        const readState = next.account.error ? 'refused' : (next.account.account?.state || 'ok');
        const missing = (next.account.account?.failed || []).map(f => SECTION_LABEL[f.status] || f.status);
        const nextProblem = asked && readState !== 'ok' && !more ? (readState === 'partial'
          ? `Only part of your ${service.label} list could be read: ${missing.join(' and ')} could not be read. ${listProblemText(service.label, next.account.account.code)}`
          : `What comes next could not be read: ${next.account.error || listProblemText(service.label, next.account.account?.code)}`) : '';
        const empty = asked ? (page.state === 'ok' ? 'Nothing on this list.' : '') : localRows.length ? ''
          : service ? `Nothing to continue: you follow no series on this device. Connect ${service.label} in Settings › Extensions › Accounts & Services to see your list.`
            : 'Nothing to continue: you follow no series on this device.';
        message = [!items.length && !more ? empty : '', asked && page.state !== 'ok' ? (page.error || listProblemText(service.label, page.code)) : '', nextProblem,
          uncertain && !more ? `For ${uncertain} of your list's titles, what comes next could not be placed exactly (not guessed).` : '',
          !more ? next.local.error || '' : ''].filter(Boolean).join(' ');
      } else if (want.section === 'upcoming') {
        // Upcoming (0.12.0): every title on Continue watching and Plan to watch that still airs, with its next episode
        // and when (the list's own airing facts: nothing else is read), whatever your progress; then what the series
        // followed on this device announce. Soonest first.
        // 0.13.0: also every title on Completed (0.13.1: Completed only) whose next part (a new season) has not aired yet,
        // as that part's first episode (Completed read up to COMPLETED_PAGES pages). 0.13.1: Plan to watch is not read.
        const asked = usableConnection(service?.connection);
        const call = callId();this.calls = [call];
        const read = (status, page) => this.lists.read('list', {service: service.id, kind: (service.kinds || [])[0] || null, status, page})
          .catch(error => ({state: 'refused', error: error.message, entries: []}));
        const completed = async () => {
          const pages = [];
          for (let page = 1; page <= COMPLETED_PAGES; page++) {
            const got = await read('completed', page);pages.push(got);
            if (got.state !== 'ok' || !got.has_next || !current()) break;
          }
          return pages;
        };
        const [current1, done, local] = await Promise.all([asked ? read('current', 1) : null,
          asked ? completed() : [], this.lists.read('upnext', {call}).catch(error => ({items: [], error: error.message}))]);
        if (!current()) return;
        const read_ = {current: [current1].filter(Boolean), completed: done};
        const entriesOf = status => read_[status].flatMap(p => p.state === 'ok' ? p.entries : []);
        const keyOf = ids => Object.entries(ids || {}).map(([k, v]) => `${k}:${v}`).sort().join('|');
        const listed = new Set(Object.keys(read_).flatMap(s => entriesOf(s).map(e => keyOf(e.media?.ids))));
        const tiles = [], seen = new Set();
        for (const status of UPCOMING_FROM) for (const e of entriesOf(status)) {
          const key = keyOf(e.media?.ids);
          if ((e.airing === true || e.next_airing) && !seen.has(key)) { seen.add(key);tiles.push(upcomingTile(e, status, this.now())); }
        }
        for (const status of SEASONS_FROM) for (const e of entriesOf(status)) {
          const key = keyOf(e.next_part?.ids);
          // a new season already on one of your lists is said by its own entry (above, or as you listed it)
          if (e.next_part?.ids && !listed.has(key) && !seen.has(key)) { seen.add(key);tiles.push(seasonTile(e, e.next_part, this.now())); }
        }
        for (const r of local.items || []) if (r.state === 'upcoming' && !tiles.some(t => shares(pairsOf(t), pairsOf(r)))) tiles.push(followedUpcomingTile(r, this.now()));
        items = bySoonest(tiles);
        const failed = Object.entries(read_).map(([s, pages]) => [s, pages.find(p => p.state !== 'ok')]).filter(([, p]) => p);
        const firstOnly = current1?.state === 'ok' && current1.has_next;
        const doneMore = done.length === COMPLETED_PAGES && done.at(-1)?.state === 'ok' && done.at(-1).has_next;
        message = [!items.length ? (asked && !failed.length ? 'Nothing still to air: no new episode of what you are watching, no new season of what you completed, and nothing announced for the series you follow on this device.'
          : 'Nothing announced for the series you follow on this device.') : '',
        failed.length ? `${failed.map(([s]) => SECTION_LABEL[s]).join(' and ')} could not be read: ${failed[0][1].error || listProblemText(service.label, failed[0][1].code)}` : '',
        firstOnly ? 'Only the first page of Continue watching was read.' : '',
        doneMore ? `New seasons were looked for in the first ${COMPLETED_PAGES * 50} titles of Completed only.` : '', local.error || ''].filter(Boolean).join(' ');
      } else if (!service || !usableConnection(service.connection)) {
        message = service ? `Connect ${service.label} in Settings › Extensions › Accounts & Services to see this list. Connecting only reads it: nothing is tracked or sent.`
          : 'No list service can be read yet.';
      } else {
        const r = await this.lists.read('list', {service: service.id, kind: (service.kinds || [])[0] || null, status: want.section, page: want.page});
        if (!current()) return;
        if (r.state !== 'ok') message = listProblemText(service.label, r.code);
        items = (r.entries || []).map(e => ({title: e.title || 'Untitled', subtitle: listCaption(e, service.label), meta: [e.format, e.year].filter(Boolean).join(' · '),
          art: e.poster || null, ids: e.media?.ids || null}));
        hasNext = r.state === 'ok' && !!r.has_next;
        if (r.state === 'ok' && !items.length && !more) message = 'Nothing on this list.';
      }
    } catch (error) { if (!current()) return;message = error.message; }
    finally { if (gen === this.generation) st.loading = false; }
    st.page = want.page;
    st.items = more ? [...st.items, ...items] : items;st.hasNext = hasNext;st.message = message || (st.items.length ? '' : 'Nothing here.');
    this.onChange();
  }
  descriptor() {
    const st = this.state;
    const sections = [];
    const asked = st.confirm != null ? st.items[st.confirm] : null;
    if (st.services.length > 1) sections.push({heading: 'Service', items: st.services.map(s => ({kind: 'action', id: 'svc.' + s.id, label: s.label, tone: s.id === st.service ? 'primary' : 'normal'}))});
    sections.push({items: LIST_SECTIONS.map(([key, label]) => ({kind: 'action', id: 'sec.' + key, label, tone: key === st.section ? 'primary' : 'normal'}))});
    if (asked) sections.push({heading: `“${asked.title}”`, items: [{kind: 'text', text: STOP_NOTE, tone: 'muted'},
      ...(asked.follow.available ? [{kind: 'action', id: 'f.open', label: 'Open its title'}] : []),
      {kind: 'action', id: 'f.stop', label: 'Stop following', tone: 'danger'}, {kind: 'action', id: 'f.keep', label: 'Keep following'}]});
    // 0.11.1 (2026-11-24, user report): the list's heading names where it comes from (service and media type), and what
    // the screen has to say (nothing on it, could not be read, a partial read) sits where the titles would be, below the
    // tabs, never between the page title and the tabs.
    const service = st.services.find(s => s.id === st.service);
    const note = st.loading ? null : st.message || null;
    sections.push({items: [{kind: 'list', id: 'titles', layout: st.section === 'following' ? 'rows' : 'tiles',
      label: [SECTION_LABEL[st.section], listSource(st.section, service)].filter(Boolean).join(' · ') || null,
      items: st.items.map((e, i) => ({id: 'e' + i, title: e.title, badge: e.badge || null, subtitle: e.subtitle, meta: e.meta || null, art: e.art || null})),
      more: st.hasNext ? 'more' : null, moreLabel: 'More'},
      // a text right after the list (not the list's own `empty`, which is kept short: these explanations are longer)
      ...(note ? [{kind: 'text', text: note, tone: 'muted'}] : [])]});
    return {title: 'Lists', lead: null, status: st.loading ? {state: 'pending', text: 'Loading…'} : null, sections};
  }
  async stop(entry) {
    const st = this.state;
    try { await this.lists.read('unfollow', {key: entry.follow.key});this.onFollows?.();if (this.closed || st !== this.state) return;
      st.confirm = null;await this.load(false);st.message = `Not following “${entry.title}” any more. ${STOP_NOTE}`;this.onChange(); }
    catch (error) { if (this.closed || st !== this.state) return;st.message = error.message || 'That could not be done.';this.onChange(); }
  }
  act({id, item}) {
    const asked = this.state.confirm != null ? this.state.items[this.state.confirm] : null;
    if (id === 'f.keep') { this.state.confirm = null;return this.onChange(); }
    if (id === 'f.stop' && asked) return this.stop(asked);
    if (id === 'f.open' && asked) { this.state.confirm = null;return this.titles.open({title: asked.follow}); }
    if (id.startsWith('sec.')) { this.state.confirm = null;return this.choose(id.slice(4)); }
    if (id.startsWith('svc.')) return this.chooseService(id.slice(4));
    if (id === 'more') return this.more();
    if (id === 'titles' && item) {
      const index = Number(item.slice(1)), entry = this.state.items[index];if (!entry) return;
      if (entry.follow) { this.state.confirm = index;return this.onChange(); }
      if (entry.row) return this.titles.open({[entry.open]: entry.row});
      if (entry.ids) return this.titles.open({ids: entry.ids});
    }
  }
}

// ---- Home's Continue and Following rows (moved from the page core, 2026-11-17 review of bh) ------------------------------
// What a continuity item says and what choosing it does. Only an aired next episode opens an episode (then its sources:
// never a play); an upcoming, uncertain or caught-up work opens its title to browse; a work that could not be read does
// nothing.
const UNREAD = {provider_unavailable: provider => `${provider || 'Its video extension'} is off or not available.`,
  not_read: () => 'Not read in time; shown again next time.', timed_out: () => 'Not read in time; shown again next time.',
  cancelled: () => 'Not read in time; shown again next time.',
  busy: () => 'Cinema was busy reading other series; shown again next time.',
  provider_changed: () => 'Its video extension changed while it was read; shown again next time.'};
// Tiles of providers that are no longer registered, marked at once from the `following` answer (no provider is asked).
export function markGone(items, providers) {
  const present = new Set(providers || []);
  return (items || []).map(item => present.has(item.provider) ? item
    : {...item, state: 'unavailable', code: 'provider_unavailable', installment: undefined, ids: undefined, episode: undefined, resume: undefined, stale: false});
}
// 0.16.0 (2026-12-21, the user's shared flow): Cinema states the episode in progress (`resume`: the latest thing watched
// of this series was stopped inside it). That tile is in Continue, says Resume, and opens THAT episode; else the next.
const inProgress = item => !!(item?.resume && typeof item.resume.installment === 'string' && Number.isInteger(item.resume.episode));
const clockOf = ms => { const s = Math.floor(ms / 1000), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`; };
export const resumeRow = item => ({...item, installment: item.resume.installment, ids: item.resume.ids || item.ids, episode: item.resume.episode,
  episode_ids: undefined, episodeLocator: undefined});
export function upNextText(item) {
  const part = item.part && item.part !== item.label ? ` · ${item.part}` : '';
  const from = item.stale ? ' (from earlier)' : '';
  const title = item.label || 'Untitled';
  if (inProgress(item)) return {title, badge: `Episode ${item.resume.episode}`,
    // A point only when Cinema states one (a Play starts there); else it is said as in progress, never "Resume".
    line: `${Number.isInteger(item.resume.position_ms) ? 'Resume from ' + clockOf(item.resume.position_ms) : 'Episode in progress'}${from}`, action: 'resume'};
  if (item.state === 'next_aired') return {title, badge: `Episode ${item.episode}`, line: `Next to watch${part}${from}`, action: 'episode'};
  if (item.state === 'upcoming') return {title, badge: 'Upcoming', line: `Upcoming: episode ${item.episode}${part}${item.at ? ' · ' + new Date(item.at * 1000).toISOString().slice(0, 10) : ''}${from}`, action: 'title'};
  if (item.state === 'caught_up') return {title, badge: 'Caught up', line: `You are caught up${from}`, action: 'title'};
  if (item.state === 'uncertain') return {title, badge: 'Your choice', line: `${item.reason}${from}`, action: 'title'};
  return {title, badge: 'Unavailable', line: (UNREAD[item.code] || (() => 'Could not be read right now.'))(item.provider_label), action: null};
}
export const FRESH_MS = 60000;   // an answer this recent is shown again without a new read
// The rows: read only while Home is shown (one bounded, cancellable read at a time); a late answer after Home was left,
// or superseded, changes nothing. Continue: next aired episodes; Following: the rest, then Manage following.
export class HomeRows {
  constructor(lists, titles, onChange = () => {}, now = () => Date.now()) {
    Object.assign(this, {lists, titles, onChange, now});
    this.state = {follows: 0, counted: false, items: null, error: null, shown: 0, lifecycle: null, loadedAt: 0};
    this.generation = 0;this.call = null;this.visible = false;this.stale = false;
  }
  withdraw() { if (this.call) this.lists.cancel(this.call);this.call = null; }
  show() { this.visible = true;return this.refresh(); }
  hide() { this.visible = false;this.generation++;this.withdraw(); }
  changed() { this.stale = true;this.refresh(); }   // a follow changed (this module's own action): the count at once, rows when shown
  async refresh() {
    const gen = ++this.generation, mine = () => gen === this.generation, st = this.state;
    let f, counted = true;
    try { f = await this.lists.read('following', {}); } catch (_) { f = {follows: 0, providers: [], lifecycle: null};counted = false; }
    if (!mine()) return;
    st.counted = counted;
    if (!f.follows) { Object.assign(st, {follows: 0, items: null, error: null});return this.onChange(); }
    st.follows = f.follows;
    if (st.items && f.lifecycle !== st.lifecycle) { st.items = markGone(st.items, f.providers);st.loadedAt = 0;this.onChange(); }
    if (!this.stale && st.items && this.now() - st.loadedAt < FRESH_MS) return this.onChange();
    if (!this.visible) return this.onChange();
    this.withdraw();const call = callId();this.call = call;this.stale = false;this.onChange();
    try {
      const a = await this.lists.read('upnext', {call});
      if (!mine()) return;
      Object.assign(st, {items: a.items, follows: a.follows, shown: a.shown, lifecycle: a.lifecycle, error: null, loadedAt: this.now()});
    } catch (error) {
      if (!mine()) return;
      if (error.code === 'watchlists_off') Object.assign(st, {follows: 0, counted: false, items: null});
      else if (error.code === 'watchlists_update') st.error = error.message;
      else if (error.code !== 'cancelled') st.error = st.items ? null : 'Your followed series could not be read right now.';
    } finally { if (this.call === call) this.call = null; }
    this.onChange();
  }
  descriptor() {
    const st = this.state;
    // 0.15.1: known to follow nothing: how to start, and the Lists page, so Home is there before the first follow. Nothing
    // is suggested or read for it. A count that could not be read says nothing.
    if (!st.follows) return {sections: !st.counted ? [] : [{heading: 'Following', items: [{kind: 'list', id: 'following', layout: 'tiles', items: [],
      empty: 'Open a series and choose Follow. Its next episode then shows here.', more: 'lists', moreLabel: 'Continue watching', moreNote: 'On the Lists page'}]}]};
    const manage = {more: 'manage', moreLabel: 'Manage following', moreNote: `${st.follows} series on this device`};
    // Still reading (or unreadable): Following already offers Manage following, so Home has these rows at once.
    if (!st.items) return {status: {state: st.error ? 'error' : 'pending', text: st.error || 'Reading your followed series…'},
      sections: [{heading: 'Continue', items: [{kind: 'text', text: st.error || 'Reading your followed series…', tone: st.error ? 'warning' : 'muted'}]},
        {heading: 'Following', items: [{kind: 'list', id: 'following', layout: 'tiles', items: [], ...manage}]}]};
    // 0.16.0: the tile is the SHOW's (its title, and its own poster when Cinema states one); the episode is its badge.
    const tile = (item, i) => { const x = upNextText(item);
      return {id: 'i' + i, title: x.title, badge: x.badge, subtitle: x.line, meta: item.provider_label || null, art: typeof item.art === 'string' ? item.art : null,
        tone: watchable(item) ? 'normal' : 'muted', disabled: !x.action}; };
    // In Cinema's order (the latest watched first): every series with an episode to watch now, in progress or next.
    const watchable = x => inProgress(x) || x.state === 'next_aired';
    const indexed = st.items.map((item, i) => [item, i]);
    const next = indexed.filter(([x]) => watchable(x)), other = indexed.filter(([x]) => !watchable(x));
    const sections = [];
    if (next.length) sections.push({heading: 'Continue', items: [{kind: 'list', id: 'continue', layout: 'tiles', items: next.map(([x, i]) => tile(x, i))}]});
    const following = [{kind: 'list', id: 'following', layout: 'tiles', items: other.map(([x, i]) => tile(x, i)), ...manage}];
    if (st.follows > st.shown) following.push({kind: 'text', text: `Showing ${st.shown} of ${st.follows} series: the ones watched most recently, then the latest followed.`, tone: 'muted'});
    sections.push({heading: 'Following', items: following});
    return {sections};
  }
  act({id, item}, showFollowing, showLists) {
    if (id === 'manage') return showFollowing();
    if (id === 'lists') return showLists?.();
    const row = item ? this.state.items?.[Number(item.slice(1))] : null;if (!row) return;
    const action = upNextText(row).action;
    if (action === 'resume') return this.titles.open({next: resumeRow(row)});
    if (action === 'episode') return this.titles.open({next: row});
    if (action === 'title') return this.titles.open({title: row});
  }
}

// ---- Title actions: Follow and Tracking ----------------------------------------------------------------------------------
export function destinationLabel(t) {
  const d = t?.current?.destination;
  return d === 'none' ? 'None' : d ? (t.suggestions?.find(s => s.service === d)?.label || d) : 'Not chosen';
}
export function titleActions(t) {
  if (!t || t.off) return [];
  const choices = [['unset', 'Not chosen', ''], ['none', 'None', 'none'], ...(t.suggestions || []).filter(s => s.compatible).map(s => [s.service, s.label, s.service])];
  return [t.followed ? {id: 'unfollow', label: 'Stop following'} : {id: 'follow', label: 'Follow'},
    {id: 'tracking', label: `Tracking: ${destinationLabel(t)}`, note: [t.current?.explanation, t.note].filter(Boolean).join(' '),
      choices: choices.map(([id, label, value]) => ({id, label, checked: (t.current?.destination || '') === value}))}];
}

let current = null;
export function mount(cinema) {
  if (!cinema.titles || !cinema.lists || !cinema.surfaces) return;   // an older Cinema: nothing of this module's shows
  const known = new Map();   // title ref -> what this module read for it (bounded)
  let alive = true;
  const handle = cinema.titles.actions(title => titleActions(known.get(title.ref)), {
    async onOpen(title) {
      if (!title.media || known.has(title.ref)) return;
      try {
        const [suggested, destination] = await Promise.all([cinema.titles.call(title.ref, 'suggest'), cinema.titles.call(title.ref, 'destination')]);
        known.set(title.ref, {suggestions: suggested.suggestions || [], note: suggested.note || '', followed: !!suggested.followed, key: suggested.key || null, current: destination});
      } catch (error) { known.set(title.ref, {off: true}); }
      while (known.size > 32) known.delete(known.keys().next().value);
      if (alive) handle.changed();
    },
    async onAction({title, id, choice}) {
      const t = known.get(title);if (!t || t.off) return;
      try {
        if (id === 'follow') { const r = await cinema.titles.call(title, 'follow');Object.assign(t, {followed: true, key: r.key || t.key});cinema.titles.status(title, 'Following this series.');home?.changed(); }
        else if (id === 'unfollow' && t.key) { await cinema.titles.call(title, 'unfollow', {key: t.key});t.followed = false;cinema.titles.status(title, 'Not following any more. Only the follow on this device went.');home?.changed(); }
        else if (id === 'tracking' && choice) { t.current = await cinema.titles.call(title, 'bind', {destination: choice === 'unset' ? null : choice});cinema.titles.status(title, t.current?.explanation || ''); }
        else return;
      } catch (error) { cinema.titles.status(title, error.message || 'That did not work.');return; }
      if (alive) handle.changed();
    },
  });
  // Home's rows (Continue, Following): this module's own, drawn by the skin on Home.
  let homeHandle = null;
  const home = cinema.surfaces.home ? new HomeRows(cinema.lists, cinema.titles, () => { if (alive && homeHandle) homeHandle.update(home.descriptor()); }) : null;
  if (home) {
    homeHandle = cinema.surfaces.home(home.descriptor(), {onAction: p => home.act(p, () => view?.show?.('following'), () => view?.show?.('current')), onOpen: () => home.show(), onClose: () => home.hide()});
    home.refresh();   // the count at once, so a Home that has only these rows can be the start view
  }
  // The Lists screen: a view in the page's navigation whose content the skin draws.
  let screen = null, view = null;
  const draw = () => { if (alive && view && screen) view.update(screen.descriptor()); };
  const fresh = () => { const s = new ListsScreen(cinema.lists, cinema.titles, draw);s.onFollows = () => home?.changed();return s; };
  screen = fresh();
  view = cinema.surfaces.view({label: 'Lists', placement: 'page'}, screen.descriptor(), {   // a full page, as Lists always was
    onAction: payload => screen.act(payload),
    onOpen: hint => { screen.close();screen = fresh();draw();screen.open(hint); },
    onClose: () => screen.close(),
  });
  current = {stop() { alive = false;screen?.close();home?.hide(); }};
}
export function unmount() { current?.stop();current = null; }
