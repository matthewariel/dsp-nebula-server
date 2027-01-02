// The page's own script (web/app.js) under node, for tests/test-demo.mjs: just enough of a browser's page for it to draw
// into, the demo's fake server behind fetch, and timers that run when the test says so. Nothing is laid out, and a
// selector finds elements by tag, id and class only.
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = fileURLToPath(new URL('../web/', import.meta.url));

class Node {
  constructor(tag, text = null) {
    Object.assign(this, { tagName: tag.toUpperCase(), kids: [], attrs: {}, dataset: {}, style: {}, className: '', hidden: false, value: '', checked: false, own: text,
      scrollTop: 0, scrollHeight: 0, clientHeight: 0, parentElement: null });
    const words = () => this.className.split(' ').filter(Boolean);
    this.classList = { contains: (c) => words().includes(c), add: (c) => this.classList.toggle(c, true), remove: (c) => this.classList.toggle(c, false),
      toggle: (c, on = !words().includes(c)) => { this.className = [...words().filter((x) => x !== c), ...(on ? [c] : [])].join(' '); return on; } };
  }
  append(...kids) { for (const k of kids) { const n = k instanceof Node ? k : new Node('#text', String(k)); n.parentElement = this; this.kids.push(n); } }
  prepend(kid) { this.append(kid); this.kids.unshift(this.kids.pop()); }
  appendChild(kid) { this.append(kid); return kid; }
  replaceChildren(...kids) { for (const k of this.kids) k.parentElement = null; this.kids = []; this.own = null; this.append(...kids); }
  remove() { if (this.parentElement) this.parentElement.kids = this.parentElement.kids.filter((k) => k !== this); }
  get children() { return this.kids.filter((k) => k.tagName !== '#TEXT'); }
  get firstChild() { return this.kids[0] || null; }
  get lastChild() { return this.kids.at(-1) || null; }
  get textContent() { return this.own ?? this.kids.map((k) => k.textContent).join(''); }
  set textContent(text) { this.kids = []; this.own = String(text); }
  setAttribute(k, v) { this.attrs[k] = v; if (k === 'id') this.id = v; if (k === 'class') this.className = v; if (k === 'hidden') this.hidden = true; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(event, fn) { (this.heard ||= []).push([event, fn]); }
  // What a person does: click() a button, enter('text') into a field, tick(true) a box.
  fire(event) { for (const [e, fn] of this.heard || []) if (e === event) fn({ target: this, preventDefault() {} }); }
  click() { if (!('disabled' in this.attrs)) this.fire('click'); }
  enter(text) { this.value = text; this.fire('input'); }
  tick(on) { this.checked = on; this.fire('change'); }
  get type() { return this.attrs.type || ''; }
  get download() { return this.attrs.download; }
  // A dialog and its form: pressing its button is form.fire('submit').
  showModal() { this.open = true; }
  close() { this.open = false; }
  reportValidity() { return true; }
  get disabled() { return 'disabled' in this.attrs; }
  set disabled(on) { if (on) this.attrs.disabled = ''; else delete this.attrs.disabled; }
  focus() { if (!this.disabled) globalThis.document.focused = this; }
  scrollIntoView() {}
  getBoundingClientRect() { return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }; }
  contains(x) { for (let n = x; n; n = n.parentElement) if (n === this) return true; return false; }
  matches(selector) {
    return selector.split(',').some((s) => { const m = /^([a-z]*)(?:#([\w-]+))?((?:\.[\w-]+)*)$/.exec(s.trim().split(/\s+/).at(-1));
      return !!m && (!m[1] || m[1].toUpperCase() === this.tagName) && (!m[2] || m[2] === this.id) && m[3].split('.').filter(Boolean).every((c) => this.classList.contains(c)); });
  }
  closest(selector) { for (let n = this; n; n = n.parentElement) if (n.matches(selector)) return n; return null; }
  querySelectorAll(selector) { return this.children.flatMap((k) => [...(k.matches(selector) ? [k] : []), ...k.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

let pages = 0;
// Opens the page at a moment of the demo D: { demo, $, find, all, run, sleep, close, net }. run(SECONDS) lets the time go on;
// sleep(SECONDS) does too, but nothing runs meanwhile; net.down: no request gets an answer.
export async function openPage(D, moment) {
  let now = 1_800_000_000, timers = [], ids = 0;
  const net = { down: false };
  const demo = new D.Demo({ clock: () => now, moment });
  const body = new Node('body'), byId = {};
  for (const [, tag, attrs, id] of readFileSync(join(web, 'index.html'), 'utf8').matchAll(/<([a-z]+)([^>]*?\bid="([^"]+)"[^>]*)>/g)) {
    byId[id] = new Node(tag);
    byId[id].id = id;
    byId[id].hidden = / hidden\b/.test(attrs);
    body.append(byId[id]);
  }
  const $ = (id) => byId[id] || body.querySelector(`#${id}`);
  const timer = (every) => (fn, ms = 0) => { timers.push({ id: ids += 1, at: now + ms / 1000, fn, every: every && ms / 1000 }); return ids; };
  const stop = (id) => { timers = timers.filter((t) => t.id !== id); };
  const globals = {
    document: { body, documentElement: Object.assign(new Node('html'), { dataset: { host: '192.0.2.10' } }), hidden: false, title: '',
      // As in a browser: what has gone from the page, or is grayed out, has no focus anymore.
      focused: body, get activeElement() { return body.contains(this.focused) && !this.focused.disabled ? this.focused : body; },
      getElementById: $, createElement: (tag) => new Node(tag), createElementNS: (ns, tag) => new Node(tag), createTextNode: (text) => new Node('#text', text),
      addEventListener() {}, querySelector: (s) => body.querySelector(s), querySelectorAll: (s) => body.querySelectorAll(s) },
    window: { addEventListener() {}, getSelection: () => null },
    location: { hostname: '192.0.2.10', host: '192.0.2.10', protocol: 'http:', hash: '' },
    history: { replaceState() {} },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async (path, { method = 'GET', headers = {}, body: text } = {}) => {
      if (net.down) throw new TypeError('Failed to fetch');
      const got = await demo.handle(method, path, Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v])), text);
      return new Response(got.json === undefined ? got.bytes : JSON.stringify(got.json), { status: got.status, headers: got.headers });
    },
    // The browser's clock goes with the test's.
    Date: class extends Date { constructor(...x) { super(...(x.length ? x : [now * 1000])); } static now() { return now * 1000; } },
    setTimeout: timer(false), setInterval: timer(true), clearTimeout: stop, clearInterval: stop,
  };
  const before = Object.fromEntries(Object.keys(globals).map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const settle = async () => { for (let i = 0; i < 12; i++) await new Promise((ok) => setImmediate(ok)); };
  const close = () => {
    for (const [k, v] of Object.entries(before)) if (v) Object.defineProperty(globalThis, k, v); else delete globalThis[k];
  };
  for (const [k, value] of Object.entries(globals)) Object.defineProperty(globalThis, k, { value, configurable: true, writable: true });
  const dir = mkdtempSync(join(tmpdir(), 'dsp-page-'));
  try {
    writeFileSync(join(dir, 'package.json'), '{"type":"module"}');
    for (const f of ['app.js', 'views.js', 'tracker.js']) cpSync(join(web, f), join(dir, f));
    await import(`${pathToFileURL(join(dir, 'app.js')).href}?${pages += 1}`);
    await settle();
  } catch (err) { close(); throw err; } finally { rmSync(dir, { recursive: true, force: true }); }
  const run = async (seconds) => {
    for (const end = now + seconds; ;) {
      const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!next) { now = end; return; }
      now = Math.max(now, next.at);
      if (next.every) next.at += next.every; else stop(next.id);
      next.fn();
      await settle();
    }
  };
  return { demo, $, find: (selector) => body.querySelector(selector), all: (selector) => body.querySelectorAll(selector), run, sleep: (seconds) => { now += seconds; }, close, net };
}
