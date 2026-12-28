// Offline checks of the setup page's list of steps (web/tracker.js): which step each state belongs to, what is
// marked done, current, waiting or failed, the later-start path, failures, the steam-login mode, and statuses
// from an older container (no step field). Needs node only.
// Usage: node tests/test-tracker.mjs
import { readFileSync } from 'node:fs';
// Loaded as a module whatever node makes of a .js file without a package.json next to it.
const src = readFileSync(new URL('../web/tracker.js', import.meta.url), 'utf8');
const { STEPS, STEP_OF, TEXT, NOTICE, view, duration } = await import('data:text/javascript,' + encodeURIComponent(src));

let checks = 0, fails = 0;
function eq(name, want, got) {
  checks++;
  const w = JSON.stringify(want), g = JSON.stringify(got);
  if (w !== g) { fails++; console.log(`FAIL ${name}: want ${w}, got ${g}`); }
}
const marks = (v) => v.rows.map((r) => r.mark[0]).join('');  // d c w f s, one letter per step
const now = 1_800_000_000;
const st = (state, extra = {}) => ({ state, detail: '', since: now, step: STEP_OF[state] || '', step_since: now - 75, last: 'server-running', ...extra });

// --- every state the container writes has a step, and every step has a state
const ids = STEPS.map((s) => s.id);
for (const [state, step] of Object.entries(STEP_OF)) {
  eq(`step of ${state} is a step`, true, ids.includes(step));
  eq(`text for ${state}`, true, Array.isArray(TEXT[state]) && TEXT[state].every((t) => typeof t === 'string' && t.length > 0));
}
for (const id of ids) eq(`step ${id} has a state`, true, Object.values(STEP_OF).includes(id));
eq('ten steps', 10, STEPS.length);

// --- a first start, in order: one current step, everything before it done, everything after waiting
const order = [
  ['wine-prefix', 'cwwwwwwwww'], ['steam-install', 'dcwwwwwwww'], ['starting', 'ddcwwwwwww'],
  ['waiting-for-sign-in', 'dddcwwwwww'], ['saving', 'ddddcwwwww'], ['game-download', 'ddddddcwww'],
  ['game-move', 'ddddddcwww'], ['mods', 'dddddddcww'], ['server-starting', 'ddddddddcw'], ['server-loading', 'ddddddddcw'],
];
for (const [state, want] of order) {
  const v = view(st(state), now);
  eq(`first start: ${state}`, want, marks(v));
  eq(`first start: ${state} step number`, want.indexOf('c') + 1, v.stepNo);
  eq(`first start: ${state} is not final`, false, v.final);
}
eq('server running: all done', 'dddddddddd', marks(view(st('server-running'), now)));
eq('server running: final', true, view(st('server-running'), now).final);

// --- what the current step shows
let v = view(st('game-download', { detail: '40% of 1.9 GB' }), now);
eq('download: detail wins', '40% of 1.9 GB', v.text);
eq('download: elapsed', '1 min 15 s', v.elapsed);
eq('download: no rough time', '', v.usually);
eq('download: percent', 40, v.percent);
eq('download: no percent without one', null, view(st('game-download', { detail: 'Checking the files' }), now).percent);
eq('failed: no percent', null, view({ state: 'failed', detail: '40% of 1.9 GB', step: 'game' }, now).percent);
eq('download: Steam window covered', true, v.covered);
v = view(st('game-download'), now);
eq('download: text without detail', 'About 2 GB.', v.text);
v = view(st('saving'), now);
eq('saving: says the sign-in is kept', true, /also after restarts/.test(v.text));
eq('saving: about a minute', 'about a minute', v.usually);
v = view(st('server-loading', { detail: 'Loading the save Big Factory' }), now);
eq('loading: the save', 'Loading the save Big Factory', v.text);
eq('loading: rough time', 'usually about a minute', v.usually);
eq('loading: not slow yet', '', v.slow);
v = view(st('server-loading', { step_since: now - 601 }), now);
eq('long load: no rough time', '', v.usually);
eq('long load: calm note', true, /^Taking longer than usual\. Big saves take longer/.test(v.slow));
eq('long load: clock goes on', '10 min 01 s', v.elapsed);
eq('long saving: note', true, /^Taking longer than usual/.test(view(st('saving', { step_since: now - 181 }), now).slow));
eq('long download: no note', '', view(st('game-download', { step_since: now - 9999 }), now).slow);
eq('failed after a long load: no note', '', view({ state: 'failed', step: 'server-start', step_since: now - 9999 }, now).slow);
v = view(st('waiting-for-sign-in'), now);
eq('sign-in: window shown', false, v.covered);
eq('wine: window shown', false, view(st('wine-prefix'), now).covered);
v = view(st('server-running'), now);
eq('done: no clock', '', v.elapsed);
eq('done: the saved sign-in is named', 'Saved, so restarts need no new sign-in.', v.rows.find((r) => r.id === 'save-sign-in').note);
eq('done: no other notes', 1, v.rows.filter((r) => r.note).length);
eq('elapsed: clock behind the start', '', view(st('mods', { step_since: now + 60 }), now).elapsed);
eq('elapsed: no clock given', '', view(st('mods'), NaN).elapsed);

// --- a later start (sign-in saved, game missing): the skipped steps show as done
eq('later start: download', 'ddddddcwww', marks(view(st('game-download'), now)));
eq('later start: sign-in again in the middle of a download', 'dddcwwwwww', marks(view(st('waiting-for-sign-in'), now)));

// --- failures: the step that was under way, with the container's message
v = view({ state: 'failed', detail: 'Could not download the mods from Thunderstore.', step: 'mods', step_since: now - 30, last: 'server-running' }, now);
eq('failed: marks', 'dddddddfww', marks(v));
eq('failed: message', 'Could not download the mods from Thunderstore.', v.text);
eq('failed: tone', 'bad', v.tone);
eq('failed: no clock', '', v.elapsed);
v = view({ state: 'failed', detail: 'Steam did not install.', step: 'steam-install' }, now);
eq('failed: install', 'dfwwwwwwww', marks(v));
v = view({ state: 'failed', detail: 'x' }, now);
eq('failed before any step', 'wwwwwwwwww', marks(v));
eq('failed before any step: no number', 0, v.stepNo);
v = view({ state: 'steam-stopped', step: 'sign-in' }, now);
eq('steam stopped: at the sign-in', 'dddfwwwwww', marks(v));
eq('steam stopped: its own text', TEXT['steam-stopped'][1], v.text);
eq('steam stopped: window shown', false, v.covered);
eq('steam stopped: older container', 'dddfwwwwww', marks(view({ state: 'steam-stopped' }, now)));
v = view({ state: 'lost', step: 'game', last: 'server-running' }, now);
eq('lost: at the last step', 'ddddddswww', marks(v));
eq('lost: tone', 'lost', v.tone);
eq('lost before any reply', 'wwwwwwwwww', marks(view({ state: 'lost' }, now)));

// --- steam-login mode: only the steps up to the saved sign-in
v = view(st('waiting-for-sign-in', { last: 'save-sign-in' }), now);
eq('steam-login: five steps', 5, v.rows.length);
eq('steam-login: sign-in', 'dddcw', marks(v));
v = view(st('signed-in', { last: 'save-sign-in' }), now);
eq('steam-login: done', 'ddddd', marks(v));
eq('steam-login: final', true, v.final);

// --- an older container: state, detail and since only
eq('older: download', 'ddddddcwww', marks(view({ state: 'game-download', detail: '10% of 1.9 GB', since: now }, now)));
eq('older: starting', 'ddcwwwwwww', marks(view({ state: 'starting', detail: '', since: now }, now)));
eq('older: no clock', '', view({ state: 'mods', since: now }, now).elapsed);
eq('unknown state', 'ddcwwwwwww', marks(view({ state: 'something-new' }, now)));
eq('nothing at all', 'ddcwwwwwww', marks(view(null, now)));
eq('step from elsewhere ignored', 'ddddddcwww', marks(view(st('game-download', { step: 'nonsense' }), now)));
eq('page: checking', 'wwwwwwwwww', marks(view({ state: 'checking' }, now)));

// --- storage on an Unraid user share (status.storage "shfs"): a calm note, and a word in the "taking longer" note
v = view(st('starting', { storage: 'shfs' }), now);
eq('shfs: notice title', 'Slower on /mnt/user', v.notice && v.notice.title);
eq('shfs: without a path, no folder named', true, v.notice.text.includes('the same folder under /mnt/cache instead of /mnt/user') && !v.notice.text.includes('appdata/dsp-nebula'));
eq('shfs: names the own folder', true, view(st('starting', { storage: 'shfs', storage_path: '/mnt/cache/appdata/dsp-nebula-test' }), now).notice.text.includes('set the Appdata path to /mnt/cache/appdata/dsp-nebula-test (your'));
eq('shfs: says nothing is lost', true, v.notice.text.includes('It is the same folder, so nothing is lost'));
for (const bad of ['/etc/passwd', '/mnt/cache/<b>x', 1, null, '/mnt/a"b']) {
  eq(`shfs: odd path ${String(bad)} not used`, true, view(st('starting', { storage: 'shfs', storage_path: bad }), now).notice.text.includes('the same folder under /mnt/cache'));
}
eq('shfs: notice names the caveat', true, v.notice.text.includes('when the appdata share is kept on that pool only'));
eq('shfs: notice gives only the pool path', false, /exclusive|stop the array/i.test(v.notice.text));
eq('shfs: notice says it works', true, v.notice.text.includes('That works, but'));
eq('shfs: notice is calm', false, /error|warning|fail/i.test(v.notice.title + v.notice.text));
eq('shfs: step marks unchanged', 'ddcwwwwwww', marks(v));
eq('shfs: tone unchanged', 'busy', v.tone);
eq('shfs: notice on every step', true, ['wine-prefix', 'game-download', 'mods', 'server-running']
  .every((s) => view(st(s, { storage: 'shfs' }), now).notice !== null));
eq('shfs: notice after a failure', true, view({ state: 'failed', detail: 'x', step: 'game', storage: 'shfs' }, now).notice !== null);
eq('no storage field: no notice', null, view(st('starting'), now).notice);
eq('storage empty: no notice', null, view(st('starting', { storage: '' }), now).notice);
eq('storage unknown: no notice', null, view(st('starting', { storage: 'nfs' }), now).notice);
eq('storage not own: no notice', null, view(st('starting', { storage: '__proto__' }), now).notice);
eq('storage not text: no notice', null, view(st('starting', { storage: 1 }), now).notice);
eq('older container: no notice', null, view({ state: 'game-download', detail: '', since: now }, now).notice);
eq('lost keeps the notice', true, view({ state: 'lost', step: 'wine', storage: 'shfs' }, now).notice !== null);
v = view(st('server-loading', { step_since: now - 601, storage: 'shfs' }), now);
eq('shfs long load: the usual note first', true, /^Taking longer than usual\. Big saves take longer/.test(v.slow));
eq('shfs long load: names the user share', true, / The appdata folder on \/mnt\/user makes it slower too; see the note about it on this page\.$/.test(v.slow));
eq('shfs long saving: names the user share', true, /\/mnt\/user/.test(view(st('saving', { step_since: now - 181, storage: 'shfs' }), now).slow));
eq('shfs not slow yet: no note', '', view(st('server-loading', { step_since: now - 599, storage: 'shfs' }), now).slow);
eq('shfs not slow yet: rough time', 'usually about a minute', view(st('server-loading', { storage: 'shfs' }), now).usually);
eq('long load without shfs: no storage words', false, /mnt\/user/.test(view(st('server-loading', { step_since: now - 601 }), now).slow));
eq('notice kinds', ['backup-space', 'steam-sign-in', 'shfs'], Object.keys(NOTICE));

// --- updates at a later start: the update step and its states, after the steps that were skipped
eq('update: checking', 'dddddcwwww', marks(view(st('update-check'), now)));
eq('update: backup', 'dddddcwwww', marks(view(st('backup'), now)));
eq('update: game', 'ddddddcwww', marks(view(st('game-update', { detail: 'Update 0.10.35.29659 → 0.10.36.30100: 40% of 1.9 GB' }), now)));
eq('update: game percent from the detail', 40, view(st('game-update', { detail: 'Update 0.10.35.29659 → 0.10.36.30100: 40% of 1.9 GB' }), now).percent);
eq('update: game percent', 40, view(st('game-update', { detail: '40% of 1.9 GB' }), now).percent);
eq('update: game text', 'About 2 GB. The server starts afterwards.', view(st('game-update'), now).text);
v = view(st('waiting-for-nebula', { detail: 'The game was updated to 0.10.36.30200, and Nebula does not support it yet (newest: 0.9.28, made for 0.10.36.30100).' }), now);
eq('waiting: at the update step', 'dddddcwwww', marks(v));
eq('waiting: title', 'Waiting for Nebula', v.title);
eq('waiting: the container says which versions', true, v.text.includes('newest: 0.9.28'));
eq('waiting: not an error', 'busy', v.tone);
eq('waiting: not final', false, v.final);
eq('waiting: own text without detail', true, /starts by itself once a Nebula release/.test(view(st('waiting-for-nebula'), now).text));
v = view(st('rolled-back', { detail: 'Nebula 0.9.28 did not load with game 0.10.36.30100; went back to game 0.10.35.29659 with Nebula 0.9.27.' }), now);
eq('rolled back: at the server start', 'ddddddddcw', marks(v));
eq('rolled back: the message', true, v.text.startsWith('Nebula 0.9.28 did not load'));
eq('rolled back: Steam window covered', true, v.covered);
eq('update states: covered', true, ['update-check', 'backup', 'waiting-for-nebula', 'game-update'].every((x) => view(st(x), now).covered));

// --- notes from the notices list: ids only, known ones, no duplicates, the storage note first
v = view(st('server-loading', { notices: ['backup-space'] }), now);
eq('notices: one', ['Backups need more room'], v.notices.map((n) => n.title));
eq('notices: names the setting', true, v.notices[0].text.includes('Backups to keep'));
eq('notices: the first is the notice', 'Backups need more room', v.notice && v.notice.title);
v = view(st('server-loading', { storage: 'shfs', notices: ['steam-sign-in', 'backup-space', 'steam-sign-in', 'nonsense', 'shfs', '__proto__', 3] }), now);
eq('notices: several, storage first', ['Slower on /mnt/user', 'Steam needs a new sign-in', 'Backups need more room'], v.notices.map((n) => n.title));
eq('notices: not a list', [], view(st('starting', { notices: 'backup-space' }), now).notices);
eq('notices: an older container', [], view({ state: 'mods', since: now }, now).notices);
eq('notices: calm', false, v.notices.some((n) => /error|fail/i.test(n.title + n.text)));

// --- times
eq('duration s', '45 s', duration(45));
eq('duration min', '3 min 05 s', duration(185));
eq('duration h', '1 h 02 min', duration(3720));
eq('duration negative', '0 s', duration(-3));

// --- "Needs you" on the sign-in step until it is done, and the whole first start under the title
const needs = (s) => view(st(s), now).rows.filter((r) => r.needs).map((r) => r.id).join(',');
eq('needs you: before the sign-in', 'sign-in', needs('wine-prefix'));
eq('needs you: at the sign-in', 'sign-in', needs('waiting-for-sign-in'));
eq('needs you: gone once signed in', '', needs('game-download'));
eq('needs you: gone when running', '', needs('server-running'));
eq('eta: shown while setting up', true, /^A first start takes about 10 minutes/.test(view(st('wine-prefix'), now).eta));
eq('eta: the download and the disk space are two numbers', [true, true], [/download of about 2 GB/, /about 17 GB of disk space/].map((r) => r.test(view(st('game-download'), now).eta)));
eq('download: with its speed', ['34% of 1.9 GB · 240 Mbps · about 40 s left', 34],
  ((x) => [x.text, x.percent])(view(st('game-download', { detail: '34% of 1.9 GB · 240 Mbps · about 40 s left' }), now)));
eq('eta: on shfs it says more', true, view(st('wine-prefix', { storage: 'shfs' }), now).eta.includes('On /mnt/user'));
eq('eta: not without shfs', false, view(st('wine-prefix'), now).eta.includes('/mnt/user'));
eq('eta: gone when running', '', view(st('server-running'), now).eta);
eq('eta: not for a sign-in only run', '', view(st('waiting-for-sign-in', { last: 'save-sign-in' }), now).eta);

if (fails) { console.log(`${fails} of ${checks} checks failed`); process.exit(1); }
console.log(`All ${checks} checks passed`);
