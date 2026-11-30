// Downloader's page part (0.2.2): its "Save" on a video source row (capability sources.actions) and its Saves page (a
// semantic surface, capability ui.surfaces: it says WHAT, the active skin draws it). Its job states, wording and
// actions are its own; Cinema's page owns the row's controls, the trusted request (execute) and the user's save-folder
// confirmation (destination). No element, markup or stylesheet of its own reaches the page.

const STATES = {queued: 'Waiting', running: 'Saving', paused: 'Paused', waiting: 'Needs the source again', verifying: 'Checking',
  done: 'Saved', failed: 'Failed', cancelled: 'Cancelled', cancelling: 'Stopping'};   // 0.7.0: a node's cancel not yet confirmed
const ACTIONS = {queued: ['pause', 'cancel'], running: ['pause', 'cancel'], paused: ['resume', 'cancel'], failed: ['resume', 'cancel'], waiting: ['cancel']};
const LABELS = {pause: 'Pause', resume: 'Resume', cancel: 'Cancel'};
const POLL_MS = 1000;

let current = null;   // this mount's own state; a late answer of an earlier mount finds it replaced and draws nothing

function size(bytes) {
  if (!Number.isInteger(bytes) || bytes <= 0) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

export function jobLine(job) {
  const total = Number.isInteger(job?.total) && job.total > 0 ? job.total : null;
  const done = Number.isInteger(job?.bytes) ? job.bytes : 0;
  const progress = total ? `${Math.floor(done * 100 / total)}% of ${size(total)}` : size(done);
  return {id: job.job, title: typeof job?.label === 'string' && job.label ? job.label : 'Video',
    subtitle: [STATES[job?.state] || 'Unknown', progress].filter(Boolean).join(' · '),
    meta: typeof job?.note === 'string' && job.note ? job.note : null, tone: ['done', 'cancelled'].includes(job?.state) ? 'muted' : 'normal'};
}

export function describe(mine) {
  const folder = mine.folder;
  const items = [{kind: 'action', id: 'folder', label: folder?.granted ? 'Stop allowing saves' : 'Allow a save folder',
    note: folder?.granted ? `Saving into ${folder.label}` : 'Saves go only into a folder you allow.'}];
  items.push({kind: 'list', id: 'jobs', label: 'Saves', items: mine.jobs.map(jobLine), empty: 'Nothing saved yet. Choose Save on a source.'});
  const sections = [{items}];
  const chosen = mine.jobs.find(j => j.job === mine.selected);
  if (chosen && (ACTIONS[chosen.state] || []).length) {
    sections.push({heading: jobLine(chosen).title, items: ACTIONS[chosen.state].map(a => ({kind: 'action', id: a, label: LABELS[a], tone: a === 'cancel' ? 'danger' : 'normal'}))});
  }
  return {schema: 'cinema.surface/1', title: 'Saves', status: mine.status || null, sections};
}

function draw(mine) { if (current === mine && mine.view) mine.view.update(describe(mine)); }

async function refresh(mine) {
  const answer = await mine.cinema.backend.read('jobs', {});
  if (current !== mine) return;
  mine.jobs = answer.ok ? (answer.value.jobs || []) : mine.jobs;
  mine.status = answer.ok ? null : {state: 'error', text: 'The saves could not be read.'};
  draw(mine);
}

function poll(mine) {
  if (current !== mine || !mine.open) return;
  refresh(mine).catch(() => {}).finally(() => {
    if (current === mine && mine.open) mine.timer = mine.cinema.timers.setTimeout(() => poll(mine), POLL_MS);
  });
}

async function act(mine, {id, item}) {
  if (id === 'folder') {
    mine.folder = await mine.cinema.sources.destination({change: true});
  } else if (id === 'jobs' && item) {
    mine.selected = item;
  } else if (LABELS[id] && mine.selected) {
    await mine.cinema.backend.read('job', {job: mine.selected, action: id});
    await refresh(mine);
  }
  draw(mine);
}

export function mount(cinema) {
  const mine = {cinema, jobs: [], selected: null, folder: null, status: null, open: false, timer: null, save: false, nodeStream: false, view: null, actions: null};
  current = mine;
  mine.view = cinema.surfaces.view({label: 'Saves', placement: 'page'}, describe(mine), {
    onAction: payload => { act(mine, payload).catch(() => {}); },
    onOpen: () => {
      mine.open = true;
      cinema.sources.destination({change: false}).then(folder => { if (current === mine) { mine.folder = folder; draw(mine); } }).catch(() => {});
      poll(mine);
    },
    onClose: () => { mine.open = false; if (mine.timer !== null) cinema.timers.clear(mine.timer); mine.timer = null; },
  });
  // Save, on each source row, only while this Downloader can save (Cinema's media IO is there). 0.7.0: "Play through a
  // node" only while node streams are on and a node is paired; Cinema asks which node and confirms that stream's link.
  mine.actions = cinema.sources.actions(() => [...(mine.save ? [{id: 'save', label: 'Save'}] : []),
    ...(mine.nodeStream ? [{id: 'node-play', label: 'Play through a node'}] : [])], {
    onAction: ({id, execute}) => {
      if (id === 'save') execute('save').then(() => { if (mine.open) refresh(mine).catch(() => {}); }).catch(() => {});
      if (id === 'node-play') execute('stream').catch(() => {});
    },
  });
  cinema.backend.read('state', {}).then(answer => {
    if (current !== mine) return;
    mine.save = Boolean(answer.ok && answer.value.save);
    mine.nodeStream = Boolean(answer.ok && answer.value.node_stream);
    mine.actions.changed();
  }).catch(() => {});
}

export function unmount() {
  current = null;   // Cinema removes the view, the row actions and the timers itself
}
