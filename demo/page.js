// The demo's page side, run before app.js: the fake server (server.js) takes the place of fetch and XMLHttpRequest, so
// the real page talks to it and nothing goes over the network; then the bar on top, and the few notes only the demo
// needs. Nothing is kept: a reload starts over.
import { Demo } from './server.js';
import { MOMENTS } from './moments.js';
import { sampleSave } from './files.js';

const HOST = '192.0.2.10';                 // an address reserved for examples
const [image, game, nebula] = document.querySelector('meta[name="demo-versions"]').content.split(' ');
const versions = { image, game, nebula };
const wanted = new URLSearchParams(location.search).get('moment') || 'evening';
const demo = new Demo({ versions, moment: wanted, seed: Date.now() });
document.documentElement.dataset.host = HOST;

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
  steamNote();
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

const el = (tag, props, ...kids) => { const x = Object.assign(document.createElement(tag), props); x.append(...kids); return x; };

// ---- the bar

const menu = document.getElementById('demo-menu');
document.getElementById('demo-moments').append(...Object.entries(MOMENTS).map(([id, m]) => {
  const a = el('a', { href: `?moment=${id}`, textContent: m.label });
  if (id === demo.moment) a.setAttribute('aria-current', 'page');
  return el('li', {}, a);
}), el('li', {}, el('a', { href: `?moment=${demo.moment}`, textContent: 'Start over', className: 'over' })));
document.getElementById('demo-note').textContent = MOMENTS[demo.moment].note || '';
document.addEventListener('click', (ev) => { if (!menu.contains(ev.target)) menu.open = false; });
menu.addEventListener('keydown', (ev) => {
  if (ev.key !== 'Escape' || !menu.open) return;
  menu.open = false;
  menu.querySelector('summary').focus();
});

// ---- First start: where a real server shows Steam's window there is only this note. Nothing can be typed.

const goOn = el('button', { type: 'button', className: 'primary', textContent: 'Go on', onclick: () => {
  demo.goOn();
  document.dispatchEvent(new Event('visibilitychange'));      // app.js then asks for the state at once
} });
document.getElementById('screen').append(el('div', { id: 'demo-steam' },
  el('h2', { textContent: 'The Steam window is not part of the demo' }),
  el('p', { textContent: 'On a real server, Steam opens here once, and the owner of the server signs in. The demo has nothing to sign in to.' }), goOn));
document.getElementById('vnc-state').textContent = 'not part of the demo';
function steamNote() { goOn.hidden = demo.status.state !== 'waiting-for-sign-in'; }
steamNote();

// ---- notes next to a few places of the page (it draws its tabs anew, so they are put back)

const note = (...kids) => el('p', { className: 'demo-hint' }, el('b', { textContent: 'Demo: ' }), ...kids);
function useSample() {
  const at = Date.now() - 36e5, size = 9_400_000;
  const files = new DataTransfer();
  files.items.add(new File(sampleSave({ name: 'Paper Lantern', seed: 27182818, stars: 32, tick: 2_950_000, version: versions.game, savedMs: at, size }),
    'Paper Lantern.dsv', { lastModified: at }));
  files.items.add(new File([new Uint8Array(184_000)], 'Paper Lantern.server', { lastModified: at }));
  const input = document.getElementById('upload-input');
  input.files = files.files;
  input.dispatchEvent(new Event('change'));
}
function hints() {
  const place = (box, make) => { if (box && !(box.nextElementSibling && box.nextElementSibling.classList.contains('demo-hint'))) box.after(make()); };
  for (const box of document.querySelectorAll('.card, dialog form')) {
    const field = box.querySelector('input[type=password]');
    if (field) place(field.closest('.pin-fields, label'), () => note('it stays in this page and is gone after a reload. Do not type a real one.'));
  }
  place(document.querySelector('.drop'), () => note('no save at hand? ', el('button', { type: 'button', textContent: 'Use a sample save', onclick: useSample }),
    ' A save of your own is read in this browser only and never sent.'));
  const waiting = document.querySelector('.card.pending > p');
  if (waiting && waiting.textContent.includes('once nobody')) place(waiting, () => note('the players leave in a moment, and the 5 minutes pass in seconds.'));
}
// app.js opens the question "Players are connected" (Roll back, now) while the dialog before it still closes, and takes
// that late close for the answer. Kept from it here; this can go once app.js looks at it itself.
document.addEventListener('close', (ev) => { if (ev.target.open) ev.stopImmediatePropagation(); }, true);

new MutationObserver(hints).observe(document.body, { childList: true, subtree: true });
