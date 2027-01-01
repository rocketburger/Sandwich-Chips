// Movies & TV, its Settings part: the TMDB connection. It publishes a SEMANTIC surface (cinema.surface/1) which the active
// skin draws and the page places under this extension in Settings; the search defaults below it are ordinary preferences.
//
// The typed token goes from the page's secret field straight to this extension's declared Settings action (connect): read
// once, never kept here and never shown again. Nothing is polled unless a check this screen started is still running.

const CONNECTION = {connected: 'Connected', not_connected: 'Not connected', needs_attention: 'Needs attention', unknown: 'Not checked yet'};
const FAILED = {
  authentication_failed: 'TMDB did not accept this token. Check it and try again.', permission_denied: 'TMDB does not allow this token to be used.',
  rate_limited: 'TMDB is limiting requests just now. Try again in a moment.', network: 'TMDB could not be reached.',
  service_error: 'TMDB had a problem. Try again later.', bad_response: 'TMDB sent an unexpected answer.',
  save_failed: 'The token may not have been saved. Choose Check now.',
  stopped: 'Movies & TV stopped before the token was saved.',
};
const OUTCOME = {
  invalid_key: 'Use the long “API Read Access Token”, not the short API key.',
  already_pending: 'A token is already being checked.', stopped: 'Movies & TV is stopping. Nothing was changed.', already_checking: 'Already checking.',
  cancelled: 'Cancelled.', disconnected: 'Disconnected.', not_connected: 'There was no token to remove.',
  failed: 'Couldn’t disconnect. Try again.',
};
const GONE = {off: 'Turn Movies & TV on to connect TMDB.', not_running: 'Movies & TV is not running.', replaced: 'Movies & TV was restarted. Read again.',
  busy: 'Movies & TV is busy. Try again.'};
const LEAD = 'From themoviedb.org › Settings › API: “API Read Access Token”. '
  + 'It is stored encrypted.';
// Without a token here, titles come through the TMDB extension's connection: which state that is in.
const SHARED = {
  ready: 'Uses the TMDB extension.',
  unconfigured: 'TMDB has no key.',
  disabled: 'TMDB is off.',
  absent: 'TMDB is not installed.',
};
const ATTRIBUTION = 'This product uses the TMDB API but is not endorsed or certified by TMDB.';
const act = (id, label, note = null, tone = 'normal') => ({kind: 'action', id, label, note, tone});
const connecting = view => view?.attempt?.state === 'verifying' || view?.attempt?.state === 'saving';

export function surfaceOf(s) {
  if (s.screen === 'key') return {title: 'TMDB token', lead: s.note || LEAD, sections: [{items: [
    {kind: 'secret', id: 'key', label: 'API Read Access Token', max: 2048, submit: 'connect'},
    act('connect', 'Connect', '', 'primary'), act('keep', 'Cancel', 'Nothing is sent')]}]};
  if (s.screen === 'confirm') return {title: 'Disconnect TMDB?', lead: 'Movies & TV then uses the TMDB extension, if it’s set up.',
    sections: [{items: [act('confirm', 'Disconnect', '', 'danger'), act('keep', 'Keep the connection')]}]};
  const view = s.view, items = [], said = s.note || (FAILED[view?.attempt?.code] ?? '');
  if (!view) items.push({kind: 'text', text: s.loading ? 'Loading…' : s.note || 'Couldn’t load.', tone: s.loading ? 'muted' : 'warning'}, act('reload', 'Read again'));
  else {
    const own = view.connection !== 'not_connected', ready = s.shared === 'ready';
    const rows = [{label: own || !ready ? 'TMDB' : 'Own token', value: connecting(view) ? 'Connecting…' : view.checking ? 'Checking…' : CONNECTION[view.connection] || CONNECTION.unknown}];
    if (view.connection === 'needs_attention') rows.push({label: 'What to do', value: 'Connect a new token.'});
    if (!own && !connecting(view) && SHARED[s.shared]) rows.unshift({label: 'TMDB extension', value: SHARED[s.shared]});
    if (said) rows.push({label: 'Last attempt', value: said});
    items.push({kind: 'facts', rows});
    if (connecting(view)) items.push(act('cancel', 'Cancel connecting', ''));
    else {
      items.push(act('key', own ? 'Use another token' : ready ? 'Use a token of my own instead' : 'Connect with a TMDB token', null, own || ready ? 'normal' : 'primary'));
      if (own) items.push(act('refresh', 'Check now', ''), act('disconnect', 'Disconnect', 'Asks first'));
    }
  }
  items.push({kind: 'text', text: ATTRIBUTION, tone: 'muted'});
  return {sections: [{heading: 'TMDB', items}]};
}

let current = null;
export function mount(cinema) {
  if (!cinema.surfaces || !cinema.settings) return;
  const s = {screen: 'home', view: null, loading: true, note: '', shared: null};
  let alive = true, turn = 0, starts = 0, timer = null;
  const handle = cinema.surfaces.settings(surfaceOf(s), {onAction, onBack});
  const draw = () => { if (alive) handle.update(surfaceOf(s)); };
  const later = (fn, ms) => { if (timer) cinema.timers.clear(timer);timer = cinema.timers.setTimeout(fn, ms); };
  current = {stop() { alive = false;turn++;if (timer) cinema.timers.clear(timer); }};

  // One command at a time owns the screen: an answer to an earlier one changes nothing.
  async function ask(action, args = {}, polls = 0) {
    const mine = ++turn;
    let answer = null;
    try { answer = await cinema.settings.act(action, {provider: 'tmdb', ...args}); } catch { /* the page ended, or it could not be asked: said below */ }
    if (!alive || mine !== turn) return;
    // Just turned on: the backend may still be starting. Asked again at most 10 times.
    if (answer?.state === 'not_running' && action === 'state' && ++starts <= 10) return later(() => ask('state'), 1000);
    s.loading = false;
    if (answer?.state !== 'ok') { s.view = null;s.note = GONE[answer?.state] || '';return draw(); }
    s.view = answer.value;
    if (s.view.connection === 'not_connected' && cinema.backend) {
      let told = null;
      try { told = await cinema.backend.read('catalogue'); } catch { /* not told: nothing is claimed about it */ }
      if (!alive || mine !== turn) return;
      s.shared = told?.ok ? told.value?.shared ?? null : null;
    }
    if (action !== 'state') s.note = OUTCOME[answer.value.outcome] || '';
    draw();
    if ((connecting(s.view) || s.view.checking) && polls < 60) later(() => ask('state', {}, polls + 1), 700);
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
    if (id === 'reload') { s.loading = true;s.note = '';starts = 0;ask('state');return draw(); }
    if (id === 'cancel' || id === 'refresh') { s.note = '';return ask(id); }
  }
  function onBack() {
    if (s.screen === 'home') return false;
    s.screen = 'home';s.note = '';draw();return true;
  }
  ask('state');
}
export function unmount() { current?.stop();current = null; }
