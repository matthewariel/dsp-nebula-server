// Offline checks of the WebUI's view module (web/views.js): which view a state gets, how often the page asks, the
// banners, the Server tab, world cards and what may be done with them, the load dialog, the import rows, the backups
// filter, the Settings tab (where each value comes from, "template says"), jobs, error texts and the formatters.
// Needs node only.
// Usage: node tests/test-views.mjs
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

// Loaded as modules whatever node makes of a .js file without a package.json next to it: copied as .mjs.
const dir = mkdtempSync(join(tmpdir(), 'dsp-views-'));
const read = (f) => readFileSync(new URL(`../web/${f}`, import.meta.url), 'utf8');
writeFileSync(join(dir, 'tracker.mjs'), read('tracker.js'));
writeFileSync(join(dir, 'views.mjs'), read('views.js').replace("from './tracker.js'", "from './tracker.mjs'"));
const V = await import(pathToFileURL(join(dir, 'views.mjs')).href);
rmSync(dir, { recursive: true, force: true });

let checks = 0, fails = 0;
function eq(name, want, got) {
  checks++;
  const w = JSON.stringify(want), g = JSON.stringify(got);
  if (w !== g) { fails++; console.log(`FAIL ${name}: want ${w}, got ${g}`); }
}
const now = 1_800_000_000;
const auth = (x = {}) => ({ pin_set: false, authed: false, writable: true, why_readonly: '', ...x });
const S = (state, extra = {}) => ({ v: 1, now, webui: 'on', status: state ? { state, detail: '', since: now, step: '',
  step_since: now - 30, notices: [] } : null, world: { active: 'main', request: null }, players: 0, port: 8469,
  disk: {}, versions: {}, job: null, auth: auth(), vnc: false, rev: 1, ...extra });

// --- mode
eq('mode: no state is lost', 'lost', V.mode(null));
for (const s of ['wine-prefix', 'steam-install', 'starting', 'waiting-for-sign-in', 'saving', 'game-download', 'game-move', 'mods', 'steam-stopped']) {
  eq(`mode: ${s} is setup`, 'setup', V.mode(S(s)));
}
for (const s of ['server-starting', 'server-loading', 'server-running', 'switching', 'needs-attention', 'update-check', 'game-update', 'waiting-for-nebula', 'rolled-back']) {
  eq(`mode: ${s} is tabs`, 'tabs', V.mode(S(s)));
}
eq('mode: no status yet is tabs', 'tabs', V.mode(S(null)));
const failedAt = (step) => S('failed', { status: { state: 'failed', step, detail: 'x' } });
eq('mode: a failed first-run step is setup', 'setup', V.mode(failedAt('game')));
eq('mode: a failed server start is tabs', 'tabs', V.mode(failedAt('server-start')));
eq('mode: setup-only is always setup', 'setup', V.mode(S('server-running', { webui: 'setup-only' })));
eq('mode: sign-in with a PIN and no session', 'pin', V.mode(S('waiting-for-sign-in', { vnc: true, auth: auth({ pin_set: true, writable: false, why_readonly: 'pin' }) })));
eq('mode: sign-in with a PIN and a session', 'setup', V.mode(S('waiting-for-sign-in', { vnc: true, auth: auth({ pin_set: true, authed: true }) })));

// --- polling
eq('poll: hidden stops', null, V.pollDelay(S('server-running'), true));
eq('poll: running and idle is slow', 10000, V.pollDelay(S('server-running'), false));
eq('poll: needs attention is slow', 10000, V.pollDelay(S('needs-attention'), false));
eq('poll: setup is fast', 2000, V.pollDelay(S('game-download'), false));
eq('poll: loading is fast', 2000, V.pollDelay(S('server-loading'), false));
eq('poll: a job is fast', 2000, V.pollDelay(S('server-running', { job: { id: 1, running: true } }), false));
eq('poll: a finished job is slow', 10000, V.pollDelay(S('server-running', { job: { id: 1, running: false } }), false));
eq('poll: a switch now is fast', 2000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', when: 'now' } } }), false));
eq('poll: a switch when idle is slow', 10000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', when: 'idle' } } }), false));
eq('poll: a switch under way is fast', 2000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', journal: { step: 'picked' } } } }), false));
eq('poll: no answer yet', 3000, V.pollDelay(null, false));

// --- banners
const ids = (b) => b.map((x) => x.id);
eq('banners: none when all is well', [], V.banners(S('server-running')));
const na = V.banners(S('needs-attention', { world: { active: 'b', needs_attention: { world: 'b', error: 'b did not load: x' } } }));
eq('banners: needs attention first, red, try again and worlds', ['needs-attention', 'bad', ['retry', 'worlds']], [na[0].id, na[0].tone, na[0].actions.map((a) => a.id)]);
eq('banners: needs attention names the error', true, na[0].text.startsWith('b did not load: x'));
const sf = V.banners(S('server-running', { world: { active: 'a', switch_failed: { world: 'b', back_to: 'a', error: 'b did not load' } } }));
eq('banners: switch failed with dismiss', ['switch-failed', 'warn', ['dismiss']], [sf[0].id, sf[0].tone, sf[0].actions.map((a) => a.id)]);
eq('banners: switch failed says where it went back to', true, sf[0].text.includes('went back to a'));
eq('banners: switching', ['switching'], ids(V.banners(S('switching', { status: { state: 'switching', switching: 'two', detail: 'Saving' } }))));
eq('banners: switching names the world', 'Switching to two', V.banners(S('switching', { status: { state: 'switching', switching: 'two' } }))[0].title);
eq('banners: read-only by host', ['readonly', 'info', []], (([b]) => [b.id, b.tone, b.actions])(V.banners(S('server-running', { auth: auth({ writable: false, why_readonly: 'host' }) }))));
eq('banners: read-only by PIN offers the PIN', ['login'], V.banners(S('server-running', { auth: auth({ pin_set: true, writable: false, why_readonly: 'pin' }) }))[0].actions.map((a) => a.id));
const sv = V.banners(S('server-running', { world: { active: 'a', save_override: { value: 'a', applied: true, at: now - 86400 } } }));
eq('banners: SAVE applied', ['save-var'], ids(sv));
eq('banners: SAVE applied says not again', true, sv[0].text.includes('not applied again'));
eq('banners: SAVE not applied yet', true, V.banners(S('server-running', { world: { active: 'a', save_override: { value: 'b', applied: false } } }))[0].text.includes('at the next start'));
const notes = V.banners(S('server-running', { status: { state: 'server-running', storage: 'shfs', notices: ['backup-space', 'steam-sign-in', 'bogus'] } }));
eq('banners: tracker notices (storage first, unknown dropped)', ['Slower on /mnt/user', 'Backups need more room', 'Steam needs a new sign-in'], notes.map((b) => b.title));
eq('banners: order', ['needs-attention', 'switch-failed', 'readonly'], ids(V.banners(S('needs-attention', { world: { active: 'a', needs_attention: { error: 'x' }, switch_failed: { error: 'y' } }, auth: auth({ writable: false, why_readonly: 'host' }) }))));

// --- the Server tab
const list = { active: 'main', worlds: [
  { id: 'main', name: 'Main world', running: true, large: false, has_save: true, has_server: true, size: 2.5e8, mod_files: [], backups: 3,
    save: { game_name: 'Iron Belt', play_time_h: 12.25, save_time_utc: '2026-12-20 10:00', galaxy_seed: 123, star_count: 64, dark_fog: true, saved_with: '0.10.35.29659', length_ok: true } },
  { id: 'two', name: 'Two', running: false, large: true, has_save: true, has_server: false, size: 2e9, mod_files: ['.moddsv'], backups: 1, last_played: now - 7200,
    save: { game_name: 'Two', play_time_h: 0.5, galaxy_seed: 9, star_count: 32, dark_fog: false, length_ok: true } },
  { id: 'empty', name: 'empty', running: false, large: false, has_save: false, has_server: false, size: 0, mod_files: [], backups: 0, save: null },
] };
const srv = V.serverView(S('server-running', { players: 2, port: 8470, disk: { saves: { free: 50e9, total: 100e9 }, backups: { free: 1, total: 2, same_disk: true } },
  versions: { image: '1.1.0', game: '0.10.35.29659', nebula: '0.9.27' } }), now, list);
eq('server: running', [true, 'ok', 'Server is running'], [srv.running, srv.tone, srv.title]);
eq('server: world with in-game name', { id: 'main', name: 'Main world', gameName: 'Iron Belt' }, srv.world);
eq('server: play time and players and port', ['12.3 h', 2, 8470], [srv.playTime, srv.players, srv.port]);
eq('server: disk lines', [{ label: 'Saves', text: '50.0 GB free of 100.0 GB', low: false }, { label: 'Backups', text: 'on the same disk as the saves' }], srv.disk);
eq('server: versions', 'Image 1.1.0 · Game 0.10.35.29659 · Nebula 0.9.27', srv.versions);
eq('server: no rows while running', 0, srv.rows.length);
eq('server: no pending', null, srv.pending);
const loading = V.serverView(S('server-loading', { players: null }), now, null);
eq('server: loading shows the steps', [true, 'busy', null], [loading.rows.length > 0, loading.tone, loading.players]);
eq('server: world from the state alone', { id: 'main', name: 'main', gameName: '' }, loading.world);
eq('server: pending idle switch can be cancelled', { text: 'Switch to two: once nobody has been connected for 5 minutes.', cancel: true },
  V.serverView(S('server-running', { world: { active: 'main', request: { action: 'switch', to: 'two', when: 'idle' } } }), now, list).pending);
eq('server: pending restore', true, V.serverView(S('server-running', { world: { active: 'main', request: { action: 'restore', backup: 'main/2026-12-20_10-00-00_hourly_x', when: 'now' } } }), now, list).pending.text.startsWith('Restore of 2026-12-20_10-00-00_hourly_x: now'));
eq('server: a switch under way has no cancel', null, V.serverView(S('switching', { world: { active: 'main', request: { to: 'two', journal: {} } } }), now, list).pending);
eq('server: needs attention is red', 'bad', V.serverView(S('needs-attention'), now, list).tone);
eq('server: nothing reported yet', 'Waiting for the server', V.serverView(S(null), now, null).title);

// --- can
const ro = S('server-running', { auth: auth({ writable: false, why_readonly: 'host' }) });
eq('can: read-only says why', false, V.can(ro, 'load', list.worlds[1]).ok);
eq('can: read-only names the PIN', true, V.can(ro, 'load', list.worlds[1]).why.includes('PIN'));
const ok = S('server-running');
eq('can: load another world', true, V.can(ok, 'load', list.worlds[1]).ok);
eq('can: not the running one', 'This world is running.', V.can(ok, 'load', list.worlds[0]).why);
eq('can: not one already requested', false, V.can(S('server-running', { world: { active: 'main', request: { to: 'two' } } }), 'load', list.worlds[1]).ok);
eq('can: not an incomplete save', false, V.can(ok, 'load', { id: 'x', save: { length_ok: false } }).ok);
eq('can: delete another world', true, V.can(ok, 'delete', list.worlds[1]).ok);
eq('can: not delete the running one', false, V.can(ok, 'delete', list.worlds[0]).ok);
eq('can: not delete a pending target', false, V.can(S('server-running', { world: { active: 'main', request: { to: 'two' } } }), 'delete', list.worlds[1]).ok);
const sw = S('switching', { world: { active: 'main', request: { to: 'two', journal: { step: 'x' } } } });
for (const a of ['load', 'delete', 'restore', 'import', 'cancel']) eq(`can: no ${a} during a switch`, false, V.can(sw, a, list.worlds[2]).ok);
eq('can: rename during a switch', true, V.can(sw, 'rename', list.worlds[2]).ok);
const job = S('server-running', { job: { id: 1, running: true } });
for (const a of ['import', 'restore', 'backup', 'verify']) eq(`can: no ${a} while a job runs`, false, V.can(job, a).ok);
eq('can: load while a job runs', true, V.can(job, 'load', list.worlds[1]).ok);
eq('can: cancel with a request', true, V.can(S('server-running', { world: { active: 'main', request: { to: 'two' } } }), 'cancel').ok);
eq('can: cancel without one', false, V.can(ok, 'cancel').ok);
eq('can: settings when writable', true, V.can(ok, 'settings').ok);

// --- world cards
const cards = V.worldCards(list, ok);
eq('cards: running first, then by name', ['main', 'empty', 'two'], cards.map((c) => c.id));
eq('cards: badges', [['RUNNING'], ['new game'], ['large world']], cards.map((c) => c.badges));
eq('cards: in-game name only when it differs', ['Iron Belt', '', ''], cards.map((c) => c.gameName));
eq('cards: facts of the running world', ['seed 123 · 64 stars · Dark Fog', 'Play time 12.3 h', 'Saved with game 0.10.35.29659', 'Size 250 MB', '3 backups'], cards[0].lines);
eq('cards: a large world says so, and the missing .server', true, cards[2].lines.some((l) => l.includes('large: loading')) && cards[2].lines.some((l) => l.includes('fresh mechas')));
eq('cards: last played', true, cards[2].lines.includes('Last played 2 h ago'));
eq('cards: peaceful', true, cards[2].lines[0].endsWith('peaceful'));
eq('cards: actions', [[false, true, false], [true, true, true], [true, true, true]], cards.map((c) => [c.load.ok, c.rename.ok, c.delete.ok]));
eq('cards: no list', [], V.worldCards(null, ok));

// --- load dialog
const ld = V.loadDialog(list.worlds[1], S('server-running', { players: 3 }));
eq('load: idle first and checked', ['idle', true], [ld.options[0].when, ld.options[0].checked]);
eq('load: now names the players', 'Now (3 players will be disconnected)', ld.options[1].label);
eq('load: large world note', true, ld.text.includes('large world'));
eq('load: confirm text', '1 player is connected and will be disconnected. Load now anyway?', ld.confirmNow(1));
eq('load: nobody on', 'Now', V.loadDialog(list.worlds[2], ok).options[1].label);

// --- import rows
const scan = { sets: [
  { name: 'mysave', source: 'import', status: 'ok', refused: [], warnings: [], size: 3e8, suggested_id: 'iron-belt', save: { game_name: 'Iron Belt', play_time_h: 3, galaxy_seed: 1, star_count: 64, dark_fog: true } },
  { name: 'mm', source: 'import', status: 'needs-confirm', refused: [], warnings: [{ code: 'server-mismatch', text: 'The .server file is from another time.' }], suggested_id: 'mm' },
  { name: 'big', source: 'import', status: 'copying', refused: [], warnings: [] },
  { name: 'new', source: 'import', status: 'refused', refused: ['saved with a newer game (0.11)'], warnings: [] },
  { name: 'old', source: 'save-folder', status: 'warn', refused: [], warnings: [{ code: 'no-server', text: 'No .server file.' }], suggested_id: 'old' },
] };
const rows = V.importRows(scan);
eq('import: can import', [true, true, false, false, true], rows.map((r) => r.canImport));
eq('import: needs confirm', [false, true, false, false, false], rows.map((r) => r.needsConfirm));
eq('import: tones', ['ok', 'warn', 'warn', 'bad', 'warn'], rows.map((r) => r.tone));
eq('import: title from the save', 'Iron Belt', rows[0].title);
eq('import: suggested id', 'iron-belt', rows[0].suggestedId);
eq('import: refusal text', ['saved with a newer game (0.11)'], rows[3].refused);
eq('import: warning text', ['The .server file is from another time.'], rows[1].warnings);
eq('import: from the Save folder', 'an old named save in the Save folder', rows[4].from);
eq('import: copying', 'Still being copied', rows[2].statusText);
eq('import: nothing', [], V.importRows({ sets: [] }));

// --- backups
const backups = { keep: 12, backups: [
  { name: '2026-12-20_10-00-00_hourly_main', world: 'main', legacy: false, reason: 'hourly', time: '2026-12-20_10-00-00', size: 1e8, play_time_h: 12 },
  { name: '2026-12-19_10-00-00_start_two', world: 'two', legacy: false, reason: 'start', time: '2026-12-19_10-00-00', size: 2e8, play_time_h: 0.5 },
  { name: '2026-11-01_10-00-00_update__lastexit_', world: 'main', legacy: true, reason: 'update', time: '2026-11-01_10-00-00', size: 3e8, play_time_h: null },
  { name: '2026-10-01_10-00-00_manual_gone', world: 'gone', legacy: false, reason: 'manual', time: '2026-10-01_10-00-00', size: 1e6 },
] };
const g = V.backupGroups(backups, list, '');
eq('backups: default filter is the running world', 'main', g.filter);
eq('backups: rows of main, newest first', ['2026-12-20_10-00-00_hourly_main', '2026-11-01_10-00-00_update__lastexit_'], g.rows.map((r) => r.name));
eq('backups: ref for the API', 'main/2026-12-20_10-00-00_hourly_main', g.rows[0].ref);
eq('backups: row text', ['2026-12-20 10:00', 'scheduled', '12.0 h', '100 MB', false, true], ((r) => [r.when, r.reason, r.playTime, r.size, r.legacy, r.running])(g.rows[0]));
eq('backups: from 1.0', true, g.rows[1].legacy);
eq('backups: options', ['main', 'two', 'gone', 'all'], g.options.map((o) => o.id));
eq('backups: option label with name', 'Main world (main)', g.options[0].label);
eq('backups: all', 4, V.backupGroups(backups, list, 'all').rows.length);
eq('backups: another world', ['2026-12-19_10-00-00_start_two'], V.backupGroups(backups, list, 'two').rows.map((r) => r.name));
eq('backups: a deleted world is marked', true, V.backupGroups(backups, list, 'gone').rows[0].gone);
eq('backups: unknown filter falls back', 'main', V.backupGroups(backups, list, 'nope').filter);
eq('backups: keep', 12, g.keep);
eq('backups: nothing yet', [], V.backupGroups(null, null, '').rows);

// --- settings
const settings = {
  values: { backups_on: true, backup_keep: 12, backup_every: 60, backup_compression: 2, mods: ['A-B', 'C-D-1.2.3'] },
  origin: { backups_on: { from: 'template', stored: true }, backup_keep: { from: 'webui', stored: true }, backup_every: { from: 'default', stored: false },
    backup_compression: { from: 'template', stored: true }, mods: { from: 'webui', stored: true } },
  env: { backups_on: { var: 'BACKUP_KEEP', raw: '24', valid: true, value: true, differs: false },
    backup_keep: { var: 'BACKUP_KEEP', raw: '24', valid: true, value: 24, differs: true },
    backup_every: { var: 'BACKUP_EVERY', raw: '', valid: false, differs: false },
    backup_compression: { var: 'BACKUP_COMPRESSION', raw: '2', valid: true, value: 2, differs: false },
    mods: { var: 'MODS', raw: 'X-Y', valid: true, value: ['X-Y'], differs: true } },
  ranges: { backup_keep: [1, 1000], backup_every: [0, 100000], backup_compression: [0, 4] },
  pin: { state: 'set', from: 'template' }, mods_installed: ['A-B'], restart_needed: true,
};
const sv2 = V.settingsView(settings);
eq('settings: rows', ['backups_on', 'backup_every', 'backup_keep', 'backup_compression'], sv2.backups.map((r) => r.key));
eq('settings: badges', ['seeded from template', 'default', 'set here', 'seeded from template'], sv2.backups.map((r) => r.badge));
eq('settings: template says (ignored)', ['', '', 'Template says BACKUP_KEEP=24 (ignored)', ''], sv2.backups.map((r) => r.templateSays));
eq('settings: use template value only where it differs', [false, false, true, false], sv2.backups.map((r) => r.useTemplate));
eq('settings: ranges', [1, 1000], [sv2.backups[2].min, sv2.backups[2].max]);
eq('settings: compression has five choices with help', [5, true], [sv2.backups[3].choices.length, sv2.backups[3].choices[0].text.startsWith('0: plain copies')]);
eq('settings: mods', { text: 'A-B\nC-D-1.2.3', badge: 'set here', installed: ['A-B'], restartNeeded: true, templateSays: 'Template says MODS=X-Y (ignored)', useTemplate: true, stored: true }, sv2.mods);
eq('settings: pin', { set: true, from: 'template' }, sv2.pin);
eq('settings: none yet', null, V.settingsView(null));

// --- jobs
eq('job: none', null, V.jobView(null));
eq('job: running', ['Import: mysave', true, false, 'busy'], ((j) => [j.title, j.running, j.canDismiss, j.tone])(V.jobView({ id: 1, kind: 'import', label: 'mysave', running: true })));
eq('job: import done', 'Imported as world iron-belt.', V.jobView({ id: 1, kind: 'import', label: 'x', running: false, exit: 0, result: { ok: true, id: 'iron-belt' } }).text);
eq('job: backup done', 'Made 2026-12-20_10-00-00_manual_x.', V.jobView({ id: 2, kind: 'backup', label: 'now', running: false, exit: 0, result: { ok: true, backup: '2026-12-20_10-00-00_manual_x', skipped: '' } }).text);
eq('job: backup skipped', 'No backup made: backups are off.', V.jobView({ id: 2, kind: 'backup', label: 'now', running: false, exit: 0, result: { ok: true, backup: null, skipped: 'backups are off' } }).text);
eq('job: restore as new', 'Restored as the new world x-restored.', V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'x-restored', from_world: 'x' } }).text);
eq('job: restore over, done', 'Restored over two.', V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'two', world: 'two', done: true } }).text);
eq('job: restore over, requested', true, V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'main', world: 'main', done: false } }).text.startsWith('Restore over main requested'));
const jf = V.jobView({ id: 4, kind: 'import', label: 'x', running: false, exit: 2, result: { ok: false, error: 'no-room', message: 'not enough room for 12 GB' } });
eq('job: failed', ['bad', 'not enough room for 12 GB', 'no-room', true], [jf.tone, jf.text, jf.error, jf.canDismiss]);
eq('job: players connected passes the count', 3, V.jobView({ id: 5, kind: 'restore', label: 'b', running: false, exit: 4, result: { ok: false, error: 'players-connected', players: 3 } }).players);

// --- errors and formatters
eq('error: the server message wins', 'there is no world x', V.errorText('not-found', 'there is no world x'));
eq('error: csrf has its own text', 'Refused: reload the page and try again.', V.errorText('csrf', 'Refused: not sent by this page.'));
eq('error: known code', 'Not enough free disk space.', V.errorText('no-room', ''));
eq('error: unknown', 'Something went wrong; the container log says what.', V.errorText('zzz', ''));
eq('validId', [true, true, false, false, false, false], ['main', 'a-b_1', '-a', 'A', 'x'.repeat(41), 'a.b'].map(V.validId));
eq('fmtBytes', ['12 kB', '860 MB', '1.2 GB', '12.5 TB', ''], [12345, 860e6, 1.2e9, 12.5e12, -1].map(V.fmtBytes));
eq('fmtAgo', ['just now', '5 min ago', '3 h ago', '2 days ago', ''], [now - 10, now - 300, now - 3 * 3600, now - 2 * 86400, 0].map((t) => V.fmtAgo(t, now)));
eq('fmtPlayTime', ['30 min', '1.5 h', '120 h', ''], [0.5, 1.5, 120, null].map(V.fmtPlayTime));

if (fails) { console.log(`${fails} of ${checks} checks failed`); process.exit(1); }
console.log(`All ${checks} checks passed`);
