// The demo's page side, run before app.js: the fake server (server.js) takes the place of fetch and XMLHttpRequest, so
// the real page talks to it and nothing goes over the network; then the few notes only the demo needs, and the bar on
// top. Nothing is kept: a reload starts over.
// The order matters: should something in here fail, what is above it is there already. The network goes first, then the
// notes about sign-ins and passwords.
import { Demo } from './server.js';
import { MOMENTS } from './moments.js';
import { sampleSave } from './files.js';
import { PLACES } from './places.js';

let demo = null, answered = () => {};

// What the page remembers (the open tab, the clock) is remembered until the reload only.
const memory = new Map();
Object.defineProperty(window, 'localStorage', { configurable: true, value: {
  getItem: (k) => (memory.has(k) ? memory.get(k) : null), setItem: (k, v) => { memory.set(k, String(v)); }, removeItem: (k) => { memory.delete(k); } } });

const lower = (headers) => Object.fromEntries(Object.entries(headers || {}).map(([k, v]) => [k.toLowerCase(), v]));
const pause = (ms) => new Promise((ok) => setTimeout(ok, ms));

window.fetch = async (input, init = {}) => {
  const url = new URL(input, location.href);
  if (!url.pathname.startsWith('/api/')) throw new TypeError('the demo has no network');
  await pause(40);
  const got = await demo.handle(init.method || 'GET', url.href, lower(init.headers), init.body);
  answered();
  return new Response(got.json === undefined ? got.bytes : JSON.stringify(got.json), { status: got.status, headers: got.headers });
};

// The one XMLHttpRequest of the page is the upload of a save. The file stays in this browser: its header is read
// (server.js, upload), the rest is only counted.
window.XMLHttpRequest = class {
  constructor() { this.upload = {}; this.headers = {}; this.status = 0; this.responseText = ''; }
  open(method, url) { Object.assign(this, { method, url: new URL(url, location.href).href }); }
  setRequestHeader(name, value) { this.headers[name] = value; }
  async send(file) {
    const steps = Math.round(Math.min(40, Math.max(8, file.size / 2e7)));
    for (let i = 1; i <= steps; i++) {
      await pause(100);
      if (this.stopped) return;
      if (this.upload.onprogress) this.upload.onprogress({ loaded: Math.floor(file.size * i / steps), total: file.size });
    }
    const got = await demo.handle(this.method, this.url, lower(this.headers), file);
    this.status = got.status;
    this.responseText = JSON.stringify(got.json);
    this.onload();
  }
  abort() { this.stopped = true; if (this.onabort) this.onabort(); }
};

const HOST = '192.0.2.10';                 // an address reserved for examples
const [image, game, nebula] = document.querySelector('meta[name="demo-versions"]').content.split(' ');
const versions = { image, game, nebula };
document.documentElement.dataset.host = HOST;
demo = new Demo({ versions, moment: new URLSearchParams(location.search).get('moment') || 'evening', seed: Date.now() });

const el = (tag, props, ...kids) => { const x = Object.assign(document.createElement(tag), props); x.append(...kids); return x; };
const find = (place) => document.querySelector(PLACES[place]);
const findAll = (place) => [...document.querySelectorAll(PLACES[place])];

// ---- notes next to a few places of the page (it draws its tabs anew, so they are put back)

const note = (...kids) => el('p', { className: 'demo-hint' }, el('b', { textContent: 'Demo: ' }), ...kids);
const SAMPLE = 'Paper Lantern';
const SOON = 'the players leave in a moment, and the 5 minutes pass in seconds.';
let sampleAt = 0;                          // when the sample was asked for; a moment later its files are on the page
const sampleBusy = () => Date.now() - sampleAt < 1000 || demo.imports.has(`${SAMPLE}.dsv`)
  || findAll('sending').some((b) => b.parentElement.textContent.includes(SAMPLE));
function useSample() {
  if (sampleBusy()) return;
  sampleAt = Date.now();
  setTimeout(hints, 1100);
  const at = Date.now() - 36e5, size = 9_400_000;
  const files = new DataTransfer();
  files.items.add(new File(sampleSave({ name: SAMPLE, seed: 27182818, stars: 32, tick: 2_950_000, version: versions.game, savedMs: at, size }),
    `${SAMPLE}.dsv`, { lastModified: at }));
  if (!demo.imports.has(`${SAMPLE}.server`)) files.items.add(new File([new Uint8Array(184_000)], `${SAMPLE}.server`, { lastModified: at }));
  const input = find('picker');
  input.files = files.files;
  input.dispatchEvent(new Event('change'));
  hints();
}
function hints() {
  const place = (box, make) => { if (box && !(box.nextElementSibling && box.nextElementSibling.classList.contains('demo-hint'))) box.after(make()); };
  for (const box of findAll('boxes')) {
    const field = box.querySelector('input[type=password]');
    if (field) place(field.closest(PLACES.password), () => note('it stays in this page and is gone after a reload. Do not type a real one.'));
  }
  // page.css hides the steps themselves: they tell how to sign in, and there is nothing to sign in to.
  place(find('steps'), () => note('on a real server, its owner signs in to Steam once, at the first start. Here there is nothing to sign in to, and every step goes by itself.'));
  place(find('drop'), () => note('no save at hand? ', el('button', { type: 'button', id: 'demo-sample', textContent: 'Use a sample save', onclick: useSample }),
    ' A save of your own is read in this browser only and never sent.'));
  const sample = document.getElementById('demo-sample');
  if (sample) {
    sample.disabled = sampleBusy();
    sample.title = sample.disabled ? 'The sample save is in the list already.' : '';
  }
  const soon = (box, is = demo.idleSoon) => {
    if (is) place(box, () => note(SOON));
    else if (box && box.nextElementSibling && box.nextElementSibling.classList.contains('demo-hint')) box.nextElementSibling.remove();
  };
  // The line over the tabs is one element that stays: the note goes when the load begins.
  const waiting = find('pending');
  if (waiting) soon(waiting, demo.idleSoon && /nobody has|last player left/.test(waiting.textContent));
  // Every card with a changed setting tells of the restart: the note once.
  soon(findAll('settings').find((x) => x.textContent.startsWith('Restart requested') && x.textContent.includes('once nobody')));
}
new MutationObserver(hints).observe(document.body, { childList: true, subtree: true });
hints();

// ---- First start: where a real server shows Steam's window there is only this note. Nothing can be typed. On a narrow
// screen, where that place is far down, it stands above the list of steps.

const goOn = el('button', { type: 'button', className: 'primary', textContent: 'Go on', onclick: () => {
  demo.goOn();
  document.dispatchEvent(new Event('visibilitychange'));      // app.js then asks for the state at once
} });
const steam = el('div', { id: 'demo-steam' },
  el('h2', { textContent: 'The Steam window is not part of the demo' }),
  el('p', { textContent: 'On a real server, Steam opens here once, and the owner of the server signs in. The demo has nothing to sign in to.' }), goOn);
const narrow = matchMedia('(max-width: 860px)');
const placeSteam = () => { if (narrow.matches) find('track').before(steam); else find('window').append(steam); };
function steamNote() {
  const waiting = demo.status.state === 'waiting-for-sign-in';
  goOn.hidden = !waiting;
  document.documentElement.classList.toggle('demo-waiting', waiting);
}
placeSteam();
narrow.addEventListener('change', placeSteam);
answered = steamNote;
steamNote();
find('windowLine').textContent = 'not part of the demo';

// ---- the bar

const menu = document.getElementById('demo-menu');
document.getElementById('demo-moments').append(...Object.entries(MOMENTS).map(([id, m]) => {
  const a = el('a', { href: `?moment=${id}`, textContent: m.label });
  if (id === demo.moment) a.setAttribute('aria-current', 'page');
  return el('li', {}, a);
}), el('li', {}, el('a', { href: `?moment=${demo.moment}`, textContent: 'Start over', className: 'demo-over' })));
document.getElementById('demo-note').textContent = MOMENTS[demo.moment].note || '';
document.addEventListener('click', (ev) => { if (!menu.contains(ev.target)) menu.open = false; });
menu.addEventListener('keydown', (ev) => {
  if (ev.key !== 'Escape' || !menu.open) return;
  menu.open = false;
  menu.querySelector('summary').focus();
});
