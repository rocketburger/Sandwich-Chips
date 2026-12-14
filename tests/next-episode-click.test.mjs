// From the account's exact next episode to its sources, as the viewer does it: the real chips behind core's real video bridge
// (next_episode_bridge.py), the Lists screen's own tile and click, core's own openFollowed (app.js, run in a VM) and VideoFlow.
// Substituted: the network (synthetic fixtures) and the page's dialog. Run with SANDWICH_CORE=<core checkout> and
// SANDWICH_PYTHON=<python>.
import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath, pathToFileURL} from 'node:url';
import vm from 'node:vm';

const HERE = fileURLToPath(new URL('.', import.meta.url));
const CORE = process.env.SANDWICH_CORE || resolve(HERE, '..', '..', '..', 'cinema-web');
const {VideoFlow} = await import(pathToFileURL(join(CORE, 'web', 'video-browser.mjs')));
const {ListsScreen} = await import(pathToFileURL(join(HERE, '..', 'chips', 'cinema.watchlists', 'ui', 'main.mjs')));
const APP = readFileSync(join(CORE, 'web', 'app.js'), 'utf8');
const cut = (from, to) => { const a = APP.indexOf(from), b = APP.indexOf(to, a);assert.ok(a > 0 && b > a, from);return APP.slice(a, b); };

async function bridge(t, stated) {
  const child = spawn(process.env.SANDWICH_PYTHON || 'python', ['-X', 'utf8', join(HERE, 'next_episode_bridge.py'), stated],
    {env: {...process.env, SANDWICH_CORE: CORE, PYTHONDONTWRITEBYTECODE: '1'}, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true});
  let said = '';child.stderr.on('data', d => { said += d; });
  t.after(() => new Promise(done => { child.once('exit', done);child.stdin.end(); }));
  const lines = createInterface({input: child.stdout})[Symbol.asyncIterator]();
  const next = async () => { const {value, done} = await lines.next();if (done) throw new Error('the bridge ended: ' + said.slice(-2000));return JSON.parse(value); };
  assert.equal(await next(), 'ready');
  const asked = [];let last = Promise.resolve();
  const api = (path, body) => last = last.catch(() => {}).then(async () => {        // one request at a time, as lines
    const op = path.split('/').pop();asked.push([op, body]);
    child.stdin.write(JSON.stringify({op, body: body || {}}) + '\n');
    const answer = await next();
    if ('error' in answer) throw Object.assign(new Error(answer.error), {code: answer.code});
    return answer.value;
  });
  return {api, asked};
}

// The page: app.js's own openFollowed and list routing, with a stand-in dialog.
function page(api) {
  const node = () => ({open: false, dataset: {}, showModal() { this.open = true; }, focus() {}});
  const nodes = {}, said = [];
  const ctx = {api, VideoFlow, busy: false, $: id => nodes[id] ??= node(), status: text => said.push(text), drawVideo() {}, closeVideo() {}, openVideoTitle() {},
    flowSourceGroups: null, pageSourceActions: null, saveDestination: null, chooseSaveTarget: null, chooseStreamTarget: null, playThroughNode: null,
    videoReturn: null, videoFlow: null, moduleViewOwner: null, page: null, itemOfRef: () => null, detailItem: null, openListEntry() {}, document: {activeElement: node(), body: node()}};
  vm.createContext(ctx);
  vm.runInContext(cut('async function openFollowed(', 'function renderHome(') + cut('const TITLE_OPS=', 'function titlesChanged(') + ';this.routing=titleRouting;', ctx);
  return {ctx, said, open: target => ctx.routing.open(target), lists: {read: (op, args) => ctx.routing.read(op, args), cancel() {}}};
}

async function click(t, stated) {
  const {api, asked} = await bridge(t, stated), p = page(api);
  const opening = [];
  const screen = new ListsScreen(p.lists, {open: target => { const done = p.open(target);opening.push(done);return done; }});
  await screen.open();
  const tiles = screen.descriptor().sections.flatMap(s => s.items).find(i => i.kind === 'list').items;
  const tile = tiles.find(x => x.title === 'Lanternfield Express');
  assert.ok(tile, JSON.stringify(tiles));
  assert.equal(tile.badge, 'Episode 1');
  assert.match(tile.subtitle, /next part/, 'two episodes of season 1 are watched: the next one is in season 2');
  screen.act({id: 'titles', item: tile.id});
  await Promise.all(opening);
  return {flow: p.ctx.videoFlow, asked, said: p.said};
}

test('a click on the next episode opens the sources of exactly the episode Trakt named, in the next season', async t => {
  const {flow, asked} = await click(t, 'same');
  assert.deepEqual([flow.state.step, flow.state.title.locator, flow.state.episode.locator], ['sources', 'se:9900101:2', 'ep:9900101:2:1']);
  assert.equal(flow.state.episode.media.ids.tmdb_episode, '9900123');
  assert.ok(flow.state.sources.length, 'its sources are listed');
  assert.ok(!asked.some(([op]) => op === 'resolve'), 'and none is played by itself');
});
test('Trakt names another episode than Movies & TV has at that number: nothing is opened for it', async t => {
  for (const id of ['9900111', '1234567']) {       // another season's, and one this show does not have
    const {flow, asked} = await click(t, id);
    assert.deepEqual([flow.state.step, flow.state.title.locator, flow.state.episode], ['title', 'se:9900101:2', null], id);
    assert.match(flow.state.error, /do not mean the same episode/);
    assert.ok(!asked.some(([op]) => op === 'sources'));
  }
});
test('Trakt states no id for the episode: season and number decide, as before', async t => {
  const {flow} = await click(t, 'none');
  assert.deepEqual([flow.state.step, flow.state.episode.locator], ['sources', 'ep:9900101:2:1']);
});
