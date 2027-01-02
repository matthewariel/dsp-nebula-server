// Offline checks of the demo's fake server (demo/server.js) with the page's own view module (web/views.js): every moment
// of the menu gives the view it promises, everything the page can press works and ends, views.js finds every key it
// reads in the answers, and no password or PIN is kept in a log or a download.
// And the page's own script (web/app.js) with a stand-in for the browser's page: its log goes on after the setup view.
// The answers are compared with the real server's in tests/test_demo.py.
// Usage: node tests/test-demo.mjs
import { gunzipSync } from 'node:zlib';
import { load, demoAt, SENT } from './demo-load.mjs';
import { openPage } from './page-stub.mjs';

const D = await load(), V = D.views;
let checks = 0, fails = 0;
function eq(name, want, got) {
  checks++;
  const w = JSON.stringify(want), g = JSON.stringify(got);
  if (w !== g) { fails++; console.log(`FAIL ${name}: want ${w}, got ${g}`); }
}
const yes = (name, got) => eq(name, true, !!got);

// Every state the fake server ever says, with its step: looked up in the page's table at the end.
const said = new Map(), say = D.Demo.prototype.say;
D.Demo.prototype.say = function (...x) { say.apply(this, x); said.set(this.status.state, this.status.step); };

eq('the headers web/app.js sends were found', [2, 2], [Object.keys(SENT.post).length, Object.keys(SENT.upload).length]);

// ---- keys views.js reads. An answer is wrapped, so a key that is read and not there is noted, with its place.
// A key the real server leaves out too in such a state is listed here, with the reason.
const OPTIONAL = [
  'state.speed.planets',                    // only a stats plugin sends it (docs/how-it-works.md)
  /^state\.players\.list\[\]\./,            // the same: more values of a player; name, status and since are always there
  'state.status.loaded_at', 'state.status.needs_attention',
  'state.players.list',                     // nobody connected
  'state.players.left_at',                  // only once somebody was on and left
  'state.world.request.journal', 'state.world.request.to', 'state.world.request.backup',   // which one: by the kind of request
  /^state\.job\.(progress|result|exit|source|save|finished)/,                              // by the kind of job, and once it is over
  /^settings\.(fixed|ranges|multiplayer\.fixed)\./,          // only the settings that have one
  'settings.multiplayer.error',             // nebula.cfg cannot be read
  /^state\.disk\.saves\.(used|place|same_disk|reserve|movable|old)$/,
];
const missing = new Set();
function watch(value, path) {
  if (!value || typeof value !== 'object') return value;
  return new Proxy(value, { get(target, key) {
    if (typeof key === 'symbol' || key === 'toJSON' || key in target || (Array.isArray(target) && !/^\d+$/.test(key))) {
      const got = target[key];
      return typeof key === 'symbol' || typeof got === 'function' ? got : watch(got, Array.isArray(target) ? `${path}[]` : `${path}.${key}`);
    }
    if (!Array.isArray(target)) missing.add(`${path}.${key}`);
    return undefined;
  } });
}
// Everything views.js can show of one state and its lists.
function show(raw) {
  const { state, worlds, backups, scan, settings, log } = Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, watch(v, k)]));
  const now = raw.state.now, ms = now * 1000;
  V.mode(state); V.pollDelay(state, false); V.banners(state, {}, ms); V.noticeLines(state, {}, ms, true);
  V.serverView(state, now, worlds); V.headerView(state, now, '192.0.2.10', false); V.joinView(state, '192.0.2.10');
  V.stopView(state, now, 'x'); V.stopHint(state); V.stopDialog(state); V.steamWays(state); V.steamDialog('switch', state); V.steamCard(settings); V.liveLine(state, now); V.logView(log, 'server'); V.logView(log, 'game');
  V.worldCards(worlds, state).forEach((c) => V.loadDialog(c, state));
  V.importRows(scan, state.job); V.importNow(state.job, scan); V.jobView(state.job);
  const rows = V.backupGroups(backups, worlds, 'all', now).rows;
  V.backupsPlace(state.disk); V.oldBackups(state, 12);
  V.keepEstimate({ list: backups.backups, world: raw.worlds.active, active: raw.worlds.active, name: 'x', keep: 12, extras: true, compressed: true, free: 1e12, reserve: 1e10 });
  V.settingsView(settings); V.serverSettingsView(settings, state); V.multiplayerView(settings, state);
  for (const action of ['load', 'delete', 'backup', 'import', 'cancel', 'move', 'settings', 'upload', 'logs', 'save-stop', 'start-server', 'steam-switch']) V.can(state, action, worlds.worlds[0]);
  return rows.length;
}
const LISTS = { worlds: '/api/worlds', backups: '/api/backups', scan: '/api/import', settings: '/api/settings', log: '/api/log' };
async function read(ask) {
  const raw = { state: (await ask({ path: '/api/state' })).json };
  for (const [k, path] of Object.entries(LISTS)) raw[k] = (await ask({ path })).json;
  show(raw);
  return raw;
}
const post = (ask, path, body = {}) => ask({ method: 'POST', path: `/api/${path}`, body });
async function until(name, ask, done, most = 120) {
  for (let s = 0; s < most; s += 2) {
    const r = await ask({ wait: 2, path: '/api/state' });
    show({ ...await lists(ask), state: r.json });
    if (done(r.json)) return r.json;
  }
  yes(`${name}: within ${most} s`, false);
  return (await ask({ path: '/api/state' })).json;
}
const lists = async (ask) => Object.fromEntries(await Promise.all(Object.entries(LISTS).map(async ([k, path]) => [k, (await ask({ path })).json])));
const running = (s) => s.status.state === 'server-running';
const jobDone = (s) => s.job && !s.job.running;

// ---- the moments
eq('the menu', ['Normal evening', 'First start', 'Nobody online', 'After a cut-off stop', 'Something went wrong'], Object.values(D.MOMENTS).map((m) => m.label));
for (const moment of ['constructor', '__proto__', 'nope', '']) eq(`a moment that is none: '${moment}'`, 'evening', demoAt(D, moment).demo.moment);
for (const moment of Object.keys(D.MOMENTS)) {
  const { ask } = demoAt(D, moment), { worlds, backups } = await read(ask);
  for (const w of worlds.worlds) {
    const n = backups.backups.filter((b) => b.world === w.id && !['activity', 'update'].includes(b.reason)).length;
    yes(`${moment}: ${w.id} has no more backups than Backups to keep`, n <= backups.keep);
  }
  for (const w of worlds.worlds.filter((x) => x.has_save && !x.has_server)) {
    eq(`${moment}: ${w.id} has no .server file, so it never ran here`, [null, 0], [w.last_played, backups.backups.filter((b) => b.world === w.id).length]);
  }
}
{
  const { ask } = demoAt(D, 'evening'), { state } = await read(ask);
  await ask({ wait: 36, path: '/api/state' });
  const [newest] = (await ask({ wait: 9, path: '/api/backups' })).json.backups;
  eq('evening: a timed backup within 45 s', ['hourly', true], [newest.reason, newest.at > state.now]);
}
{ // another Steam account: asked again with players on, the sign-in page, back to the old one, then one that stays
  const { ask } = demoAt(D, 'evening'), who = async () => (await ask({ path: '/api/settings' })).json.steam;
  await read(ask);
  const first = await who();
  eq('steam: a name to show', [true, true], [first.signed_in, first.name.length > 3]);
  eq('steam: nothing to go back to', 409, (await post(ask, 'steam/keep-old')).status);
  eq('steam: players are on', ['players-connected', true], (({ error, players }) => [error, players > 0])((await post(ask, 'steam/switch')).json));
  eq('steam: with force', 200, (await post(ask, 'steam/switch', { force: true })).status);
  const waits = (x) => x.status.state === 'waiting-for-sign-in';
  eq('steam: the way back', { another: false, old: true, asked: false }, (await until('steam: the sign-in page', ask, waits)).steam);
  eq('steam: nobody is signed in there', { signed_in: false, name: '' }, await who());
  await post(ask, 'steam/keep-old');
  await until('steam: runs with the old one', ask, running);
  eq('steam: the old one is back', first, await who());
  await post(ask, 'steam/switch', { force: true });
  await until('steam: the sign-in page again', ask, waits);
  eq('steam: done, nothing to go back to', { another: true, old: false, asked: false }, (await until('steam: runs with the new one', ask, running)).steam);
  yes('steam: another name', (await who()).name !== first.name);
}
{ // during the first download: the same way out, and then the download goes on
  const { ask } = demoAt(D, 'first-start');
  await until('first start: download', ask, (x) => x.status.state === 'game-download');
  await post(ask, 'steam/switch');
  await until('first start: sign-in page', ask, (x) => x.status.state === 'waiting-for-sign-in' && x.steam.old);
  await until('first start: download again', ask, (x) => x.status.state === 'game-download');
  await until('first start: runs', ask, running);
}
{
  const { ask } = demoAt(D, 'evening');
  let { state, worlds } = await read(ask);
  eq('evening: runs, with players', ['tabs', true, 2], [V.mode(state), running(state), state.players.count]);
  eq('evening: several saves, one with combat, one small', [4, 1, true], [worlds.worlds.length, worlds.worlds.filter((w) => w.save.dark_fog).length,
    worlds.worlds.some((w) => w.size < 2e7)]);
  const counts = new Set(), names = new Set(), first = state, backups = (await read(ask)).backups.backups.length;
  let joining = false;
  for (let i = 0; i < 180; i++) {
    ({ state } = await read((x) => ask({ wait: 2, ...x })));
    counts.add(state.players.count);
    for (const p of state.players.list) { if (p.name) names.add(p.name); joining ||= p.status === 'joining'; }
    yes('evening: about 60', state.speed.ups > 55 && state.speed.ups <= 60.5);
  }
  yes('evening: players come and go', counts.size > 1 && names.size > 2 && joining && !counts.has(0));
  const later = await read(ask);
  yes('evening: autosaves go on, and the play time', later.state.speed.at > first.speed.at
    && later.worlds.worlds.find((w) => w.running).save.game_tick > worlds.worlds.find((w) => w.running).save.game_tick);
  yes('evening: a timed backup was made', later.backups.backups[0].reason === 'hourly' && later.backups.backups[0].at > first.now && backups > 20);
  yes('evening: it is in the log', later.log.server.some((x) => x.includes(later.backups.backups[0].name)));
  // A browser tab left alone for two days.
  const after = await ask({ wait: 2 * 86400, path: '/api/state' });
  yes('evening: two days later it still runs', running(after.json));
  yes('evening: the log does not grow for ever', (await ask({ path: '/api/log' })).json.server.length <= 150);
}
{
  const { demo, ask } = demoAt(D, 'first-start');
  const seen = new Set();
  for (let i = 0; i < 15; i++) {       // each read asks six times
    const { state } = await read((x) => ask({ wait: 0.2, ...x }));
    seen.add(state.status.state);
    eq('first start: never a Steam window', false, state.vnc);
  }
  eq('first start: waits a while at the sign-in', 'waiting-for-sign-in', demo.status.state);
  demo.goOn();
  eq('first start: and goes on at once when asked to', 'saving', (await ask({ path: '/api/state' })).json.status.state);
  await until('first start: runs', ask, (s) => { seen.add(s.status.state); return running(s); });
  eq('first start: every step', ['wine-prefix', 'steam-install', 'starting', 'waiting-for-sign-in', 'saving', 'game-download', 'game-move', 'mods', 'server-starting',
    'server-loading', 'server-running'], [...seen]);
  const s = await until('first start: the first autosave', ask, (x) => x.speed && x.speed.at);
  yes('first start: the new game is there', (await ask({ path: '/api/worlds' })).json.worlds[0].has_save && s.players.count > 0);
}
{
  const { ask } = demoAt(D, 'empty');
  const { state } = await read(ask);
  eq('nobody online: paused', ['Paused', 0], [V.serverView(state, state.now, null).speedCard.value, state.players.count]);
  eq('nobody online: old backups can be moved', 2, state.disk.backups.old.count);
  await post(ask, 'backups/move');
  yes('nobody online: the move tells how far it is', (await ask({ wait: 3, path: '/api/state' })).json.job.progress.size > 0);
  const done = await until('nobody online: moved', ask, jobDone);
  eq('nobody online: moved', [2, null], [done.job.result.moved, done.disk.backups.old]);
  eq('nobody online: restart now', 200, (await post(ask, 'restart', { when: 'now' })).status);
  eq('nobody online: it restarts', 'server-starting', (await ask({ path: '/api/state' })).json.status.state);
  await until('nobody online: runs again', ask, running);
}
{
  const { ask } = demoAt(D, 'trouble');
  let { state } = await read(ask);
  eq('trouble: the banner', 'needs-attention', V.banners(state, {}, state.now * 1000)[0].id);
  eq('trouble: try again', 200, (await post(ask, 'worlds/retry')).status);
  await until('trouble: starts', ask, (s) => s.status.state === 'server-loading');
  await until('trouble: and fails again', ask, (s) => s.status.state === 'needs-attention');
  await post(ask, 'settings', { set: { workers: '6' } });
  await post(ask, 'restart', { when: 'idle' });
  await until('trouble: a restart for the settings tries it again, at once', ask, (s) => s.status.state === 'server-loading', 20);
  await until('trouble: and fails again', ask, (s) => s.status.state === 'needs-attention');
  await post(ask, 'worlds/load', { id: 'ancient-halo' });
  state = await until('trouble: another save loads', ask, running);
  eq('trouble: no banner then', [], V.banners(state, {}, state.now * 1000));
  await post(ask, 'worlds/load', { id: 'quarantine-zone', when: 'now', force: true });
  await until('trouble: the broken one does not', ask, (s) => s.world.switch_failed);
  state = await until('trouble: back to the save before', ask, running);
  eq('trouble: back to the save before', ['ancient-halo', ['switch-failed']], [state.world.active, V.banners(state, {}, state.now * 1000).map((b) => b.id)]);
  await post(ask, 'worlds/dismiss');
  const bad = (await ask({ path: '/api/backups' })).json.backups.find((b) => b.world === 'quarantine-zone');
  await post(ask, 'backups/restore', { backup: `quarantine-zone/${bad.name}`, mode: 'over' });
  eq('trouble: rolled back', true, (await until('trouble: rolled back', ask, jobDone)).job.result.done);
  await post(ask, 'worlds/load', { id: 'quarantine-zone', when: 'now', force: true });
  await until('trouble: switches', ask, (s) => s.world.active === 'quarantine-zone');
  await until('trouble: it loads after the roll back', ask, running);
}

// ---- Save and stop
const SAVED = 'Saved and stopped', MAIN = 'ancient-halo';
const isStopped = (s) => s.status.state === 'stopped';
{
  const { ask, now } = demoAt(D, 'evening');
  let s = (await ask({ path: '/api/state' })).json;
  eq('stop: the dialog names the players', true, V.stopDialog(s).text[1].startsWith('2 players are connected'));
  eq('stop: asked twice', [false, true], [(await post(ask, 'stop')).json.already, (await post(ask, 'stop')).json.already]);
  s = (await ask({ path: '/api/state' })).json;
  eq('stop: no second press', [true, false], [s.stop.asked, V.can(s, 'save-stop').ok]);
  const steps = [];
  for (let i = 0; i < 40 && !isStopped(s); i++) {
    s = (await ask({ wait: 0.5, path: '/api/state' })).json;
    const v = V.stopView(s, s.now);
    if (s.status.state === 'stopping') {
      steps.push(v.steps.findIndex((x) => x.mark === 'current'));
      for (const [path, body] of [['start'], ['worlds/load', { id: 'quarantine-zone' }]]) eq(`stop: ${path} meanwhile`, 'busy', (await post(ask, path, body)).json.error);
      eq('stop: restart meanwhile', 'refused', (await post(ask, 'restart', { when: 'now' })).json.error);
      eq('stop: no Load meanwhile', false, V.can(s, 'load', { id: 'quarantine-zone' }).ok);
    }
  }
  eq('stop: its three steps', [0, 1, 2], [...new Set(steps)]);
  const { state, worlds, log } = await read(ask), card = V.stopView(state, state.now, 'Amber'), save = worlds.worlds.find((w) => w.running);
  eq('stop: saved', [SAVED, true, '_lastexit_', '_lastexit_.dsv', save.size, null, null], [card.title, card.start, state.stop.ended.save, save.save.file, state.stop.ended.size,
    state.players, state.speed]);
  yes('stop: when', now() - state.stop.ended.at < 10 && card.lines[0].includes('742 MB'));
  yes('stop: in the log', log.server.some((x) => x.includes('Stop: Saved and stopped')));
  yes('stop: stays so', isStopped((await ask({ wait: 7200, path: '/api/state' })).json));
  eq('stopped: no restart', 'The server is stopped; the settings apply when it starts.', (await post(ask, 'restart', { when: 'idle' })).json.message);
  await post(ask, 'backups/now');
  await until('stopped: a backup', ask, jobDone);
  eq('start: pressed twice', [false, true], [(await post(ask, 'start')).json.already, (await post(ask, 'start')).json.already]);
  s = await until('start', ask, running);
  eq('start: the same save', [MAIN, null], [s.world.active, s.stop.ended]);
  await until('start: players come back', ask, (x) => x.players.count > 1, 400);
}
{ // another save: chosen only (it loads at Start server), and at once; and a roll back
  const { ask } = demoAt(D, 'evening');
  const stop = async () => { await post(ask, 'stop'); return until('stop', ask, isStopped); };
  await stop();
  await post(ask, 'worlds/load', { id: 'quarantine-zone' });
  let s = (await ask({ wait: 120, path: '/api/state' })).json;
  eq('stopped: a save only chosen waits', [true, 'quarantine-zone is waiting to load'], [isStopped(s), V.goingView(s).title]);
  await post(ask, 'start');
  s = await until('stopped: the chosen save', ask, running);
  eq('stopped: the chosen save', ['quarantine-zone', null], [s.world.active, s.world.request]);
  await stop();
  await post(ask, 'worlds/load', { id: 'silent-cartographer', when: 'now' });
  eq('stopped: load now', 'silent-cartographer', (await until('stopped: load now', ask, running)).world.active);
  await stop();
  const { backups } = (await ask({ path: '/api/backups' })).json, b = backups.find((x) => x.world === 'silent-cartographer');
  await post(ask, 'backups/restore', { backup: `silent-cartographer/${b.name}`, mode: 'over', when: 'now' });
  await until('stopped: roll back', ask, running);
  const w = (await ask({ path: '/api/worlds' })).json.worlds.find((x) => x.running);
  yes('stopped: rolled back', w.save.file.startsWith('restored-'));
}
// Asked for in the second before the stop begins, or waiting already: Save and stop wins, and the start does it.
for (const [path, body, ends] of [['worlds/load', { id: 'quarantine-zone', when: 'now', force: true }, running], ['worlds/load', { id: 'quarantine-zone' }, isStopped],
  ['restart', { when: 'idle' }, isStopped]]) {
  for (const first of [true, false]) {
    if (first && ends === running) continue;           // refused then, see below
    const { ask, demo } = demoAt(D, 'evening'), name = `stop ${first ? 'after' : 'before'} ${path} ${body.when || 'idle'}`;
    if (first) await post(ask, path, body);
    eq(name, 200, (await post(ask, 'stop')).status);
    if (!first) eq(name, 200, (await post(ask, path, body)).status);
    eq(`${name}: no note that it comes in a moment`, false, demo.idleSoon);
    let s = await until(name, ask, (x) => isStopped(x) || x.world.active === body.id);    // asked for "now": it starts at once
    s = (await ask({ wait: 60, path: '/api/state' })).json;
    eq(name, true, ends(s));
    if (isStopped(s)) { await post(ask, 'start'); s = await until(name, ask, running); }
    eq(name, [body.id || MAIN, null, null], [s.world.active, s.world.request, (await ask({ path: '/api/settings' })).json.restart]);
  }
}
{ // refused, with the same reason as the page's
  const refused = async (name, ask, code) => {
    const r = await post(ask, 'stop'), s = (await ask({ path: '/api/state' })).json;
    eq(`stop, ${name}`, [409, code, false], [r.status, r.json.error, V.can(s, 'save-stop').ok]);
  };
  await refused('no save runs', demoAt(D, 'trouble').ask, 'refused');
  await refused('first start', demoAt(D, 'first-start').ask, 'refused');
  const { ask } = demoAt(D, 'evening');
  await post(ask, 'worlds/load', { id: 'quarantine-zone', when: 'now', force: true });
  await refused('a switch asked for', ask, 'busy');
  await until('switching', ask, (s) => s.status.state === 'switching');
  await refused('switching', ask, 'busy');
  await until('loading', ask, (s) => s.status.state === 'server-loading');
  await refused('loading', ask, 'refused');
  await until('runs', ask, running);
  const [b] = (await ask({ path: '/api/backups' })).json.backups;
  await post(ask, 'backups/restore', { backup: `${b.world}/${b.name}`, mode: 'new', id: 'a-copy' });
  await refused('a restore runs', ask, 'job-running');
}
{ // the banner after a stop that was cut off
  const { ask } = demoAt(D, 'cut-off'), banner = (s) => V.banners(s, {}, s.now * 1000).map((b) => b.id);
  const { state, log } = await read(ask), n = state.stop.note;
  eq('cut off: the banner', [['stop-cut'], true], [banner(state), running(state)]);
  yes('cut off: its times fit', n.save_at < n.requested && n.requested < state.speed.running_since && n.requested - n.save_at === n.lost);
  yes('cut off: in the log', log.server.some((x) => x.includes('the last stop was cut off')));
  await post(ask, 'stop');
  await until('cut off: stopped', ask, isStopped);
  await post(ask, 'start');
  eq('cut off: gone after a stop that saved', [], banner(await until('cut off: starts', ask, running)));
  const { ask: again } = demoAt(D, 'cut-off');
  await post(again, 'stop/dismiss');
  eq('cut off: dismissed', [], banner((await again({ path: '/api/state' })).json));
}

// ---- in the middle of a switch
for (const wait of [0, 0.6, 1, 1.6, 2.2, 3, 4]) {
  const { ask } = demoAt(D, 'trouble'), name = `try again ${wait} s after Load`;
  await post(ask, 'worlds/load', { id: 'ancient-halo', when: 'now' });
  eq(name, 200, (await ask({ wait, method: 'POST', path: '/api/worlds/retry', body: {} })).status);
  const s = await until(name, ask, running);
  eq(name, ['ancient-halo', null, null], [s.world.active, s.world.request, s.world.needs_attention]);
}
{
  const { ask } = demoAt(D, 'evening');
  await post(ask, 'worlds/load', { id: 'quarantine-zone' });
  await ask({ wait: 13, method: 'POST', path: '/api/worlds/cancel', body: {} });
  for (let i = 0; i < 200; i++) {
    const { speed } = (await ask({ wait: 3, path: '/api/state' })).json;
    yes('canceled after 13 s: the speed stays', speed.ups > 58 && speed.ups <= 60);
  }
}
// Cancel at every second: before the stop and during it nothing is switched, later it is refused.
for (const [moment, when, active] of [['empty', 'idle', 'ancient-halo'], ['evening', 'now', 'ancient-halo'], ['trouble', 'now', 'quarantine-zone']]) {
  const to = active === 'quarantine-zone' ? 'silent-cartographer' : 'quarantine-zone', answers = new Set();
  for (let wait = 0; wait < 30; wait++) {
    const { ask } = demoAt(D, moment), name = `${moment}: cancel ${wait} s after Load`;
    await post(ask, 'worlds/load', { id: to, when, force: true });
    const r = await ask({ wait, method: 'POST', path: '/api/worlds/cancel', body: {} });
    answers.add(r.json.error || r.json.cancelled);
    if (r.json.cancelled) eq(`${name}, then the save can go`, 200, (await post(ask, 'worlds/delete', { id: to, confirm: to })).status);
    await ask({ wait: 60, path: '/api/state' });
    const { state } = await read(ask);
    eq(name, [r.json.cancelled ? active : to, null, r.json.cancelled && moment === 'trouble' ? 'needs-attention' : 'server-running'],
      [state.world.active, state.world.request, state.status.state]);
  }
  eq(`${moment}: cancel, every answer`, ['busy', false, true], [...answers].sort());
}

// ---- the page's own script: the Server log stops while the setup view is on the page, and goes on after it
for (const [moment, seconds] of [['first-start', 120], ['empty', 60]]) {
  const page = await openPage(D, moment);
  if (moment === 'empty') {                // a changed list of mods: the setup view comes back at the restart
    await page.run(5);
    await page.demo.handle('POST', '/api/settings', SENT.post, JSON.stringify({ set: { mods: ['Someone-CoolMod'] } }));
    await page.demo.handle('POST', '/api/restart', SENT.post, JSON.stringify({ when: 'now' }));
  }
  let setup = false;
  for (let s = 0; s < seconds; s++) { await page.run(1); setup ||= !page.$('setup-view').hidden; }
  eq(`${moment}: the setup view, then the tabs with the log up to now`, [true, true, page.demo.lines.at(-1)],
    [setup, !page.$('tabs-view').hidden, page.find('pre').textContent.split('\n').at(-1)]);
  page.close();
}

// ---- the page's own script: Feedback opens and closes, in the header and on the setup page, and its log download says how it went
for (const [moment, id, seconds] of [['evening', 'hdr-feedback', 3], ['first-start', 'setup-feedback', 3]]) {
  const page = await openPage(D, moment);
  await page.run(seconds);
  const [button, menu] = page.$(id).children, shown = () => [button.getAttribute('aria-expanded'), menu.hidden];
  const links = menu.querySelectorAll('a');
  eq(`${moment}: feedback is closed at first`, ['false', true], shown());
  button.click();
  eq(`${moment}: feedback opens`, ['true', false], shown());
  eq(`${moment}: every feedback link opens a new tab that knows nothing of this one`, [3, true],
    [links.length, links.every((a) => a.getAttribute('target') === '_blank' && a.getAttribute('rel') === 'noopener noreferrer')]);
  menu.querySelectorAll('button')[0].click();
  // The file is packed by node itself, which takes as long as it takes.
  const said = () => menu.querySelectorAll('p')[0].textContent;
  for (let i = 0; i < 20000 && said().startsWith('Preparing'); i++) await new Promise((ok) => setImmediate(ok));
  yes(`${moment}: the logs are saved, and the list says so (${said()})`, /^Saved dsp-nebula-logs-.*Attach it/.test(said()));
  links[0].click();
  eq(`${moment}: feedback closes after a link`, ['false', true], shown());
  page.close();
}

// ---- the page's own script: what is typed into a setting stays through the redraws until it is saved, also after a refusal
{
  const page = await openPage(D, 'evening');
  const shown = () => page.$('tab-settings');
  const labelled = (text) => shown().querySelectorAll('input').concat(shown().querySelectorAll('textarea')).find((x) => x.attrs['aria-label'] === text);
  const boxOf = (text) => shown().querySelectorAll('.setting').find((x) => x.querySelector('.label')?.textContent === text).querySelector('input');
  const press = async (text) => { shown().querySelectorAll('button').find((x) => x.textContent === text).click(); await page.run(3); };
  const redrawn = async () => { const old = labelled('Extra mods'); await page.run(130); return labelled('Extra mods') !== old; };
  const refused = () => page.$('note').className.includes('bad');
  page.$('tabbtn-settings').click();
  await page.run(3);
  const pause = boxOf('Pause when nobody is on').checked;
  labelled('Extra mods').enter('Author-Typed');
  labelled('Join password').enter('typed-pass');
  boxOf('Pause when nobody is on').tick(!pause);
  labelled('New PIN').enter('2468');
  const fields = () => [labelled('Extra mods').value, labelled('Join password').value, boxOf('Pause when nobody is on').checked, labelled('New PIN').value];
  const typed = fields();
  eq('typed settings: still there after a redraw', [true, typed], [await redrawn(), fields()]);
  labelled('Extra mods').enter('not a mod');
  await press('Save mods');
  eq('typed settings: a refused list stays, to be put right', [true, true, 'not a mod'], [refused(), await redrawn(), labelled('Extra mods').value]);
  labelled('Extra mods').enter('Author-One  Author-Two');
  await press('Save mods');
  eq('typed settings: a saved list is shown as it was saved', [false, 'Author-One\nAuthor-Two'], [refused(), labelled('Extra mods').value]);
  await page.demo.handle('POST', '/api/settings', SENT.post, JSON.stringify({ set: { mods: ['Author-Three'] } }));
  await page.run(10);
  eq('typed settings: and follows a change made elsewhere', 'Author-Three', labelled('Extra mods').value);
  await press('Save multiplayer settings');
  eq('typed settings: a saved password leaves its field, a saved switch stays', [false, '', !pause],
    [refused(), labelled('Join password').value, boxOf('Pause when nobody is on').checked]);
  labelled('Join password').enter('another-pass');
  await press('Save multiplayer settings');
  eq('typed settings: a changed password too, though the page looks the same', [false, ''], [refused(), labelled('Join password').value]);
  await press('Set PIN');
  eq('typed settings: a saved PIN leaves its field', [false, ''], [refused(), labelled('New PIN').value]);
  page.close();
}

// ---- the page's own script: the container gives no answer. The tabs say so and that they show what was before; when
// answers come again all is as before, also a tab opened meanwhile. A computer that slept gets no false alarm.
{
  const page = await openPage(D, 'empty'), badge = () => page.$('hdr-badge-text').textContent;
  const banner = () => page.$('banners').textContent, facts = () => page.$('hdr-facts').textContent;
  await page.run(5);
  page.net.down = true;
  await page.run(12);
  eq('no answer: not after one miss', ['Running', ''], [badge(), banner()]);
  await page.run(20);
  eq('no answer: the badge, the banner, no uptime and no next backup', ['No answer', true, '192.0.2.10 · port 8469'],
    [badge(), banner().startsWith('No answer from the container'), facts()]);
  page.$('tabbtn-backups').click();
  await page.run(5);
  page.net.down = false;
  await page.run(5);
  eq('answers again: as before, and the tab opened meanwhile is there', ['Running', '', true, true],
    [badge(), banner(), facts().includes(' · up 4h'), page.$('tab-backups').querySelectorAll('.backup').length > 3]);
  // Its network goes first, then it sleeps, and after it wakes the network needs some seconds.
  await page.run(5);
  page.net.down = true;
  await page.run(14);
  page.sleep(8 * 3600);
  await page.run(12);
  eq('after a sleep: no false alarm', ['Running', ''], [badge(), banner()]);
  page.net.down = false;
  await page.run(10);
  eq('after a sleep: goes on', ['Running', ''], [badge(), banner()]);
  page.close();
}
// Breaks too short for that: between two polls, and with one or two missed. A tab opened meanwhile fills too.
for (const seconds of [1, 12]) {
  const page = await openPage(D, 'empty');
  await page.run(5);
  page.net.down = true;
  page.$('tabbtn-settings').click();
  await page.run(seconds);
  page.net.down = false;
  await page.run(12);
  eq(`no answer for ${seconds} s: the tab opened meanwhile is there`, ['Running', true],
    [page.$('hdr-badge-text').textContent, page.$('tab-settings').textContent.includes('CPU cores')]);
  page.close();
}
{ // The setup page of a container without the WebUI closes by itself once the setup is done: its last message stays.
  const page = await openPage(D, 'evening'), handle = page.demo.handle.bind(page.demo);
  page.demo.handle = async (...x) => {
    const got = await handle(...x);
    if (x[1] === '/api/state') got.json = { ...got.json, webui: 'setup-only' };
    return got;
  };
  await page.run(12);
  page.net.down = true;
  await page.run(60);
  eq('setup only: "you can close this page" stays', [false, true], [page.$('setup-view').hidden, page.$('status').textContent.endsWith('You can close this page.')]);
  page.close();
}
{ // While the state changes the page asks every 2 seconds: three misses are only 4 seconds then.
  const page = await openPage(D, 'trouble'), badge = () => page.$('hdr-badge-text').textContent;
  await page.run(3);
  eq('trouble: said once on the Server tab, in the red note', [1, 0], [page.$('banners').querySelectorAll('.bad').length, page.$('tab-server').querySelectorAll('.state').length]);
  await page.demo.handle('POST', '/api/worlds/retry', SENT.post, '{}');
  await page.run(11);
  page.net.down = true;
  await page.run(8);
  eq('no answer: not within some seconds', 'Starting', badge());
  await page.run(12);
  eq('no answer: then it is told', 'No answer', badge());
  page.close();
}

// ---- the page's own script: another Steam account. The keyboard goes along to the sign-in page, and the way back is in Settings as
// long as the old account waits, also when the server could not load its save.
{
  const page = await openPage(D, 'empty');
  const card = () => page.$('steam-account'), labels = () => card().querySelectorAll('button').map((b) => b.textContent);
  const press = (text) => card().querySelectorAll('button').find((b) => b.textContent === text);
  page.$('tabbtn-settings').click();
  await page.run(3);
  eq('steam card: nothing to go back to', ['Use another Steam account'], labels());
  press('Use another Steam account').click();
  page.$('dlg').querySelector('form').fire('submit');
  for (let i = 0; i < 60 && page.$('setup-view').hidden; i++) await page.run(1);
  eq('steam: the sign-in page has the keyboard', [false, 'setup-title'], [page.$('setup-view').hidden, document.activeElement.id]);
  page.close();
}
{
  const page = await openPage(D, 'trouble');
  page.demo.steam.old = 'TheOldOne';
  page.$('tabbtn-settings').click();
  await page.run(12);
  const back = page.$('steam-account').querySelectorAll('button').find((b) => b.textContent === 'Keep the old account');
  eq('steam card: the way back while a save needs attention', false, !back || back.disabled);
  back?.click();
  page.$('dlg').querySelector('form')?.fire('submit');
  await page.run(12);
  eq('steam card: it is asked for', 'TheOldOne', page.demo.steam.name);
  page.close();
}

// ---- the page's own script: the lists were refused without the PIN. Once it is accepted the open tab fills by itself.
{
  const page = await openPage(D, 'evening'), handle = page.demo.handle.bind(page.demo);
  await handle('POST', '/api/pin', SENT.post, JSON.stringify({ new: '2468' }));
  await handle('POST', '/api/logout', SENT.post, '{}');
  let out = true;            // opened by a name that is not local: as need_readable in bin/dsp-web
  page.demo.handle = async (method, path, ...x) => {
    if (out && method === 'GET' && ['/api/settings', '/api/worlds', '/api/backups', '/api/import'].includes(path)) return { status: 403, headers: {}, json: { ok: false, error: 'host' } };
    const got = await handle(method, path, ...x);
    if (path === '/api/login' && got.status === 200) out = false;
    if (path === '/api/state') got.json = { ...got.json, rev: 5 };      // signing in changes nothing in it
    return got;
  };
  page.$('tabbtn-settings').click();
  await page.run(12);
  eq('without the PIN', 'Loading…', page.$('tab-settings').textContent);
  page.$('login-btn').click();
  page.$('dlg').querySelector('input').value = '2468';
  page.$('dlg').querySelector('form').fire('submit');
  await page.run(3);
  eq('with the PIN: the settings are there', true, page.$('tab-settings').textContent.includes('CPU cores'));
  page.close();
}

// ---- the page's own script: the CPU cores, by clicks: what is ticked, what is said and what is sent
{
  const page = await openPage(D, 'evening'), sent = [], handle = page.demo.handle.bind(page.demo);
  page.demo.handle = async (method, path, headers, body) => { if (method === 'POST') sent.push([path, JSON.parse(body)]); return handle(method, path, headers, body); };
  page.$('tabbtn-settings').click();
  await page.run(3);
  const row = () => page.$('setting-workers'), say = () => row().querySelectorAll('p').findLast((p) => ['live-value', 'warn-text'].includes(p.className)).textContent;
  const ticked = () => row().querySelectorAll('input').filter((x) => x.checked).length, tiles = () => row().querySelectorAll('.core');
  const press = (text, box = row()) => box.querySelectorAll('button').find((b) => b.textContent === text).click();
  const choose = (mode) => { const el = row().querySelector('select'); el.value = mode; el.fire('change'); };
  const save = async () => { sent.length = 0; press('Save game settings', page.$('card-game')); await page.run(3); return sent.map(([path, body]) => [path, body.set.workers]); };
  // The stand-in for a list does not take the value of its chosen entry by itself.
  const settle = () => { const el = row().querySelector('select'); el.value = el.querySelectorAll('option').find((o) => 'selected' in o.attrs).value; el.fire('change'); };
  settle();
  eq('cores: Auto', [true, 'Auto now: the 8 cores (16 CPU threads) this container may use.'], [page.find('.cores-pick').hidden, say()]);
  choose('manual');
  eq('cores: Manual begins with all', [false, 8, 16, 'Chosen: 8 of 8 cores (16 of 16 CPU threads).'], [page.find('.cores-pick').hidden, tiles().length, ticked(), say()]);
  eq('cores: a tile, as it is read out', ['Both', 'Both: CPU 0 and HT 12', 'CPU 0', 'HT 12, hyperthread of CPU 0'],
    [tiles()[0].children[0].textContent, tiles()[0].children[0].getAttribute('aria-label'), ...tiles()[0].querySelectorAll('input').map((x) => x.getAttribute('aria-label'))]);
  press('Untick all');
  eq('cores: Untick all', [0, 'Tick at least one core, or choose Auto.'], [ticked(), say()]);
  eq('cores: nothing ticked is not sent', [[], 'CPU cores: tick at least one core, or choose Auto'], [await save(), page.$('note').textContent]);
  const pressed = () => tiles().slice(0, 3).map((t) => t.children[0].getAttribute('aria-pressed')).join();
  press('Both', tiles()[0]);
  tiles()[1].querySelectorAll('input')[1].tick(true);
  eq('cores: both of a core, and one box', [3, 'true,mixed,false', 'Chosen: 2 of 8 cores (3 of 16 CPU threads).'], [ticked(), pressed(), say()]);
  press('Both', tiles()[1]);
  eq('cores: Both of a half ticked core ticks the rest', [4, 'true,true,false'], [ticked(), pressed()]);
  press('Both', tiles()[0]);
  eq('cores: and of a ticked one unticks both', [2, 'false,true,false'], [ticked(), pressed()]);
  choose('auto');
  choose('manual');
  eq('cores: Auto and back, the ticks are still there', 2, ticked());
  const before = tiles()[0];
  await handle('POST', '/api/settings', SENT.post, JSON.stringify({ set: { stop_wait: 100 } }));
  await page.run(12);
  eq('cores: the page drew itself anew, the ticks are still there', [false, 2, 'Chosen: 1 of 8 cores (2 of 16 CPU threads).'], [before === tiles()[0], ticked(), say()]);
  settle();
  eq('cores: saved', [['/api/settings', 'cpus:1,13']], await save());
  eq('cores: as stored', ['cpus:1,13', 2, true], [page.demo.settings.get('workers'), ticked(), page.$('card-game').textContent.includes('Changed since the server started: CPU cores.')]);
  settle();
  eq('cores: saved again: nothing changed', [[], 'Nothing changed.'], [await save(), page.$('note').textContent]);
  page.close();
}

// ---- the page's own script: the tiles of other CPUs, and of a setting that a variable fixes
for (const [name, cores, isolated, fixed, both, starts, ticks] of [
  ['numbered in pairs', [[0, 1], [2, 3], [4, 5]], [], '', ['Both: CPU 0 and HT 1', 'Both: CPU 2 and HT 3', 'Both: CPU 4 and HT 5'], [], 2],
  ['two kinds of cores', [[0, 1], [2, 3], [4], [5], [6]], [], '', ['Both: CPU 0 and HT 1', 'Both: CPU 2 and HT 3'], [2], 2],
  ['the other thread not here', [[0, 4], [1], [2, 6]], [], '', ['Both: CPU 0 and HT 4', 'Both: CPU 2 and HT 6'], [], 2],
  ['no hyperthreads', [[0], [1], [2]], [], '', [], [], 2],
  ['isolated ones', [[0, 4], [1, 5]], [2, 3, 6, 7], '', ['Both: CPU 0 and HT 4', 'Both: CPU 1 and HT 5'], [], 2],
  ['fixed', [[0, 4], [1, 5]], [], 'WORKERS', [], [], 0],
]) {
  const page = await openPage(D, 'evening'), cpus = page.demo.cpus.bind(page.demo), show = page.demo.settingsShow.bind(page.demo);
  page.demo.cpus = () => ({ ...cpus(), cores, isolated, allowed: 8, host: 8 });
  page.demo.settingsShow = () => ({ ...show(), fixed: fixed ? { workers: fixed } : {} });
  page.$('tabbtn-settings').click();
  await page.run(3);
  const tiles = page.all('.core'), buttons = page.find('.cores-pick').querySelectorAll('button');
  eq(`cores: ${name}`, [both, starts, ticks], [buttons.filter((b) => b.textContent === 'Both').map((b) => b.getAttribute('aria-label')),
    tiles.flatMap((t, i) => (t.className.split(' ').includes('row') ? [i] : [])), buttons.filter((b) => /ick all$/.test(b.textContent)).length]);
  page.close();
}

// ---- the page's own script: Check backup. How it went is told at the button too, not only in the card above the list.
{
  const page = await openPage(D, 'evening'), note = () => page.$('note').textContent, handle = page.demo.handle.bind(page.demo);
  const button = () => page.$('tab-backups').querySelectorAll('button').filter((b) => b.textContent === 'Check backup')[5], when = () => page.all('.b-when')[5].children[0].textContent;
  const focus = () => globalThis.document.activeElement;
  const check = async () => { button().focus(); button().click(); await page.run(1); };
  page.$('tabbtn-backups').click();
  await page.run(3);
  await check();
  eq('check: started, its button grayed out', ['Check started. The result shows here and at the top of this tab.', 'BODY'], [note(), focus().tagName]);
  await page.run(8);
  const said = (word) => `The backup from ${when().replace(/^\w+day,/, (x) => x.toLowerCase())} is ${word}.`;
  eq('check: good', [said('good'), true, true], [note(), page.find('.job').textContent.startsWith(`Check backup: ${when()} ${page.demo.job.label}`), page.find('.job').textContent.includes('This backup is good')]);
  eq('check: the button that was pressed has the focus again', true, focus() === button());
  let bad = false;
  page.demo.handle = async (method, path, ...x) => {
    const got = await handle(method, path, ...x);
    const job = path === '/api/state' && got.json.job;
    if (bad && job && !job.running) got.json = { ...got.json, job: { ...job, exit: 2, result: { ok: false, error: 'damaged', message: 'Backups: x is damaged' } } };
    return got;
  };
  await check();
  bad = true;
  page.$('tab-backups').querySelectorAll('button').find((b) => b.textContent === '24 h').focus();
  await page.run(30);
  eq('check: damaged: said until something else is done', [`${said('damaged')} What to do now is at the top of the Backups tab.`, 'note-line bad', true],
    [note(), page.$('note').className, page.find('.job').textContent.includes('What the check found: x is damaged')]);
  eq('check: the focus stays where it was put meanwhile', '24 h', focus().textContent);
  page.close();
}

// ---- the page's own script: Import and load, now, with players on: asked once more, then it is loaded
{
  const page = await openPage(D, 'evening'), dlg = page.$('dlg');
  const send = async () => { dlg.querySelector('form').fire('submit'); await page.run(1); };
  const file = new Blob(D.files.sampleSave({ name: 'Paper Lantern', seed: 7, stars: 32, tick: 2_950_000, version: '0.10.35.29659', savedMs: 1_799_990_000_000, size: 3_000_000 }));
  await page.demo.handle('POST', '/api/upload?name=Paper%20Lantern.dsv&mtime=1799990000000', SENT.upload, file);
  page.$('tabbtn-saves').click();
  await page.run(3);
  page.$('tab-saves').querySelectorAll('button').find((x) => x.textContent === 'Import and load').click();
  for (const x of dlg.querySelectorAll('input')) x.checked = x.value === 'now';
  await send();
  eq('import and load now: players are on, so it asks', [true, 'Players are connected'], [dlg.open, dlg.querySelector('form').children[0].textContent]);
  await send();
  await page.run(10);
  eq('import and load now: imported, and it loads', ['Imported as save paper-lantern. Loading it now... The mecha in this save came along. After joining, type /playerdata load mecha in the chat, before picking anything up: it replaces the bag.', 'switching'],
    [page.$('tab-saves').querySelector('.now-text').children[0].textContent, page.demo.status.state]);
  page.close();
}

// ---- the page's own script: the line of a save on its way in (drawGoing)
{
  const open = async () => {
    const page = await openPage(D, 'evening'), handle = page.demo.handle.bind(page.demo), o = { page, change: (s) => s };
    page.demo.handle = async (method, path, ...more) => {
      const got = await handle(method, path, ...more);
      if (path === '/api/state') got.json = o.change(structuredClone(got.json));
      return got;
    };
    page.$('tabbtn-saves').click();
    await page.run(3);
    return o;
  };
  const buttons = (page) => page.$('going').querySelectorAll('button').filter((b) => !b.hidden);
  const text = (page) => page.$('going').querySelector('.going-text').textContent;
  { // a player leaves meanwhile, then the PIN is entered: the words and the buttons change, the elements stay (focus, a click under way)
    const o = await open(), { page } = o;
    let count = 2, writable = false;
    o.change = (s) => { s.world.request = { action: 'switch', to: 'lone-wolf', when: 'idle' }; s.players = { count }; s.auth = { ...s.auth, writable, why_readonly: writable ? '' : 'pin' }; return s; };
    await page.run(12);
    const before = buttons(page), off = before.map((b) => [b.textContent, b.disabled]), said = text(page);
    count = 0;
    writable = true;
    await page.run(12);
    const after = buttons(page);
    eq('going: read-only: grayed out, and not anymore after the PIN', [[['Load now', true], ['Cancel', true]], [['Load now', false], ['Cancel', false]]], [off, after.map((b) => [b.textContent, b.disabled])]);
    eq('going: the words follow the players', [true, true], [said.includes('2 players are connected'), text(page).includes('Nobody is connected')]);
    yes('going: the buttons stay the same elements', before.length === 2 && before.every((b, i) => b === after[i]));
    page.close();
  }
  { // a roll back keeps its name until the save runs: the server drops the request once it is carried out, and then only starts
    const o = await open(), { page } = o, main = page.demo.active, title = () => page.$('going').querySelector('b').textContent;
    let status = null, more = {};
    o.change = (s) => { if (status) Object.assign(s, { status: { ...s.status, switching: '', ...status }, world: { ...s.world, pending_load: null, ...more } }); return s; };
    const told = [];
    for (const [state, detail, request] of [['switching', 'Saving before the restore', { action: 'restore', backup: `${main}/x`, when: 'now' }],
      ['server-starting', 'Getting ready to start', null], ['server-loading', 'Loading the save', null]]) {
      status = { state, detail };
      more = { request };
      await page.run(12);          // a server that just runs is asked every ten seconds
      told.push(title());
    }
    eq('going: a roll back is called that until it has loaded', Array(3).fill(`Rolling back ${main}`), told);
    status = { state: 'server-running', detail: '' };
    await page.run(4);
    status = { state: 'server-starting', detail: 'Getting ready to start' };
    await page.run(12);
    eq('going: a later start is not', 'The server is starting', title());
    page.close();
  }
  { // the time is that of the whole load, also when a step begins a count of its own; the connection goes, then the save runs
    const o = await open(), { page } = o;
    let status = null, more = {};
    o.change = (s) => { if (status) Object.assign(s, { status: { ...s.status, ...status }, world: { ...s.world, ...more } }); return s; };
    const t0 = Math.floor(page.demo.seconds), time = () => page.$('going').querySelector('.going-time').textContent;
    status = { state: 'switching', detail: 'Saving before the switch', step_since: t0 };
    more = { request: { action: 'switch', to: 'lone-wolf', when: 'now' } };
    await page.run(20);
    more = { request: null, active: 'lone-wolf', pending_load: { world: 'lone-wolf', since: t0 + 15 } };
    status = { state: 'server-loading', detail: 'Loading the save lone-wolf (2.3 GB)', step_since: t0 + 19 };
    await page.run(6);
    yes(`going: one time for the whole load (${time()})`, /^(2[4-9]|3\d) s$/.test(time()));
    page.net.down = true;
    await page.run(25);
    yes('going: nothing is called loaded while there is no answer', page.$('note').hidden || !page.$('note').textContent.includes('is loaded'));
    page.net.down = false;
    status = { state: 'server-running', detail: '' };
    more = { request: null, active: 'lone-wolf', pending_load: null };
    await page.run(4);
    eq('going: it says when players can join, and goes', [true, 'lone-wolf is loaded. Players can join.'], [page.$('going').hidden, page.$('note').textContent]);
    page.close();
  }
}

// ---- everything the page can press
{
  const { demo, ask } = demoAt(D, 'evening');
  await post(ask, 'worlds/load', { id: 'quarantine-zone' });
  let s = (await ask({ path: '/api/state' })).json;
  eq('load when idle: waits, with Cancel', ['idle', true], [s.world.request.when, V.can(s, 'cancel').ok]);
  await post(ask, 'worlds/cancel');
  await until('load when idle: canceled, players come back', ask, (x) => !x.world.request && x.players.count > 1, 400);
  // A restart and a switch asked for together: the one start does both, and nothing stays pending.
  await post(ask, 'settings', { set: { workers: '6', mods: ['Author-ModName'] } });
  await post(ask, 'restart', { when: 'idle' });
  await post(ask, 'worlds/load', { id: 'quarantine-zone' });
  const seen = new Set();
  s = await until('load when idle', ask, (x) => { seen.add(x.status.state); return x.world.active === 'quarantine-zone' && running(x); }, 200);
  yes('load when idle: steps', ['switching', 'server-starting', 'mods', 'server-loading'].every((x) => seen.has(x)));
  let set = (await ask({ path: '/api/settings' })).json;
  eq('a restart takes the settings over', [[], false, null, ['Author-ModName']], [set.pending_restart, set.restart_needed, set.restart, set.mods_installed]);
  // A switch while the server is still starting.
  await post(ask, 'worlds/load', { id: 'silent-cartographer', when: 'now', force: true });
  await until('switch: starts', ask, (x) => x.status.state === 'server-starting');
  await post(ask, 'worlds/load', { id: 'lone-wolf' });
  s = await until('switch asked for during a start', ask, (x) => x.world.active === 'lone-wolf' && running(x), 200);
  eq('switch: the way it came', 'silent-cartographer', s.world.previous);

  const made = await post(ask, 'worlds/new');
  yes('new save: a galaxy name', V.validId(made.json.id));
  await post(ask, 'worlds/load', { id: made.json.id, when: 'now', force: true });
  s = await until('new save: loads', ask, (x) => x.world.active === made.json.id && running(x));
  await until('new save: its first autosave', ask, (x) => x.speed && x.speed.at, 200);

  const at = 1_799_990_000_000, size = 3_000_000;
  const parts = D.files.sampleSave({ name: 'Paper Lantern', seed: 7, stars: 32, tick: 2_950_000, version: '0.10.35.29659', savedMs: at, size });
  const file = new Blob(parts);
  eq('the sample save: its size', size, file.size);
  const head = V.readSaveHeader(new Uint8Array(await file.slice(0, V.HEADER_BYTES).arrayBuffer()), file.size);
  eq('the sample save: whole, for the page', [true, 2_950_000], [head.complete, head.tick]);
  const up = (name, blob) => ask({ method: 'POST', path: `/api/upload?name=${encodeURIComponent(name)}&mtime=${at}`, file: blob });
  eq('upload', [200, true], await up('Paper Lantern.server', new Blob(['x'])).then((r) => [r.status, r.json.ok]));
  eq('upload', [200, true], await up('Paper Lantern.dsv', file).then((r) => [r.status, r.json.ok]));
  eq('upload: twice', 'exists', (await up('Paper Lantern.dsv', file)).json.error);
  eq('upload: something else', 'not-a-save', (await up('x.dsv', new Blob(['PK and more']))).json.error);
  const set1 = (await read(ask)).scan.sets[0];
  eq('import list', ['Paper Lantern', 'ok', 'paper-lantern', 7, 32], [set1.save.game_name, set1.status, set1.suggested_id, set1.save.galaxy_seed, set1.save.star_count]);
  await post(ask, 'import', { name: 'Paper Lantern', id: 'paper-lantern', load: 'no' });
  eq('one long action at a time', 'job-running', (await post(ask, 'backups/now')).json.error);
  eq('import', 'paper-lantern', (await until('import', ask, jobDone)).job.result.id);
  // The load asked for with an import is refused: players are on. The save is imported all the same.
  await until('import and load: players are on', ask, (x) => x.players.count > 0, 400);
  await up('Paper Lantern.dsv', file);
  await post(ask, 'import', { name: 'Paper Lantern', id: 'lantern-two', load: 'now' });
  const unloaded = (await until('import, not loaded', ask, jobDone)).job.result;
  eq('import, not loaded', [true, 'lantern-two', false, 'players-connected', true], [unloaded.ok, unloaded.id, 'load' in unloaded, unloaded.load_error.error,
    (await read(ask)).worlds.worlds.some((w) => w.id === 'lantern-two')]);

  // Backups to keep, and a copy.
  await post(ask, 'settings', { set: { backup_keep: 2, backup_compression: 0 } });
  for (let i = 0; i < 3; i++) { await post(ask, 'backups/now'); await until('backup', ask, jobDone); }
  const list = (await read(ask)).backups.backups.filter((b) => b.world === made.json.id);
  eq('backups to keep: 2', [2, false], [list.length, list[0].compressed]);
  await post(ask, 'backups/restore', { backup: `${made.json.id}/${list[0].name}`, mode: 'new', id: 'a-copy' });
  eq('restore as a copy', 'a-copy', (await until('restore', ask, jobDone)).job.result.id);
  await post(ask, 'backups/restore', { backup: `${made.json.id}/${list[1].name}`, mode: 'over', when: 'now', force: true });
  await until('roll back: requested', ask, (x) => x.status.state === 'switching');
  s = await until('roll back the running save', ask, running);
  yes('roll back: a backup of what was there', (await read(ask)).backups.backups[0].reason === 'restore');
  await post(ask, 'backups/now');
  let { job } = (await ask({ path: '/api/state' })).json;
  eq('stop a backup', 200, (await post(ask, 'job/cancel', { id: job.id })).status);
  eq('stop a backup', 1, (await until('stopped', ask, jobDone)).job.exit);
  // A check: a good one, one that was stopped, and one of a backup that is not there.
  const there = (await ask({ path: '/api/backups' })).json.backups[0], mine = `${there.world}/${there.name}`, checked = async (name) => V.jobView((await until(name, ask, jobDone)).job);
  await post(ask, 'backups/verify', { backup: mine });
  eq('check a backup: good', ['ok', true], ((v) => [v.tone, v.text.startsWith('This backup is good')])(await checked('check')));
  await post(ask, 'backups/verify', { backup: mine });
  await post(ask, 'job/cancel', { id: (await ask({ path: '/api/state' })).json.job.id });
  eq('check a backup: stopped', ['bad', 'The check was stopped.'], ((v) => [v.tone, v.text])(await checked('check, stopped')));
  await post(ask, 'backups/verify', { backup: 'x/2020-01-01_00-00-00_hourly_x' });
  eq('check a backup: gone', [true, 'refused'], ((v) => [v.text.includes('no backup named'), v.error])(await checked('check, gone')));
  job = (await ask({ path: '/api/state' })).json.job;
  eq('dismiss', [200, null], [(await post(ask, 'job/dismiss', { id: job.id })).status, (await ask({ path: '/api/state' })).json.job]);

  // The PIN and the passwords: used, never shown again.
  const PIN = 'zebra-pin-77', PASS = 'zebra-pass-77';
  await post(ask, 'multiplayer', { set: { join_password: PASS, commands_password: PASS, commands_on: true } });
  await post(ask, 'pin', { new: PIN });
  await post(ask, 'logout');
  s = (await ask({ path: '/api/state' })).json;
  eq('PIN: read-only without it', [false, 'pin', 401], [s.auth.writable, s.auth.why_readonly, (await post(ask, 'worlds/new')).status]);
  eq('PIN: no log without it', 401, (await ask({ path: '/api/log' })).status);
  for (let i = 4; i >= 0; i--) eq('PIN: tries left', i, (await post(ask, 'login', { pin: 'nope' })).json.left);
  eq('PIN: wait', 429, (await post(ask, 'login', { pin: PIN })).status);
  await ask({ wait: 61, path: '/api/state' });
  eq('PIN: right', 200, (await post(ask, 'login', { pin: PIN })).status);
  const got = await ask({ path: '/api/logs.tar.gz' });
  const tar = gunzipSync(got.bytes).toString();
  yes('log download: a .tar.gz with the log', V.bundleFileName(got.headers['Content-Disposition']).startsWith('dsp-nebula-logs-demo-') && tar.includes('ustar') && tar.includes('server.log'));
  const all = tar + JSON.stringify(await lists(ask)) + JSON.stringify((await ask({ path: '/api/state' })).json);
  yes('no PIN or password in any answer', !all.includes(PIN) && !all.includes(PASS));
  yes('a password is not kept at all', !JSON.stringify(demo.mp).includes(PASS));
}

// A state that was renamed in bin/ and web/ would show the wrong view here.
for (const [state, step] of said) eq(`the page knows the state ${state} (STEP_OF in web/tracker.js)`, step, D.tracker.STEP_OF[state]);
yes('the states were seen', said.size > 10);

const unknown = [...missing].filter((k) => !OPTIONAL.some((o) => (typeof o === 'string' ? o === k : o.test(k)))).sort();
eq('views.js reads only keys the demo answers with (add them to demo/server.js)', [], unknown);

console.log(`${checks} checks, ${fails} failed`);
process.exit(fails ? 1 : 0);
