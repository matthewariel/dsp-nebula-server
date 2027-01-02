// The WebUI's page code: polls /api/state (bin/dsp-web), draws what web/views.js says, and sends the actions.
// Text from the container goes in with textContent only (save names come from other people's files).
// noVNC (./core/rfb.js) is loaded only while a Steam sign-in needs its window.
import { view, duration, STEP_OF, STICKY } from './tracker.js';
import {
  backupsPlace, oldBackups, fixedNote, fmtAgo, mode, pollDelay, banners, serverView, worldCards, can, loadDialog, importRows, backupGroups, settingsView,
  jobView, jobNote, errorText, validId, READONLY, ID_RULE, logView, uploadPlan, fmtBytes, tabKey, uploadLeftovers,
  headerView, brandView, joinView, sparkPoints, playerCount, multiplayerView, multiplayerChange, bundleFileName, serverSettingsView,
  serverSettingsChange, guessOs, SAVE_FOLDERS, readSaveHeader, HEADER_BYTES, pngOk, folderSaves, finderRow, finderStatus,
  liveLine, importStarted, importNow, keepEstimate, noticeBanners, noticeLines, hideNotice, RELEASES, setClock, stopDialog,
  steamWays, steamDialog, steamCard, OLD_KEPT, rollBackText, lostBanner, deleteText, goingView, backupWays, ROLL_BACK, NEW_FROM, CHECK, coresModes, coresHelp, coresLine, coresNote, jobBackup,
  feedbackView
} from './views.js';

const $ = (id) => document.getElementById(id);
// The host this page was opened by: the join address and the header show it. Only the demo site (demo/) sets data-host,
// to an example address; the real page has none.
const pageHost = document.documentElement.dataset.host || location.hostname;

// h('div', { class: 'x', onclick: f }, 'text', child, ...): an element; strings become text nodes.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'value') el.value = v;
    else if (k === 'checked') el.checked = !!v;
    else el.setAttribute(k, v === true ? '' : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false || kid === '') continue;
    el.append(typeof kid === 'string' || typeof kid === 'number' ? document.createTextNode(String(kid)) : kid);
  }
  return el;
}

// An SVG element: svg('polyline', { points: '0,1 2,3' }).
function svg(tag, attrs, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
  el.append(...kids);
  return el;
}

// ---- talking to the container

let state = null;          // the last /api/state
let misses = 0;            // polls in a row without an answer, the first and the last of them (ms, this browser's clock)
let firstMiss = 0, lastMiss = 0;
let lost = false;          // no answer for a while (missed), until the next one
let clockSkew = 0;         // container clock minus this browser's, in seconds (from the Date header)
const lists = { worlds: null, backups: null, settings: null, scan: null };   // scan: GET /api/import
const listRev = {};        // the rev each list was read at
const readAgain = () => { for (const name of ['worlds', 'backups', 'settings', 'import']) listRev[name] = -1; };
readAgain();

async function getJSON(path, signal) {
  const res = await fetch(path, { cache: 'no-store', credentials: 'same-origin', signal });
  const date = Date.parse(res.headers.get('Date') || '');
  if (Number.isFinite(date)) clockSkew = date / 1000 - Date.now() / 1000;
  const body = await res.json().catch(() => ({ ok: false, error: 'network' }));
  if (!res.ok && body.ok !== false) return { ok: false, error: 'network' };
  return body;
}

// Every change: POST, a JSON body, X-DSP-Request (dsp-web refuses anything else). Returns the JSON answer, with
// ok false on any error.
async function post(path, body) {
  let res;
  try {
    res = await fetch(path, { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-DSP-Request': '1' }, body: JSON.stringify(body || {}) });
  } catch (err) {
    return { ok: false, error: 'network' };
  }
  const r = await res.json().catch(() => ({ ok: false, error: 'network' }));
  if (r.error === 'pin-required') askPin();
  return r;
}

// One miss is nothing yet: it takes three over 15 seconds. When the last one is long ago, this computer slept or the tab was
// hidden, and the count starts anew: the network needs a moment then.
function missed() {
  const at = Date.now();
  if (!misses || at - lastMiss > 60000) { misses = 0; firstMiss = at; }
  misses++;
  lastMiss = at;
  if (misses >= 3 && at - firstMiss >= 15000) lost = true;
}

let timer = null;
async function poll() {
  clearTimeout(timer);
  timer = null;
  try {
    // A server that lost its power or its network never answers: given up after a while.
    const s = await getJSON('/api/state', AbortSignal.timeout && AbortSignal.timeout(15000));
    if (!s || typeof s !== 'object' || !('v' in s)) throw new Error('bad state');
    if (lost) readAgain();   // a list asked for meanwhile got no answer
    misses = 0;
    lost = false;
    state = s;
    importEnded();
    backupEnded();
  } catch (err) {
    missed();
  }
  render();
  const delay = pollDelay(lost ? null : state, document.hidden);
  if (delay !== null) timer = setTimeout(poll, delay);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); else clearTimeout(timer); });
const now = () => Date.now() / 1000 + clockSkew;

// ---- the whole page

function render() {
  // The setup view keeps its last message ("you can close this page"); the tabs say that it is from before.
  const keep = state && state.status && STICKY.includes(state.status.state) && mode(state) !== 'tabs';
  const m = lost && !keep ? 'lost' : mode(state);
  const setup = m === 'setup' || m === 'pin' || (m === 'lost' && (!state || state.webui === 'setup-only'));
  const opens = !setup && $('tabs-view').hidden;
  $('setup-view').hidden = !setup;
  $('tabs-view').hidden = setup;
  document.body.className = setup ? 'is-setup' : 'is-tabs';
  drawBrand();
  drawFeedback();
  if (setup) renderSetup(m);
  else { stopVnc(); renderTabs(); }
  if (!setup) drawHeader(m === 'lost');
  // The button that asked for another account is gone with the tabs, and the Tab key would begin at the top of the page again.
  if (setup && toSignIn) { toSignIn = false; $('setup-title').focus(); }
  if (opens) logPoll();      // it stops while the setup view is on the page
}

// ---- setup view (the steps and the Steam window), as the page of version 1.0

let spoken = '', drawn = '';
function renderSetup(m) {
  drawBanners('setup-banners', noticeBanners(state, noticesHidden, Date.now()));
  let status = state && state.status ? state.status : { state: 'checking' };
  if (m === 'lost') {
    const last = state && state.status;
    status = { state: 'lost', step: last ? last.step || STEP_OF[last.state] : '', last: last && last.last,
      storage: last && last.storage, notices: last && last.notices };
  }
  drawSteps(status);
  drawWays(m === 'lost' ? null : steamWays(state));
  const pinNeeded = m === 'pin';
  $('pin-pane').hidden = !pinNeeded;
  $('screen').hidden = pinNeeded;
  if (state && state.vnc && !pinNeeded && state.auth && state.auth.writable) startVnc();
  else {
    stopVnc();
    // A sign-in is needed, but this address may not open the Steam window: say why instead of "connecting…".
    const why = state && state.vnc && !pinNeeded && state.auth && state.auth.why_readonly;
    if (why && READONLY[why]) $('vnc-state').textContent = READONLY[why];
  }
}

// Under the steps: another Steam account, and the way back to the old one (views.steamWays). What went wrong with a press is said there
// too, because the line for it is part of the tabs.
let waysDrawn = '', waysError = '';
let toSignIn = false;            // another account was asked for: the setup page gets the keyboard focus once it is there
function drawWays(ways) {
  const key = JSON.stringify([ways, waysError]);
  if (key === waysDrawn) return;
  waysDrawn = key;
  $('steam-ways').replaceChildren(...(ways ? [h('p', {}, ways.text),
    ways.buttons.length ? h('div', { class: 'actions' }, ways.buttons.map((x) => h('button', { type: 'button', onclick: () => steamAccount(x.id) }, x.label))) : null,
    waysError ? h('p', { class: 'warn-text', role: 'alert' }, waysError) : null].filter(Boolean) : []));
  $('steam-ways').hidden = !ways;
}
// The two buttons (ID: switch or keep-old), here, in Settings and in the note above the tabs. Asked once more when players have
// joined since: the dialog then says how many.
async function steamAccount(id) {
  const d = steamDialog(id, state), told = playerCount(state) || 0;
  if (!(await dialog(d))) return;
  const path = id === 'switch' ? '/api/steam/switch' : '/api/steam/keep-old';
  let r = await post(path, told ? { force: true } : {});
  if (!r.ok && r.error === 'players-connected') {
    const n = r.players || 0;
    if (!(await dialog({ title: 'Players are connected', text: `${n} player${n === 1 ? ' is' : 's are'} connected and will be disconnected. Go on anyway?`, ok: 'Go on' }))) return;
    r = await post(path, { force: true });
  }
  waysError = r.ok ? '' : errorText(r.error, r.message);
  toSignIn = r.ok && id === 'switch';
  run(async () => r, 'The Steam account is being changed.');
}

function drawSteps(status) {
  const v = view(status, now());
  // The Steam window asks for the sign-in: the note on why it is needed stands out next to it.
  const why = $('why-steam');
  if (why) why.classList.toggle('spotlight', status.state === 'waiting-for-sign-in');
  const time = [v.elapsed, v.usually].filter(Boolean).join(' · ');
  const key = JSON.stringify({ ...v, elapsed: !!v.elapsed, state: status.state });
  if (key === drawn) {
    for (const el of document.querySelectorAll('#track .t-time')) el.textContent = time;
    $('cover-time').textContent = v.covered ? time : '';
    return;
  }
  drawn = key;
  $('setup-eta').textContent = v.eta;
  $('setup-eta').hidden = !v.eta;
  $('track').replaceChildren(...trackRows(v, time));
  if (v.stepNo === 0 && !v.final) {
    $('track').prepend(h('li', { class: `t-step ${({ bad: 'failed', lost: 'stopped' })[v.tone] || 'current'}` },
      h('span', { class: 'mark', 'aria-hidden': 'true' }), h('span', { class: 't-label' }, v.title),
      h('div', { class: 't-more t-detail' }, v.text)));
  }
  $('notices').replaceChildren(...v.notices.map((n) => h('p', { class: 'notice' }, h('b', {}, n.title), n.text)));
  const say = `${v.stepNo ? `Step ${v.stepNo} of ${v.total}: ` : ''}${v.title}. ${v.text}`;
  if (say !== spoken) { spoken = say; $('status').textContent = say; }
  $('cover').hidden = !v.covered;
  $('cover').style.display = v.covered ? 'flex' : 'none';
  $('viewer-bar').style.visibility = v.covered ? 'hidden' : 'visible';
  if (v.covered) {
    $('cover-step').textContent = v.stepNo && !v.final ? `Step ${v.stepNo} of ${v.total}` : '';
    $('cover-title').textContent = status.state === 'saving' ? 'Signed in. Nothing more to do here.' : v.title;
    $('cover-detail').textContent = v.slow ? `${v.text}${/[.!?]$/.test(v.text) ? '' : '.'} ${v.slow}` : v.text;
    $('cover-time').textContent = time;
  }
}

function trackRows(v, time) {
  return v.rows.map((row) => {
    const li = h('li', { class: `t-step ${row.mark}`, 'aria-current': row.mark === 'current' ? 'step' : null },
      h('span', { class: 'mark', 'aria-hidden': 'true' }), h('span', { class: 't-label' }, row.label,
        row.needs ? h('span', { class: 'needs-you' }, 'Needs you') : null));
    const more = (cls, text) => { if (text) li.append(h('div', { class: `t-more ${cls}` }, text)); };
    if (row.mark === 'done') more('t-note', row.note);
    if (['current', 'failed', 'stopped'].includes(row.mark)) {
      if (row.mark !== 'current') more('t-detail', v.title);
      more('t-detail', v.text);
      if (row.mark === 'current' && v.percent !== null) {
        const fill = h('span', {});
        fill.style.width = `${v.percent}%`;
        li.append(h('div', { class: 't-bar', 'aria-hidden': 'true' }, fill));
      }
      more('t-time', time);
      if (row.mark === 'current') more('t-note', v.slow);
    }
    return li;
  });
}

// The remote view of the Steam window. Only while state.vnc (dsp-web relays to it only then).
let rfb = null, retry = null, wantVnc = false, RFB = null;
async function startVnc() {
  if (wantVnc) return;
  wantVnc = true;
  if (!RFB) {
    try { RFB = (await import('./core/rfb.js')).default; } catch (err) {
      $('vnc-state').textContent = `could not load the remote view (${err.message})`;
      wantVnc = false;
      return;
    }
  }
  connectVnc();
}
function connectVnc() {
  retry = null;
  if (!wantVnc || rfb) return;
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  try {
    rfb = new RFB($('screen'), `${scheme}://${location.host}/websockify`);
  } catch (err) {
    $('vnc-state').textContent = `could not open the remote view (${err.message})`;
    return;
  }
  rfb.scaleViewport = true;
  rfb.background = '#070b16';
  rfb.addEventListener('connect', () => { $('vnc-state').textContent = 'connected. Click inside it before you type.'; });
  rfb.addEventListener('disconnect', () => {
    rfb = null;
    if (!wantVnc) return;
    $('vnc-state').textContent = 'not connected, trying again…';
    if (!retry) retry = setTimeout(connectVnc, 3000);
  });
}
function stopVnc() {
  wantVnc = false;
  clearTimeout(retry);
  retry = null;
  if (rfb) { const r = rfb; rfb = null; try { r.disconnect(); } catch (err) { /* gone already */ } }
}

$('pin-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const r = await post('/api/login', { pin: $('pin-input').value });
  $('pin-input').value = '';
  $('pin-msg').textContent = r.ok ? '' : errorText(r.error, r.message) + (r.left !== undefined ? ` ${r.left} tries left.` : '');
  if (r.ok) readAgain();     // the lists were refused before
  poll();
});

// ---- tabs

const TABS = ['server', 'saves', 'backups', 'settings'];
const OLD_TAB = { worlds: 'saves' };  // the tab's earlier name, in old links
let tab = 'server';
let jumpTo = null;         // a setting row to scroll to and focus once the Settings tab has drawn it (Other port?)
try { const t = localStorage.getItem('dsp-tab'); if (TABS.includes(OLD_TAB[t] || t)) tab = OLD_TAB[t] || t; } catch (err) { /* no storage */ }
{ const t = location.hash.slice(1); if (TABS.includes(OLD_TAB[t] || t)) tab = OLD_TAB[t] || t; }
for (const t of TABS) {
  $(`tabbtn-${t}`).addEventListener('click', () => showTab(t));
}
function showTab(t) {
  if (t !== tab && !$('note').classList.contains('bad')) note('');
  tab = t;
  try { localStorage.setItem('dsp-tab', t); } catch (err) { /* no storage */ }
  history.replaceState(null, '', `#${t}`);
  readAgain();               // a tab opened is read again
  followed = false;
  logJump = true;
  render();
  logPoll();
}

async function refreshLists() {
  const rev = state ? state.rev : 0;
  const want = { server: ['worlds'], saves: ['worlds', 'import'], backups: ['backups', 'worlds', 'settings'], settings: ['settings'] }[tab];
  const names = want.filter((name) => listRev[name] !== rev);
  for (const name of names) listRev[name] = rev;
  // Asked at the same time: the tab draws once, when all of them are in.
  const got = await Promise.all(names.map((name) => getJSON(`/api/${name}`).catch(() => null)));
  let any = false;
  got.forEach((r, i) => {
    if (r && r.ok) { lists[names[i] === 'import' ? 'scan' : names[i]] = r; any = true; }
    else if (!r || r.error === 'network') listRev[names[i]] = -1;      // no answer: asked for again at the next poll
  });
  if (any) drawTab();
  if (names.includes('import')) settle();
}

// The name, the mark and the browser tab: gold with a DEV BUILD tag on a dev build.
function drawBrand() {
  const v = brandView(state);
  document.body.classList.toggle('dev', v.dev);
  for (const el of document.querySelectorAll('.dev-tag')) el.hidden = !v.dev;
  if (document.title !== v.title) document.title = v.title;
  if ($('tab-icon').getAttribute('href') !== v.icon) $('tab-icon').setAttribute('href', v.icon);
}

// The header: hostname · port · up · next backup on the left; the versions and the status badge on the right.
function drawHeader(lost) {
  const v = headerView(state, now(), pageHost, lost);
  $('hdr-facts').textContent = v.facts;
  $('hdr-image').textContent = v.image;
  $('hdr-nebula').textContent = v.nebula;
  $('hdr-nebula').hidden = !v.nebula;
  $('hdr-badge').className = `status-badge ${v.badge.tone}`;
  $('hdr-badge-text').textContent = v.badge.label;
}

// Feedback: a button in BOX that opens the list of views.js (feedbackView) under it. It closes with Escape, a click next
// to it, or when the focus moves on. Returns the function that brings the list up to date.
function feedbackMenu(box, label) {
  const list = h('ul'), foot = h('p'), said = h('p', { role: 'status' });
  const menu = h('div', { class: 'fb-menu', id: `${box.id}-menu`, role: 'group', 'aria-label': label, hidden: true }, list, said, foot);
  const btn = h('button', { type: 'button', class: 'fb-btn', 'aria-expanded': 'false', 'aria-controls': menu.id, onclick: () => open(menu.hidden) },
    svg('svg', { width: 16, height: 16, viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linejoin': 'round', 'aria-hidden': 'true' },
      svg('path', { d: 'M2 3h12v8H7.5L4.5 13.8V11H2z' })), label);
  const open = (on) => {
    if (on) said.textContent = '';
    menu.hidden = !on;
    btn.setAttribute('aria-expanded', String(on));
  };
  box.append(btn, menu);
  box.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !menu.hidden) { open(false); btn.focus(); } });
  box.addEventListener('focusout', (ev) => { if (ev.relatedTarget && !box.contains(ev.relatedTarget)) open(false); });
  // While the event is still on its way down: the Steam window keeps clicks to itself.
  document.addEventListener('pointerdown', (ev) => { if (!box.contains(ev.target)) open(false); }, true);
  const item = (x) => {
    const text = [h('b', {}, x.label), h('span', {}, x.text)];
    return h('li', {}, x.href
      ? h('a', { class: 'fb-item', href: x.href, target: '_blank', rel: 'noopener noreferrer', onclick: () => open(false) },
        text, h('span', { class: 'sr-only' }, 'Opens in a new tab.'))
      : h('button', { type: 'button', class: 'fb-item', disabled: x.off, onclick: () => {
        said.textContent = 'Preparing the logs…';
        downloadLogs((line) => { said.textContent = line; });
      } }, text));
  };
  let drawn = '';
  return (v) => {
    const key = JSON.stringify(v);
    // A link that has the focus stays until the focus is elsewhere, or a keyboard would be back at the top of the page.
    if (key === drawn || list.contains(document.activeElement)) return;
    drawn = key;
    list.replaceChildren(...v.items.map(item));
    foot.textContent = v.foot;
  };
}
const feedbackMenus = [feedbackMenu($('hdr-feedback'), 'Feedback'), feedbackMenu($('setup-feedback'), 'Get help')];
function drawFeedback() {
  const v = feedbackView(state, { demo: !!document.documentElement.dataset.host, lost });
  for (const draw of feedbackMenus) draw(v);
}

let lastTabsKey = '';
function renderTabs() {
  for (const t of TABS) {
    $(`tabbtn-${t}`).setAttribute('aria-selected', String(t === tab));
    $(`tab-${t}`).hidden = t !== tab;
  }
  const a = (state && state.auth) || {};
  $('login-btn').hidden = !(a.pin_set && !a.authed);
  $('logout-btn').hidden = !(a.pin_set && a.authed);
  drawBanners('banners', [...(lost ? [lostBanner(state, now())] : []), ...banners(state, noticesHidden, Date.now())]);
  drawGoing();
  // The Server log sits under the Server tab, outside it: the tab is redrawn, the log keeps its place.
  const sl = $('server-log');
  if (!sl.firstChild) sl.append(logCard());
  else logCard();
  sl.hidden = tab !== 'server';
  drawTab();
  refreshLists();
}

// Critical update notices hidden in this browser, by id, until when (views.hideNotice). Without storage: until a reload.
let noticesHidden = {};
try { noticesHidden = Object(JSON.parse(localStorage.getItem('dsp-notice-hidden'))); } catch (err) { /* none */ }
function hideUpdate(id) {
  noticesHidden = hideNotice(noticesHidden, id, Date.now());
  try { localStorage.setItem('dsp-notice-hidden', JSON.stringify(noticesHidden)); } catch (err) { /* no storage */ }
  lastTabsKey = '';
  render();
}
const releasesLink = () => h('a', { class: 'touch', href: RELEASES, target: '_blank', rel: 'noopener noreferrer' }, 'Release notes');

// Drawn again only when they changed: a poll keeps the focus and the selected text, and an alert is read out once.
const bannersDrawn = {};
function drawBanners(id, list) {
  const key = JSON.stringify(list);
  if (bannersDrawn[id] === key) return;
  bannersDrawn[id] = key;
  $(id).replaceChildren(...list.map(drawBanner));
}

function drawBanner(b) {
  const act = {
    retry: () => run(() => post('/api/worlds/retry', {})),
    dismiss: () => run(() => post('/api/worlds/dismiss', {})),
    worlds: () => showTab('saves'),
    backups: () => showTab('backups'),
    login: askPin,
    'hide-notice': (x) => hideUpdate(x.notice),
    steam: (x) => steamAccount(x.way),
    'dismiss-stop': () => run(() => post('/api/stop/dismiss', {})),
  };
  return h('div', { class: `banner ${b.tone}`, role: b.tone === 'bad' ? 'alert' : null },
    h('b', {}, b.title), h('span', {}, b.text),
    b.how ? h('ul', { class: 'how' }, b.how.map((x) => h('li', {}, x.where ? h('b', {}, `${x.where} `) : null, x.text, x.code ? h('code', {}, x.code) : null))) : null,
    b.link ? releasesLink() : null,
    b.actions.length ? h('span', { class: 'actions' }, b.actions.map((x) => h('button', { type: 'button', onclick: () => act[x.id](x) }, x.label))) : null);
}

// Redraws the open tab when what it shows changed, unless an input in it has the focus (the next poll does it then).
// The save finder's tick boxes do not count: their state is kept in `finder`. Nor do the fields of a save to import
// (kept in `importDrafts`) when the import list, the saves or the import itself have news.
// What had the focus gets it back after the redraw, a text field with its cursor. A button that is grayed out for now, as
// Check backup is while it checks, gets it back later, unless something else has it by then.
let lastImports = '';
let greyed = null;
function drawTab() {
  const box = $(`tab-${tab}`);
  const act = document.activeElement;
  const imports = tab === 'saves' ? JSON.stringify([lists.scan, lists.worlds, state && state.job]) : '';
  if (box.contains(act) && act.matches('input:not([type=file]), textarea, select') && !act.closest('.found-list')
    && !(act.closest('.import-row') && imports !== lastImports)) return;
  const key = tabKey(tab, state, lists[{ server: 'worlds', saves: 'worlds' }[tab] || tab],
    tab === 'backups' ? [lists.worlds, lists.settings] : 0, tab === 'saves' ? lists.scan : 0, backupFilter);
  if (key === lastTabsKey) return;
  lastTabsKey = key;
  lastImports = imports;
  const had = box.contains(act) ? focusSig(box, act) : act === document.body ? greyed : null;
  const atNow = act === nowEl, sawNow = followed && onScreen(importPlace());
  box.replaceChildren(...{ server: drawServer, saves: drawWorlds, backups: drawBackups, settings: drawSettings }[tab]());
  greyed = had && !atNow && refocus(box, had) === null ? had : null;
  // The line of an import started here, or its row when it failed, stays on the screen when the page above it grows
  // (the new save's card), and keeps the focus.
  const place = importPlace();
  if (sawNow && place) place.scrollIntoView({ block: 'nearest' });
  if (atNow && place) (place === nowEl ? nowEl : place.querySelector('input:not([type=checkbox])') || place).focus({ preventScroll: true });
  const row = jumpTo && tab === 'settings' ? document.getElementById(`setting-${jumpTo}`) : null;
  if (row) {
    jumpTo = null;
    row.scrollIntoView({ block: 'center' });
    const inp = row.querySelector('input');
    if (inp && !inp.disabled) inp.focus({ preventScroll: true });
  }
}
// True: it has the focus again. Null: it is there, but grayed out.
function refocus(box, had) {
  const again = [...box.querySelectorAll(had.tag)].filter((el) => focusSig(box, el).text === had.text)[had.nth];
  if (!again || again.disabled) return again ? null : false;
  again.focus({ preventScroll: true });
  if (had.at) again.setSelectionRange(...had.at);
  return true;
}
const onScreen = (el) => {
  const r = el && el.getBoundingClientRect();
  return !!r && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
};
// What finds a focused element again after a redraw: its tag, id or text, and which of those it was.
function focusSig(box, el) {
  const tag = el.tagName.toLowerCase();
  const text = `${el.id}|${el.getAttribute('aria-label') || ''}|${el.textContent.trim().slice(0, 80)}`;
  const nth = [...box.querySelectorAll(tag)].filter((x) => x === el
    || `${x.id}|${x.getAttribute('aria-label') || ''}|${x.textContent.trim().slice(0, 80)}` === text).indexOf(el);
  return { tag, text, nth, at: el.matches('input[type=text], input:not([type])') ? [el.selectionStart, el.selectionEnd] : null };
}

// An action: shows its error (or OK note) under the tabs, then reads the state again. An error stays until the next
// action; any other note goes after 8 seconds, or when another tab is opened.
async function run(fn, okText) {
  const r = await fn();
  note(r && r.ok ? (okText || '') : errorText(r && r.error, r && r.message), r && r.ok ? 'ok' : 'bad');
  readAgain();
  lastTabsKey = '';
  await poll();
  return r;
}
// Back up save now, on the Server and the Backups tab, and Check backup. What came of it is told where the button was
// pressed too: the job's card is at the top of the tab, and shows one that went well on the Backups tab only.
let backupAsked = null;    // the job's id
const askBackup = (path, body, started) => run(async () => {
  const a = await post(path, body);
  if (a.ok && a.job) backupAsked = a.job.id;
  return a;
}, started);
const backUpNow = () => askBackup('/api/backups/now', {}, 'Backup started.');
const checkBackup = (b) => askBackup('/api/backups/verify', { backup: b.ref }, 'Check started. The result shows here and at the top of this tab.');
function backupEnded() {
  const job = state && state.job;
  if (backupAsked === null || !job || job.id < backupAsked || (job.id === backupAsked && job.running)) return;
  const mine = job.id === backupAsked;
  backupAsked = null;
  if (mine) note(...jobNote(job, tab, jobBackup(job, lists.backups, now(), h12)));
}
let noteTimer = null;
function note(text, tone) {
  clearTimeout(noteTimer);
  if (text && tone !== 'bad') noteTimer = setTimeout(() => note(''), 8000);
  $('note').textContent = text || '';
  $('note').className = `note-line ${tone || ''}`;
  $('note').hidden = !text;
}

function disabledBtn(label, c, onclick, extra = {}) {
  return h('button', { type: 'button', disabled: !c.ok, title: c.ok ? null : c.why, onclick, ...extra }, label);
}

function jobCard() {
  const j = jobView(state && state.job, tab, jobBackup(state && state.job, lists.backups, now(), h12));
  if (!j) return null;
  return h('div', { class: `card job ${j.tone}` }, h('b', {}, j.title), j.file ? [' ', h('code', {}, j.file)] : null, h('p', {}, j.text),
    j.canDismiss ? h('button', { type: 'button', onclick: () => run(() => post('/api/job/dismiss', { id: j.id })) }, 'Dismiss') : null,
    j.canCancel ? h('button', { type: 'button', onclick: () => run(() => post('/api/job/cancel', { id: j.id }), 'Stopping.') }, 'Stop') : null);
}

// -- Server

function drawServer() {
  const v = serverView(state, now(), lists.worlds);
  const t = view((state && state.status) || { state: 'server-starting' }, now());
  const time = (liveLine(state, now()) || {}).time;     // the same clock as the live line under the log (drawLive)
  const out = [];
  // Not running yet (or stopped): what the server does, with its steps, above the cards.
  if (v.stop) out.push(stopCard(v.stop, time));
  // That no save could be loaded stands in the red note above the tabs, so it is not said a second time here.
  else if (!v.running && state?.status?.state !== 'needs-attention') {
    out.push(h('div', { class: `card state ${v.tone}` },
      h('h2', {}, v.title), h('p', {}, v.text), time ? h('p', { class: 'muted live-clock' }, time) : null,
      v.rows.length ? h('ol', { id: 'track-tabs', class: 'track' }, trackRows(t, time)) : null));
  }
  out.push(jobCard());
  if (v.stopHint) {
    out.push(h('div', { class: 'banner warn', id: 'stop-hint' }, h('span', {}, v.stopHint),
      disabledBtn('I have set it', can(state, 'stop-time-set'), () => run(() => post('/api/stop/time-set', {}), 'Noted.'))));
  }
  out.push(joinCard());
  out.push(h('div', { class: 'cards3' }, speedCardEl(v.speedCard), saveCardEl(v), playersCardEl(v.playersCard)));
  out.push(...noticeEls());
  return out.filter(Boolean);
}

// Save and stop: its steps while it goes on, then how it ended, with Start server (views.stopView).
function stopCard(v, time) {
  return h('div', { class: `card state ${v.tone}`, id: 'stop-card' },
    h('h2', {}, v.title), v.lines.map((x) => h('p', {}, x)),
    v.steps.length ? h('ol', { class: 'track' }, v.steps.map((x) => h('li', { class: `t-step ${x.mark}`, 'aria-current': x.mark === 'current' ? 'step' : null },
      h('span', { class: 'mark', 'aria-hidden': 'true' }), h('span', { class: 't-label' }, x.label),
      x.mark === 'current' ? h('div', { class: 't-more t-time live-clock' }, time) : null))) : null,
    v.start ? h('div', { class: 'actions' }, disabledBtn('Start server', can(state, 'start-server'),
      () => run(() => post('/api/start', {}), 'Starting the server.'), { class: 'primary' })) : null);
}
async function saveAndStop() {
  if (await dialog(stopDialog(state))) run(() => post('/api/stop', {}), 'Saving and stopping.');
}

// The quiet lines about newer releases (views.noticeLines).
const noticeEls = (all) => noticeLines(state, noticesHidden, Date.now(), all).map((text) =>
  h('p', { class: 'muted small notice-line' }, text, ' ', releasesLink()));

// JOIN: the address players type, big, with Copy (views.joinView). The port is Settings > Game, Game port.
function joinCard() {
  const j = joinView(state, pageHost);
  const addr = h('span', { class: 'join-addr', id: 'join-addr' }, j.address);
  const btn = j.copyable ? h('button', { type: 'button', onclick: () => copyText(j.address, addr) }, 'Copy') : null;
  return h('section', { class: 'card join', 'aria-label': 'Join address' },
    h('p', { class: 'kicker' }, 'Join address'),
    h('div', { class: 'join-row' }, addr, btn),
    h('p', { class: 'card-note' }, j.note, ' ',
      h('a', { href: '#setting-join_port', onclick: (ev) => { ev.preventDefault(); jumpTo = 'join_port'; showTab('settings'); } }, 'Other port?')));
}

// Copies TEXT. The clipboard API needs HTTPS, and this page is plain HTTP on most networks: then the text in EL is
// selected and copied the old way. Ctrl+C still works when both fail (the text stays selected).
async function copyText(text, el) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return note('Copied.', 'ok');
    }
  } catch (err) { /* the old way below */ }
  const range = document.createRange();
  range.selectNodeContents(el);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
  note(ok ? 'Copied.' : 'Selected: press Ctrl+C to copy.', ok ? 'ok' : '');
}

// GAME SPEED: the UPS, a trend line of this run's speeds, and per-planet rows when the stats plugin sends them.
function speedCardEl(c) {
  const pts = sparkPoints(c.history);
  return h('section', { class: 'card speed', 'aria-label': 'Game speed' },
    h('p', { class: 'kicker' }, 'Game speed'),
    h('div', { class: 'speed-row' },
      h('div', { class: `big${c.dim ? ' dim' : ''}` }, c.value, c.unit ? h('span', { class: 'unit' }, ` ${c.unit}`) : null),
      pts ? svg('svg', { class: 'spark', viewBox: '0 0 400 40', preserveAspectRatio: 'none', 'aria-hidden': 'true' },
        svg('polyline', { points: pts })) : null),
    h('p', { class: 'card-line' }, c.line),
    c.planets.length ? h('ul', { class: 'plist', 'aria-label': 'Planets' }, c.planets.map((r) =>
      h('li', {}, h('span', {}, r.name), h('span', { class: 'vals' }, r.values.join(' · '))))) : null);
}

// SAVE: the running save's name, then seed · stars · size · autosaved; play time and free disk under it.
function saveCardEl(v) {
  const c = v.saveCard;
  const more = [v.playTime ? `Play time ${v.playTime}` : '', v.world && v.world.gameName ? `in game: ${v.world.gameName}` : '']
    .filter(Boolean).join(' · ');
  return h('section', { class: 'card save', 'aria-label': 'Save' },
    h('p', { class: 'kicker' }, 'Save'),
    c.name ? h('div', { class: 'save-name' }, c.name) : null,
    c.facts ? h('div', { class: 'save-facts' }, c.facts) : null,
    more ? h('p', { class: 'card-note' }, more) : null,
    v.disk.length ? h('p', { class: `card-note${v.disk.some((d) => d.low) ? ' low' : ''}` },
      `Free disk: ${v.disk.map((d) => `${d.label.toLowerCase()} ${d.text}`).join(' · ')}`) : null);
}

// PLAYERS: the count; one row per player (name, then any extra values): names from the game's log, a small
// "joining" tag while one still syncs, extra values from a stats plugin. Names are text nodes only (h()).
function playersCardEl(c) {
  return h('section', { class: 'card players', 'aria-label': 'Players' },
    h('div', { class: 'players-head' }, h('p', { class: 'kicker' }, 'Players'), h('span', { class: 'players-count' }, c.count)),
    c.rows.length ? h('ul', { class: 'plist' }, c.rows.map((r) =>
      h('li', { class: r.joining ? 'joining' : null },
        h('span', {}, r.name || (r.joining ? 'Someone' : '(no name)'), r.joining ? h('span', { class: 'ptag' }, 'joining') : null),
        h('span', { class: 'vals' }, r.values.join(' · '))))) : null,
    c.note ? h('p', { class: 'card-note' }, c.note) : null);
}

// The Server log panel: one element, in #server-log under the Server tab (never redrawn with it, so it keeps its
// scroll place and focus), filled by logPoll every 5 s while the Server tab is open and the page visible. Read-only.
// It opens at the newest lines, and follows them while it is scrolled to the end.
let logWhich = 'server', logData = null, logTimer = null, logEl = null, logPre = null, logEmpty = null, logJump = true;
let logPaused = false, pauseBtn = null, backupBtn = null, stopBtn = null, logTag = null, dlBtn = null, dlBusy = false;
let logLive = null;
const DL_TITLE = 'One file with the logs, versions and settings (passwords, the PIN and public IP addresses removed), '
  + 'to attach when you ask for help. '
  + 'Player names, home network addresses and the names of your saves stay in.';
try { if (localStorage.getItem('dsp-log') === 'game') logWhich = 'game'; } catch (err) { /* no storage */ }
function logCard() {
  if (!logEl) {
    const sel = h('select', { 'aria-label': 'Which log', onchange: (ev) => {
      logWhich = ev.target.value;
      try { localStorage.setItem('dsp-log', logWhich); } catch (err) { /* no storage */ }
      drawLog(true, true);
    } }, h('option', { value: 'server', selected: logWhich === 'server' ? true : null }, 'Server'),
    h('option', { value: 'game', selected: logWhich === 'game' ? true : null }, 'Game (key lines)'));
    // Pause: the lines stay as they are (to read or copy them) until Resume.
    pauseBtn = h('button', { type: 'button', 'aria-pressed': 'false', onclick: () => {
      logPaused = !logPaused;
      pauseBtn.textContent = logPaused ? 'Resume' : 'Pause';
      pauseBtn.setAttribute('aria-pressed', String(logPaused));
      if (!logPaused) drawLog(true);
    } }, 'Pause');
    backupBtn = h('button', { type: 'button', class: 'primary',
      onclick: backUpNow }, 'Back up save now');
    stopBtn = h('button', { type: 'button', id: 'save-stop', onclick: saveAndStop }, 'Save and stop');
    dlBtn = h('button', { type: 'button', onclick: () => downloadLogs(note) }, 'Download logs');
    logPre = h('pre', { class: 'log', tabindex: '0', 'aria-label': 'Server log', 'aria-live': 'off' });
    logEmpty = h('p', { class: 'muted' }, 'Loading…');
    // What the server does now, until it runs. Only the text is announced, not the seconds.
    logLive = h('p', { class: 'log-live', hidden: true }, h('span', { class: 'dot', 'aria-hidden': 'true' }),
      h('span', { role: 'status' }), h('span', { class: 'live-time' }));
    logEl = h('section', { class: 'log-panel' },
      h('div', { class: 'log-head' }, h('h2', {}, 'Server log'), h('div', { class: 'actions' }, sel, pauseBtn, dlBtn, backupBtn, stopBtn)),
      h('div', { class: 'log-body' }, logEmpty, logPre, logLive,
        h('p', { class: 'muted small' }, 'The newest lines, read-only. The full log: the container log (Unraid: the '
          + 'container\'s Logs), and data/logs/ in the Appdata folder.')));
  }
  const c = can(state, 'backup');
  backupBtn.disabled = !c.ok;
  backupBtn.title = c.ok ? '' : c.why;
  const e = can(state, 'save-stop');
  stopBtn.disabled = !e.ok;
  stopBtn.title = e.ok ? '' : e.why;
  const d = can(state, 'logs');
  dlBtn.disabled = dlBusy || !d.ok;
  dlBtn.title = d.ok ? DL_TITLE : d.why;
  drawLog(false);
  drawLive();
  return logEl;
}
function drawLive() {
  if (!logLive) return;
  const v = lost ? null : liveLine(state, now());
  logLive.hidden = !v;
  if (!v) return;
  const [, text, time] = logLive.children;
  logLive.classList.toggle('still', v.still);
  if (text.textContent !== v.text) text.textContent = v.text;
  time.textContent = v.time;
  for (const el of document.querySelectorAll('#tab-server .live-clock, #track-tabs .t-time')) el.textContent = v.time;
}
function drawLog(jump, force) {
  if (!logPre || (logPaused && !force && logPre.textContent)) return;
  const v = logView(logData, logWhich);
  const atEnd = logPre.scrollTop + logPre.clientHeight >= logPre.scrollHeight - 8;
  const text = v.lines.join('\n');
  if (logPre.textContent !== text) logPre.textContent = text;
  logPre.hidden = !v.lines.length;
  logEmpty.textContent = v.empty;
  logEmpty.hidden = !v.empty;
  if (jump || atEnd) logPre.scrollTop = logPre.scrollHeight;
}
// Download logs: the support bundle (GET /api/logs.tar.gz, made on the server as it is sent), saved as a file. Read
// as a blob first, so a refusal shows as a note instead of a downloaded error. SAY shows how it went: the note over the
// tabs, or the line in the Feedback list, which is there on the setup page too. The setup page has no Download logs button.
async function downloadLogs(say) {
  if (dlBusy) return;
  dlBusy = true;
  if (dlBtn) {
    dlBtn.disabled = true;
    dlBtn.textContent = 'Preparing…';
  }
  try {
    let res;
    try {
      res = await fetch('/api/logs.tar.gz', { cache: 'no-store', credentials: 'same-origin' });
    } catch (err) {
      res = null;
    }
    if (!res || !res.ok) {
      const r = res ? await res.json().catch(() => ({ ok: false, error: 'network' })) : { ok: false, error: 'network' };
      if (r.error === 'pin-required') askPin();
      say(errorText(r.error, r.message), 'bad');
      return;
    }
    let blob;
    try {
      blob = await res.blob();
    } catch (err) {
      // Sent in chunks: a download that stops early fails here, so a broken file is never saved.
      say('The download broke off; try again.', 'bad');
      return;
    }
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: bundleFileName(res.headers.get('Content-Disposition')), hidden: true });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    say(`Saved ${a.download} (${fmtBytes(blob.size)}). Attach it when you ask for help.`, 'ok');
  } finally {
    dlBusy = false;
    if (dlBtn) {
      dlBtn.textContent = 'Download logs';
      dlBtn.disabled = !can(state, 'logs').ok;
    }
  }
}
async function logPoll() {
  clearTimeout(logTimer);
  logTimer = null;
  if (tab !== 'server' || document.hidden || $('tabs-view').hidden) return;
  // Sent with the last answer's ETag: a 304 (nothing new) keeps the lines as they are.
  let r = null;
  try {
    const res = await fetch('/api/log', { cache: 'no-store', credentials: 'same-origin',
      headers: logTag && logData && logData.ok ? { 'If-None-Match': logTag } : {} });
    if (res.status === 304) r = 'same';
    else {
      r = await res.json().catch(() => ({ ok: false, error: 'network' }));
      if (!res.ok && r.ok !== false) r = { ok: false, error: 'network' };
      logTag = r.ok ? res.headers.get('ETag') : null;
    }
  } catch (err) { r = null; }
  if (r === 'same') {
    drawLog(false);
  } else if (r && (r.ok || r.error !== 'network')) {
    logData = r;
    drawLog(logJump);
    if (r.ok) logJump = false;
  }
  if (tab === 'server' && !document.hidden) logTimer = setTimeout(logPoll, 5000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) logPoll(); else clearTimeout(logTimer); });

// -- Saves (each is a world folder in saves/worlds; ids and the API keep the word world)

function drawWorlds() {
  // An import is told in the import card, where the save's row was.
  const out = [state && state.job && state.job.kind === 'import' ? null : jobCard()];
  out.push(h('div', { class: 'row-head' }, h('h2', {}, 'Saves'),
    disabledBtn('New save', can(state, 'new'), newWorld)));
  const cards = worldCards(lists.worlds, state);
  if (!lists.worlds) out.push(h('p', { class: 'muted' }, 'Loading…'));
  else if (!cards.length) out.push(h('p', { class: 'muted' }, 'No saves yet. The server makes one at its first start.'));
  for (const c of cards) {
    out.push(h('div', { class: `card world${c.going ? ' going' : c.running ? ' running' : ''}` },
      h('div', { class: 'world-head' }, h('b', {}, c.name), c.name !== c.id ? h('code', {}, c.id) : null,
        c.badges.map((b) => h('span', { class: `badge ${b === 'RUNNING' ? 'ok' : ['LOADING', 'LOADS NEXT', 'CLOSING'].includes(b) ? 'warn' : ''}` }, b))),
      c.gameName ? h('p', { class: 'muted' }, `In-game name: ${c.gameName}`) : null,
      h('ul', { class: 'lines' }, c.lines.map((l) => h('li', {}, l))),
      h('div', { class: 'actions' },
        disabledBtn('Load', c.load, () => loadWorld(c)),
        disabledBtn('Rename', c.rename, () => renameWorld(c)),
        disabledBtn('Delete', c.delete, () => deleteWorld(c), { class: 'danger' }))));
  }
  out.push(drawImport());
  return out.filter(Boolean);
}

async function newWorld() {
  const v = await dialog({ title: 'New save', text: 'A new game: the server starts it, from the current game settings, '
    + 'when you load this save. Leave the name empty and the server picks a galaxy name, like cygnus-drift.', fields: [
    { name: 'id', label: 'Name (optional)', placeholder: 'cygnus-drift', pattern: '[a-z0-9][a-z0-9_\\-]{0,39}' }], ok: 'Make it' });
  if (!v) return;
  if (v.id && !validId(v.id)) return note(errorText('bad-request', ID_RULE), 'bad');
  const r = await run(() => post('/api/worlds/new', v.id ? { id: v.id } : {}));
  if (r && r.ok) note(`Made ${r.id || v.id}.`, 'ok');
}

// Asks for the load of save ID; with players on, "now" is asked again. Null when that was a no.
async function sendLoad(id, when, confirmNow) {
  const send = (force) => post('/api/worlds/load', { id, when, ...(force ? { force: true } : {}) });
  const r = await send(false);
  if (r.ok || r.error !== 'players-connected') return r;
  if (!(await dialog({ title: 'Players are connected', text: confirmNow(r.players || 0), ok: 'Load now' }))) return null;
  return send(true);
}

async function loadWorld(c) {
  const world = (lists.worlds && lists.worlds.worlds.find((x) => x.id === c.id)) || c;
  const d = loadDialog(world, state);
  const v = await dialog({ title: d.title, text: d.text, choice: { name: 'when', options: d.options }, ok: 'Load' });
  if (!v) return;
  const r = await sendLoad(c.id, v.when, d.confirmNow);
  if (r) run(async () => r);             // the line over the tabs says how far it is (drawGoing)
}

// The save on its way in (views.goingView), over the tabs and in view while the page scrolls. Once it runs, that is said too. The
// elements stay the same while their words change: a button keeps the focus and a click, and the steps are read out.
let goingEl = null, goingNow = null, goingTo = '', goingBegun = null, goingTitle = '';
function drawGoing() {
  if (!goingEl) {
    const say = h('p', { role: 'status' }, h('b', {}), ' ', h('span', {}));
    goingEl = { dot: h('span', { class: 'dot', 'aria-hidden': 'true' }), say, hint: h('p', { class: 'muted small' }), time: h('span', { class: 'going-time' }),
      now: h('button', { type: 'button', onclick: async () => {
        const id = goingNow && goingNow.to;
        const r = id && await sendLoad(id, 'now', loadDialog({ id }, state).confirmNow);
        if (r) run(async () => r);
      } }, 'Load now'),
      cancel: h('button', { type: 'button', onclick: () => run(() => post('/api/worlds/cancel', {}), 'Canceled.') }, 'Cancel') };
    $('going').append(goingEl.dot, h('div', { class: 'going-text' }, say, goingEl.hint), goingEl.time, goingEl.now, goingEl.cancel);
  }
  const s = state && state.status && state.status.state;
  let v = lost ? null : goingView(state, now());
  if (!lost) {
    if (!v && goingTo && s === 'server-running' && state.world && state.world.active === goingTo) note(`${goingTo} is loaded. Players can join.`, 'ok');
    const loads = !!v && v.phase === 'loads';
    if (!loads || v.to !== goingTo) { goingBegun = null; goingTitle = ''; }
    // After a roll back has been carried out the server only tells of a start: it is still the same roll back.
    if (loads && v.named) goingTitle = v.title;
    else if (loads && goingTitle) v = { ...v, title: goingTitle };
    goingTo = loads ? v.to : '';
    // Some steps begin a count of their own; the time here is that of the whole load.
    if (loads && v.begun !== null) goingBegun = goingBegun === null ? v.begun : Math.min(goingBegun, v.begun);
  }
  if (tab === 'server' && v && v.phase === 'loads' && s !== 'server-running') v = null;      // its card shows the steps there
  goingNow = v;
  $('going').hidden = !v;
  if (!v) return;
  const put = (el, text) => { if (el.textContent !== text) el.textContent = text; };
  goingEl.dot.className = `dot${v.phase === 'loads' ? ' on' : ''}`;
  put(goingEl.say.firstChild, v.title);
  put(goingEl.say.lastChild, v.text);
  put(goingEl.hint, v.hint);
  goingEl.hint.hidden = !v.hint;
  put(goingEl.time, v.phase === 'loads' && goingBegun !== null && now() >= goingBegun ? duration(now() - goingBegun) : '');
  for (const [name, action] of [['now', 'settings'], ['cancel', 'cancel']]) {
    const c = can(state, action), b = goingEl[name];
    b.hidden = !v.actions.includes(name);
    if (b.disabled !== !c.ok) b.disabled = !c.ok;
    if (c.ok) b.removeAttribute('title'); else b.title = c.why;
  }
}

async function renameWorld(c) {
  const v = await dialog({ title: `Rename ${c.id}`, text: 'Only the display name changes; the id stays.',
    fields: [{ name: 'name', label: 'Display name', value: c.name, maxlength: 80, required: true }], ok: 'Rename' });
  if (v) run(() => post('/api/worlds/rename', { id: c.id, name: v.name }), 'Renamed.');
}

async function deleteWorld(c) {
  const v = await dialog({ title: `Delete ${c.name}`, text: deleteText(c.id, lists.worlds && lists.worlds.trash_days),
    fields: [{ name: 'confirm', label: 'Save id', required: true }], ok: 'Delete', danger: true });
  if (v) run(() => post('/api/worlds/delete', { id: c.id, confirm: v.confirm }), `${c.id} moved to the trash.`);
}

// The import folder is read again: when the Saves tab opens and when something changed (refreshLists), when an import
// ends, and every 10 s while a save in it is still settling (dsp-backup waits until its files are a minute old).
// REVEAL: bring the first row into view, as it may be drawn above what is on the screen.
let settling = null;
function settle() {
  clearTimeout(settling);
  if (importRows(lists.scan).some((r) => r.status === 'copying')) {
    settling = setTimeout(() => { if (tab !== 'saves') return; if (document.hidden) settle(); else checkImport(); }, 10000);
  }
}
async function checkImport(reveal) {
  const r = await getJSON('/api/import').catch(() => null);
  if (r && r.ok) lists.scan = r;
  else if (reveal || !lists.scan) lists.scan = { sets: [], error: r && r.message };
  lastTabsKey = '';
  drawTab();
  settle();
  const row = reveal && tab === 'saves' ? $('tab-saves').querySelector('.import-row') : null;
  if (row) row.scrollIntoView({ block: 'nearest' });
}

// What was typed for a save that waits for its import, by source and name: { id, tick, error }. A redraw keeps it.
// ERROR: what is wrong with the name, or why the import did not start; '' hides what the last import said.
const importDrafts = {};
let importing = null;      // the id of the import that runs
let followed = false;      // it was started here, and the tab was not left since
// Once it is over the import folder is read again: the save has left it, or is still there when the import failed.
function importEnded() {
  const job = state && state.job;
  if (job && job.kind === 'import' && job.running) importing = job.id;
  // An answer asked for before the import started still has an older job, or none.
  if (importing === null || !job || job.id < importing || (job.id === importing && job.running)) return;
  if (job.id === importing && jobView(job).tone !== 'bad') {
    delete importDrafts[`${job.source}/${job.label}`];
    lists.scan = importStarted([], lists.scan, job.label, job.source).scan;
  }
  importing = null;
  if (tab === 'saves') checkImport();
}

// The import that runs and how it ended, above the rows: one element kept across redraws, so its text is read out.
let nowEl = null;
const importPlace = () => (nowEl && !nowEl.hidden ? nowEl : $('tab-saves').querySelector('.import-row.failed'));
function importNowEl() {
  if (!nowEl) {
    nowEl = h('div', { id: 'import-now', tabindex: '-1' }, h('span', { class: 'dot', 'aria-hidden': 'true' }),
      h('div', { class: 'now-text' }, h('p', { role: 'status' }), h('p', { class: 'muted small' }, 'A large save takes a few minutes. You can leave this page.')),
      h('button', { type: 'button', onclick: () => run(() => post('/api/job/dismiss', { id: state.job && state.job.id })) }, 'Dismiss'));
  }
  const n = importNow(state && state.job, lists.scan, state);
  const [, words, btn] = nowEl.children;
  nowEl.hidden = !n;
  nowEl.className = `import-now ${n ? n.tone : ''}`;
  words.firstChild.textContent = n ? n.text : '';
  words.lastChild.hidden = !n || n.tone !== 'busy';
  btn.hidden = !n || n.id === null;
  return nowEl;
}

function drawImport() {
  const s = lists.scan;
  const rows = s ? importRows(s, state && state.job) : [];
  return h('div', { class: 'card import' }, h('h2', {}, 'Import a save from your PC'),
    dropZone(),
    importNowEl(),
    rows.map(importRow),
    finder.os === 'phone' ? null : finderBox(),
    uploadList(),
    h('h3', {}, 'Where are my saves?'),
    finder.os === 'phone' ? h('p', { class: 'muted' }, 'On the PC you play on. Open this page there to see the path.') : finder.help,
    h('p', { class: 'muted' }, 'Or copy the files into saves/import inside your Appdata folder, for example ',
      h('code', {}, '\\\\TOWER\\appdata\\dsp-nebula\\saves\\import'), ', then check the import folder.'),
    h('div', { class: 'actions' }, h('button', { type: 'button', onclick: () => checkImport(true) }, 'Check import folder'),
      s && !rows.length ? h('span', { class: 'muted' }, s.error || 'Nothing to import.') : null));
}

// -- uploads: files dropped or picked go to saves/import one at a time (POST /api/upload), then the import list
// (right under the drop area) takes them from there. The list of uploads is one element kept across redraws.
let uploads = [];          // [{ name, size, sent, state: waiting|sending|done|failed|cancelled, error, xhr }]
let uploadEl = null, uploadsBusy = false;

// -- the save finder: the user chooses (or drops) the PC's save folder, the page lists its saves, the ticked ones go to
// pickFiles below. The browser hands over the file list only; the page reads each save's first bytes and its picture.
// The box (status and list) and the help with the folder's path are elements kept across redraws, so the list and its
// ticks stay. The button that opens the folder window is in the drop area.
const FINDER_FIRST = 12, WALK_MAX = 20000, WALK_DEPTH = 8;
const SAVE_FILE = /\.(dsv|server|moddsv)$|\.dsv\./;
const finder = { os: guessOs(navigator.userAgent), el: null, help: null, input: null, turn: 0, files: [], found: null, heads: new Map(), shots: new Map(),
  picked: new Set(), all: false, busy: false, sending: false, info: {} };

function finderReset() {
  finder.turn += 1;
  for (const url of finder.shots.values()) URL.revokeObjectURL(url);
  Object.assign(finder, { files: [], found: null, heads: new Map(), shots: new Map(), picked: new Set(), all: false,
    busy: false, info: {} });
}

function finderBox() {
  if (!finder.el) {
    // The status line is one element whose text changes, so screen readers hear each change once.
    finder.help = h('div', { class: 'finder-help' });
    finder.status = h('p', { class: 'muted', role: 'status', tabindex: '-1' });
    finder.list = h('div', {});
    finder.el = h('div', { class: 'finder' }, finder.status, finder.list);
  }
  drawFinder();
  return finder.el;
}

function drawFinder() {
  if (!finder.el) return;
  const act = document.activeElement;
  const part = [finder.el, finder.help].find((x) => x.contains(act));
  const had = part && act !== finder.status ? focusSig(part, act) : null;
  const where = SAVE_FOLDERS[finder.os];
  const path = h('code', { id: 'save-path' }, where.path);
  finder.help.replaceChildren(
    h('ol', { class: 'finder-steps' },
      h('li', {}, 'Copy the path of the save folder on ',
        h('span', { class: 'os-pick', role: 'group', 'aria-label': 'Your PC' }, Object.entries(SAVE_FOLDERS).map(([os, x]) =>
          h('button', { type: 'button', 'aria-pressed': String(os === finder.os),
            onclick: () => { finder.os = os; drawFinder(); } }, x.label))),
        h('div', { class: 'path-row' }, path, h('button', { type: 'button', onclick: () => copyText(where.path, path) }, 'Copy path')),
        h('p', { class: 'muted small' }, where.hint)),
      h('li', {}, 'Press Choose save folder above and paste the path in the window that opens',
        finder.os === 'linux' ? ' (press Ctrl+L first if there is no place to paste)' : '', ', or drop the folder in the box.',
        h('p', { class: 'muted small' }, 'Your browser may ask to upload every file in it. Nothing is sent until you tick a save and press Upload.'))));
  const text = finderStatus(finder);
  if (finder.status.textContent !== text) finder.status.textContent = text;
  const list = finderList();
  finder.list.replaceChildren(...(list ? [list] : []));
  // The focus stays where it was, or goes to the status line when that button is gone.
  if (had && !refocus(part, had)) finder.status.focus({ preventScroll: true });
}

// The folder window's input: one element, so it is still there when the window closes after a redraw.
function folderInput() {
  if (!finder.input) {
    finder.input = h('input', { type: 'file', webkitdirectory: true, multiple: true, class: 'sr-only', tabindex: '-1', 'aria-hidden': 'true',
      id: 'folder-input', onchange: (ev) => {
        // Nothing chosen (the browser's own question was answered with Cancel): what is on the page stays. The size and
        // date of a file are slow to read in Chromium, so only a save's files are looked at.
        const all = [...ev.target.files];
        ev.target.value = '';
        if (!all.length) return;
        openFolder(all.filter((f) => SAVE_FILE.test(f.name)).map((f) => ({ file: f, path: f.webkitRelativePath || f.name })), { count: all.length });
      } });
  }
  return finder.input;
}

function finderList() {
  const found = finder.found;
  if (finder.busy || !found || !found.saves.length) return null;
  const c = can(state, 'upload');
  const go = h('button', { type: 'button', class: 'primary', onclick: uploadPicked });
  const count = () => {
    const picked = found.saves.filter((s) => finder.picked.has(s.stem));
    go.textContent = picked.length ? `Upload ${picked.length} ${picked.length === 1 ? 'save' : 'saves'} (${fmtBytes(picked.reduce((n, s) => n + s.size, 0))})`
      : 'Upload selected';
    go.disabled = !picked.length || !c.ok || finder.sending;
    go.title = c.ok ? '' : c.why;
  };
  const game = (state && state.versions && state.versions.game) || '';
  const shown = finder.all ? found.saves : found.saves.slice(0, FINDER_FIRST);
  let newest = true;       // the first one that can be brought over
  const rows = shown.map((s) => {
    const r = finderRow(s, finder.heads.get(s.stem), game, finder.files);
    if (r.blocked) finder.picked.delete(s.stem);
    const tick = h('input', { type: 'checkbox', id: `found-${s.dsv}`, checked: finder.picked.has(s.stem), disabled: !!r.blocked,
      onchange: (ev) => { if (ev.target.checked) finder.picked.add(s.stem); else finder.picked.delete(s.stem); count(); } });
    const url = finder.shots.get(s.stem);
    const first = newest && !r.blocked;
    if (first) newest = false;
    return h('li', {}, h('label', { class: `found${r.blocked ? ' off' : ''}` }, tick,
      url ? h('img', { src: url, alt: '', width: 96, height: 54 }) : h('span', { class: 'no-shot', 'aria-hidden': 'true' }),
      h('span', { class: 'found-text' },
        h('span', {}, h('b', {}, r.title), first ? h('span', { class: 'badge ok' }, 'newest') : null),
        h('span', { class: 'muted small' }, [s.mtime ? new Date(s.mtime).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '',
          ...r.facts, r.file].filter(Boolean).join(' · ')),
        r.blocked ? h('span', { class: 'bad-text small' }, r.blocked) : null)));
  });
  count();
  const n = found.saves.length;
  return h('div', {},
    h('ul', { class: 'found-list' }, rows),
    h('div', { class: 'actions' }, go,
      shown.length < n ? h('button', { type: 'button', onclick: () => { finder.all = true; drawFinder(); } }, `Show all ${n}`) : null,
      h('button', { type: 'button', onclick: () => { finderReset(); drawFinder(); } }, 'Close the list')));
}

// ITEMS: [{ file, path }]; INFO: { count: files in the folder, cut: not all of it was read, unreadable }. Lists the saves, then reads each one's header and picture (64 bytes and the picture only).
async function openFolder(items, info) {
  finderReset();
  const turn = finder.turn;
  finder.files = items.map((x) => ({ file: x.file, path: x.path, size: x.file.size, mtime: x.file.lastModified }));
  finder.found = folderSaves(finder.files);
  finder.info = info;
  finder.busy = true;
  drawFinder();
  for (const [i, s] of finder.found.saves.entries()) {
    const file = finder.files[s.dsv].file;
    let head = null, shot = null;
    try {
      head = readSaveHeader(new Uint8Array(await file.slice(0, HEADER_BYTES).arrayBuffer()), file.size);
      if (head && head.shot) {
        const png = new Uint8Array(await file.slice(head.shot.start, head.shot.end).arrayBuffer());
        if (pngOk(png)) shot = new Blob([png], { type: 'image/png' });
      }
    } catch (err) { s.error = s.error || 'could not be read'; }
    if (turn !== finder.turn) return;     // another folder was chosen meanwhile
    finder.heads.set(s.stem, head);
    if (shot) finder.shots.set(s.stem, URL.createObjectURL(shot));
    if (i + 1 === FINDER_FIRST) { finder.busy = false; drawFinder(); }
  }
  finder.busy = false;
  drawFinder();
}

// Every file in the dropped folders (webkitGetAsEntry), up to WALK_MAX of them and WALK_DEPTH folders deep.
async function walkFolders(entries) {
  const items = [];
  let seen = 0, unreadable = false;
  const failed = () => { unreadable = true; };
  const walk = async (dir, depth) => {
    const reader = dir.createReader();
    for (;;) {
      const batch = await new Promise((ok, no) => reader.readEntries(ok, no));
      if (!batch.length) return;
      for (const x of batch) {
        if (seen >= WALK_MAX) return;
        seen += 1;
        if (x.isDirectory) { if (depth < WALK_DEPTH) await walk(x, depth + 1).catch(failed); continue; }
        if (!SAVE_FILE.test(x.name)) continue;
        const file = await new Promise((ok) => x.file(ok, () => ok(null)));
        if (file) items.push({ file, path: x.fullPath.replace(/^\//, '') });
        else failed();
      }
    }
  };
  for (const x of entries) await walk(x, 1).catch(failed);
  return { items, info: { count: seen, cut: seen >= WALK_MAX, unreadable } };
}

async function dropped(data) {
  // Both are read now: the browser empties them once this handler gives way.
  const entries = [...(data.items || [])].map((x) => (x.webkitGetAsEntry ? x.webkitGetAsEntry() : null)).filter(Boolean);
  const files = [...(data.files || [])];
  const dirs = entries.filter((x) => x.isDirectory);
  if (!dirs.length) return pickFiles(files);
  const loose = await Promise.all(entries.filter((x) => x.isFile).map((x) => new Promise((ok) => x.file(ok, () => ok(null)))));
  const c = can(state, 'upload');
  if (!c.ok) return note(c.why, 'bad');
  if (finder.os === 'phone') finder.os = 'windows';
  finderReset();
  finder.busy = true;
  const turn = finder.turn;
  drawFinder();
  pickFiles(loose.filter(Boolean));       // files dropped next to a folder go as files dropped alone do
  const { items, info } = await walkFolders(dirs);
  if (turn === finder.turn) openFolder(items, info);
}

async function uploadPicked() {
  const picked = finder.found.saves.filter((s) => finder.picked.has(s.stem));
  const files = picked.flatMap((s) => s.files.map((i) => finder.files[i].file));
  finder.sending = true;
  drawFinder();
  try {
    // A save that was refused (no room, changed) keeps its tick.
    const queued = await pickFiles(files);
    for (const stem of queued || []) finder.picked.delete(stem);
  } finally {
    finder.sending = false;
    drawFinder();
  }
}

function dropZone() {
  const c = can(state, 'upload');
  // No accept filter: it would hide the NAME.dsv.<mod> files (the page checks every name anyway).
  const input = h('input', { type: 'file', multiple: true, class: 'sr-only', tabindex: '-1', 'aria-hidden': 'true',
    id: 'upload-input', disabled: !c.ok, onchange: (ev) => { pickFiles(ev.target.files); ev.target.value = ''; } });
  const phone = finder.os === 'phone';
  const tile = (ext, title, text) => h('div', { class: 'tile' }, h('span', { class: 'ext' }, ext), h('b', {}, title), h('span', {}, text));
  const zone = h('div', { class: `drop${c.ok ? '' : ' off'}`, title: c.ok ? null : c.why },
    h('p', { class: 'drop-title' }, phone ? 'Choose a save' : 'Drop a save here'),
    h('div', { class: 'tiles' },
      tile('.dsv', 'The game', 'Required. Galaxy, factories, research, Dyson spheres.'),
      tile('.server', 'The players', 'From multiplayer saves. Mechas, inventory, positions. Without it, only your own mecha can come along.')),
    h('p', { class: 'muted small' }, 'Mod files (.moddsv, .dsv.<mod>) go along too. '
      + `${phone ? '' : 'You can also drop the whole save folder. '}Unpack .zip files first.`),
    h('div', { class: 'actions' },
      phone ? null : h('button', { type: 'button', class: 'primary', id: 'folder-pick', disabled: !c.ok, onclick: () => folderInput().click() }, 'Choose save folder'),
      h('button', { type: 'button', class: phone ? 'primary' : null, id: 'upload-pick', disabled: !c.ok, onclick: () => input.click() }, 'Choose files')),
    h('p', { class: 'muted small' }, c.ok ? 'The server can keep running. Large saves take a while: keep this page open until they are in.' : c.why),
    input, phone ? null : folderInput());
  if (c.ok) {
    zone.addEventListener('dragover', (ev) => { ev.preventDefault(); ev.dataTransfer.dropEffect = 'copy'; zone.classList.add('over'); });
    // Also fired when the pointer moves onto a tile or a button inside: only leaving the area counts.
    zone.addEventListener('dragleave', (ev) => { if (!zone.contains(ev.relatedTarget)) zone.classList.remove('over'); });
    zone.addEventListener('drop', (ev) => { ev.preventDefault(); zone.classList.remove('over'); dropped(ev.dataTransfer); });
  }
  return zone;
}
// A file dropped next to the zone would make the browser leave the page to show it.
for (const ev of ['dragover', 'drop']) window.addEventListener(ev, (e) => { if (!e.defaultPrevented) e.preventDefault(); });

function uploadList() {
  if (!uploadEl) uploadEl = h('div', { class: 'uploads', 'aria-live': 'polite' });
  drawUploads();
  return uploadEl;
}

function drawUploads() {
  if (!uploadEl) return;
  const rows = uploads.map((u) => {
    const pct = u.size ? Math.min(100, Math.floor((u.sent / u.size) * 100)) : 0;
    const bar = h('span', {});
    bar.style.width = `${u.state === 'done' ? 100 : pct}%`;
    const what = { waiting: 'waiting', sending: `${pct}% of ${fmtBytes(u.size)}`, done: `in the import folder (${fmtBytes(u.size)})`,
      failed: u.error, cancelled: 'canceled' }[u.state];
    return h('div', { class: `upload ${u.state}` },
      h('div', { class: 'upload-head' }, h('code', {}, u.name), h('span', { class: u.state === 'failed' ? 'bad-text' : 'muted' }, what),
        ['waiting', 'sending'].includes(u.state) ? h('button', { type: 'button', onclick: () => cancelUpload(u) }, 'Cancel') : null),
      u.state === 'sending' || u.state === 'done' ? h('div', { class: 't-bar', 'aria-hidden': 'true' }, bar) : null);
  });
  const finished = uploads.length && uploads.every((u) => !['waiting', 'sending'].includes(u.state));
  uploadEl.replaceChildren(...rows, finished ? h('div', { class: 'actions' },
    h('button', { type: 'button', onclick: () => { uploads = []; drawUploads(); } }, 'Clear this list')) : '');
}

// Returns the names (without .dsv) of the saves that were queued.
async function pickFiles(fileList) {
  const files = [...(fileList || [])];
  if (!files.length) return;
  const c = can(state, 'upload');
  if (!c.ok) return note(c.why, 'bad');
  const inImport = (((lists.scan && lists.scan.sets) || []).filter((x) => x.source === 'import')
    .flatMap((x) => x.files || [`${x.name}.dsv`]));
  const free = state && state.disk && state.disk.saves ? state.disk.saves.free : undefined;
  const plan = uploadPlan(files.map((f) => ({ name: f.name, size: f.size })), inImport, free);
  // A .dsv must start like a save and be whole (the game may have written it again since it was chosen; Firefox then
  // still sends the old length): looked at here first, so a wrong file is not sent at all.
  for (const it of plan.send.filter((x) => x.dsv)) {
    try {
      const head = readSaveHeader(new Uint8Array(await files[it.i].slice(0, HEADER_BYTES).arrayBuffer()), files[it.i].size);
      if (!head) it.error = 'not a Dyson Sphere Program save';
      else if (!head.complete) it.error = 'cut short, or changed since you chose it: choose it again';
    } catch (err) { it.error = 'could not be read; if the game changed it since you chose it, choose it again'; }
  }
  // The files next to a refused .dsv stay here too.
  const refused = new Set(plan.send.filter((x) => x.dsv && x.error).map((x) => x.stem));
  for (const it of plan.send.filter((x) => !x.error && refused.has(x.stem))) it.error = `not sent: ${it.stem}.dsv was refused`;
  for (const it of plan.items.filter((x) => x.error)) {
    uploads.push({ name: it.name, size: it.size, sent: 0, state: 'failed', error: it.error });
  }
  for (const it of plan.send.filter((x) => !x.error)) {
    uploads.push({ name: it.name, size: it.size, sent: 0, state: 'waiting', error: '', file: files[it.i], stem: it.stem, dsv: it.dsv });
  }
  drawUploads();
  runUploads();
  return plan.send.filter((x) => x.dsv && !x.error).map((x) => x.stem);
}

async function runUploads() {
  if (uploadsBusy) return;
  uploadsBusy = true;
  let any = false;
  try {
    for (let u = uploads.find((x) => x.state === 'waiting'); u; u = uploads.find((x) => x.state === 'waiting')) {
      await sendUpload(u);
      if (u.state === 'done') any = true;
    }
  } finally {
    uploadsBusy = false;
  }
  if (any) await checkImport(true);
  const left = uploadLeftovers(uploads);
  if (left) note(left, 'bad');
  else if (any) {
    note(importRows(lists.scan).some((r) => r.ask) ? 'Uploaded, not imported yet. Choose a name for it, then press Import.'
      : 'Uploaded, not imported yet. The page checks that it is complete; then choose a name and press Import.', 'ok');
  }
}

function sendUpload(u) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    u.xhr = xhr;
    u.state = 'sending';
    drawUploads();
    const mtime = u.file && u.file.lastModified ? `&mtime=${Math.floor(u.file.lastModified)}` : '';
    xhr.open('POST', `/api/upload?name=${encodeURIComponent(u.name)}${mtime}`);
    xhr.setRequestHeader('X-DSP-Request', '1');
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    let drawn = 0;
    xhr.upload.onprogress = (ev) => {
      u.sent = ev.loaded;
      if (Date.now() - drawn > 250) { drawn = Date.now(); drawUploads(); }
    };
    const end = (st, error) => {
      u.state = st; u.error = error || ''; u.xhr = null; u.file = st === 'done' ? null : u.file;
      drawUploads();
      resolve();
    };
    xhr.onload = () => {
      let r = null;
      try { r = JSON.parse(xhr.responseText); } catch (err) { r = null; }
      if (xhr.status === 200 && r && r.ok) return end('done');
      if (r && r.error === 'pin-required') askPin();
      end('failed', errorText(r && r.error, r && r.message) || `failed (${xhr.status})`);
    };
    xhr.onerror = async () => {
      // The answer may be lost when the server refused while the file was still on its way: the state says why.
      const s = await getJSON('/api/state').catch(() => null);
      const a = (s && s.auth) || {};
      if (a.pin_set && !a.authed) { end('failed', 'the PIN is needed: enter it, then drop the file again'); askPin(); return; }
      if (s && s.auth && !a.writable) { end('failed', READONLY[a.why_readonly] || 'read-only'); return; }
      end('failed', 'the connection broke off; the container log says why');
    };
    xhr.onabort = () => end('cancelled');
    xhr.send(u.file);
  });
}

function cancelUpload(u) {
  if (u.state === 'waiting') { u.state = 'cancelled'; drawUploads(); }
  else if (u.xhr) u.xhr.abort();
}

// One save in the import folder. One that waits for the person at the page stands out in amber (r.ask).
function importRow(r) {
  const key = `${r.source}/${r.name}`;
  const d = importDrafts[key] || {};
  const at = encodeURIComponent(key);        // for ids: a save's name may hold spaces
  const idIn = h('input', { id: `import-id-${at}`, value: d.id !== undefined ? d.id : r.suggestedId, pattern: '[a-z0-9][a-z0-9_\\-]{0,39}',
    size: 24, maxlength: 40, autocomplete: 'off', spellcheck: 'false', 'aria-describedby': `import-hint-${at} import-error-${at}` });
  const tick = r.needsConfirm ? h('input', { type: 'checkbox', id: `mm-${at}`, checked: d.tick }) : null;
  const err = h('p', { class: 'row-error', id: `import-error-${at}`, role: 'alert' });
  // What went wrong stands next to the name, until something else is typed.
  const say = (text) => {
    err.textContent = text;
    err.hidden = !text;
    idIn.setAttribute('aria-invalid', String(!!text));
  };
  const keep = (error) => {
    importDrafts[key] = { id: idIn.value, tick: !!(tick && tick.checked), error };
    say(error);
  };
  const refuse = (text) => { keep(text); idIn.focus(); };
  say(d.error !== undefined ? d.error : r.error);
  idIn.addEventListener('input', () => keep(''));
  if (tick) tick.addEventListener('change', () => keep(''));
  const go = async (load) => {
    if (!validId(idIn.value)) return refuse(ID_RULE);
    let when = 'no', force = false;
    if (load) {
      const d = loadDialog({ id: idIn.value }, state);
      const v = await dialog({ title: `Import and load ${idIn.value}`, text: d.text, choice: { name: 'when', options: d.options }, ok: 'Import and load' });
      if (!v) return;
      when = v.when;
      // "Now" with players on: asked again, as for Load (the server would import it and then not load it).
      const n = playerCount(state) || 0;
      if (when === 'now' && n > 0) {
        if (!(await dialog({ title: 'Players are connected', text: loadDialog({ id: idIn.value }, state).confirmNow(n), ok: 'Import and load now' }))) return;
        force = true;
      }
    }
    const a = await post('/api/import', { name: r.name, source: r.source, id: idIn.value, load: when,
      ...(tick && tick.checked ? { allow_server_mismatch: true } : {}), ...(force ? { force: true } : {}) });
    if (!a.ok) return refuse(errorText(a.error, a.message));
    note('');
    // The row makes way for the line that says it is being imported; a redraw of an import that failed says why.
    importDrafts[key] = { id: idIn.value, tick: !!(tick && tick.checked) };
    const left = importStarted(uploads, lists.scan, r.name, r.source);
    uploads = left.uploads;
    lists.scan = left.scan;
    importing = a.job.id;
    followed = true;
    state.job = a.job;
    lastTabsKey = '';
    drawTab();
    nowEl.scrollIntoView({ block: 'nearest' });
    nowEl.focus({ preventScroll: true });
    readAgain();
    poll();
  };
  const c = can(state, 'import');
  return h('div', { class: `import-row ${r.tone}${r.ask ? ' ask' : ''}${r.error ? ' failed' : ''}` },
    h('div', {}, h('b', {}, r.title), ' ', h('code', {}, r.name), ' ', h('span', { class: `badge ${r.tone}` }, r.statusText)),
    r.ask ? h('p', { class: 'ask-line' }, r.ask) : null,
    r.hint ? h('p', { class: 'hint-line' }, r.hint) : null,
    h('p', { class: 'muted' }, [`From ${r.from}`, ...r.facts].join(' · ')),
    r.refused.length ? h('ul', { class: 'bad-list' }, r.refused.map((x) => h('li', {}, x))) : null,
    r.warnings.length ? h('ul', { class: 'warn-list' }, r.warnings.map((x) => h('li', {}, x))) : null,
    r.canImport ? [
      tick ? h('label', { class: 'tick', for: tick.id }, tick, ' Import anyway (the .server file does not match)') : null,
      h('div', { class: 'name-row' }, h('label', { for: idIn.id }, 'Save name'), idIn,
        h('span', { class: 'small', id: `import-hint-${at}` }, 'Lowercase letters, digits, - and _.')),
      err,
      h('div', { class: 'actions' }, disabledBtn('Import', c, () => go(false), { class: 'go' }),
        disabledBtn('Import and load', c, () => go(true), { class: 'go2' })),
    ] : r.error ? err : null);
}

// -- Backups

let backupFilter = '';
// 12- or 24-hour clock for every time on the page: this browser's own way, until the user picks one (kept in this browser).
let h12 = false;
try { h12 = !!new Intl.DateTimeFormat(undefined, { hour: 'numeric' }).resolvedOptions().hour12; } catch (err) { /* 24 h */ }
try { const v = localStorage.getItem('dsp-clock'); if (v) h12 = v === '12'; } catch (err) { /* no storage */ }
setClock(h12);
function drawBackups() {
  const g = backupGroups(lists.backups, lists.worlds, backupFilter, now(), h12);
  // Without the focus the tab is redrawn at once (drawTab waits for a field that has it); the new list then gets it.
  const sel = h('select', { id: 'backup-filter', 'aria-label': 'Save', onchange: (ev) => {
    backupFilter = ev.target.value;
    lastTabsKey = '';
    ev.target.blur();
    drawTab();
    $('backup-filter').focus({ preventScroll: true });
  } },
    g.options.map((o) => h('option', { value: o.id, selected: o.id === g.filter ? true : null }, o.label)));
  const clock = h('span', { class: 'seg', role: 'group', 'aria-label': 'Clock' }, [[true, '12 h'], [false, '24 h']].map(([v, text]) =>
    h('button', { type: 'button', 'aria-pressed': String(v === h12), onclick: () => {
      h12 = v;
      setClock(v);
      try { localStorage.setItem('dsp-clock', v ? '12' : '24'); } catch (err) { /* no storage */ }
      lastTabsKey = '';
      drawTab();
    } }, text)));
  const out = [jobCard(), backupSettings(g), h('div', { class: 'row-head' }, h('h2', {}, 'Backups'), clock, sel,
    disabledBtn('Back up save now', can(state, 'backup'), backUpNow))];
  if (!lists.backups) out.push(h('p', { class: 'muted' }, 'Loading…'));
  else if (!g.rows.length) out.push(h('p', { class: 'muted' }, 'No backups of this save yet.'));
  if (g.rows.length) {
    const mine = lists.worlds && lists.worlds.active === g.filter;
    out.push(h('dl', { class: 'ways' }, backupWays(mine, lists.backups && lists.backups.keep, g.filter === 'all').map(([name, what]) => h('div', {}, h('dt', {}, name), h('dd', {}, what)))));
  }
  // Newest first, one low row each: when and how long ago, what is in it, and the buttons at the side.
  const table = h('ul', { class: 'backups' });
  for (const b of g.rows) {
    const name = b.worldName || b.world;
    const which = `${name ? `${name}, ` : ''}${b.when}`;
    table.append(h('li', { class: 'backup' },
      h('div', { class: 'b-when' }, h('b', {}, b.when), h('span', { class: 'b-ago', 'data-at': b.at }, fmtAgo(b.at, now()))),
      h('div', { class: 'b-what' },
        h('span', {}, b.reason.charAt(0).toUpperCase() + b.reason.slice(1), g.filter === 'all' && name ? ` · ${name}` : '', b.legacy ? h('span', { class: 'badge' }, 'from 1.0') : null),
        h('span', { class: 'muted' }, b.details)),
      h('div', { class: 'b-do' },
        b.world && !b.gone ? disabledBtn(ROLL_BACK, can(state, 'restore'), () => rollBack(b), { 'aria-label': `${ROLL_BACK}: ${which}` }) : null,
        disabledBtn(NEW_FROM, can(state, 'restore'), () => restoreNew(b), { 'aria-label': `${NEW_FROM}: ${which}` }),
        disabledBtn(CHECK, can(state, 'verify'), () => checkBackup(b),
          { title: 'Finds out if this backup is still good. Nothing is changed.', 'aria-label': `${CHECK}: ${which}` }))));
  }
  if (g.rows.length) out.push(table);
  if (g.keep !== undefined && g.keep !== null) out.push(h('p', { class: 'muted small' }, `The newest ${g.keep} of each save are kept, plus the newest one made before an update.`));
  return out.filter(Boolean);
}

// The backup settings, above the list on the Backups tab, two in a row. G: the list's view (backupGroups), for the size estimate of
// the save it shows. What is typed is kept across redraws (drafts), as on the Settings tab.
function backupSettings(g) {
  const v = settingsView(lists.settings);
  if (!v) return h('section', { class: 'card' }, h('h2', {}, 'Backup settings'), h('p', { class: 'muted' }, 'Loading…'));
  const c = can(state, 'settings');
  const gets = {};
  const size = h('p', { class: 'muted', id: 'keep-size' });
  const rows = Object.fromEntries(v.backups.map((r) => {
    const inp = settingInput(r, c);
    gets[r.key] = inp.get;
    return [r.key, settingEl(r, c, inp, r.key === 'backup_keep' ? size : null)];
  }));
  const id = g.filter === 'all' ? lists.worlds && lists.worlds.active : g.filter;
  const known = ((lists.worlds && lists.worlds.worlds) || []).find((x) => x.id === id);
  const keepRow = v.backups.find((r) => r.key === 'backup_keep');
  const disk = (state && state.disk && state.disk.backups) || {};
  const estimate = () => {
    const keep = String(gets.backup_keep()).trim();
    const e = keepEstimate({ list: lists.backups && lists.backups.backups, world: g.filter, active: lists.worlds && lists.worlds.active,
      name: (known && known.name) || id, keep: /^\d+$/.test(keep) && Number(keep) <= (keepRow.max || 1000) ? Number(keep) : NaN, extras: gets.backup_activity() && Number(gets.backup_every()) > 0,
      compressed: Number(gets.backup_compression()) > 0,
      free: disk.free, reserve: disk.reserve });
    size.textContent = lists.backups ? e.text : '';
    size.className = e.low ? 'warn-text' : 'muted';
  };
  estimate();
  const save = () => {
    const ch = serverSettingsChange({ rows: v.backups }, Object.fromEntries(Object.entries(gets).map(([k, get]) => [k, get()])));
    if (ch.error !== undefined) return note(ch.error || 'Nothing changed.', ch.error ? 'bad' : '');
    sendTyped('/api/settings', { set: ch.set }, Object.keys(gets), 'Saved. Backup settings apply within 15 seconds.');
  };
  const place = backupsPlace(state && state.disk), old = oldBackups(state, lists.backups && lists.backups.keep);
  return h('section', { class: 'card', oninput: estimate }, h('h2', {}, 'Backup settings'),
    place.advice ? h('div', { class: 'banner warn' }, h('b', {}, `Backups take ${fmtBytes(disk.used)}`), h('span', {}, place.advice), h('ol', { class: 'steps' }, place.steps.map((x) => h('li', {}, x)))) : null,
    place.line ? h('p', { class: 'muted small', id: 'backups-place' }, place.line) : null,
    old && old.text ? h('div', { class: 'banner', id: 'backups-old' }, h('span', {}, old.text), disabledBtn('Move them here', can(state, 'move'), () => moveBackups(old))) : null,
    old && old.stay ? h('p', { class: 'muted small', id: 'backups-stay' }, old.stay) : null,
    fixedLine(v.backups),
    h('div', { class: 'pair' }, rows.backups_on, rows.backup_activity, rows.backup_every, rows.backup_keep, rows.backup_compression, rows.backup_threads),
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary', disabled: !c.ok || v.backups.every((r) => r.fixed), onclick: save }, 'Save backup settings')));
}

async function moveBackups(old) {
  if (await dialog({ title: old.title, text: old.lines, ok: 'Move them here' })) run(() => post('/api/backups/move', {}), 'Move started.');
}

async function restoreNew(b) {
  const v = await dialog({ title: 'Make a new save from this backup', text: `The backup from ${b.when} is added to the Saves tab as a save of its own. `
    + 'The save you play now stays as it is, and you can switch between the two there. Leave the name empty and the server picks one.', fields: [
    { name: 'id', label: 'Save name (lowercase letters, digits, - and _)', placeholder: b.world ? `${b.world.slice(0, 18)}-restored-...` : '',
      pattern: '[a-z0-9][a-z0-9_\\-]{0,39}', maxlength: 40 }], ok: 'Make the save' });
  if (!v) return;
  run(() => post('/api/backups/restore', { backup: b.ref, mode: 'new', ...(v.id ? { id: v.id } : {}) }), 'Making the save...');
}

async function rollBack(b) {
  const running = b.running;
  const name = b.worldName || b.world;
  const v = await dialog({ title: `Roll back ${name}?`, text: rollBackText(b, state, lists.backups && lists.backups.keep),
    choice: running ? { name: 'when', options: loadDialog({ id: b.world }, state).options } : null,
    ok: 'Roll back', danger: true });
  if (!v) return;
  const send = (force) => post('/api/backups/restore', { backup: b.ref, mode: 'over',
    ...(running ? { when: v.when } : {}), ...(force ? { force: true } : {}) });
  // "Now" with players on: asked again, as for Load (the server refuses it otherwise).
  let force = false;
  const n = playerCount(state) || 0;
  if (running && v.when === 'now' && n > 0) {
    const d = loadDialog({ id: b.world }, state);
    if (!(await dialog({ title: 'Players are connected', text: d.confirmNow(n), ok: 'Roll back now', danger: true }))) return;
    force = true;
  }
  run(() => send(force), 'Roll back started.');
}

// -- Settings

function drawSettings() {
  const v = settingsView(lists.settings);
  if (!v) return [h('p', { class: 'muted' }, 'Loading…')];
  const c = can(state, 'settings');
  const cards = serverSettingsView(lists.settings, state);
  const card = (id) => serverCard(cards.find((x) => x.id === id), c, id === 'game' ? modsPart(v, c) : null);
  const pinCur = kept('pin:current', h('input', { type: 'password', autocomplete: 'current-password', 'aria-label': 'Current PIN' }));
  const pinNew = kept('pin:new', h('input', { type: 'password', autocomplete: 'new-password', 'aria-label': 'New PIN', minlength: 4, maxlength: 64 }));
  const setPin = (change, done) => sendTyped('/api/pin', { ...(v.pin.set ? { current: pinCur.value } : {}), ...change },
    ['pin:current', 'pin:new'], done);
  const mp = multiplayerView(lists.settings, state) || {};
  const fixed = fixedLine([...cards.flatMap((x) => x.rows), v.mods, ...(mp.passwords || []), ...(mp.switches || [])]);
  return [
    ...(fixed ? [fixed] : []),
    card('game'),
    multiplayerCard(c),
    card('updates'),
    card('advanced'),
    steamAccountCard(),
    h('section', { class: 'card' }, h('h2', {}, 'Access'),
      h('p', {}, v.pin.set ? 'A PIN protects every change on this page.'
        : 'No PIN: anyone on your home network can make changes here.'),
      h('p', { class: 'muted' }, 'The PIN is set here only: 4 characters or more. It keeps others on your home network '
        + 'from changing things. The page is plain HTTP, so keep it to your home network, or put a reverse proxy '
        + 'with TLS in front.'),
      h('div', { class: 'pin-fields' }, v.pin.set ? h('label', {}, 'Current PIN ', pinCur) : null, h('label', {}, 'New PIN ', pinNew)),
      h('div', { class: 'actions' },
        h('button', { type: 'button', disabled: !c.ok, onclick: () => setPin({ new: pinNew.value }, 'PIN saved.') }, v.pin.set ? 'Change PIN' : 'Set PIN'),
        v.pin.set ? h('button', { type: 'button', class: 'danger', disabled: !c.ok, onclick: () => setPin({ remove: true }, 'PIN removed.') }, 'Remove PIN') : null),
      h('p', { class: 'muted' }, 'Forgot it? In the container\'s console: dsp-backup settings reset pin (it removes the PIN; '
        + 'set a new one here).')),
    h('section', { class: 'card' }, h('h2', {}, 'About'),
      h('p', {}, 'Every setting is kept here. A template or Compose variable only gives a setting its first value; '
        + 'after that this page wins, unless ENV_WINS is on (README, Without the WebUI). "Use template value" goes back to what the variable says. The backup settings '
        + 'are on the Backups tab.'),
      h('p', { class: 'muted' }, serverView(state, now(), null).versions || ''),
      noticeEls(true),
      h('p', {}, h('a', { class: 'touch', href: 'https://github.com/matthewariel/dsp-nebula-server#readme', target: '_blank', rel: 'noopener noreferrer' }, 'README and help'))),
  ];
}

function steamAccountCard() {
  const v = steamCard(lists.settings), old = !!(state && state.steam && state.steam.old);
  if (!v) return null;
  return h('section', { class: 'card', id: 'steam-account' }, h('h2', {}, 'Steam account'),
    h('p', {}, v.text, v.name ? [h('b', {}, v.name), '.'] : null),
    h('p', { class: 'muted' }, 'The server runs the full game, so this account has to own Dyson Sphere Program. Use another one when you bought a copy for the server, or signed in with the wrong account.'),
    old ? h('p', { class: 'muted' }, OLD_KEPT) : null,
    h('div', { class: 'actions' }, disabledBtn('Use another Steam account', can(state, 'steam-switch'), () => steamAccount('switch')),
      old ? disabledBtn('Keep the old account', can(state, 'steam-keep-old'), () => steamAccount('keep-old')) : null));
}

// Extra mods: grayed examples in the empty box (not saved), and where to find more.
const MODS_EXAMPLE = 'For example:\nAuthor-ModName\nAuthor-OtherMod-1.2.3';
const THUNDERSTORE = 'https://thunderstore.io/c/dyson-sphere-program/';

// Extra mods, inside the Game card: a list of its own with its own Save (mods change when the server builds them).
function modsPart(v, c) {
  const off = !c.ok || !!v.mods.fixed;
  if (v.mods.fixed) forget('mods');
  const mods = kept('mods', h('textarea', { rows: 5, disabled: off, spellcheck: 'false', 'aria-label': 'Extra mods',
    placeholder: MODS_EXAMPLE, value: v.mods.text }));
  const saveMods = () => sendTyped('/api/settings', { set: { mods: mods.value.split(/[\s,]+/).filter(Boolean) } }, ['mods'],
    'Saved. The mods change at the next restart.');
  return h('div', { class: `setting${v.mods.fixed ? ' fixed' : ''}` }, h('h3', {}, 'Extra mods'),
    h('p', { class: 'muted' }, 'One Thunderstore package per line: Author-Name (kept at the newest version) or '
      + 'Author-Name-1.2.3 (that version). Applies at the next restart. Players need the same mods.'),
    h('p', {}, h('a', { class: 'touch', href: THUNDERSTORE, target: '_blank', rel: 'noopener noreferrer' }, 'Browse DSP mods on Thunderstore')),
    h('label', {}, mods), h('span', { class: 'badge' }, v.mods.badge),
    v.mods.templateSays ? h('p', { class: 'warn-text' }, v.mods.templateSays, ' ',
      h('button', { type: 'button', disabled: !c.ok, onclick: () => { forget('mods'); run(() => post('/api/settings', { reset: ['mods'] }), 'Template value applied.'); } }, 'Use template value')) : null,
    h('p', { class: 'muted' }, `Installed now: ${v.mods.installed.join(', ') || 'none'}`
      + (v.mods.restartNeeded ? '. The list above applies at the next restart.' : '')),
    h('div', { class: 'actions' }, h('button', { type: 'button', disabled: off, onclick: saveMods }, 'Save mods')));
}

// What was typed into a setting and not saved yet, by key: a redraw (a poll) keeps it. Cleared when its card is saved.
const drafts = {};
const forget = (...keys) => { for (const k of keys) delete drafts[k]; };
// Sends what was typed. It stays in its fields until the page has read the new values, so nothing flips back for a moment.
// Then the tab is drawn without it, also when the values look the same: a saved password must not stay in its field.
async function sendTyped(path, body, keys, done) {
  const r = await run(() => post(path, body), done);
  if (!r || !r.ok) return;
  forget(...keys);
  lastTabsKey = '';
}

// EL, a field or a box to tick, that keeps what was typed or ticked under KEY in the drafts.
function kept(key, el) {
  const [what, event] = el.type === 'checkbox' ? ['checked', 'change'] : ['value', 'input'];
  if (key in drafts) el[what] = drafts[key];
  el.addEventListener(event, () => { drafts[key] = el[what]; });
  return el;
}

// The line that says why settings are grayed out (Settings: at the top; Backups: in the settings card), or null.
function fixedLine(rows) {
  const text = fixedNote(rows);
  return text ? h('p', { class: 'fixed-note' }, text) : null;
}

// The input(s) of one server setting row; GET() reads them back in the form views.settingValue takes.
function settingInput(r, c) {
  const off = !c.ok || !!r.fixed;
  if (r.fixed) forget(r.key);
  const d = drafts[r.key];
  const remember = (get) => () => { drafts[r.key] = get(); };
  if (r.type === 'bool') {
    const el = h('input', { type: 'checkbox', checked: d !== undefined ? d : r.value, disabled: off, 'aria-label': r.label });
    const get = () => el.checked;
    el.addEventListener('change', remember(get));
    return { els: [el], get };
  }
  if (r.type === 'choice') {
    const cur = Number(d !== undefined ? d : r.value);
    const el = h('select', { disabled: off, 'aria-label': r.label },
      r.choices.map((o) => h('option', { value: o.value, selected: o.value === cur ? true : null }, o.text)));
    const get = () => el.value;
    el.addEventListener('change', remember(get));
    return { els: [el], get };
  }
  if (r.type === 'cores') return coresInput(r, off);
  if (['threads', 'version'].includes(r.type)) {
    const cur = d !== undefined ? d : r.value;
    const opts = { threads: [['auto', 'Auto'], ['number', 'Fixed number']], version: [['newest', 'Newest'], ['pin', 'Pinned']] }[r.type];
    const field = r.type === 'version' ? 'version' : 'number';
    const [min, max] = [1, 64];
    const sel = h('select', { disabled: off, 'aria-label': r.label },
      opts.map(([value, text]) => h('option', { value, selected: value === cur.mode ? true : null }, text)));
    const box = field === 'number'
      ? h('input', { type: 'number', min, max, step: 1, value: cur.number, disabled: off, 'aria-label': `${r.label}: number`, placeholder: `${min}-${max}`, class: 'short' })
      : h('input', { type: 'text', value: cur.version, disabled: off, 'aria-label': `${r.label}: version`, placeholder: 'e.g. 0.9.27', class: 'short', spellcheck: 'false' });
    const sync = () => { box.hidden = sel.value !== (field === 'number' ? 'number' : 'pin'); };
    sync();
    const get = () => ({ mode: sel.value, [field]: box.value });
    sel.addEventListener('change', () => { sync(); drafts[r.key] = get(); });
    box.addEventListener('input', remember(get));
    return { els: [sel, box], get };
  }
  const attrs = r.type === 'text'
    ? { type: 'text', maxlength: 1000, spellcheck: 'false', class: 'wide' }
    : { type: 'number', min: r.min, max: r.max, step: r.step, class: 'short' };
  const val = d !== undefined ? d : (r.value === null || r.value === undefined ? '' : r.value);
  const el = h('input', { ...attrs, value: val, disabled: off, 'aria-label': r.label });
  const get = () => el.value;
  el.addEventListener('input', remember(get));
  return { els: [el], get };
}

// CPU cores: Auto or Manual. Under Manual a tile per core, with a box for its CPU thread and one for its hyperthread, as Unraid
// pairs them; "Both" on top ticks or unticks the two. No tile has a number of its own: the host's core numbers are not known here.
function coresInput(r, off) {
  const cur = drafts[r.key] !== undefined ? drafts[r.key] : r.value;
  const sel = h('select', { disabled: off, 'aria-label': r.label },
    coresModes(r).map(([value, text]) => h('option', { value, selected: value === cur.mode ? true : null }, text)));
  const line = h('p', { role: 'status' }), small = h('p', { class: 'muted' });
  // With performance and efficiency cores, the ones with a single box begin a new row.
  const one = r.cores.findIndex((core) => core.length === 1), row = one > 0 && r.cores.slice(one).every((core) => core.length === 1) ? one : -1;
  const tiles = r.cores.map((core, at) => {
    const boxes = core.map((n, i) => {
      const el = h('input', { type: 'checkbox', checked: cur.cpus.includes(n), disabled: off, 'aria-label': i ? `HT ${n}, hyperthread of CPU ${core[0]}` : `CPU ${n}` });
      el.addEventListener('change', () => changed());
      return [n, el, h('label', {}, el, h('span', {}, i ? 'HT ' : 'CPU ', h('b', {}, String(n))))];
    });
    const whole = () => boxes.every(([, el]) => el.checked);
    const tick = (on) => { for (const [, el] of boxes) el.checked = on; };
    const both = core.length > 1 && !r.fixed ? h('button', { type: 'button', disabled: off, 'aria-label': `Both: ${core.map((n, i) => `${i ? 'HT' : 'CPU'} ${n}`).join(' and ')}`,
      onclick: () => { tick(!whole()); changed(); } }, 'Both') : null;
    return { boxes, whole, tick, both, css: at === row ? 'core row' : 'core', el: h('div', {}, both, boxes.map((x) => x[2])) };
  });
  const all = (on) => h('button', { type: 'button', disabled: off, onclick: () => { for (const t of tiles) t.tick(on); changed(); } }, on ? 'Tick all' : 'Untick all');
  const help = coresHelp(r);
  const picker = h('div', { class: 'cores-pick' },
    help.gone ? h('p', { class: 'warn-text' }, help.gone) : null, help.how ? h('p', { class: 'muted' }, help.how) : null,
    r.fixed ? null : h('div', { class: 'actions' }, all(true), all(false)),
    h('div', { class: 'cores', role: 'group', 'aria-label': 'Cores the server may use' }, tiles.map((t) => t.el)));
  const get = () => ({ mode: sel.value, cpus: tiles.flatMap((t) => t.boxes.filter(([, el]) => el.checked).map(([n]) => n)) });
  const sync = () => {
    const now = get();
    picker.hidden = now.mode !== 'manual';
    line.textContent = coresLine(r, now);
    line.className = now.mode === 'manual' && !now.cpus.length ? 'warn-text' : 'live-value';
    line.hidden = !line.textContent;
    small.textContent = coresNote(r, now);
    small.hidden = !small.textContent;
    for (const t of tiles) {
      const some = t.boxes.some(([, el]) => el.checked);
      t.el.className = `${t.css}${some ? ' on' : ''}`;
      if (t.both) t.both.setAttribute('aria-pressed', t.whole() ? 'true' : some ? 'mixed' : 'false');
    }
  };
  const changed = () => { drafts[r.key] = get(); sync(); };
  sel.addEventListener('change', changed);
  sync();
  return { els: [sel], get, below: [picker, line, small] };
}

// The restart part of a card (VIEW: views.restartBits plus status): the note, then a pending request with Cancel,
// or the two restart buttons.
function restartPart(v, c) {
  const out = [];
  if (v.status) out.push(h('p', { class: v.restartNeeded ? 'warn-text' : 'muted' }, v.status));
  if (v.restart && v.showRequest) {
    out.push(h('p', { class: 'muted' }, v.restart.text),
      h('div', { class: 'actions' }, h('button', { type: 'button', disabled: !c.ok,
        onclick: () => run(() => post('/api/restart', { when: 'cancel' }), 'Restart canceled.') }, 'Cancel restart')));
  } else if (v.restartNeeded) {
    if (v.nowNote) out.push(h('p', { class: 'muted' }, v.nowNote));
    out.push(h('div', { class: 'actions' },
      v.onlyNow ? null : h('button', { type: 'button', disabled: !c.ok || !v.canRestartIdle,
        onclick: () => run(() => post('/api/restart', { when: 'idle' }), 'Restart requested.') }, 'Restart when nobody is on'),
      h('button', { type: 'button', disabled: !c.ok || !v.canRestartNow, title: v.nowWhy || null,
        onclick: () => run(() => post('/api/restart', { when: 'now' }), 'Restarting.') }, 'Restart now')),
    v.nowWhy ? h('p', { class: 'muted' }, `Restart now: ${v.nowWhy}`) : null);
  }
  return out;
}

// One setting: label, input, where the value comes from, the help, the live value (r.live), what belongs under the input,
// MORE, and what the template says when that differs.
function settingEl(r, c, inp, more) {
  return h('div', { class: `setting${r.fixed ? ' fixed' : ''}`, id: `setting-${r.key}` },
    h('label', {}, h('span', { class: 'label' }, r.label), ...inp.els, h('span', { class: 'badge' }, r.badge)),
    h('p', { class: 'muted' }, r.help),
    r.live ? h('p', { class: 'live-value' }, r.live) : null,
    ...(inp.below || []),
    more,
    r.templateSays ? h('p', { class: 'warn-text' }, r.templateSays, ' ',
      h('button', { type: 'button', disabled: !c.ok, onclick: () => { forget(r.key); run(() => post('/api/settings', { reset: [r.key] }), 'Template value applied.'); } }, 'Use template value')) : null);
}

// Settings > Game, Updates, Advanced: one card of server settings (views.serverSettingsView), with one Save.
function serverCard(v, c, extra) {
  const gets = {};
  const rows = v.rows.map((r) => {
    const inp = settingInput(r, c);
    gets[r.key] = inp.get;
    return settingEl(r, c, inp);
  });
  const save = () => {
    const fields = Object.fromEntries(Object.entries(gets).map(([k, get]) => [k, get()]));
    const ch = serverSettingsChange(v, fields);
    if (ch.error !== undefined) return note(ch.error || 'Nothing changed.', ch.error ? 'bad' : '');
    const later = v.rows.some((r) => r.restart && r.key in ch.set);
    sendTyped('/api/settings', { set: ch.set }, Object.keys(gets), later ? 'Saved. Marked settings apply at the next restart.' : 'Saved.');
  };
  return h('section', { class: 'card', id: `card-${v.id}` }, h('h2', {}, v.title), rows,
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary', disabled: !c.ok || v.rows.every((r) => r.fixed), onclick: save }, `Save ${v.title.toLowerCase()} settings`)),
    extra, restartPart(v, c));
}

// Settings > Multiplayer: Nebula's join password, player server commands, pause and invincibility (nebula.cfg).
// Passwords are write-only: the page shows set or not set, and sends one only when it is typed here.
function multiplayerCard(c) {
  const v = multiplayerView(lists.settings, state);
  const title = h('h2', {}, 'Multiplayer');
  if (!v) return h('section', { class: 'card' }, title, h('p', { class: 'muted' }, 'Loading…'));
  if (v.error) return h('section', { class: 'card' }, title, h('p', { class: 'warn-text' }, v.error));
  const els = {};
  // One input of this card, which keeps what was typed; not while a variable fixes the setting, or when it is not shown.
  const field = (key, fixed, el) => {
    if (fixed || !el) forget(`mp:${key}`);
    els[key] = el && kept(`mp:${key}`, el);
    return el;
  };
  const pwRows = v.passwords.map((r) => {
    const input = h('input', { type: 'password', autocomplete: 'new-password', maxlength: 64, disabled: !c.ok || !!r.fixed,
      placeholder: r.fixed ? 'Set by a variable' : r.set ? 'Type to change' : 'Type to set', 'aria-label': r.label });
    const remove = r.set && !r.fixed ? h('input', { type: 'checkbox', disabled: !c.ok, 'aria-label': `Remove the ${r.label.toLowerCase()}` }) : null;
    field(r.key, r.fixed, input);
    field(`${r.key}_remove`, r.fixed, remove);
    return h('div', { class: `setting${r.fixed ? ' fixed' : ''}` },
      h('label', {}, h('span', { class: 'label' }, r.label), input, h('span', { class: `badge${r.set ? ' ok' : ''}` }, r.badge)),
      remove ? h('label', { class: 'check' }, remove, ' Remove it') : null,
      h('p', { class: 'muted' }, r.help, r.unsetText ? ` ${r.unsetText}` : ''));
  });
  const swRows = v.switches.map((r) => {
    const input = field(r.key, r.fixed, h('input', { type: 'checkbox', checked: r.value, disabled: !c.ok || !!r.fixed }));
    return h('div', { class: `setting${r.fixed ? ' fixed' : ''}` }, h('label', {}, h('span', { class: 'label' }, r.label), input,
      r.badge ? h('span', { class: 'badge' }, r.badge) : null),
      r.warn ? h('p', { class: 'warn-text' }, r.warn) : null,
      h('p', { class: 'muted' }, r.help), r.advice ? h('p', { class: 'muted small' }, r.advice) : null);
  });
  const save = () => {
    const fields = {};
    for (const [k, el] of Object.entries(els)) {
      if (!el) continue;
      fields[k] = el.type === 'checkbox' ? el.checked : el.value;
    }
    const ch = multiplayerChange(v, fields);
    if (ch.error !== undefined) return note(ch.error || 'Nothing changed.', ch.error ? 'bad' : '');
    sendTyped('/api/multiplayer', { set: ch.set }, Object.keys(els).map((k) => `mp:${k}`), 'Saved. Changes apply at the next restart.');
  };
  return h('section', { class: 'card' }, title,
    h('p', { class: 'muted' }, 'Nebula has no admins. These are its own settings; the game reads them when it starts.'),
    pwRows[0], h('div', { class: 'pair' }, swRows[0], pwRows[1]), swRows[1], swRows[2],
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary', disabled: !c.ok || [...v.passwords, ...v.switches].every((r) => r.fixed), onclick: save }, 'Save multiplayer settings')),
    restartPart(v, c));
}

// ---- dialogs: { title, text (one paragraph, or a list of them), fields: [{ name, label, ... }], choice: { name, options }, ok, danger }
// Resolves to the values, or null when canceled.
function dialog(spec) {
  return new Promise((resolve) => {
    const dlg = $('dlg');
    const fields = (spec.fields || []).map((f) => {
      const input = h('input', { name: f.name, type: f.type || 'text', value: f.value || '', placeholder: f.placeholder, pattern: f.pattern,
        maxlength: f.maxlength, required: f.required, autocomplete: 'off' });
      return { f, input, el: h('label', {}, h('span', { class: 'label' }, f.label), input) };
    });
    // One way only: nothing to choose, and the text says what happens.
    const radios = spec.choice && spec.choice.options.length > 1 ? spec.choice.options.map((o) => {
      const input = h('input', { type: 'radio', name: spec.choice.name, value: o.when, checked: o.checked });
      return { o, input, el: h('label', { class: 'radio' }, input, ' ', o.label) };
    }) : [];
    const form = h('form', { method: 'dialog' },
      h('h2', {}, spec.title), [].concat(spec.text || []).map((x) => h('p', {}, x)),
      fields.map((x) => x.el), radios.map((x) => x.el),
      h('div', { class: 'actions' },
        h('button', { type: 'button', onclick: () => { dlg.close(); resolve(null); } }, 'Cancel'),
        h('button', { type: 'submit', class: spec.danger ? 'danger' : 'primary' }, spec.ok || 'OK')));
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      if (!form.reportValidity()) return;
      const out = {};
      for (const x of fields) out[x.f.name] = x.input.value.trim();
      const pick = radios.find((x) => x.input.checked);
      if (spec.choice) out[spec.choice.name] = pick ? pick.o.when : spec.choice.options[0].when;
      dlg.close();
      resolve(out);
    });
    // The event comes a moment after close(): by then a second question (Now, with players on) may be open, and the
    // first one's event must not cancel it.
    dlg.onclose = () => { if (!dlg.open) resolve(null); };
    dlg.replaceChildren(form);
    dlg.showModal();
    const first = form.querySelector('input');
    if (first) first.focus();
  });
}

async function askPin() {
  const v = await dialog({ title: 'Enter the PIN', text: 'The PIN set for this server (Settings, Access).',
    fields: [{ name: 'pin', label: 'PIN', type: 'password', required: true }], ok: 'Sign in' });
  if (!v) return;
  const r = await post('/api/login', { pin: v.pin });
  note(r.ok ? 'Signed in.' : errorText(r.error, r.message) + (r.left !== undefined ? ` ${r.left} tries left.` : ''), r.ok ? 'ok' : 'bad');
  if (r.ok) readAgain();     // the lists were refused before
  poll();
}
$('login-btn').addEventListener('click', askPin);
$('logout-btn').addEventListener('click', () => run(() => post('/api/logout', {}), 'Signed out.'));

// Keep the step's clock ticking between two replies, without asking the container.
setInterval(() => { if (state && !lost && !document.hidden && !$('setup-view').hidden) drawSteps(state.status || { state: 'checking' }); }, 1000);
setInterval(() => {
  if (document.hidden) return;
  if (tab === 'server') drawLive();
  if (!$('tabs-view').hidden) drawGoing();
}, 1000);
setInterval(() => {      // "4 min ago" moves on by itself
  if (tab === 'backups' && !document.hidden) for (const el of document.querySelectorAll('.b-ago')) el.textContent = fmtAgo(Number(el.dataset.at), now());
}, 15000);
render();
poll();
