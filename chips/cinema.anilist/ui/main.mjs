// AniList, its Settings part: sign in at AniList's own page (or paste a token), check and disconnect. It publishes a SEMANTIC
// surface (cinema.surface/1) which the active skin draws; the title language is an ordinary preference, and what is reported
// to AniList is chosen in the media extension's own Tracking section, never here.
//
// The typed token goes from the page's secret field straight to this chip's declared Settings action: read once, never kept
// here, never shown again.

const CONNECTION = {connected: 'Connected', not_connected: 'Not connected', needs_attention: 'Needs attention', unknown: 'Not checked yet'};
const ATTEMPT = {
  authentication_failed: 'AniList did not accept this token. Check it and try again.', token_expired: 'This token has expired. Get a new one and try again.',
  timed_out: 'The sign-in waited 10 minutes without a token, so Cinema stopped waiting. Nothing was kept.', rate_limited: 'AniList is limiting requests just now. Try again in a minute.',
  network: 'AniList could not be reached. Check the connection and try again.', service_error: 'AniList had a problem. Try again later.',
  bad_response: 'AniList answered something Cinema does not understand. Nothing was changed.', save_failed: 'The token was accepted but could not be saved. Your previous sign-in, if any, is unchanged.',
  write_unconfirmed: 'The token may or may not have been saved. Choose Check now to see what Cinema has.', stopped: 'The AniList extension stopped before the token was saved.',
  internal: 'Something went wrong. Nothing was changed.',
};
const OUTCOME = {
  invalid_key: 'That does not look like an AniList access token (three parts separated by dots).', already_pending: 'A sign-in is already being checked.',
  stopped: 'The AniList extension is stopping. Nothing was changed.', unsupported: 'The browser could not be opened. Paste a token instead.',
  not_registered: 'Sign-in is not available in this Cinema. Paste a token instead.', nothing_pending: 'Nothing was being connected.', cancelled: 'Cancelled. Nothing was changed.',
  already_checking: 'Already checking.', disconnected: 'Disconnected. Cinema no longer keeps the token.', not_connected: 'There was no connection to remove.',
  failed: 'The token could not be removed just now. Try again.',
};
const REASON = {too_large: 'larger than an account answer can be', not_json: 'not readable as data', not_object: 'not the expected kind of data', redirect: 'a redirect (not followed)',
  graphql_errors: 'an error message from AniList', no_viewer: 'no account in the answer', viewer_id: 'no usable account number', viewer_name: 'no account name',
  http_status: 'an unexpected status', edge_refused: 'refused at the network edge in front of AniList, before reaching it'};
const GONE = {off: 'Turn AniList on to connect it.', not_running: 'The AniList extension is not running just now.', replaced: 'The AniList extension was restarted. Read again.',
  busy: 'The AniList extension is busy. Try again.'};
const act = (id, label, note = null, tone = 'normal') => ({kind: 'action', id, label, note, tone});
const text = (t, tone = 'muted') => ({kind: 'text', text: t, tone});
const working = view => ['verifying', 'saving'].includes(view?.attempt?.state) || !!view?.checking;

export function details(attempt) {
  const d = attempt && typeof attempt.detail === 'object' ? attempt.detail : null;
  if (!d) return '';
  const size = Number.isInteger(d.bytes) ? (d.reason === 'too_large' ? `more than ${d.bytes - 1} bytes` : `${d.bytes} bytes`) : '';
  return [Number.isInteger(d.http) ? `HTTP ${d.http}` : '', typeof d.media === 'string' ? d.media : '', size, REASON[d.reason] || ''].filter(Boolean).join(' · ');
}

export function surfaceOf(s) {
  if (s.screen === 'key') return {title: 'AniList access token', lead: s.note || 'Paste the token AniList shows after you approve Cinema, or one you already have. Cinema checks with AniList who it belongs to, keeps it encrypted for your Windows account, and never shows it again. Tokens last about a year.',
    sections: [{items: [{kind: 'secret', id: 'key', label: 'Access token', max: 2048, submit: 'connect'}, act('connect', 'Connect', 'Checks the token, then saves it', 'primary'), act('keep', 'Cancel', 'Nothing is sent')]}]};
  if (s.screen === 'confirm') return {title: 'Disconnect AniList?', lead: 'Cinema removes the token it keeps. The token itself stays valid at AniList until it expires or you revoke it there. Nothing on your lists changes; episodes still waiting to be sent stay waiting for this account.',
    sections: [{items: [act('confirm', 'Disconnect', 'Removes the token from Cinema', 'danger'), act('keep', 'Keep the connection')]}]};
  const {view} = s, items = [];
  if (!view) items.push(text(s.loading ? 'Reading the AniList connection…' : s.note || 'The connection could not be read just now.', s.loading ? 'muted' : 'warning'), act('reload', 'Read again'));
  else {
    const state = view.attempt?.state, waiting = state === 'awaiting_token', connecting = state === 'verifying' || state === 'saving';
    const rows = [{label: 'AniList', value: view.checking ? 'Checking…' : connecting ? 'Connecting…' : CONNECTION[view.connection] || CONNECTION.unknown}];
    if (view.connection === 'needs_attention') rows.push({label: 'What to do', value: 'The saved token no longer works (it expired or was revoked). Sign in again, or disconnect.'});
    const said = s.note || (waiting || connecting || state === 'connected' ? '' : ATTEMPT[view.attempt?.code] || '');
    if (said) rows.push({label: 'Last attempt', value: said});
    const more = details(view.attempt);
    if (more) rows.push({label: 'Details', value: more});
    items.push({kind: 'facts', rows});
    if (waiting) items.push(text('AniList is open in your browser. Approve Cinema there; AniList then shows a token. Paste it here. Cinema waits up to 10 minutes.', 'normal'),
      act('key', 'Paste the token from AniList', 'Checks it, then saves it', 'primary'), act('cancel', 'Cancel', 'Stops waiting; nothing is kept'));
    else if (connecting) items.push(act('cancel', 'Cancel connecting', 'Stops before the token is saved'));
    else {
      const first = view.connection === 'not_connected' ? 'primary' : 'normal';
      if (s.signIn) items.push(act('authorize', view.connection === 'connected' ? 'Sign in to AniList again' : 'Sign in with AniList', 'Opens AniList in your browser to approve Cinema', first));
      items.push(act('key', view.connection === 'not_connected' ? 'Connect with an access token' : 'Use another access token', s.signIn ? 'If you already have one' : null, s.signIn ? 'normal' : first));
      if (view.connection !== 'not_connected') items.push(act('refresh', 'Check now', 'Asks AniList whether the token still works'), act('disconnect', 'Disconnect', 'Asks first'));
    }
  }
  items.push(text('Connecting reports nothing by itself. Choose AniList under Tracking in the settings of the extension you watch with.'));
  return {sections: [{heading: 'AniList', items}]};
}

let current = null;
export function mount(cinema) {
  if (!cinema.surfaces || !cinema.settings) return;
  const s = {screen: 'home', view: null, signIn: false, loading: true, note: ''};
  let alive = true, turn = 0, starts = 0, timer = null;
  const handle = cinema.surfaces.settings(surfaceOf(s), {onAction, onBack});
  const draw = () => { if (alive) handle.update(surfaceOf(s)); };
  const later = (fn, ms) => { if (timer) cinema.timers.clear(timer);timer = cinema.timers.setTimeout(fn, ms); };
  current = {stop() { alive = false;turn++;if (timer) cinema.timers.clear(timer); }};

  async function ask(action, args = {}) {
    const mine = ++turn;
    let answer = null;
    try { answer = await cinema.settings.act(action, {provider: 'anilist', ...args}); } catch { /* it could not be asked: said below */ }
    if (!alive || mine !== turn) return;
    if (answer?.state === 'not_running' && action === 'state' && ++starts <= 10) return later(() => ask('state'), 1000);
    s.loading = false;
    if (answer?.state !== 'ok') { s.view = null;s.note = GONE[answer?.state] || '';return draw(); }
    s.view = answer.value;
    if (action !== 'state') s.note = OUTCOME[answer.value.outcome] || '';
    draw();
    // A check or a verification ends within seconds; the browser step ends after 10 minutes: asked again only while one runs.
    if (working(s.view)) later(() => ask('state'), 700);
    else if (s.view.attempt?.state === 'awaiting_token') later(() => ask('state'), 5000);
  }
  async function open() {
    try { const listed = await cinema.settings.act('list', {});s.signIn = listed?.state === 'ok' && listed.value.providers.some(p => p.provider === 'anilist' && p.sign_in); } catch { s.signIn = false; }
    if (alive) ask('state');
  }
  function onAction({id, secret}) {
    if (s.screen === 'key' && id === 'connect') {
      const key = typeof secret === 'string' ? secret.trim() : '';
      if (!key) { s.note = 'Paste the token first.';return draw(); }
      s.screen = 'home';s.note = '';ask('connect', {key});return draw();
    }
    if (s.screen === 'confirm' && id === 'confirm') { s.screen = 'home';s.note = '';ask('disconnect');return draw(); }
    if (id === 'keep') { s.screen = 'home';s.note = '';return draw(); }
    if (s.screen !== 'home') return;
    if (id === 'key' || id === 'disconnect') { s.screen = id === 'key' ? 'key' : 'confirm';s.note = '';return draw(); }
    if (id === 'reload') { s.loading = true;s.note = '';starts = 0;open();return draw(); }
    if (id === 'cancel' || id === 'refresh' || id === 'authorize') { s.note = '';return ask(id); }
  }
  function onBack() {
    if (s.screen === 'home') return false;
    s.screen = 'home';s.note = '';draw();return true;
  }
  open();
}
export function unmount() { current?.stop();current = null; }
