// The Settings parts of Movies & TV and Trakt: every screen is a valid cinema.surface/1 (core's own validator), the typed
// secret goes to the declared action once and is never drawn, and waiting ends. Run with SANDWICH_CORE=<core checkout>.
import test from 'node:test';
import assert from 'node:assert/strict';
import {join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const HERE = fileURLToPath(new URL('.', import.meta.url));
const CORE = process.env.SANDWICH_CORE || resolve(HERE, '..', '..', '..', 'cinema-web');
const {validSurface} = await import(pathToFileURL(join(CORE, 'web', 'surface.mjs')));
const view = (provider, connection, state = 'idle', more = {}) => ({provider, label: provider, connection, entitlement: 'unknown', checking: false, attempt: {state, code: null}, outcome: null, ...more});
const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

// A page stand-in: `answers` gives each action's answer; timers run only when the test says so.
async function open(chip, answers, device) {
  const module = await import(`${pathToFileURL(join(HERE, '..', 'chips', chip, 'ui', 'main.mjs'))}?${Math.random()}`);
  const p = {acts: [], drawn: [], timers: [], module};
  const keep = s => { assert.ok(validSurface(s), JSON.stringify(s));p.surface = s;p.drawn.push(JSON.stringify(s)); };
  module.mount({
    surfaces: {settings(s, handlers) { keep(s);p.on = handlers;return {update: keep}; }},
    settings: {async act(action, args) { p.acts.push([action, args]);const a = answers[action];return typeof a === 'function' ? a(args) : a || {state: 'ok', value: null}; }},
    backend: {async read() { p.reads = (p.reads || 0) + 1;return {ok: true, value: device?.()}; }},
    timers: {setTimeout(fn) { p.timers.push(fn);return p.timers.length; }, clear(id) { p.timers[id - 1] = null; }},
  });
  p.run = async () => { const due = p.timers.filter(Boolean);p.timers.fill(null);for (const fn of due) fn();await settle();return due.length; };
  p.press = async (id, more = {}) => { p.on.onAction({id, ...more});await settle(); };
  p.ids = () => p.surface.sections.flatMap(s => s.items).filter(i => i.kind === 'action').map(i => i.id);
  await settle();
  return p;
}

for (const [chip, provider] of [['cinema.movie-tv', 'tmdb'], ['cinema.trakt', 'trakt']]) {
  const list = {state: 'ok', value: {providers: [{provider, label: provider, sign_in: false}]}};
  test(`${chip}: the typed secret is sent once and never drawn`, async () => {
    let state = view(provider, 'not_connected');
    const p = await open(chip, {list, state: () => ({state: 'ok', value: state}), connect: () => ({state: 'ok', value: view(provider, 'not_connected', 'verifying', {outcome: 'started'})})});
    assert.deepEqual(p.ids(), ['key']);
    await p.press('key');
    await p.press('connect', {secret: ' '});
    assert.ok(!p.acts.some(([a]) => a === 'connect'), 'an empty secret is not sent');
    await p.press('connect', {secret: 'synthetic-secret-value'});
    assert.deepEqual(p.acts.filter(([a]) => a === 'connect'), [['connect', {provider, key: 'synthetic-secret-value'}]]);
    state = view(provider, 'connected', 'connected');
    await p.run();
    assert.deepEqual(p.ids(), ['key', 'refresh', 'disconnect']);
    assert.equal(await p.run(), 0, 'nothing is asked again once it ended');
    assert.ok(!p.drawn.some(d => d.includes('synthetic-secret-value')));
  });
  test(`${chip}: disconnect asks first, and Back leaves one screen at a time`, async () => {
    const p = await open(chip, {list, state: {state: 'ok', value: view(provider, 'connected')}, disconnect: {state: 'ok', value: view(provider, 'not_connected', 'idle', {outcome: 'disconnected'})}});
    await p.press('disconnect');
    assert.ok(!p.acts.some(([a]) => a === 'disconnect'));
    assert.equal(p.on.onBack(), true);
    assert.equal(p.on.onBack(), false);
    await p.press('disconnect');await p.press('confirm');
    assert.equal(p.acts.filter(([a]) => a === 'disconnect').length, 1);
    assert.deepEqual(p.ids(), ['key']);
  });
  test(`${chip}: every failure has words, and an ended page draws nothing more`, async () => {
    for (const answer of [{state: 'off'}, {state: 'replaced'}, {state: 'busy'}, {state: 'unknown'}, null]) assert.ok((await open(chip, {list, state: answer || (() => { throw Error('x'); })})).ids().includes('reload'));
    for (const code of ['authentication_failed', 'permission_denied', 'rate_limited', 'network', 'service_error', 'bad_response', 'save_failed', 'stopped']) {
      const p = await open(chip, {list, state: {state: 'ok', value: view(provider, 'not_connected', 'failed', {attempt: {state: 'failed', code}})}});
      assert.ok(p.surface.sections[0].items[0].rows.some(r => r.label === 'Last attempt'), code);
    }
    const p = await open(chip, {list, state: {state: 'not_running'}});
    const before = p.drawn.length;p.module.unmount();
    assert.equal(await p.run(), 0);
    assert.equal(p.drawn.length, before);
  });
}

test('cinema.trakt: the code and address are shown while it waits', async () => {
  const p = await open('cinema.trakt', {list: {state: 'ok', value: {providers: [{provider: 'trakt', label: 'Trakt', sign_in: true}]}}, state: {state: 'ok', value: view('trakt', 'not_connected', 'awaiting_token')}},
    () => ({state: 'waiting', user_code: 'ABCD1234', verification_url: 'https://auth.trakt.tv/activate', expires_in_s: 590}));
  const rows = p.surface.sections[0].items[0].rows;
  assert.equal(rows.find(r => r.label === 'Type this code').value, 'ABCD1234');
  assert.equal(rows.find(r => r.label === 'Go to').value, 'https://auth.trakt.tv/activate');
  assert.deepEqual(p.ids(), ['cancel']);
});

test('cinema.movie-tv: without a token it says how the TMDB extension stands, and a token stays optional', async () => {
  const facts = p => p.surface.sections[0].items.find(i => i.kind === 'facts').rows;
  for (const [shared, words, primary] of [['ready', /Uses the TMDB extension/, false], ['unconfigured', /has no key/, true], ['disabled', /is off/, true], ['absent', /not installed/, true]]) {
    const p = await open('cinema.movie-tv', {state: {state: 'ok', value: view('tmdb', 'not_connected')}}, () => ({shared}));
    assert.match(facts(p)[0].value, words);
    assert.equal(p.surface.sections[0].items.find(i => i.id === 'key').tone === 'primary', primary);
  }
  const p = await open('cinema.movie-tv', {state: {state: 'ok', value: view('tmdb', 'connected')}}, () => ({shared: 'ready'}));
  assert.ok(!p.reads && !JSON.stringify(p.surface).includes('Uses the TMDB extension'), 'a token here is the one in use');
});
