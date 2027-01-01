// Dusk (cinema.screensaver/1, core docs/sdk/SCREENSAVERS.md): the time over hills that drift by, under a sky that follows
// the hour. It draws into host.root and knows nothing else of Cinema. Everything on it moves a little, so no screen keeps
// a mark of it: the hills and the disc always, the words by a few pixels a minute, the line by fading in and out.
export const api = 1;

// The sky by the clock: [hour, top, horizon, disc, nearest hills, how much of the stars shows]. 18:00 is the look it is named for.
const SKY = [
  [0, '#0a1520', '#26404f', '#dbe4ea', '#060c12', 1],
  [5, '#0d1b28', '#3a4a58', '#dbe4ea', '#080f16', .8],
  [6.7, '#24425a', '#cf957f', '#f3ddcf', '#13202a', .1],
  [9, '#2c5468', '#b7a283', '#f6ecd9', '#17282f', 0],
  [15.5, '#2a5064', '#bf9d74', '#f6e8cf', '#17272e', 0],
  [18, '#1d3b4f', '#c98a5a', '#e4ddd2', '#14222c', .08],
  [20.5, '#132b3d', '#7f5b4f', '#dcdcda', '#0c161e', .5],
  [22.5, '#0c1926', '#334856', '#dbe4ea', '#070e14', .9],
  [24, '#0a1520', '#26404f', '#dbe4ea', '#060c12', 1]
];
const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const css = (c, a = 1) => `rgba(${c.map(Math.round).join(',')},${a})`;
export function skyAt(hour) {
  const i = Math.max(1, SKY.findIndex(k => k[0] >= hour)), a = SKY[i - 1], b = SKY[i], t = (hour - a[0]) / (b[0] - a[0]);
  const [top, low, disc, near] = [1, 2, 3, 4].map(n => mix(rgb(a[n]), rgb(b[n]), t));
  return {top, low, disc, near, stars: a[5] + (b[5] - a[5]) * t};
}

// The same number for the same place, always: hills and stars are the same whenever they are drawn.
const chance = (n, seed) => { const x = Math.sin(n * 127.1 + seed * 311.7) * 43758.5453; return x - Math.floor(x); };
// Straight-edged hills, far to near: how far apart, how high (from the bottom, of 1080), how fast (px a second).
const HILLS = [
  {seed: 3, step: 330, valley: [470, 60], peak: [600, 90], speed: 1.1, depth: .3},
  {seed: 7, step: 430, valley: [300, 70], peak: [450, 110], speed: 2.4, depth: .64},
  {seed: 11, step: 560, valley: [120, 70], peak: [270, 110], speed: 4.6, depth: 1}
];

export function create(host) {
  const {root, signal} = host, doc = root.ownerDocument, el = (tag, cls) => { const e = doc.createElement(tag); e.className = cls; return e; };
  const canvas = el('canvas', 'dusk-scene'), words = el('div', 'dusk-words'), day = el('strong', 'dusk-day'), date = el('span', 'dusk-date'),
    clock = el('time', 'dusk-clock'), figures = el('span', ''), half = el('small', ''), line = el('div', 'dusk-line'), passed = el('i', '');
  clock.append(figures, half); words.append(day, date, clock); line.append(passed); root.append(canvas, words, line);
  const g = canvas.getContext('2d'), begun = performance.now();
  let width = 0, height = 0, unit = 1, minute = null, frame = 0, drawn = 0, timer = null;

  // A fine grain over the gradients: without it, dark skies show steps.
  const grain = doc.createElement('canvas'); grain.width = grain.height = 160;
  { const n = grain.getContext('2d'), d = n.createImageData(160, 160); for (let i = 0; i < d.data.length; i += 4) { d.data[i] = d.data[i + 1] = d.data[i + 2] = Math.random() * 255; d.data[i + 3] = 6; } n.putImageData(d, 0, 0); }
  function size() {
    const box = root.getBoundingClientRect(), sharp = Math.min(globalThis.devicePixelRatio || 1, 2560 / Math.max(1, box.width));
    canvas.width = width = Math.max(1, Math.round(box.width * sharp)); canvas.height = height = Math.max(1, Math.round(box.height * sharp)); unit = height / 1080;
  }
  function hills(h, gone, color, haze) {
    const step = h.step * unit, off = gone * h.speed * unit, first = Math.floor(off / step) - 1;
    g.beginPath(); g.moveTo(-step, height);
    for (let k = first, x = 0; x < width + step; k++) {
      const [low, more] = k % 2 ? h.peak : h.valley; x = (k + .5 * (chance(k, h.seed) - .5)) * step - off;
      g.lineTo(x, height - (low + more * (chance(k, h.seed + 1) - .5) * 2) * unit);
    }
    g.lineTo(width + step * 2, height); g.closePath();
    const fill = g.createLinearGradient(0, height - (h.peak[0] + h.peak[1]) * unit, 0, height); fill.addColorStop(0, css(color)); fill.addColorStop(1, css(haze));
    g.fillStyle = fill; g.fill();
  }
  function scene(now) {
    const gone = (performance.now() - begun) / 1000 + 4000, hour = now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600, sky = skyAt(hour);
    const back = g.createLinearGradient(0, 0, 0, height * .8); back.addColorStop(0, css(sky.top)); back.addColorStop(1, css(sky.low));
    g.fillStyle = back; g.fillRect(0, 0, width, height);
    // The disc: the sun from five to five, then the moon, one fading into the other; it crosses the open side of the picture.
    const way = ((hour + 7) % 12) / 12, x = width * (.46 + .46 * way), y = height * (.35 - .13 * Math.sin(Math.PI * way)), r = 90 * unit, there = Math.min(1, way * 90, (1 - way) * 90);
    if (sky.stars > .02) for (let i = 0; i < 130; i++) {
      const sx = chance(i, 20) * width, sy = chance(i, 21) ** 1.4 * height * .5, dim = 1 - sy / (height * .56);
      if (Math.hypot(sx - x, sy - y) < r + 6 * unit) continue;
      g.fillStyle = css([255, 255, 255], sky.stars * dim * (.25 + .5 * chance(i, 22) + .2 * Math.sin(gone * (.3 + chance(i, 23)) + i)));
      const s = (1 + chance(i, 24) * 1.5) * unit; g.fillRect(sx, sy, s, s);
    }
    const glow = g.createRadialGradient(x, y, r * .9, x, y, r * 5); glow.addColorStop(0, css(sky.disc, .16 * there)); glow.addColorStop(1, css(sky.disc, 0));
    g.fillStyle = glow; g.fillRect(x - r * 5, y - r * 5, r * 10, r * 10);
    g.fillStyle = css(sky.disc, .74 * there); g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill();
    for (const h of HILLS) { const color = mix(mix(sky.top, sky.low, .42), sky.near, h.depth); hills(h, gone, color, mix(color, h.depth === 1 ? sky.near : sky.low, h.depth === 1 ? .5 : .28)); }
    const shade = g.createLinearGradient(0, 0, width * .56, 0); shade.addColorStop(0, 'rgba(4,7,11,.8)'); shade.addColorStop(.5, 'rgba(4,7,11,.42)'); shade.addColorStop(1, 'rgba(4,7,11,0)');
    g.fillStyle = shade; g.fillRect(0, 0, width, height);
    g.fillStyle = g.createPattern(grain, 'repeat'); g.fillRect(0, 0, width, height);
  }
  function write(now) {
    const parts = new Intl.DateTimeFormat(undefined, {hour: 'numeric', minute: '2-digit'}).formatToParts(now), of = type => parts.find(p => p.type === type)?.value || '';
    figures.textContent = `${of('hour')}:${of('minute')}`; half.textContent = of('dayPeriod');
    day.textContent = now.toLocaleDateString(undefined, {weekday: 'long'}); date.textContent = now.toLocaleDateString(undefined, {month: 'long', day: 'numeric'});
    const m = now.getHours() * 60 + now.getMinutes(); passed.style.width = `${m / 14.4}%`;
    words.style.transform = `translate(${(Math.sin(m / 7) * 18).toFixed(1)}px,${(Math.cos(m / 11) * 26).toFixed(1)}px)`;
  }
  function tick() {
    const now = host.now();
    if (now.getMinutes() !== minute) { minute = now.getMinutes(); write(now); if (host.still) scene(now); }
    if (!host.still && performance.now() - drawn > 31) { drawn = performance.now(); scene(now); }
  }
  const run = () => { tick(); frame = requestAnimationFrame(run); };
  size(); scene(host.now()); globalThis.addEventListener('resize', () => { size(); scene(host.now()); }, {signal});
  if (host.still) { root.classList.add('dusk-still'); tick(); timer = setInterval(tick, 1000); } else run();
  return {destroy() { cancelAnimationFrame(frame); clearInterval(timer); }};
}
