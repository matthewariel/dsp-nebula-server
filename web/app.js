// The WebUI's page code: polls /api/state (bin/dsp-web), draws what web/views.js says, and sends the actions.
// Text from the container goes in with textContent only (world names come from other people's saves).
// noVNC (./core/rfb.js) is loaded only while a Steam sign-in needs its window.
import { view, STEP_OF, STICKY } from './tracker.js';
import {
  mode, pollDelay, banners, serverView, worldCards, can, loadDialog, importRows, backupGroups, settingsView,
  jobView, errorText, validId, READONLY, ID_RULE,
} from './views.js';

const $ = (id) => document.getElementById(id);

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

// ---- talking to the container

let state = null;          // the last /api/state
let misses = 0;
let clockSkew = 0;         // container clock minus this browser's, in seconds (from the Date header)
const lists = { worlds: null, backups: null, settings: null, scan: null };
const listRev = { worlds: -1, backups: -1, settings: -1 };

async function getJSON(path) {
  const res = await fetch(path, { cache: 'no-store', credentials: 'same-origin' });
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

let timer = null;
async function poll() {
  clearTimeout(timer);
  timer = null;
  try {
    const s = await getJSON('/api/state');
    if (!s || typeof s !== 'object' || !('v' in s)) throw new Error('bad state');
    misses = 0;
    state = s;
  } catch (err) {
    misses++;
  }
  render();
  const delay = pollDelay(misses >= 3 ? null : state, document.hidden);
  if (delay !== null) timer = setTimeout(poll, delay);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); else clearTimeout(timer); });
const now = () => Date.now() / 1000 + clockSkew;

// ---- the whole page

function render() {
  const m = misses >= 3 && !(state && state.status && STICKY.includes(state.status.state)) ? 'lost' : mode(state);
  const setup = m === 'setup' || m === 'pin' || (m === 'lost' && (!state || state.webui === 'setup-only'));
  $('setup-view').hidden = !setup;
  $('tabs-view').hidden = setup;
  document.body.className = setup ? 'is-setup' : 'is-tabs';
  if (setup) renderSetup(m);
  else { stopVnc(); renderTabs(m); }
}

// ---- setup view (the steps and the Steam window), as the page of version 1.0

let spoken = '', drawn = '';
function renderSetup(m) {
  let status = state && state.status ? state.status : { state: 'checking' };
  if (m === 'lost') {
    const last = state && state.status;
    status = { state: 'lost', step: last ? last.step || STEP_OF[last.state] : '', last: last && last.last,
      storage: last && last.storage, notices: last && last.notices };
  }
  drawSteps(status);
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
  rfb.background = '#000';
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
  poll();
});

// ---- tabs

const TABS = ['server', 'worlds', 'backups', 'settings'];
let tab = 'server';
try { const t = localStorage.getItem('dsp-tab'); if (TABS.includes(t)) tab = t; } catch (err) { /* no storage */ }
if (TABS.includes(location.hash.slice(1))) tab = location.hash.slice(1);
for (const t of TABS) {
  $(`tabbtn-${t}`).addEventListener('click', () => showTab(t));
}
function showTab(t) {
  tab = t;
  try { localStorage.setItem('dsp-tab', t); } catch (err) { /* no storage */ }
  history.replaceState(null, '', `#${t}`);
  listRev.worlds = listRev.backups = listRev.settings = -1;  // a tab opened is read again
  render();
}

async function refreshLists() {
  const rev = state ? state.rev : 0;
  const want = { server: ['worlds'], worlds: ['worlds'], backups: ['backups', 'worlds'], settings: ['settings'] }[tab];
  let got = false;
  for (const name of want) {
    if (listRev[name] === rev) continue;
    listRev[name] = rev;
    const r = await getJSON(`/api/${name}`).catch(() => null);
    if (r && r.ok) { lists[name] = r; got = true; }
  }
  if (got) drawTab();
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
  $('banners').replaceChildren(...banners(state).map(drawBanner));
  drawTab();
  refreshLists();
}

function drawBanner(b) {
  const act = {
    retry: () => run(() => post('/api/worlds/retry', {})),
    dismiss: () => run(() => post('/api/worlds/dismiss', {})),
    worlds: () => showTab('worlds'),
    login: askPin,
  };
  return h('div', { class: `banner ${b.tone}`, role: b.tone === 'bad' ? 'alert' : null },
    h('b', {}, b.title), h('span', {}, b.text),
    b.actions.length ? h('span', { class: 'actions' }, b.actions.map((x) => h('button', { type: 'button', onclick: act[x.id] }, x.label))) : null);
}

// Redraws the open tab, unless an input in it has the focus (the next poll does it then).
function drawTab() {
  const box = $(`tab-${tab}`);
  if (box.contains(document.activeElement) && document.activeElement.matches('input, textarea, select')) return;
  const key = JSON.stringify([tab, state, lists[tab === 'server' ? 'worlds' : tab], tab === 'backups' ? lists.worlds : 0,
    tab === 'worlds' ? lists.scan : 0, backupFilter]);
  if (key === lastTabsKey) return;
  lastTabsKey = key;
  box.replaceChildren(...{ server: drawServer, worlds: drawWorlds, backups: drawBackups, settings: drawSettings }[tab]());
}

// An action: shows its error (or OK note) under the tabs, then reads the state again.
async function run(fn, okText) {
  const r = await fn();
  note(r && r.ok ? (okText || '') : errorText(r && r.error, r && r.message), r && r.ok ? 'ok' : 'bad');
  listRev.worlds = listRev.backups = listRev.settings = -1;
  lastTabsKey = '';
  await poll();
  return r;
}
function note(text, tone) {
  $('note').textContent = text || '';
  $('note').className = `note-line ${tone || ''}`;
  $('note').hidden = !text;
}

function disabledBtn(label, c, onclick, extra = {}) {
  return h('button', { type: 'button', disabled: !c.ok, title: c.ok ? null : c.why, onclick, ...extra }, label);
}

function jobCard() {
  const j = jobView(state && state.job);
  if (!j) return null;
  return h('div', { class: `card job ${j.tone}` }, h('b', {}, j.title), h('p', {}, j.text),
    j.canDismiss ? h('button', { type: 'button', onclick: () => run(() => post('/api/job/dismiss', { id: j.id })) }, 'Dismiss') : null,
    j.canCancel ? h('button', { type: 'button', onclick: () => run(() => post('/api/job/cancel', { id: j.id }), 'Stopping.') }, 'Stop') : null);
}

// -- Server

function drawServer() {
  const v = serverView(state, now(), lists.worlds);
  const t = view((state && state.status) || { state: 'server-starting' }, now());
  const out = [];
  out.push(h('div', { class: `card state ${v.tone}` },
    h('h2', {}, v.title), h('p', {}, v.text), v.elapsed && !v.running ? h('p', { class: 'muted' }, v.elapsed) : null,
    v.rows.length ? h('ol', { id: 'track-tabs', class: 'track' }, trackRows(t, v.elapsed)) : null));
  const facts = h('dl', { class: 'facts' });
  const fact = (k, val) => { if (val !== '' && val !== null && val !== undefined) facts.append(h('dt', {}, k), h('dd', {}, String(val))); };
  if (v.world) fact('World', v.world.name === v.world.id ? v.world.id : `${v.world.name} (${v.world.id})`);
  if (v.world && v.world.gameName) fact('In-game name', v.world.gameName);
  fact('Play time', v.playTime);
  fact('Last save', v.lastSave);
  fact('Players online', v.players === null ? (v.running ? '' : 'not running') : v.players);
  fact('Game port', v.port);
  for (const d of v.disk) fact(`Free disk (${d.label.toLowerCase()})`, d.text);
  fact('Versions', v.versions);
  out.push(h('div', { class: 'card' }, facts));
  if (v.pending) {
    out.push(h('div', { class: 'card pending' }, h('p', {}, v.pending.text),
      disabledBtn('Cancel', can(state, 'cancel'), () => run(() => post('/api/worlds/cancel', {}), 'Cancelled.'))));
  }
  out.push(jobCard());
  out.push(h('div', { class: 'card' }, h('p', { class: 'muted' }, 'A backup of the newest save, at once, at the lowest priority.'),
    disabledBtn('Back up now', can(state, 'backup'), () => run(() => post('/api/backups/now', {}), 'Backup started.'))));
  return out.filter(Boolean);
}

// -- Worlds

function drawWorlds() {
  const out = [jobCard()];
  out.push(h('div', { class: 'row-head' }, h('h2', {}, 'Worlds'),
    disabledBtn('New world', can(state, 'new'), newWorld)));
  const cards = worldCards(lists.worlds, state);
  if (!lists.worlds) out.push(h('p', { class: 'muted' }, 'Loading…'));
  else if (!cards.length) out.push(h('p', { class: 'muted' }, 'No worlds yet. The server makes one at its first start.'));
  for (const c of cards) {
    out.push(h('div', { class: `card world${c.running ? ' running' : ''}` },
      h('div', { class: 'world-head' }, h('b', {}, c.name), h('code', {}, c.id),
        c.badges.map((b) => h('span', { class: `badge ${b === 'RUNNING' ? 'ok' : ''}` }, b))),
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
  const v = await dialog({ title: 'New world', text: 'An empty world. The server makes a new game in it, from the '
    + 'current game settings, when you load it.', fields: [
    { name: 'id', label: 'Id (folder name)', placeholder: 'my-world', pattern: '[a-z0-9][a-z0-9_-]{0,39}', required: true },
    { name: 'name', label: 'Display name (optional)', maxlength: 80 }], ok: 'Make it' });
  if (!v) return;
  if (!validId(v.id)) return note(errorText('bad-request', ID_RULE), 'bad');
  run(() => post('/api/worlds/new', { id: v.id, ...(v.name ? { name: v.name } : {}) }), `Made ${v.id}.`);
}

async function loadWorld(c, imported) {
  const world = (lists.worlds && lists.worlds.worlds.find((x) => x.id === c.id)) || c;
  const d = loadDialog(world, state);
  const v = await dialog({ title: d.title, text: d.text, choice: { name: 'when', options: d.options }, ok: 'Load' });
  if (!v) return;
  const send = (force) => post('/api/worlds/load', { id: c.id, when: v.when, ...(force ? { force: true } : {}) });
  let r = await send(false);
  if (!r.ok && r.error === 'players-connected') {
    if (!(await dialog({ title: 'Players are connected', text: d.confirmNow(r.players || 0), ok: 'Load now' }))) return;
    r = await send(true);
  }
  run(async () => r, v.when === 'now' ? `Loading ${c.id} now.` : `${c.id} loads once nobody has been connected for 5 minutes.`);
}

async function renameWorld(c) {
  const v = await dialog({ title: `Rename ${c.id}`, text: 'Only the display name changes; the id stays.',
    fields: [{ name: 'name', label: 'Display name', value: c.name, maxlength: 80, required: true }], ok: 'Rename' });
  if (v) run(() => post('/api/worlds/rename', { id: c.id, name: v.name }), 'Renamed.');
}

async function deleteWorld(c) {
  const v = await dialog({ title: `Delete ${c.name}`, text: `The world moves to saves/trash and is removed for good after `
    + `${(lists.worlds && lists.worlds.trash_days) || 14} days. Its backups are kept. Type ${c.id} to confirm.`,
  fields: [{ name: 'confirm', label: 'World id', required: true }], ok: 'Delete', danger: true });
  if (v) run(() => post('/api/worlds/delete', { id: c.id, confirm: v.confirm }), `${c.id} moved to the trash.`);
}

function drawImport() {
  const box = h('div', { class: 'card import' }, h('h2', {}, 'Import a save from your PC'),
    h('p', {}, 'Copy every file of one save (name.dsv, plus name.server, name.moddsv and name.dsv.<mod> when they '
      + 'exist) into saves/import inside your Appdata folder, for example '),
    h('p', {}, h('code', {}, '\\\\TOWER\\appdata\\dyson-sphere-program-nebula\\saves\\import')),
    h('p', { class: 'muted' }, 'On the PC they are in Documents\\Dyson Sphere Program\\Save; recent progress is often in '
      + '_lastexit_ or _autosave_0. The server can stay running while you copy.'),
    h('button', { type: 'button', onclick: async () => {
      const r = await getJSON('/api/import').catch(() => null);
      lists.scan = r && r.ok ? r : { sets: [], error: r && r.message };
      lastTabsKey = '';
      drawTab();
    } }, 'Check import folder'));
  const s = lists.scan;
  if (s) {
    const rows = importRows(s);
    if (!rows.length) box.append(h('p', { class: 'muted' }, s.error || 'Nothing to import.'));
    for (const r of rows) box.append(importRow(r));
  }
  return box;
}

function importRow(r) {
  const idIn = h('input', { value: r.suggestedId, pattern: '[a-z0-9][a-z0-9_-]{0,39}', 'aria-label': 'World id', size: 20 });
  const tick = r.needsConfirm ? h('input', { type: 'checkbox', id: `mm-${r.name}` }) : null;
  const go = async (load) => {
    if (!validId(idIn.value)) return note(ID_RULE, 'bad');
    let when = 'no';
    if (load) {
      const v = await dialog({ title: `Import and load ${idIn.value}`, choice: { name: 'when',
        options: loadDialog({ id: idIn.value }, state).options }, ok: 'Import and load' });
      if (!v) return;
      when = v.when;
    }
    run(() => post('/api/import', { name: r.name, source: r.source, id: idIn.value, load: when,
      ...(tick && tick.checked ? { allow_server_mismatch: true } : {}) }), 'Import started.');
  };
  const c = can(state, 'import');
  return h('div', { class: `import-row ${r.tone}` },
    h('div', {}, h('b', {}, r.title), ' ', h('code', {}, r.name), ' ', h('span', { class: `badge ${r.tone}` }, r.statusText)),
    h('p', { class: 'muted' }, [`From ${r.from}`, ...r.facts].join(' · ')),
    r.refused.length ? h('ul', { class: 'bad-list' }, r.refused.map((x) => h('li', {}, x))) : null,
    r.warnings.length ? h('ul', { class: 'warn-list' }, r.warnings.map((x) => h('li', {}, x))) : null,
    r.canImport ? h('div', { class: 'actions' }, h('label', {}, 'Id ', idIn),
      tick ? h('label', { for: `mm-${r.name}` }, tick, ' Import anyway (the .server file does not match)') : null,
      disabledBtn('Import', c, () => go(false)), disabledBtn('Import and load', c, () => go(true))) : null);
}

// -- Backups

let backupFilter = '';
function drawBackups() {
  const g = backupGroups(lists.backups, lists.worlds, backupFilter);
  const sel = h('select', { 'aria-label': 'World', onchange: (ev) => { backupFilter = ev.target.value; lastTabsKey = ''; drawTab(); } },
    g.options.map((o) => h('option', { value: o.id, selected: o.id === g.filter ? true : null }, o.label)));
  const out = [jobCard(), h('div', { class: 'row-head' }, h('h2', {}, 'Backups'), sel,
    disabledBtn('Back up now', can(state, 'backup'), () => run(() => post('/api/backups/now', {}), 'Backup started.')))];
  if (!lists.backups) out.push(h('p', { class: 'muted' }, 'Loading…'));
  else if (!g.rows.length) out.push(h('p', { class: 'muted' }, 'No backups of this world yet.'));
  const table = h('div', { class: 'backups' });
  for (const b of g.rows) {
    table.append(h('div', { class: 'card backup' },
      h('div', {}, h('b', {}, b.when), ' ', b.reason, b.legacy ? h('span', { class: 'badge' }, 'from 1.0') : null,
        g.filter === 'all' && b.worldName ? h('span', { class: 'muted' }, ` · ${b.worldName}`) : null),
      h('p', { class: 'muted' }, [b.playTime && `Play time ${b.playTime}`, b.size].filter(Boolean).join(' · ')),
      h('div', { class: 'actions' },
        disabledBtn('Restore as new world', can(state, 'restore'), () => restoreNew(b)),
        b.world && !b.gone ? disabledBtn(`Restore over ${b.worldName || b.world}`, can(state, 'restore'), () => restoreOver(b), { class: 'danger' }) : null,
        disabledBtn('Verify', can(state, 'verify'), () => run(() => post('/api/backups/verify', { backup: b.ref }), 'Verify started.')))));
  }
  out.push(table);
  if (g.keep !== undefined) out.push(h('p', { class: 'muted' }, `Keeping the newest ${g.keep} per world (Settings), plus the newest one made before an update.`));
  return out.filter(Boolean);
}

async function restoreNew(b) {
  const v = await dialog({ title: 'Restore as a new world', text: `Backup ${b.name} becomes a world of its own; `
    + 'nothing running is touched. Load it afterwards from Worlds.', fields: [
    { name: 'id', label: 'Id (optional)', pattern: '[a-z0-9][a-z0-9_-]{0,39}' },
    { name: 'name', label: 'Display name (optional)', maxlength: 80 }], ok: 'Restore' });
  if (!v) return;
  run(() => post('/api/backups/restore', { backup: b.ref, mode: 'new', ...(v.id ? { id: v.id } : {}),
    ...(v.name ? { name: v.name } : {}) }), 'Restore started.');
}

async function restoreOver(b) {
  const running = b.running;
  const text = `This replaces the current progress of ${b.worldName || b.world} with backup ${b.name}. Its save before `
    + 'is kept in its previous/ folder' + (running ? ', and the newest save is backed up first. The world is running: '
    + 'the server restarts for it.' : '.');
  const v = await dialog({ title: `Restore over ${b.worldName || b.world}`, text,
    choice: running ? { name: 'when', options: loadDialog({ id: b.world }, state).options } : null,
    ok: `Restore over ${b.world}`, danger: true });
  if (!v) return;
  const send = (force) => post('/api/backups/restore', { backup: b.ref, mode: 'over',
    ...(running ? { when: v.when } : {}), ...(force ? { force: true } : {}) });
  // "Now" with players on: asked again, as for Load (the server refuses it otherwise).
  let force = false;
  const n = (state && state.players) || 0;
  if (running && v.when === 'now' && n > 0) {
    const d = loadDialog({ id: b.world }, state);
    if (!(await dialog({ title: 'Players are connected', text: d.confirmNow(n), ok: 'Restore now', danger: true }))) return;
    force = true;
  }
  run(() => send(force), 'Restore started.');
}

// -- Settings

function drawSettings() {
  const v = settingsView(lists.settings);
  if (!v) return [h('p', { class: 'muted' }, 'Loading…')];
  const c = can(state, 'settings');
  const inputs = {};
  const rows = v.backups.map((r) => {
    let input;
    if (r.type === 'bool') input = h('input', { type: 'checkbox', checked: r.value, disabled: !c.ok });
    else if (r.type === 'choice') input = h('select', { disabled: !c.ok }, r.choices.map((o) => h('option', { value: o.value, selected: o.value === r.value ? true : null }, o.text)));
    else input = h('input', { type: 'number', value: r.value, min: r.min, max: r.max, step: 1, disabled: !c.ok });
    inputs[r.key] = { el: input, row: r };
    return h('div', { class: 'setting' },
      h('label', {}, h('span', { class: 'label' }, r.label), input),
      h('span', { class: 'badge' }, r.badge),
      h('p', { class: 'muted' }, r.help),
      r.templateSays ? h('p', { class: 'warn-text' }, r.templateSays, ' ',
        h('button', { type: 'button', disabled: !c.ok, onclick: () => run(() => post('/api/settings', { reset: [r.key] }), 'Template value applied.') }, 'Use template value')) : null);
  });
  const save = () => {
    const set = {};
    for (const [k, { el, row }] of Object.entries(inputs)) {
      const val = row.type === 'bool' ? el.checked : Number(el.value);
      if (val !== row.value) set[k] = val;
    }
    if (!Object.keys(set).length) return note('Nothing changed.', '');
    run(() => post('/api/settings', { set }), 'Saved. Backup settings apply within 15 seconds.');
  };
  const mods = h('textarea', { rows: 5, disabled: !c.ok, spellcheck: 'false', 'aria-label': 'Extra mods' });
  mods.value = v.mods.text;
  const saveMods = () => run(() => post('/api/settings', { set: { mods: mods.value.split(/[\s,]+/).filter(Boolean) } }),
    'Saved. The mods change at the next container restart.');
  const pinCur = h('input', { type: 'password', autocomplete: 'current-password', 'aria-label': 'Current PIN' });
  const pinNew = h('input', { type: 'password', autocomplete: 'new-password', 'aria-label': 'New PIN', minlength: 4, maxlength: 64 });
  const pinBody = (extra) => ({ ...(v.pin.set ? { current: pinCur.value } : {}), ...extra });
  return [
    h('section', { class: 'card' }, h('h2', {}, 'Backups'), rows,
      h('div', { class: 'actions' }, h('button', { type: 'button', disabled: !c.ok, onclick: save }, 'Save'))),
    h('section', { class: 'card' }, h('h2', {}, 'Extra mods'),
      h('p', { class: 'muted' }, 'One Thunderstore package per line: Author-Name (kept at the newest version) or '
        + 'Author-Name-1.2.3 (that version). Changes apply after a container restart. Players need the same mods.'),
      h('label', {}, mods), h('span', { class: 'badge' }, v.mods.badge),
      v.mods.templateSays ? h('p', { class: 'warn-text' }, v.mods.templateSays, ' ',
        h('button', { type: 'button', disabled: !c.ok, onclick: () => run(() => post('/api/settings', { reset: ['mods'] }), 'Template value applied.') }, 'Use template value')) : null,
      h('p', { class: 'muted' }, `Installed now: ${v.mods.installed.join(', ') || 'none'}`
        + (v.mods.restartNeeded ? '. Restart the container to apply the list above.' : '')),
      h('div', { class: 'actions' }, h('button', { type: 'button', disabled: !c.ok, onclick: saveMods }, 'Save mods'))),
    h('section', { class: 'card' }, h('h2', {}, 'Access'),
      h('p', {}, v.pin.set ? `A PIN protects every change on this page${v.pin.from === 'template' ? ' (set from the template)' : ''}.`
        : 'No PIN: anyone on your home network can make changes here.'),
      h('p', { class: 'muted' }, 'Use 6 characters or more. The page is plain HTTP: the PIN crosses the network unencrypted, '
        + 'so keep it to your home network, or put a reverse proxy with TLS in front.'),
      h('div', { class: 'pin-fields' }, v.pin.set ? h('label', {}, 'Current PIN ', pinCur) : null, h('label', {}, 'New PIN ', pinNew)),
      h('div', { class: 'actions' },
        h('button', { type: 'button', disabled: !c.ok, onclick: () => run(() => post('/api/pin', pinBody({ new: pinNew.value })), 'PIN saved.') }, v.pin.set ? 'Change PIN' : 'Set PIN'),
        v.pin.set ? h('button', { type: 'button', class: 'danger', disabled: !c.ok, onclick: () => run(() => post('/api/pin', pinBody({ remove: true })), 'PIN removed.') }, 'Remove PIN') : null),
      h('p', { class: 'muted' }, 'Forgot it? In the container\'s console: dsp-backup settings reset pin')),
    h('section', { class: 'card' }, h('h2', {}, 'About'),
      h('p', {}, 'A template variable only gives a setting its first value; after that this page wins. "Use template value" '
        + 'goes back to what the template says.'),
      h('p', { class: 'muted' }, serverView(state, now(), null).versions || ''),
      h('p', {}, h('a', { href: 'https://github.com/matthewariel/dsp-nebula-server#readme', target: '_blank', rel: 'noopener noreferrer' }, 'README and help'))),
  ];
}

// ---- dialogs: { title, text, fields: [{ name, label, ... }], choice: { name, options }, ok, danger }
// Resolves to the values, or null when cancelled.
function dialog(spec) {
  return new Promise((resolve) => {
    const dlg = $('dlg');
    const fields = (spec.fields || []).map((f) => {
      const input = h('input', { name: f.name, type: f.type || 'text', value: f.value || '', placeholder: f.placeholder, pattern: f.pattern,
        maxlength: f.maxlength, required: f.required, autocomplete: 'off' });
      return { f, input, el: h('label', {}, h('span', { class: 'label' }, f.label), input) };
    });
    const radios = spec.choice ? spec.choice.options.map((o) => {
      const input = h('input', { type: 'radio', name: spec.choice.name, value: o.when, checked: o.checked });
      return { o, input, el: h('label', { class: 'radio' }, input, ' ', o.label) };
    }) : [];
    const form = h('form', { method: 'dialog' },
      h('h2', {}, spec.title), spec.text ? h('p', {}, spec.text) : null,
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
    dlg.onclose = () => resolve(null);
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
  poll();
}
$('login-btn').addEventListener('click', askPin);
$('logout-btn').addEventListener('click', () => run(() => post('/api/logout', {}), 'Signed out.'));

// Keep the step's clock ticking between two replies, without asking the container.
setInterval(() => { if (state && misses < 3 && !document.hidden && !$('setup-view').hidden) drawSteps(state.status || { state: 'checking' }); }, 1000);
render();
poll();
