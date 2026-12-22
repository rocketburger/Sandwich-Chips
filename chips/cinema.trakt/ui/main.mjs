// Trakt, its Settings part: sign-in by a code shown here and typed at Trakt's own page, check and disconnect. It publishes
// a SEMANTIC surface (cinema.surface/1) which the active skin draws; "Read my Trakt lists" is an ordinary preference.
//
// The state is asked again only while a sign-in or a check this viewer started is running.

const CONNECTION = {connected: 'Connected', not_connected: 'Not connected', needs_attention: 'Needs attention', unknown: 'Not checked yet'};
const ATTEMPT = {
  authentication_failed: 'Trakt does not know this client ID. Check it and try again.', permission_denied: 'Trakt says the request was declined. Nothing was changed.',
  timed_out: 'The code ran out before it was used. Start again for a new one.', rate_limited: 'Trakt is limiting requests just now. Try again in a minute.',
  network: 'Trakt could not be reached. Check the connection and try again.', service_error: 'Trakt had a problem. Try again later.',
  bad_response: 'Trakt answered something Cinema does not understand. Nothing was changed.', save_failed: 'Trakt approved Cinema, but the sign-in could not be saved. Start again.',
  stopped: 'The Trakt extension stopped before the sign-in ended.', internal: 'Something went wrong. Nothing was changed.',
};
const OUTCOME = {
  invalid_key: 'That does not look like a Trakt client ID (letters, digits, - and _ only).', already_pending: 'A sign-in is already running.',
  not_registered: 'Cinema has no Trakt app of its own yet. Use your own client ID.', stopped: 'The Trakt extension is stopping. Nothing was changed.',
  already_checking: 'Already checking.', cancelled: 'Cancelled. Nothing was changed.', disconnected: 'Disconnected. Cinema removed its sign-in and asked Trakt to end it.',
  not_connected: 'There was no connection to remove.', failed: 'The sign-in could not be removed just now. Try again.',
};
const GONE = {off: 'Turn Trakt on to connect it.', not_running: 'The Trakt extension is not running just now.', replaced: 'The Trakt extension was restarted. Read again.',
  busy: 'The Trakt extension is busy. Try again.'};
const CREDIT = 'Cinema uses Trakt but is not endorsed or certified by Trakt.';
const act = (id, label, note = null, tone = 'normal') => ({kind: 'action', id, label, note, tone});
const text = (t, tone = 'muted') => ({kind: 'text', text: t, tone});
const signingIn = view => ['verifying', 'saving', 'awaiting_token'].includes(view?.attempt?.state);

export function surfaceOf(s) {
  if (s.screen === 'key') return {title: 'Your Trakt client ID', lead: s.note || 'Make an app at Trakt (app.trakt.tv, Settings, Apps) and paste its client ID. Never paste a client secret: Cinema does not need one. Cinema then shows a code to type at Trakt.',
    sections: [{items: [{kind: 'secret', id: 'key', label: 'Client ID', max: 128, submit: 'connect'}, act('connect', 'Get a code', 'Asks Trakt for a sign-in code', 'primary'), act('keep', 'Cancel', 'Nothing is sent')]}]};
  if (s.screen === 'confirm') return {title: 'Disconnect Trakt?', lead: 'Cinema removes its sign-in and asks Trakt to end it. Nothing in your Trakt account changes.',
    sections: [{items: [act('confirm', 'Disconnect', 'Removes the sign-in from Cinema', 'danger'), act('keep', 'Keep the connection')]}]};
  const {view, device} = s, items = [];
  if (!view) items.push(text(s.loading ? 'Reading the Trakt connection…' : s.note || 'The connection could not be read just now.', s.loading ? 'muted' : 'warning'), act('reload', 'Read again'));
  else {
    const rows = [{label: 'Trakt', value: view.checking ? 'Checking…' : CONNECTION[view.connection] || CONNECTION.unknown}];
    if (view.connection === 'needs_attention') rows.push({label: 'What to do', value: 'Trakt no longer accepts the sign-in. Sign in again, or disconnect.'});
    const said = s.note || (signingIn(view) ? '' : ATTEMPT[view.attempt?.code] ?? '');
    if (said) rows.push({label: 'Last attempt', value: said});
    if (signingIn(view)) {
      if (device?.state === 'waiting') rows.push({label: 'Go to', value: device.verification_url}, {label: 'Type this code', value: device.user_code},
        {label: 'Time left', value: `About ${Math.max(1, Math.ceil(device.expires_in_s / 60))} min`});
      else rows.push({label: 'Sign-in', value: 'Asking Trakt for a code…'});
    }
    items.push({kind: 'facts', rows});
    if (signingIn(view)) items.push(act('cancel', 'Cancel sign-in', 'Stops waiting; nothing is kept'));
    else {
      const first = view.connection === 'not_connected' ? 'primary' : 'normal';
      if (s.signIn) items.push(act('authorize', 'Sign in with Trakt', 'Shows a code to type at Trakt', first));
      items.push(act('key', 'Sign in with your own client ID', null, s.signIn ? 'normal' : first));
      if (view.connection !== 'not_connected') items.push(act('refresh', 'Check now', 'Asks Trakt whether the sign-in still works'), act('disconnect', 'Disconnect', 'Asks first'));
    }
  }
  items.push(text('Connecting reports nothing by itself. Choose Trakt under Tracking in the settings of the extension you watch with; what you finish is then added to your Trakt history. Lists are read only while "Read my Trakt lists" is On.'), text(CREDIT));
  return {sections: [{heading: 'Trakt', items}]};
}

let current = null;
export function mount(cinema) {
  if (!cinema.surfaces || !cinema.settings || !cinema.backend) return;
  const s = {screen: 'home', view: null, device: null, signIn: false, loading: true, note: ''};
  let alive = true, turn = 0, starts = 0, timer = null;
  const handle = cinema.surfaces.settings(surfaceOf(s), {onAction, onBack});
  const draw = () => { if (alive) handle.update(surfaceOf(s)); };
  const later = (fn, ms) => { if (timer) cinema.timers.clear(timer);timer = cinema.timers.setTimeout(fn, ms); };
  current = {stop() { alive = false;turn++;if (timer) cinema.timers.clear(timer); }};

  async function ask(action, args = {}) {
    const mine = ++turn, own = () => alive && mine === turn;
    let answer = null, device = null;
    try {
      answer = await cinema.settings.act(action, {provider: 'trakt', ...args});
      if (own() && answer?.state === 'ok' && signingIn(answer.value)) {
        const got = await cinema.backend.read('device', {});
        device = got?.ok ? got.value : null;
      }
    } catch { /* it could not be asked: said below */ }
    if (!own()) return;
    if (answer?.state === 'not_running' && action === 'state' && ++starts <= 10) return later(() => ask('state'), 1000);
    s.loading = false;
    if (answer?.state !== 'ok') { s.view = null;s.note = GONE[answer?.state] || '';return draw(); }
    s.view = answer.value;s.device = device;
    if (action !== 'state') s.note = OUTCOME[answer.value.outcome] || '';
    draw();
    // A sign-in ends by itself within 15 minutes and a check within seconds, so this always ends.
    if (signingIn(s.view) || s.view.checking) later(() => ask('state'), device ? 3000 : 700);
  }
  async function open() {
    try { const listed = await cinema.settings.act('list', {});s.signIn = listed?.state === 'ok' && listed.value.providers.some(p => p.provider === 'trakt' && p.sign_in); } catch { s.signIn = false; }
    if (alive) ask('state');
  }
  function onAction({id, secret}) {
    if (s.screen === 'key' && id === 'connect') {
      const key = typeof secret === 'string' ? secret.trim() : '';
      if (!key) { s.note = 'Paste the client ID first.';return draw(); }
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
