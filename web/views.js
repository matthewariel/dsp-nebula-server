// What the WebUI shows, as plain data: no page code in here, so tests/test-views.mjs can run it under node.
// app.js turns these into elements (textContent only: names in saves come from other people's files).
// The container's side: bin/dsp-web, GET /api/state (the only call that is polled) and the lists it serves.
import { view as trackView, duration, STEP_OF } from './tracker.js';

// States in which the setup view (the steps and the Steam window) takes the whole page.
export const SETUP_STATES = ['wine-prefix', 'steam-install', 'starting', 'waiting-for-sign-in', 'saving',
  'game-download', 'game-move', 'mods', 'steam-stopped'];
// Steps of a first start: a failure at one of them is a setup failure, shown in the setup view.
const SETUP_STEPS = ['wine', 'steam-install', 'steam-start', 'sign-in', 'save-sign-in', 'game', 'mods'];
const ID = /^[a-z0-9][a-z0-9_-]{0,39}$/;
const REASON = { start: 'at start', hourly: 'scheduled', activity: 'after big changes', update: 'before an update',
  restore: 'before a restore', manual: 'by hand' };

export const validId = (s) => typeof s === 'string' && ID.test(s);
// The same words as dsp-web's and dsp-backup's message.
export const ID_RULE = 'A save\'s id is 1 to 40 characters: a-z, 0-9, - and _, starting with a letter or digit.';

// 1.2 GB, 860 MB, 12 kB.
export function fmtBytes(n) {
  if (typeof n !== 'number' || !Number.isFinite(n) || n < 0) return '';
  if (n >= 1e12) return `${(n / 1e12).toFixed(1)} TB`;
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  if (n >= 1e6) return `${Math.round(n / 1e6)} MB`;
  return `${Math.max(0, Math.round(n / 1e3))} kB`;
}

// "just now", "5 min ago", "3 h ago", "2 days ago". THEN and NOW in seconds.
// A backup's time as this browser's clock shows it: { day: 'Today', time: '5:30 PM' or '17:30' }. H12: 12-hour clock.
export function fmtClock(at, now, h12) {
  if (!finite(at) || !at) return null;
  const d = new Date(at * 1000), n = new Date(now * 1000);
  const p = (x) => String(x).padStart(2, '0');
  const h = d.getHours();
  const time = h12 ? `${h % 12 || 12}:${p(d.getMinutes())} ${h < 12 ? 'AM' : 'PM'}` : `${p(h)}:${p(d.getMinutes())}`;
  const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(n) - midnight(d)) / 864e5);
  const month = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()];
  const day = days === 0 ? 'Today' : days === 1 ? 'Yesterday'
    : `${month} ${d.getDate()}${d.getFullYear() === n.getFullYear() ? '' : `, ${d.getFullYear()}`}`;
  return { day, time };
}
export function fmtAgo(then, now) {
  if (typeof then !== 'number' || !Number.isFinite(then) || !then) return '';
  const s = Math.max(0, Math.floor(now - then));
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400 * 2) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} days ago`;
}

// Play time from hours: "45 min", "12.5 h".
export function fmtPlayTime(h) {
  if (typeof h !== 'number' || !Number.isFinite(h) || h < 0) return '';
  if (h < 1) return `${Math.round(h * 60)} min`;
  return `${h >= 100 ? Math.round(h) : h.toFixed(1)} h`;
}

// The clock of the whole page, 12 or 24 hours: app.js sets it (this browser's own way, or what the user picked on the
// Backups tab).
let clock12 = false;
export function setClock(h12) { clock12 = !!h12; }

// A date and time from seconds, in this browser's time zone: "2026-12-23 14:05" or "2026-12-23 2:05 PM" ("" when there
// is none).
export function fmtWhen(t) {
  if (typeof t !== 'number' || !t) return '';
  const d = new Date(t * 1000);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${clock12
    ? `${d.getHours() % 12 || 12}:${p(d.getMinutes())} ${d.getHours() < 12 ? 'AM' : 'PM'}` : `${p(d.getHours())}:${p(d.getMinutes())}`}`;
}

const st = (state) => (state && state.status && state.status.state) || '';
// The server waits and no game runs, so nobody can be connected: whatever is asked for is carried out at once.
const waits = (state) => ['needs-attention', 'waiting-for-nebula'].includes(st(state));

// The number of connected players, or null (the game does not run). state.players is the players contract
// { count, list?, source } (docs/how-it-works.md); a bare number from an older dsp-web counts too.
export function playerCount(state) {
  const p = state && state.players;
  if (typeof p === 'number') return p;
  return p && typeof p.count === 'number' ? p.count : null;
}
// The minutes until nobody has been connected for 5 minutes, or 0: that long already, or nobody was on since the game loaded.
// state.players.left_at: when the last player left (the keeper looks all the time, so the time before a request counts).
const waitLeft = (state, now) => {
  const left = state && state.players && state.players.left_at;
  return playerCount(state) === 0 && typeof left === 'number' && now >= left && now - left < 300 ? Math.ceil((300 - (now - left)) / 60) : 0;
};
const busySwitch = (state) => {
  const w = state && state.world;
  return st(state) === 'switching' || !!(w && w.request && w.request.journal);
};

// Which view: setup (steps and the Steam window), pin (the setup view, but the Steam window needs the PIN first),
// tabs (Server | Saves | Backups | Settings), lost (no answer from the container).
export function mode(state) {
  if (!state) return 'lost';
  const s = st(state);
  const step = (state.status && (state.status.step || STEP_OF[s])) || '';
  const setup = state.webui === 'setup-only' || SETUP_STATES.includes(s)
    || (s === 'failed' && SETUP_STEPS.includes(step));
  if (!setup) return 'tabs';
  const a = state.auth || {};
  return state.vnc && a.pin_set && !a.authed ? 'pin' : 'setup';
}

// Milliseconds until the next /api/state, or null: no polling while the page is hidden. Fast while something
// changes (setup, a switch, a job), slow while the server just runs.
export function pollDelay(state, hidden) {
  if (hidden) return null;
  if (!state) return 3000;
  const calm = ['server-running', 'needs-attention', 'waiting-for-nebula', 'stopped'];
  const job = state.job && state.job.running;
  const req = state.world && state.world.request;
  if (job || busySwitch(state) || (state.stop && state.stop.asked) || steamOf(state).asked || (req && (req.when === 'now' || st(state) === 'server-running')) || !calm.includes(st(state))) return 2000;
  return 10000;
}

export const READONLY = {
  host: 'This address is read-only without a PIN. Open the page by the server\'s IP address (for example '
    + 'http://192.168.1.10:8479) and set a PIN there (Settings > Access); after that this address works with the PIN too.',
  outside: 'Without a PIN, changes are accepted only from your home network. Set a PIN from there (Settings > '
    + 'Access); after that this address works with the PIN.',
  settings: 'The settings file cannot be read, so changes are off (it may hold a PIN). The container log says why; '
    + 'dsp-backup settings reset pin in the container\'s console fixes it.',
  pin: 'Read-only until you enter the PIN.',
};

// Update notices (bin/dsp-notice; state.notice: { critical: [{ id, title, text }], info: [...], latest }). Their words
// are plain text from this project's notices.json; the link is always this one, never one from that file.
export const RELEASES = 'https://github.com/matthewariel/dsp-nebula-server/releases';
export const NOTICE_HIDE_MS = 7 * 86400e3;
const UPDATE_HOW = [
  { where: 'Unraid:', text: 'Docker tab, dsp-nebula, "update ready". Not there? Press Check for Updates.' },
  { where: 'Docker Compose:', code: 'docker compose pull && docker compose up -d' },
  { where: 'Started with docker-compose.headless.yml:',
    code: 'docker compose -f docker-compose.headless.yml pull && docker compose -f docker-compose.headless.yml up -d' },
  { where: '', text: 'The game is saved first; players are disconnected while it restarts.' },
];
// HIDDEN: { id: until (ms) }, what this browser hid; NOWMS: its clock. A time further off than 7 days (a clock that
// was wrong) does not count.
const isHidden = (id, hidden, nowMs) => {
  const until = (hidden || {})[id];
  return typeof until === 'number' && until > nowMs && until <= nowMs + NOTICE_HIDE_MS;
};
export function noticeBanners(state, hidden, nowMs) {
  const n = (state && state.notice) || {};
  return (n.critical || []).filter((x) => !isHidden(x.id, hidden, nowMs)).map((x) => ({
    id: `update-${x.id}`, tone: 'bad', title: `Update needed: ${x.title}`, text: x.text, how: UPDATE_HOW, link: RELEASES,
    actions: [{ id: 'hide-notice', label: 'Hide for 7 days', notice: x.id }] }));
}
// The hidden notices after ID is hidden; those that ran out are dropped.
export function hideNotice(hidden, id, nowMs) {
  const kept = Object.entries(hidden || {}).filter(([k]) => isHidden(k, hidden, nowMs));
  return Object.fromEntries([...kept, [id, nowMs + NOTICE_HIDE_MS]]);
}
// The quiet lines: on the Server tab what no banner says now (info, a newer release, a hidden critical one); in
// Settings > About (ALL) everything.
export function noticeLines(state, hidden, nowMs, all = false) {
  const n = (state && state.notice) || {};
  const open = noticeBanners(state, hidden, nowMs).map((b) => b.id);
  const out = (n.critical || []).filter((x) => all || !open.includes(`update-${x.id}`)).map((x) => `Update needed: ${x.title}. ${x.text}`);
  out.push(...(n.info || []).map((x) => `${x.title}: ${x.text}`));
  const image = state && state.versions && state.versions.image;
  if (n.latest && (all || !open.length)) out.push(`Release ${n.latest} is out${image ? `; this server runs ${image}` : ''}.`);
  return out;
}

// Stops (bin/dsp-stop; state.stop: { note, hint, ended, asked, timeout, unraid }).
const stopOf = (state) => (state && state.stop) || {};
const stopTimeout = (state) => (finite(stopOf(state).timeout) ? stopOf(state).timeout : 150);
// The banner after a stop that lost something (note: { by, why, wait, save, save_at, lost, loaded: { save, at, chosen } }),
// or null. It waits until the start has chosen its save. NOW in seconds.
const STOP_WHY = { switch: 'switch', restore: 'roll back', restart: 'restart', update: 'update' };
export function stopBanner(state, now) {
  const n = stopOf(state).note;
  if (!n || !n.loaded) return null;
  const t = stopTimeout(state), got = n.loaded;
  const when = `at the last ${STOP_WHY[n.by] || 'stop'}`;
  const at = (x) => (x ? ` from ${clock(x, now)}` : '');
  let title, why, how = null;
  if (n.why === 'docker') {
    title = 'The last stop was cut off';
    why = 'The container was ended before the game had finished saving.';
    how = [...(stopOf(state).unraid ? [] : [{ where: 'Docker:', code: `docker stop -t ${t} <container>` },
      { where: 'Docker Compose:', code: `stop_grace_period: ${t}s` }]),
    { where: 'Unraid:', text: `set Settings > Docker > Docker stop timeout to ${t}. If the whole server was shutting down, set Settings > Disk `
      + 'Settings > Shutdown time-out to more than that.' }];
    how.push({ where: '', text: 'Or press Save and stop on the Server tab before you stop the container.' });
  } else if (n.why === 'wait') {
    title = 'The game was not saved in time';
    why = `The save ${when} was not finished when Stop wait (${n.wait || 90} s) ran out.`;
    how = [{ where: '', text: 'Raise Stop wait (Settings > Advanced), and keep Docker\'s stop timeout at least 60 s above it.' }];
  } else if (n.why === 'interrupted') {
    title = 'The server ended while it was saving';
    why = `The save ${when} was not finished: a crash or a power cut, perhaps.`;
  } else {
    title = 'The game was not saved';
    why = `The game ended before the save ${when} was finished. The log may say why.`;
  }
  const newest = n.save ? ` The newest complete save from before is ${n.save}${at(n.save_at)}.` : '';
  let then;
  if (got.chosen === 'switch') then = `Another save runs now.${n.world ? newest.replace('save from before', `save of ${n.world}`) : newest}`;
  else if (got.chosen === 'NEW') then = `A new game was started, as the NEW_GAME variable asks.${newest}`;
  else if (got.chosen) then = `The server loaded ${got.save}, as the ${got.chosen} variable asks.${newest}`;
  else if (!got.save) then = 'There was no complete save, so a new game was started.';
  else {
    then = `The server loaded ${got.save}${at(got.at)} instead`
      + (finite(n.lost) && n.lost > 0 ? `; up to ${fmtDuration(n.lost)} of play is lost.` : '.')
      // Nebula pauses an empty server, and a paused game makes no autosave: the last one is old, and nothing is missing.
      + (n.lost > 1800 ? ' Less if nobody was playing: the game is paused then.' : '');
  }
  return { id: 'stop-cut', tone: 'warn', title, text: `${why} ${then}`, how, actions: [{ id: 'dismiss-stop', label: 'Dismiss' }] };
}
// The note on the Server tab (Unraid only) that a stop may need longer than Unraid gives it, or ''. The container cannot
// see Unraid's setting, so it never says that it is wrong.
export function stopHint(state) {
  const x = stopOf(state).hint;
  if (!x || st(state) !== 'server-running') return '';
  const set = `set Settings > Docker > Docker stop timeout to ${stopTimeout(state)}, or use Save and stop here first.`;
  return finite(x.took) ? `Saving takes about ${Math.round(x.took)} s. Unraid gives a container 10 s to stop unless you change it: ${set}`
    : `This save is ${fmtBytes(x.size)}, so saving it may take 10 s or more. Unraid gives a container 10 s to stop unless you change it: ${set}`;
}
// The Server tab's card during and after Save and stop (NAME: the save's), or null: { title, tone, lines, steps: [{ label, mark }], start }.
const STOP_STEPS = ['Save the game', 'Close the game', 'Close Steam'];
export function stopView(state, now, name = '') {
  const s = st(state);
  if (s === 'stopping') {
    const d = String(state.status.detail || '');     // server.sh, stop_step
    const at = /^Closing Steam/.test(d) ? 2 : /^Closing the game/.test(d) ? 1 : 0;
    return { title: 'Saving and stopping', tone: 'busy', lines: ['Leave the container running until this is done.'],
      steps: STOP_STEPS.map((label, i) => ({ label, mark: i < at ? 'done' : i === at ? 'current' : 'waiting' })), start: false };
  }
  if (s !== 'stopped') return null;
  const e = stopOf(state).ended;
  const job = state.job && state.job.running;
  const after = [job ? 'Wait until the action below is done before you stop the container.'
    : 'You can stop the container now, or leave it as it is.', 'Restarting the container starts the server too.'].join(' ');
  if (!e) return { title: 'The server is stopped', tone: 'warn', lines: ['How the save ended cannot be told here; the log below says it.', after], steps: [], start: true };
  if (e.ok) {
    return { title: 'Saved and stopped', tone: 'ok', steps: [], start: true,
      lines: [`${name || 'The game'} was saved at ${clock(e.at, now)} as ${e.save}${e.size ? ` (${fmtBytes(e.size)})` : ''}.`, after] };
  }
  const next = e.next || {};
  const why = e.why === 'wait' ? `The save was not finished when Stop wait (${e.wait || 90} s) ran out. Raise Stop wait (Settings > Advanced) before the next try.`
    : 'The game ended before its save was finished. The log below may say why.';
  return { title: 'Stopped, but the game was not saved', tone: 'bad', steps: [], start: true,
    lines: [why, next.save ? `The next start loads ${next.save}${next.at ? ` from ${clock(next.at, now)}` : ''}; what was played after it is lost.`
      : 'There is no complete save to load at the next start. Restore a backup (Backups tab).', after] };
}
// What the Save and stop dialog says.
export function stopDialog(state) {
  const n = playerCount(state) || 0;
  return { title: 'Save and stop', ok: 'Save and stop',
    text: ['The game is saved and the server stops. The container and this page stay up, and Start server starts it again.',
      n ? `${n} player${n === 1 ? ' is' : 's are'} connected and will be disconnected.` : ''].filter(Boolean) };
}

// ---- the Steam account (bin/dsp-steam)
const steamOf = (state) => (state && state.steam) || {};
export const OLD_KEPT = 'The old sign-in is kept until the server has run with the new account.';
// The ways out next to the setup's steps, or null when there are none: { text, buttons: [{ id: 'switch'|'keep-old', label }] }.
// An account that was signed in by mistake is seen here first: the download does not begin, or the server does not start.
export function steamWays(state) {
  const x = steamOf(state);
  if (!state || !state.auth || !state.auth.writable) return null;
  if (x.asked) return { text: 'The Steam account is being changed.', buttons: [] };
  const buttons = [...(x.another ? [{ id: 'switch', label: 'Use another Steam account' }] : []),
    ...(x.old ? [{ id: 'keep-old', label: 'Keep the old account' }] : [])];
  if (!buttons.length) return null;
  return { text: [x.another ? 'Signed in with the wrong account? Use another one.' : '', x.old ? OLD_KEPT : ''].filter(Boolean).join(' '), buttons };
}
// What the dialogs of the two buttons say. ID: as in steamWays.
export function steamDialog(id, state) {
  const n = playerCount(state) || 0;
  const stop = st(state) === 'server-running' ? ['The server saves and stops.'] : [];
  if (n) stop.push(`${n} player${n === 1 ? ' is' : 's are'} connected and will be disconnected.`);
  if (id === 'keep-old') {
    return { title: 'Keep the old account', ok: 'Keep the old account',
      text: [[...stop, steamOf(state).another ? 'The new sign-in is deleted, and the server starts with the old account.'
        : 'The server starts with the old account.'].join(' ')] };
  }
  return { title: 'Use another Steam account', ok: 'Go to the sign-in',
    text: [[...stop, 'Steam\'s sign-in window then opens on this page.'].join(' '), 'The account has to own Dyson Sphere Program. Saves, backups, the game and the mods stay as they are.',
      steamOf(state).old ? 'The account signed in now is forgotten. The one from before is still kept.'
        : 'Until the server has run with the new account, you can go back to the old one. After that the old sign-in is deleted.'] };
}
// The Settings card: who is signed in, by the name others see on Steam.
export function steamCard(settings) {
  const x = settings && settings.steam;
  if (!x) return null;
  return { text: !x.signed_in ? 'No account is signed in.' : x.name ? 'Signed in as ' : 'An account is signed in.', name: x.signed_in ? x.name : '' };
}

// What to do about a save that could not be loaded, after the ERROR that says what happened. Nothing when that says it already.
function naAdvice(error, half) {
  const end = /[.!?]$/.test(error || '.') ? '' : '.';
  if (half) return `${end} Put that right, then try again.`;
  if (/\banother save\b/.test(error || '')) return '';
  return `${end} ${/\bthe game refused it\b/.test(error) ? 'It may be damaged: restore a backup of it, load' : 'Load'} another save, or try again.`;
}

// The notes above the tabs: [{ id, tone: bad|warn|info|busy, title, text, actions: [{ id, label }] }]; an update notice
// also has how (lines) and link. HIDDEN, NOWMS: see noticeBanners.
export function banners(state, hidden, nowMs) {
  const out = [];
  if (!state) return out;
  const w = state.world || {};
  const s = st(state);
  const na = w.needs_attention || (s === 'needs-attention' ? { error: state.status.needs_attention
    || state.status.detail } : null);
  if (na) {
    // A switch that stopped halfway (a full disk) is finished by "Try again"; until then no other save can be loaded.
    const half = !!(w.request && w.request.journal);
    out.push({ id: 'needs-attention', tone: 'bad', title: 'No save could be loaded',
      text: `${na.error || 'The server waits for another save to be picked.'}${naAdvice(na.error, half)}`,
      actions: [{ id: 'retry', label: 'Try again' }, ...(half ? [] : [{ id: 'worlds', label: 'Saves' }])] });
  }
  out.push(...noticeBanners(state, hidden, nowMs));
  // The server did not start with the account that is signed in (server.sh says so in the status).
  if (s === 'failed') {
    const ways = steamWays(state);
    if (ways && (steamOf(state).old || /\bdoes not own\b/.test(state.status.detail || ''))) {
      out.push({ id: 'steam-account', tone: 'warn', title: 'Steam account', text: ways.text, actions: ways.buttons.map((x) => ({ id: 'steam', way: x.id, label: x.label })) });
    }
  }
  const cut = stopBanner(state, state.now);
  if (cut) out.push(cut);
  const skip = state.backup_skipped;
  if (skip) {
    out.push({ id: 'backup-skipped', tone: 'warn', title: `No backup could be made since ${clock(skip.since, state.now)}`,
      text: `${skip.why ? `The last one was skipped: ${skip.why}. ` : ''}${skip.why && !/\bfree\b|space|quota/i.test(skip.why)
        ? 'Check the Backups folder: it has to be there, and the server has to be able to write to it.'
        : 'Free some room, keep fewer backups, or choose another folder for them. Lowering "Backups to keep" makes room at the next backup.'}`,
      actions: [{ id: 'backups', label: 'Backups' }] });
  }
  if (state.backup_slow) {
    out.push({ id: 'backup-slow', tone: 'warn', title: 'A backup does not end',
      text: `It began ${clock(state.backup_slow.since, state.now)}, and no other one is made until it is done. `
        + 'Does the disk with the Backups folder still answer? If it does, restart the container: the next backup begins anew.',
      actions: [{ id: 'backups', label: 'Backups' }] });
  }
  if (w.switch_failed) {
    const f = w.switch_failed;
    out.push({ id: 'switch-failed', tone: 'warn', title: 'The switch did not work',
      text: `${f.error || ''}${f.back_to ? ` The server went back to ${f.back_to}.` : ''}`.trim(),
      actions: [{ id: 'dismiss', label: 'Dismiss' }] });
  }
  const a = state.auth || {};
  if (a.why_readonly) {
    out.push({ id: 'readonly', tone: 'info', title: 'Read-only', text: READONLY[a.why_readonly] || '',
      actions: a.why_readonly === 'pin' ? [{ id: 'login', label: 'Enter PIN' }] : [] });
  }
  const so = w.save_override;
  if (so && so.value) {
    out.push({ id: 'save-var', tone: 'info', title: 'Save variable',
      text: so.applied
        ? `The SAVE variable (SAVE=${so.value}) was applied${so.at ? ` on ${fmtWhen(so.at)}` : ''} and is `
          + 'not applied again. Switching here works as usual; remove the variable when you like.'
        : `The SAVE variable (SAVE=${so.value}) is applied once, at the next start.`,
      actions: [] });
  }
  if (state.status) {
    for (const n of trackView(state.status, state.now).notices) {
      out.push({ id: 'notice', tone: 'info', title: n.title, text: n.text, actions: [] });
    }
  }
  return out;
}

// The save that is on its way in, from the request until the game has loaded it, or null. The page shows it over the tabs and
// keeps it in view: a load takes a minute or more, and the button for it may be far down the page.
//   phase  'waits' (for the players to leave, or for the server) or 'loads'
//   to     the save's id, '' when it is not known; named: it was asked for (a switch, a roll back), so not a plain start
//   text   what happens now, or what it waits for; begun: when the load began (seconds since 1970), or null
// status.switching is only set while the switch itself is carried out; world.pending_load from there until the game has loaded.
const LOADS = { switching: 'Saving the game, then loading the next save', 'server-starting': 'Getting ready to start', 'server-loading': 'Loading the save',
  'update-check': 'Checking for updates', backup: 'Backing up the save before the update', 'game-update': 'Updating the game', 'rolled-back': 'Loading the save' };
const LOAD_HINT = 'Usually about a minute; a large save takes a few.';
const ENDING = /^(Saving|Closing|Stopping)/;                  // a stop's own steps (server.sh, stop_step)
export function goingView(state, now = state && state.now) {
  const s = st(state), w = (state && state.world) || {}, status = (state && state.status) || {};
  if (s === 'needs-attention') return null;                    // its banner tells what is wrong, also of a switch cut short
  const req = w.request || null, coming = w.pending_load || {}, detail = String(status.detail || '');
  const back = !!req && req.action === 'restore';
  const from = back ? String(req.backup || '').split('/') : [];
  const asked = (req && req.to) || (from.length > 1 ? from[0] : '');
  const doing = (to) => (back ? `Rolling back${to ? ` ${to}` : ''}` : `Loading ${to}`);
  const loads = (to, named, title, text, begun) => ({ phase: 'loads', to, named, title, text, begun: begun.length ? Math.min(...begun) : null,
    hint: ['update-check', 'backup', 'game-update'].includes(s) ? '' : LOAD_HINT, actions: [] });
  // Whether what the server does now is what was asked for: the switch itself, or a stop or a start that will carry it out. One
  // that was asked for while another save loads waits for that one first.
  const under = !!req && (s === 'switching' || !!req.journal || (s === 'server-starting' && (ENDING.test(detail) || /^Getting ready/.test(detail))));
  if (s in LOADS && (!req || under)) {
    const to = status.switching || (under && asked) || coming.world || w.active || '';
    const named = !!(status.switching || (under && asked) || coming.world || (back && under));
    return loads(to, named, named ? doing(to) : s === 'switching' ? 'Switching saves' : ENDING.test(detail) ? 'The server is restarting' : s === 'server-loading' && to ? `Loading ${to}` : 'The server is starting',
      `${(detail || LOADS[s]).replace(/[\s.…]+$/, '')}...`, [status.step_since, coming.since].filter((t) => finite(t) && t > 0));
  }
  if (!req) return null;
  if (req.when === 'now' && !['stopped', 'stopping', 'waiting-for-nebula', 'failed'].includes(s)) return loads(asked, true, doing(asked), 'Asking the server to save and restart...', []);
  const n = playerCount(state);
  const text = s in LOADS ? `${coming.world || w.active || 'The save before it'} is loading first. After that it waits until nobody has been connected for 5 minutes.`
    : s !== 'server-running' ? 'It waits until the server starts.'
      : n ? `It waits until nobody has been connected for 5 minutes. ${n} player${n === 1 ? ' is' : 's are'} connected.`
        : n === 0 ? (waitLeft(state, now) ? `The last player left ${fmtAgo(state.players.left_at, now)}. It starts in about ${waitLeft(state, now)} min, unless somebody joins.`
          : 'Nobody is connected. It starts in a moment.') : 'It waits until nobody has been connected for 5 minutes.';
  return { phase: 'waits', to: asked, named: true, title: back ? `The roll back${asked ? ` of ${asked}` : ''} is waiting` : `${asked} is waiting to load`,
    text, begun: null, hint: '', actions: [...(!back && asked && s === 'server-running' ? ['now'] : []), 'cancel'] };
}

// The note over the tabs while the container gives no answer: what they show is from its last one.
export function lostBanner(state, now) {
  return { id: 'lost', tone: 'warn', title: 'No answer from the container',
    text: `This page shows how things were at ${clock(state && state.now, now)}. The container may be stopped or restarting, or the network is down. `
      + 'The page goes on by itself once there is an answer.', actions: [] };
}

const TONE = { 'server-running': 'ok', 'needs-attention': 'bad', failed: 'bad', 'steam-stopped': 'bad',
  'waiting-for-nebula': 'warn', 'rolled-back': 'warn' };

// The Server tab. LIST (GET /api/worlds) only adds the running save's name and details when it is there.
export function serverView(state, now, list) {
  const status = (state && state.status) || null;
  const s = st(state);
  const t = trackView(status || { state: 'server-starting' }, now);
  const w = (state && state.world) || {};
  const worlds = (list && list.worlds) || [];
  const run = worlds.find((x) => x.running) || null;
  const id = w.active || (status && status.world) || '';
  const save = run && run.save;
  const disk = [];
  const d = (state && state.disk) || {};
  for (const [k, label] of [['saves', 'Saves'], ['backups', 'Backups']]) {
    const x = d[k];
    if (!x) continue;
    if (k === 'backups') {
      const place = backupsPlace(d);
      if (place.big || x.same_disk) {
        disk.push({ label: 'Backups', text: place.big ? `${fmtBytes(x.used)}, on the same storage as the saves (Backups tab)`
          : 'on the same disk as the saves', ...(place.big ? { low: true } : {}) });
        continue;
      }
    }
    disk.push({ label, text: `${fmtBytes(x.free)} free of ${fmtBytes(x.total)}`, low: x.free < 10e9 });
  }
  const v = (state && state.versions) || {};
  const going = goingView(state);
  return {
    title: s ? (going && going.phase === 'loads' && going.named ? going.title : t.title) : 'Waiting for the server',
    text: s ? t.text : 'The server has not reported anything yet.',
    tone: TONE[s] || 'busy',
    running: s === 'server-running',
    rows: s && !['server-running', 'needs-attention', 'stopping', 'stopped'].includes(s) ? t.rows : [],
    stop: stopView(state, now, (run && run.name) || id),
    stopHint: stopHint(state),
    world: id ? { id, name: (run && run.name) || id, gameName: save && save.game_name !== (run && run.name)
      ? save.game_name || '' : '' } : null,
    playTime: save ? fmtPlayTime(save.play_time_h) : '',
    lastSave: save && save.save_time_utc ? save.save_time_utc : '',
    players: playerCount(state),
    port: joinPort(state),
    disk,
    versions: [['Image', v.image], ['Game', v.game], ['Nebula', v.nebula]].filter((x) => x[1])
      .map(([k, x]) => `${k} ${x}`).join(' · '),
    speed: speedText(state && state.speed, playerCount(state), now),
    uptime: s === 'server-running' && state.speed ? fmtUptime(state.speed.running_since, now) : '',
    speedCard: speedCard(s === 'server-running' ? state.speed : null, playerCount(state), now, s === 'server-running'),
    saveCard: saveCard(id, run, s === 'server-running' ? state.speed : null, now),
    playersCard: playersCard(s === 'server-running' ? state.players : null, now),
  };
}

// The port players join on: Settings > Game, Game port (state.join_port), else the game's own port. The container
// cannot see Docker's port mapping, so a host port other than the game's is set there.
export function joinPort(state) {
  const ok = (p) => Number.isInteger(p) && p > 0 && p < 65536;
  if (state && ok(state.join_port)) return state.join_port;
  return state && ok(state.port) ? state.port : 8469;
}

// The join address on the Server tab: this page's host (an IP address or a name, as the browser opened it) and the
// game port. HOST: location.hostname. A host only this computer knows (localhost) gets a note instead.
export function joinView(state, host) {
  const port = joinPort(state);
  let h = String(host || '').trim();
  if (h.includes(':') && !h.startsWith('[')) h = `[${h}]`;  // an IPv6 address
  const local = !h || /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/i.test(h);
  const name = !local && !h.startsWith('[') && !/^\d+\.\d+\.\d+\.\d+$/.test(h);
  return {
    address: local ? `<server IP>:${port}` : `${h}:${port}`,
    port,
    copyable: !local,
    note: local ? 'Open this page by the server\'s address on your network to see the full address.'
      : 'Players type this in Nebula\'s Join Game. From outside your network they use your public IP, with this '
        + 'port forwarded on your router.'
        + (name ? ' If this name points at a proxy, use the server\'s LAN IP instead.' : ''),
  };
}

// A dev build (its image version is dev-<commit>; releases are x.y.z): the page then has a gold name with a DEV BUILD tag.
// title and icon are the browser tab's: the orbit mark in the page's color.
export function brandView(state) {
  const image = state && state.versions && state.versions.image;
  const dev = typeof image === 'string' && image.startsWith('dev-');
  const c = dev ? '%23ffd75e' : '%2338c8ff';
  const ring = (turn) => `<ellipse cx='18' cy='18' rx='16' ry='6' fill='none' stroke='${c}' stroke-width='2.4' transform='rotate(${turn} 18 18)'/>`;
  return { dev, title: `${dev ? 'DEV · ' : ''}DSP Nebula server`,
    icon: `data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 36 36'><circle cx='18' cy='18' r='7' fill='${c}'/>${ring(0)}${ring(60)}</svg>` };
}

// The header: the line under the brand, the versions on the right, and the status badge. LOST: the container gives no
// answer, so how long it has been up and when the next backup comes are not known.
const BADGE_OF = { 'server-running': ['Running', 'ok'], 'needs-attention': ['Needs attention', 'bad'],
  failed: ['Needs attention', 'bad'], 'steam-stopped': ['Needs attention', 'bad'], 'rolled-back': ['Starting', 'warn'],
  'waiting-for-nebula': ['Stopped', 'warn'], switching: ['Switching', 'warn'], stopping: ['Stopping', 'warn'],
  stopped: ['Stopped', 'muted'] };
export function headerView(state, now, host, lost) {
  const s = st(state);
  const v = (state && state.versions) || {};
  const running = s === 'server-running' && !lost;
  const facts = [host || ''];
  facts.push(`port ${joinPort(state)}`);
  if (running && state.speed && state.speed.running_since) facts.push(`up ${fmtShort(now - state.speed.running_since)}`);
  const b = running && state.backup;
  if (b) {
    const left = b.due ? Math.ceil((b.due - now) / 60) : 0;
    facts.push(left > 0 ? `next backup in ${left} min` : 'next backup at the next autosave');
  }
  let badge = BADGE_OF[s] || (s ? ['Starting', 'warn'] : ['Stopped', 'muted']);
  if (busySwitch(state)) badge = ['Switching', 'warn'];
  if (lost) badge = ['No answer', 'warn'];
  return {
    facts: facts.filter(Boolean).join(' · '),
    image: v.image ? `dsp-nebula ${v.image}` : 'dsp-nebula',
    nebula: [v.nebula ? `Nebula ${v.nebula}` : '', v.game ? `for DSP ${v.game}` : ''].filter(Boolean).join(' · '),
    badge: { label: badge[0], tone: badge[1] },
  };
}

// "3h 12m", "45m", "2d 4h": the uptime in the header.
export function fmtShort(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '';
  const m = Math.floor(seconds / 60), hh = Math.floor(m / 60), d = Math.floor(hh / 24);
  if (d >= 1) return `${d}d ${hh % 24}h`;
  if (hh >= 1) return `${hh}h ${m % 60}m`;
  return `${Math.max(1, m)}m`;
}

// HH:MM for a time today (NOW), else the date and time.
const clock = (t, now) => {
  const when = t ? fmtWhen(t) : '';
  return when && now && when.slice(0, 10) === fmtWhen(now).slice(0, 10) ? when.slice(11) : when;
};
const num = (x) => (typeof x === 'number' && Number.isFinite(x) ? (x >= 10 ? Math.round(x) : Math.round(x * 10) / 10) : null);

// Extra values of one player or planet row, in a fixed order for the known ones, then any others: the 1.2 stats
// plugin only adds data, the page shows it as it comes.
const finite = (x) => typeof x === 'number' && Number.isFinite(x);
const text = (x) => typeof x === 'string' || finite(x);
const upsText = (x) => (x < 100 ? x.toFixed(1) : String(Math.round(x)));
// Each known key: [does the value have the right type, how it shows]. A value of the wrong type is left out.
const KNOWN = {
  ping_ms: [finite, (x) => `${Math.round(x)} ms`],
  ups: [finite, (x) => `${upsText(x)} UPS`],
  planet: [text, String],
  status: [text, String],
};
function rowValues(row, now) {
  const out = [];
  for (const [k, [ok, f]] of Object.entries(KNOWN)) {
    // status "playing" is the normal case and "joining" shows as its own tag (playersCard): neither as a value.
    if (k === 'status' && (row[k] === 'playing' || row[k] === 'joining')) continue;
    if (ok(row[k]) && row[k] !== '') out.push(f(row[k]));
  }
  for (const [k, x] of Object.entries(row).sort(([a], [b]) => a.localeCompare(b))) {
    if (k === 'name' || k === 'since' || k in KNOWN) continue;
    const label = k.replace(/_/g, ' ');
    // Other keys show with their name: "deaths 3", "afk" (a true flag; false shows nothing).
    if (x === true) out.push(label);
    else if ((typeof x === 'string' && x !== '') || finite(x)) out.push(`${label} ${x}`);
  }
  // since (seconds): when the player connected or joined, "since 14:02" (the date too when not today).
  if (finite(row.since) && row.since > 0) out.push(`since ${clock(row.since, now)}`);
  return out;
}
const NAME_MAX = 32;
const rows = (list, now) => (Array.isArray(list) ? list : []).filter((x) => x && typeof x === 'object')
  .map((x) => ({ name: text(x.name) ? String(x.name).slice(0, NAME_MAX) : '', values: rowValues(x, now),
    ...(x.status === 'joining' ? { joining: true } : {}) }));

// The GAME SPEED card: state.speed is { ups, paused, at, history: [ups, ...] (this run, oldest first),
// planets?: [{ name, ups?, ... }] }. RUNNING false: the game does not run.
export function speedCard(sp, players, now, running) {
  const out = { value: '', unit: '', line: '', history: [], planets: [], dim: false };
  if (!running || !sp) {
    return { ...out, value: '–', line: running ? 'Not known yet: it needs two autosaves of this run.'
      : 'Shown while the server runs.', dim: true };
  }
  const n = num(sp.ups);
  const at = clock(sp.at, now);
  out.history = (Array.isArray(sp.history) ? sp.history : []).filter((x) => typeof x === 'number' && Number.isFinite(x));
  out.planets = rows(sp.planets, now);
  if (players === 0) {
    return { ...out, value: 'Paused', dim: true, line: `Nebula pauses the game while nobody is connected${
      n && !sp.paused ? ` · last measured ${n} UPS, ${at}` : ''}` };
  }
  if (sp.paused) return { ...out, value: 'Paused', dim: true, line: 'The game did not move between the last two autosaves.' };
  if (n === null) return { ...out, value: '–', dim: true, line: 'Not known yet: it needs two autosaves of this run.' };
  const big = sp.ups < 100 ? sp.ups.toFixed(1) : String(Math.round(sp.ups));
  return { ...out, value: big, unit: 'UPS', line: `Full speed is 60 · from the last two autosaves${at ? `, ${at}` : ''}` };
}

// The points of the trend line, in a 0..W x 0..H box, scaled to the values (at least 4 UPS high, so the small
// wobble of a server at full speed stays small). '' below two values.
export function sparkPoints(values, w = 400, h = 40) {
  const v = (values || []).filter((x) => typeof x === 'number' && Number.isFinite(x));
  if (v.length < 2) return '';
  const lo = Math.min(...v), hi = Math.max(...v), mid = (lo + hi) / 2, span = Math.max(4, hi - lo);
  const y = (x) => h / 2 - ((x - mid) / span) * (h - 6);
  return v.map((x, i) => `${Math.round((i / (v.length - 1)) * w)},${y(x).toFixed(1)}`).join(' ');
}

// The SAVE card: the running save's name, then seed · stars · size · autosaved HH:MM where known.
export function saveCard(id, run, sp, now) {
  if (!id) return { name: '', facts: 'No save is running.' };
  const save = (run && run.save) || {};
  const seed = run && run.galaxy_seed !== undefined && run.galaxy_seed !== null ? run.galaxy_seed : save.galaxy_seed;
  const stars = (run && run.star_count) || save.star_count;
  const facts = [seed !== undefined && seed !== null ? `seed ${seed}` : '', stars ? `${stars} stars` : '',
    run && run.size ? fmtBytes(run.size) : '', sp && sp.at ? `autosaved ${clock(sp.at, now)}` : ''].filter(Boolean);
  if (run && !run.has_save && !facts.length) facts.push('a new game: no save yet');
  return { name: (run && run.name) || id, id, facts: facts.join(' · ') };
}

// The PLAYERS card: the count (network connections), then one row per player when a list is there: names from
// the game's log (source "log"; a player still joining has no name yet), extra values from a stats plugin. Names
// are chosen by the players: shown as text only, cut at 32 characters. NOW (seconds) for "since 14:02".
export function playersCard(p, now) {
  const count = typeof p === 'number' ? p : p && typeof p.count === 'number' ? p.count : null;
  const list = p && typeof p === 'object' ? rows(p.list, now) : [];
  let note = '';
  if (count === null) note = 'Shown while the server runs.';
  else if (!list.length) note = count === 0 ? 'Nobody connected.' : 'No names in the game\'s log yet.';
  else if (list.length !== count) {
    note = `The game's log lists ${list.length}, the network shows ${count} connected; the count is the network's.`;
  }
  return { count: count === null ? '–' : String(count), rows: list, note, source: (p && p.source) || '' };
}

// "3 h 20 min", "45 min", "2 days 4 h". THEN and NOW in seconds.
export function fmtDuration(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '';
  const m = Math.floor(seconds / 60), hh = Math.floor(m / 60), d = Math.floor(hh / 24);
  if (d >= 1) return `${d} day${d === 1 ? '' : 's'}${hh % 24 ? ` ${hh % 24} h` : ''}`;
  if (hh >= 1) return `${hh} h${m % 60 ? ` ${m % 60} min` : ''}`;
  return `${Math.max(1, m)} min`;
}

// How long the game has run since it loaded: "3 h 20 min (since 2026-12-21 10:00)".
export function fmtUptime(since, now) {
  if (typeof since !== 'number' || !since || !(now >= since)) return '';
  return `${fmtDuration(now - since)} (since ${fmtWhen(since)})`;
}

// The game's speed from its last two autosaves (state.speed, from dsp-web), as one line; '' while it does not run.
// PLAYERS 0: Nebula pauses the game and it stops autosaving, so the last number is old; it is shown as such. The
// time is the clock time when it is from today (NOW), else the date too.
export function speedText(sp, players, now) {
  if (!sp) return '';
  const n = typeof sp.ups === 'number' ? (sp.ups >= 10 ? Math.round(sp.ups) : Math.round(sp.ups * 10) / 10) : null;
  const when = sp.at ? fmtWhen(sp.at) : '';
  const at = when && now && when.slice(0, 10) === fmtWhen(now).slice(0, 10) ? when.slice(11) : when;
  if (players === 0) {
    return n && !sp.paused ? `paused while nobody is connected (last measured: about ${n} ticks per second, ${at})`
      : 'paused while nobody is connected';
  }
  if (sp.paused) return 'paused (nobody connected)';
  if (n === null) return 'not known yet (it needs two autosaves of this run)';
  return `about ${n} ticks per second (60 is full speed), from the last two autosaves${at ? `, ${at}` : ''}`;
}

// The Server log panel (GET /api/log): WHICH is 'server' (the container's own lines) or 'game' (the game's log).
// LOG may be a refusal ({ ok: false, error }): the log is only for those who may change things.
export function logView(log, which) {
  if (log && log.ok === false) {
    return { lines: [], empty: log.error === 'pin-required' ? 'Enter the PIN to see the log.'
      : READONLY[log.error] || errorText(log.error, log.message) };
  }
  const lines = (log && Array.isArray(log[which]) ? log[which] : []).map(String);
  return {
    lines,
    empty: !log ? 'Loading…' : lines.length ? '' : which === 'game'
      ? 'The game has not written anything yet.' : 'Nothing logged yet.',
  };
}

// The live line at the bottom of the Server log card: what the server does now and for how long, or null while it runs
// (or while nothing is reported). { text, time, still }: STILL when nothing moves (it waits for somebody, or stopped).
// status.since is when the state was last written; a percentage is written again and again, so there the step's own
// start counts.
const STILL = ['needs-attention', 'failed', 'steam-stopped', 'waiting-for-nebula', 'stopped'];
export function liveLine(state, now) {
  const s = st(state);
  if (!s || s === 'server-running') return null;
  const t = trackView(state.status, now);
  if (STILL.includes(s)) return { text: (s === 'stopped' && state.status.detail) || t.title, time: '', still: true };
  const detail = typeof state.status.detail === 'string' ? state.status.detail : '';
  const begun = t.percent !== null && finite(state.status.step_since) ? state.status.step_since : state.status.since;
  return { text: `${(detail || t.title).replace(/[\s.…]+$/, '')}...`, still: false,
    time: finite(begun) && begun > 0 && now >= begun - 5 ? duration(now - begun) : '' };
}

// The key a tab is redrawn by: the state without its clock (it changes at every poll; a redraw takes the keyboard
// focus and the scroll away), but with the minute, so "5 min ago" and "Running for" still move.
export function tabKey(tab, state, ...parts) {
  const s = state && typeof state === 'object' ? { ...state, now: Math.floor((state.now || 0) / 60) } : state;
  return JSON.stringify([tab, s, ...parts]);
}

// Files picked or dropped on the Saves tab: what will be uploaded into saves/import, and in which order (the files
// next to a .dsv first, the .dsv last: the import list sees a save once its .dsv is there). FILES: [{ name, size }];
// INIMPORT: names already in the import folder; FREE: free bytes on the saves disk (state.disk.saves.free).
const UPLOAD_KIND = /^(.+)\.(dsv|server|moddsv)$|^(.+)\.dsv\.[A-Za-z0-9_-]{1,40}$/;
const UPLOAD_BAD = /[/\\\x00-\x1f\x7f:*?"<>|]/;
export const UPLOAD_KEEP = 5e9;            // free room that stays on the saves disk (dsp-backup's SAVE_DISK_MIN)
export const UPLOAD_SIDE_MAX = 2 ** 31;    // a .server, .moddsv or .dsv.<mod>
export function uploadPlan(files, inImport, free) {
  const have = new Set(inImport || []);
  const items = (files || []).map((f, i) => {
    const name = String(f.name || '');
    const m = UPLOAD_KIND.exec(name);
    const it = { i, name, size: f.size, stem: m ? (m[1] || m[3]) : '', dsv: !!(m && m[2] === 'dsv'), error: '' };
    if (!name || name.length > 200 || UPLOAD_BAD.test(name) || /^[.\- ]|[. ]$/.test(name)) it.error = 'not a plain file name';
    else if (!m) it.error = 'not a file of a save (NAME.dsv, NAME.server, NAME.moddsv)';
    else if (!f.size) it.error = 'empty';
    else if (!it.dsv && f.size > UPLOAD_SIDE_MAX) it.error = 'larger than 2 GB; the files next to a save are small';
    else if (have.has(name)) it.error = 'in the import folder already';
    return it;
  });
  const stems = new Set(items.filter((x) => x.dsv && !x.error).map((x) => x.stem));
  for (const it of items) {
    if (!it.error && !it.dsv && !stems.has(it.stem) && !have.has(`${it.stem}.dsv`)) {
      it.error = `no ${it.stem}.dsv with it: drop the .dsv together with it`;
    }
  }
  const ok = items.filter((x) => !x.error);
  const total = ok.reduce((n, x) => n + (x.size || 0), 0);
  // The upload, then its copy into saves/worlds at the import, and 5 GB left for the game's autosaves.
  if (ok.length && typeof free === 'number' && 2 * total + UPLOAD_KEEP > free) {
    for (const x of ok) {
      x.error = `not enough free disk space: ${fmtBytes(2 * total + UPLOAD_KEEP)} is needed (the upload, its copy `
        + `when it is imported, and 5 GB that stays free for the game's saves), ${fmtBytes(free)} is free`;
    }
  }
  const send = items.filter((x) => !x.error).sort((a, b) => (a.stem.localeCompare(b.stem)) || (a.dsv - b.dsv));
  return { items, send, total: send.reduce((n, x) => n + (x.size || 0), 0) };
}

// -- the save finder: the PC's save folder, chosen or dropped on the Saves tab, as a list of saves to tick.
// The folder window of a browser has no start folder on plain HTTP, so the page shows the path to paste into it.
export function guessOs(userAgent) {
  const ua = String(userAgent || '');
  if (/Android|iPhone|iPad|Mobile/i.test(ua)) return 'phone';
  return /Linux|X11|CrOS/i.test(ua) && !/Windows/i.test(ua) ? 'linux' : 'windows';
}
export const SAVE_FOLDERS = {
  windows: { label: 'Windows', path: '%USERPROFILE%\\Documents\\Dyson Sphere Program\\Save',
    hint: 'Not there? If OneDrive keeps your Documents, look in %USERPROFILE%\\OneDrive\\Documents instead.' },
  linux: { label: 'Linux', path: '~/.local/share/Steam/steamapps/compatdata/1366540/pfx/drive_c/users/steamuser/'
    + 'Documents/Dyson Sphere Program/Save',
  hint: 'Not there? With the game in another Steam library, compatdata is in that library\'s steamapps folder. '
    + 'Flatpak Steam keeps it under ~/.var/app/com.valvesoftware.Steam/.local/share/Steam.' },
};

// The start of a .dsv in the browser: read_header in bin/dsp-backup, plus where the save's own picture is. BYTES: a
// Uint8Array of the first 64 bytes; SIZE: the file's. Returns { complete, version, tick, shot: { start, end } | null },
// or null when it is not a save.
export const HEADER_BYTES = 64;
export const SHOT_MAX = 2 * 1024 * 1024;
export function readSaveHeader(bytes, size) {
  if (!bytes || bytes.length < 30 || String.fromCharCode(...bytes.subarray(0, 6)) !== 'VFSAVE') return null;
  const d = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const hv = d.getInt32(14, true);
  let pos = 18 + (hv >= 7 ? 2 : 0) + (hv >= 8 ? 1 : 0);
  const n = hv >= 6 ? 4 : 3;
  if (bytes.length < pos + 4 * n + 16) return null;
  const version = Array.from({ length: n }, (_, i) => d.getInt32(pos + 4 * i, true)).join('.');
  pos += 4 * n;
  const tick = Number(d.getBigInt64(pos, true));
  pos += 16;
  const len = bytes.length >= pos + 4 ? d.getInt32(pos, true) : 0;
  const start = pos + 4;
  const shot = len >= 24 && len <= SHOT_MAX && start + len <= size ? { start, end: start + len } : null;
  return { complete: size > 0 && d.getBigInt64(6, true) === BigInt(size), old: hv < 4, version, tick, shot };
}
// A PNG of a sane size (its first 24 bytes): anything else in the picture's place is not shown.
export function pngOk(b) {
  if (!b || b.length < 24 || [137, 80, 78, 71, 13, 10, 26, 10].some((x, i) => b[i] !== x)) return false;
  const d = new DataView(b.buffer, b.byteOffset, b.byteLength);
  const w = d.getUint32(16), hh = d.getUint32(20);
  return w > 0 && hh > 0 && w <= 4096 && hh <= 4096;
}

// The saves in a chosen folder, newest first. FILES: [{ path: 'Save/a.dsv', size, mtime }], as the browser lists them
// (the first part is the chosen folder). Taken from the chosen folder itself; when it has no .dsv, from a
// "Dyson Sphere Program/Save" folder inside it (the one with the newest save). Other subfolders are left out.
// Returns { saves: [{ stem, title, mtime, size, files: [index], dsv: index, error }], more, elsewhere }: MORE saves past
// the limit, ELSEWHERE .dsv files in folders that were not looked at.
export const FOLDER_SAVES_MAX = 500;
export function folderSaves(files, limit = FOLDER_SAVES_MAX) {
  const dirs = new Map();
  let dsvs = 0;
  (files || []).forEach((f, i) => {
    const parts = String(f.path || '').split('/').filter(Boolean);
    const name = parts.pop() || '';
    const m = UPLOAD_KIND.exec(name);
    if (!m) return;
    const key = parts.join('/');
    if (!dirs.has(key)) dirs.set(key, { depth: parts.length, newest: -1, stems: new Map() });
    const dir = dirs.get(key);
    const stem = m[1] || m[3], dsv = m[2] === 'dsv';
    if (!dir.stems.has(stem)) dir.stems.set(stem, { stem, dsv: -1, files: [], size: 0, mtime: 0 });
    const s = dir.stems.get(stem);
    s.files.push(i);
    s.size += f.size || 0;
    if (dsv) { s.dsv = i; s.mtime = f.mtime || 0; dir.newest = Math.max(dir.newest, s.mtime); dsvs += 1; }
  });
  const withSaves = [...dirs].filter(([, d]) => d.newest >= 0);
  const top = withSaves.find(([, d]) => d.depth <= 1);
  const inside = withSaves.filter(([k]) => /(^|\/)Dyson Sphere Program\/Save$/i.test(k)).sort((a, b) => b[1].newest - a[1].newest)[0];
  const pick = top || inside;
  const all = pick ? [...pick[1].stems.values()].filter((s) => s.dsv >= 0) : [];
  all.sort((a, b) => b.mtime - a.mtime || a.stem.localeCompare(b.stem));
  const saves = all.slice(0, limit).map((s) => {
    const auto = /^_autosave_(\d+)$/.exec(s.stem);
    const f = files[s.dsv];
    return { ...s, title: s.stem === '_lastexit_' ? 'Last exit' : auto ? `Autosave ${Number(auto[1]) + 1}` : s.stem,
      error: uploadPlan([{ name: `${s.stem}.dsv`, size: f.size }], [], undefined).items[0].error };
  });
  return { saves, more: all.length - saves.length, elsewhere: dsvs - all.length };
}

// One line of the finder's list: SAVE from folderSaves, HEAD from readSaveHeader (undefined: not read yet), GAME: the
// server's game version. blocked: why it cannot be ticked, or ''.
const versionNewer = (a, b) => {
  const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number);
  if (x.some(Number.isNaN) || y.some(Number.isNaN) || !b) return false;
  for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};
export function finderRow(save, head, game, files) {
  let blocked = save.error || '';
  if (!blocked && head === null) blocked = 'not a Dyson Sphere Program save';
  if (!blocked && head) {
    if (!head.complete) blocked = 'incomplete: cut short, or the game is still writing it';
    else if (head.old) blocked = 'saved with a game too old to read here';
    else if (versionNewer(head.version, game)) blocked = `saved with game ${head.version}, newer than the server's ${game}`;
  }
  const out = [fmtBytes(save.size)];
  if (head && head.tick >= 0) out.push(`play time ${fmtPlayTime(head.tick / 216000)}`);
  if (head) out.push(`game ${head.version}`);
  const server = save.files.some((i) => String(files[i].path).endsWith('.server') && files[i].size > 0);
  out.push(server ? 'with its players' : 'single-player');
  return { title: save.title, file: save.title === save.stem ? '' : `${save.stem}.dsv`, facts: out.filter(Boolean), blocked };
}

// The finder's status line. FINDER: { busy, found (folderSaves, or null: nothing chosen), info: { count, cut, unreadable } }.
export function finderStatus({ busy, found, info = {} }) {
  if (busy) return 'Reading the folder…';
  if (!found) return '';
  const n = found.saves.length, away = found.elsewhere;
  if (n) {
    return [`${n} ${n === 1 ? 'save' : 'saves'} found, newest first. Tick the ones to bring over.`,
      found.more ? `${found.more} older ones are not listed.` : '',
      away ? `${away} more .dsv ${away === 1 ? 'file' : 'files'} in other folders ${away === 1 ? 'is' : 'are'} not listed: choose the folder that holds them.` : '',
      info.cut ? 'The folder is very big: not all of it was read.' : ''].filter(Boolean).join(' ');
  }
  if (away) return 'No saves right in that folder, only in folders inside it. Choose the folder that holds the .dsv files.';
  if (info.cut) return 'That folder is too big to search. Choose the Save folder itself (its path is under Where are my saves?).';
  if (info.unreadable) return 'That folder, or a part of it, could not be read. Try the Choose save folder button.';
  if (!info.count) return 'That folder is empty.';
  return 'No saves (.dsv files) in that folder. Choose the Save folder (its path is under Where are my saves?).';
}

// After a batch of uploads: the files next to a save that went in while their .dsv did not (canceled, refused).
// They wait alone in saves/import, where the import list does not show them. UPLOADS: [{ name, stem, dsv, state }].
// Returns a sentence, or ''.
export function uploadLeftovers(uploads) {
  const list = uploads || [];
  const lost = new Set(list.filter((u) => u.dsv && ['failed', 'cancelled'].includes(u.state)).map((u) => u.stem));
  const left = list.filter((u) => !u.dsv && u.state === 'done' && lost.has(u.stem)).map((u) => u.name);
  if (!left.length) return '';
  const stems = [...new Set(list.filter((u) => left.includes(u.name)).map((u) => u.stem))];
  return `${left.join(', ')} ${left.length === 1 ? 'is' : 'are'} still in saves/import without `
    + `${stems.map((s) => `${s}.dsv`).join(', ')}: drop the .dsv again, or delete ${left.length === 1 ? 'it' : 'them'} there.`;
}

// Whether an action can be done now: { ok, why }.
export function can(state, action, world) {
  const no = (why) => ({ ok: false, why });
  if (!state || !state.auth || !state.auth.writable) {
    return no(READONLY[(state && state.auth && state.auth.why_readonly) || 'pin'] || 'Read-only.');
  }
  const w = state.world || {};
  const req = w.request;
  const job = state.job && state.job.running;
  if (['import', 'restore', 'backup', 'verify', 'move'].includes(action) && job) {
    return no('Another long action is running; wait until it is done.');
  }
  if (st(state) === 'stopping' && ['load', 'restore'].includes(action)) return no('The server is stopping; wait until it has stopped.');
  if (busySwitch(state) && ['load', 'delete', 'restore', 'import', 'cancel', 'move'].includes(action)) {
    return no('A switch is under way.');
  }
  // Another Steam account: dsp-steam's reasons.
  if (action === 'steam-switch' || action === 'steam-keep-old') {
    if (job && ['import', 'restore'].includes(state.job.kind)) return no('An import or a restore is running; wait until it is done.');
    if (st(state) === 'stopping') return no('The server is stopping; wait until it has stopped.');
    if (steamOf(state).asked) return no('The Steam account is being changed.');
    if (action === 'steam-keep-old') return steamOf(state).old ? { ok: true, why: '' } : no('There is no old account to go back to.');
    if (!steamOf(state).another) return no('Not with SETUP off, or while nobody is signed in.');
    return { ok: true, why: '' };
  }
  // Save and stop: the same reasons as dsp-stop's and dsp-web's.
  if (action === 'save-stop') {
    const s = st(state);
    if (s === 'stopping' || stopOf(state).asked) return no('The server is stopping already.');
    if (s === 'stopped') return no('The server is stopped.');
    if (busySwitch(state) || (req && req.when === 'now')) return no('A switch is under way; wait until the save has loaded.');
    // The save and the end of the game before a restart of its own (server.sh, stop_step).
    if (s === 'server-starting' && /^(Saving|Closing)/.test(state.status.detail || '')) return no('The server is restarting; try again once it runs.');
    if (s !== 'server-running') return no('No save is loaded, so there is nothing to save.');
    if (job && ['import', 'restore'].includes(state.job.kind)) return no('An import or a restore is running; wait until it is done.');
    return { ok: true, why: '' };
  }
  if (action === 'load') {
    if (!world) return no('');
    if (world.running) return no(st(state) === 'stopped' ? 'This save loads when you press Start server (Server tab).' : 'This save is running.');
    if (req && req.to === world.id) return no('A switch to this save is already requested.');
    if (world.save && world.save.length_ok === false) return no('Its save file is incomplete.');
    return { ok: true, why: '' };
  }
  if (action === 'delete') {
    if (!world) return no('');
    if (world.running) return no('The running save cannot be deleted; load another one first.');
    if (req && req.to === world.id) return no('A switch to this save is pending; cancel it first.');
    return { ok: true, why: '' };
  }
  if (action === 'cancel') return req && !req.journal ? { ok: true, why: '' } : no('Nothing is pending.');
  return { ok: true, why: '' };
}

// Feedback (the button in the header and on the setup page): every place it leads to, in the order shown. A link opens in
// a new tab; the one without an address is the log download. Nothing is sent from here: the address of a new issue only
// carries the three versions and the kind of Docker, and GitHub shows them in the form before anyone sends it. The names
// of the fields are the ids in .github/ISSUE_TEMPLATE/, and installed servers keep using them, so they stay the same.
const ISSUES = 'https://github.com/matthewariel/dsp-nebula-server/issues/new';
const FORUM = 'https://forums.unraid.net/topic/201684-support-dsp-nebula-server-dyson-sphere-program-dedicated-multiplayer-server/';
const versionOnly = (v) => (/^[0-9A-Za-z.+-]{1,40}$/.test(v || '') ? v : '');
// DEMO: the page is the demo, so an issue from there does not look like one about a real server. LOST: no answer from
// the container, so there is nothing to download from.
export function feedbackView(state, { demo, lost } = {}) {
  const v = (state && state.versions) || {};
  const unraid = !!(state && state.unraid);
  const fields = { image: versionOnly(v.image), game: versionOnly(v.game), nebula: versionOnly(v.nebula),
    system: demo ? 'Demo' : state ? (unraid ? 'Unraid' : 'Docker') : '' };
  const issue = (template, names) => `${ISSUES}?${new URLSearchParams([['template', template],
    ...names.filter((n) => fields[n]).map((n) => [n, fields[n]])])}`;
  const noLogs = lost || !state || state.webui === 'setup-only';
  const logs = can(state, 'logs');
  return {
    items: [
      { id: 'bug', label: 'Report a bug', text: 'On GitHub, with your versions filled in.', href: issue('bug.yml', ['image', 'game', 'nebula', 'system']) },
      { id: 'idea', label: 'Suggest something', text: 'An idea for the server or this page, on GitHub.', href: issue('idea.yml', ['image']) },
      // The forum is for people who run Unraid; on any other system GitHub is the place for questions, too.
      ...(unraid ? [{ id: 'forum', label: 'Ask in the Unraid forum', text: 'The support thread of this app.', href: FORUM }] : []),
      ...(noLogs ? [] : [{ id: 'logs', label: 'Download logs to attach', off: !logs.ok,
        text: logs.ok ? 'Without passwords, the PIN and public IP addresses. Player names, home network addresses and the names of your saves stay in.' : logs.why }]),
    ],
    foot: (noLogs ? 'The log to attach is data/logs/server.log in the Appdata folder. ' : '') + 'GitHub needs a free account. This page sends nothing by itself.',
  };
}

// The support bundle's file name (GET /api/logs.tar.gz) from its Content-Disposition header: only safe characters.
export function bundleFileName(disposition) {
  const m = /filename="([A-Za-z0-9_.-]{1,120}\.tar\.gz)"/.exec(String(disposition || ''));
  return m ? m[1] : 'dsp-nebula-logs.tar.gz';
}

const facts = (save) => {
  if (!save) return [];
  const out = [];
  const seed = [save.galaxy_seed !== undefined && save.galaxy_seed !== null ? `seed ${save.galaxy_seed}` : '',
    save.star_count ? `${save.star_count} stars` : '',
    save.dark_fog === true ? 'Dark Fog' : save.dark_fog === false ? 'peaceful' : ''].filter(Boolean).join(' · ');
  if (seed) out.push(seed);
  if (typeof save.play_time_h === 'number') out.push(`Play time ${fmtPlayTime(save.play_time_h)}`);
  if (save.saved_with) out.push(`Saved with game ${save.saved_with}`);
  return out;
};

// One card per save (a world folder), running first.
export function worldCards(list, state) {
  const worlds = ((list && list.worlds) || []).slice();
  worlds.sort((a, b) => (b.running - a.running) || String(a.name).localeCompare(String(b.name)));
  const now = (state && state.now) || Date.now() / 1000;
  const going = goingView(state), s = st(state), loads = !!going && going.phase === 'loads';
  const ends = s === 'stopping' || s === 'switching' || (s === 'server-starting' && ENDING.test(String(state.status.detail || '')));
  return worlds.map((x) => {
    const badges = [];
    const next = !!going && going.to === x.id && !(x.running && (!loads || (ends && !going.named))) && going.phase;
    if (next) badges.push(loads ? 'LOADING' : 'LOADS NEXT');
    // The save the game had until now closes during a stop; at a start of the server its own save loads.
    else if (x.running) badges.push(s === 'stopped' || s === 'failed' || waits(state) ? 'CURRENT' : ends ? 'CLOSING' : s in LOADS ? 'LOADING' : 'RUNNING');
    if (x.large) badges.push('large save');
    if (!x.has_save) badges.push('new game');
    const lines = facts(x.save);
    if (x.last_played) lines.push(`Last played ${fmtAgo(x.last_played, now)}`);
    if (x.size) lines.push(`Size ${fmtBytes(x.size)}${x.large ? ' (large: loading takes a few minutes)' : ''}`);
    if (x.mod_files && x.mod_files.length) lines.push(`Mod data in the save: ${x.mod_files.join(', ')}`);
    if (x.has_save && !x.has_server) lines.push('No .server file: players join with fresh mechas.');
    if (typeof x.backups === 'number') lines.push(`${x.backups} backup${x.backups === 1 ? '' : 's'}`);
    return {
      id: x.id,
      name: x.name || x.id,
      gameName: x.save && x.save.game_name && x.save.game_name !== x.name ? x.save.game_name : '',
      running: !!x.running,
      going: next || '',
      badges,
      lines,
      load: can(state, 'load', x),
      rename: can(state, 'rename', x),
      delete: can(state, 'delete', x),
    };
  });
}

// The choice the Load button opens. A save loads at a restart of the game: when nobody is connected (the default),
// or now, which disconnects whoever is on.
export function loadDialog(world, state) {
  const n = playerCount(state) || 0;
  if (st(state) === 'stopped') {     // after Save and stop: nothing runs, so there is nobody to wait for
    return { title: `Load ${world.name || world.id}`, text: `The server is stopped. It can start with ${world.id} now.`
      + (world.large ? ' It is a large save: loading takes a few minutes.' : ''),
    options: [{ when: 'now', label: 'Start the server with it now', checked: true },
      { when: 'idle', label: 'Only choose it: it loads when the server is started', checked: false }],
    confirmNow: () => '' };
  }
  if (waits(state)) {
    const nebula = st(state) === 'waiting-for-nebula';
    return { title: `Load ${world.name || world.id}`, text: (nebula ? `No save is running: the server waits for Nebula. It loads ${world.id} once it starts.`
      : `No save is running. The server starts with ${world.id} now.`) + (world.large ? ' It is a large save: loading takes a few minutes.' : ''),
    options: [{ when: 'now', label: nebula ? 'Once the server starts (it still waits for Nebula)' : 'Start the server with it now', checked: true }],
    confirmNow: () => '' };
  }
  // With nobody on there is nobody to wait for: now comes first, and alone when the 5 minutes are over anyway.
  const free = playerCount(state) === 0, left = waitLeft(state, state && state.now);
  const idle = { when: 'idle', label: `Once nobody has been connected for 5 minutes${left ? ` (in about ${left} min)` : ''}`, checked: !free };
  const at = { when: 'now', label: free ? 'Now (nobody is connected)' : n ? `Now (${n} player${n === 1 ? '' : 's'} will be disconnected)` : 'Now', checked: free };
  return {
    title: `Load ${world.name || world.id}`,
    text: `${free && !left ? 'Nobody is connected, so it goes right ahead: the' : 'The'} server saves the game it runs now and restarts with ${world.id}. ${world.large ? 'It is a large save: loading takes a few minutes.'
      : 'That takes about a minute, longer for a large save.'}`,
    options: free ? (left ? [at, idle] : [at]) : [idle, at],
    // Asked again when the server answers players-connected.
    confirmNow: (players) => `${players} player${players === 1 ? ' is' : 's are'} connected and will be disconnected. `
      + 'Load now anyway?',
  };
}

// What rolling a save back to backup B does, for its dialog. KEEP: Backups to keep (0: backups are off). Only a save that
// is not running gets a copy in previous/ (dsp-backup, restore_over); for the running one its newest save is backed up.
export function rollBackText(b, state, keep) {
  const kept = !b.running ? "What the save has now is kept in its previous/ folder."
    : keep === 0 ? 'Backups are off, so what you have now is NOT backed up first.'
      : state && state.backup_skipped ? 'What you have now is backed up first if there is room; the last backup was skipped.'
        : 'What you have now is backed up first, so you can come back to it from this list.';
  const restart = !b.running || st(state) === 'stopped' || waits(state) ? '' : ' The server restarts to load it.';
  return `${b.worldName || b.world} goes back to this backup: ${b.when}. Everything built after that is undone. ${kept}${restart}`;
}

// What the buttons of a backup do, above the list. RUNNING: the list is the running save's; KEEP: Backups to keep; ALL: the
// list of all saves, with the running one's among them.
export const ROLL_BACK = 'Roll back to this backup';
export const NEW_FROM = 'Make a new save from it';
export const CHECK = 'Check backup';
export function backupWays(running, keep, all) {
  return [
    [ROLL_BACK, 'Your save goes back to how it was then, and everything built after that is undone.'
      + (running ? keep === 0 ? ' Backups are off, so what you have now is not backed up first.' : ' What you have now is backed up first.' : '')],
    [NEW_FROM, 'The backup is added to the Saves tab as a save of its own. The save you play now stays as it is.'],
    [CHECK, 'Finds out if the backup is still good. A failing disk can damage a file without anyone noticing, so this reads all of it and '
      + 'compares it with what was written when it was made. Nothing is changed. The other two check it too'
      + (running || all ? ', but a roll back of the running save does so only once the server has stopped, so check it here first.' : '.')],
  ];
}

// What the Delete dialog says. DAYS: Deleted saves kept (0: the next start empties the trash).
export function deleteText(id, days) {
  const n = finite(days) ? days : 14;
  return `The save moves to saves/trash and is removed for good ${n ? `after ${n} day${n === 1 ? '' : 's'}` : 'at the next start'}. `
    + `Its backups are kept. Type ${id} to confirm.`;
}

const STATUS_TEXT = { ok: 'Ready', warn: 'Ready, with warnings', 'needs-confirm': 'Needs a tick',
  copying: 'Checking', refused: 'Refused' };

// Which save a long action imports, as source/name; '' for any other action.
const importOf = (job) => (job && job.kind === 'import' ? `${job.source || 'import'}/${job.label}` : '');
const jobOk = (job) => job.exit === 0 && (job.result || {}).ok !== false;

// The rows of the import panel (GET /api/import). JOB: the long action of /api/state. The save it imports has no row
// while it runs (its files are still in the folder); when that failed, its row comes first and says why (error).
export function importRows(scan, job) {
  const its = importOf(job);
  const mine = (s) => its !== '' && `${s.source}/${s.name}` === its;
  const failed = its && !job.running && !jobOk(job);
  const sets = ((scan && scan.sets) || []).filter((s) => !(mine(s) && job.running));
  if (failed) sets.sort((a, b) => mine(b) - mine(a));
  return sets.map((s) => {
    const warn = (s.warnings || []).map((x) => x.text || String(x.code || ''));
    return {
      name: s.name,
      source: s.source,
      from: s.source === 'save-folder' ? 'an old named save in the Save folder' : 'the import folder',
      status: s.status,
      statusText: STATUS_TEXT[s.status] || s.status,
      tone: s.status === 'refused' ? 'bad' : s.status === 'ok' ? 'ok' : 'warn',
      title: (s.save && s.save.game_name) || s.name,
      facts: [...facts(s.save), s.size ? `Size ${fmtBytes(s.size)}` : ''].filter(Boolean),
      refused: (s.refused || []).map(String),
      warnings: warn,
      needsConfirm: s.status === 'needs-confirm',
      suggestedId: s.suggested_id || '',
      canImport: ['ok', 'warn', 'needs-confirm'].includes(s.status),
      error: failed && mine(s) ? notImported(job) : '',
      // What the row waits for, from the person at the page ('' when it waits for nobody: an old save in the Save
      // folder may stay there).
      ask: s.source === 'save-folder' ? '' : s.status === 'needs-confirm' ? 'Not imported yet. Tick the box, choose a name, then press Import.'
        : ['ok', 'warn'].includes(s.status) ? 'Not imported yet. Choose a name, then press Import.' : '',
      hint: s.status === 'copying' ? 'Checking that it is complete, up to a minute. Then you can import it.'
        : s.source === 'save-folder' && s.status !== 'refused' ? 'It can stay where it is. Import makes a copy of it in the list of saves above.' : '',
    };
  });
}
const notImported = (job) => `Not imported: ${jobView(job).text.replace(/([^.!?])$/, '$1.')}`;

// The line above those rows, where the row of the save was: the import that runs, or how it ended. { tone, text, id }
// (id: the job, once it can be dismissed), or null. A failed one whose row is back is told there.
// STATE: an import that was to be loaded says how far that is. Last comes what became of the mecha in the save, which
// may be something to type in the game; amber when it did not come along.
export function importNow(job, scan, state) {
  const now = importLine(job, scan, state), mecha = ((job && job.result) || {}).mecha;
  if (!now || !mecha || !mecha.text || !jobOk(job)) return now;
  return { ...now, text: `${now.text} ${mecha.text}`, tone: mecha.way === 'left' && now.tone === 'ok' ? 'warn' : now.tone };
}
function importLine(job, scan, state) {
  if (!importOf(job)) return null;
  if (job.running) return { tone: 'busy', text: `Importing ${job.save || job.label}...`, id: null };
  if (jobOk(job)) {
    const { tone, text } = jobView(job), r = job.result || {}, w = (state && state.world) || {};
    if (!r.load || r.load_error) return { tone, text, id: job.id };
    const going = goingView(state);
    if (going && going.to === r.id) {
      return { tone: 'busy', id: job.id, text: `${text} ${going.phase === 'loads' ? 'Loading it now...' : going.text}` };
    }
    return { tone, id: job.id, text: w.active === r.id && st(state) === 'server-running' ? `${text} It is loaded: players can join.` : text };
  }
  return importRows(scan, job).some((r) => r.error) ? null : { tone: 'bad', text: notImported(job), id: job.id };
}

// An import of the save NAME has started: its finished uploads leave the upload list and its row leaves the import
// list. Returns { uploads, scan }.
export function importStarted(uploads, scan, name, source) {
  return {
    uploads: (uploads || []).filter((u) => !(source === 'import' && u.state === 'done' && u.stem === name)),
    scan: scan && { ...scan, sets: (scan.sets || []).filter((x) => !(x.name === name && x.source === source)) },
  };
}

// A backup by its place, as the program names it, and by its day and time in this browser's zone (else those in its name).
const backupRef = (b) => (b.world ? `${b.world}/${b.name}` : b.name);
const backupWhen = (b, now, h12) => ((t) => (t ? `${t.day}, ${t.time}` : String(b.time || '').replace(/^(\d{4}-\d\d-\d\d)_(\d\d)-(\d\d)-\d\d$/, '$1 $2:$3')))(fmtClock(b.at, now, h12));
// The backup that JOB checks or restores, in the words of the list; '' when the list does not have it (anymore).
export function jobBackup(job, backups, now = Date.now() / 1000, h12 = false) {
  const b = job && ['verify', 'restore'].includes(job.kind) && ((backups && backups.backups) || []).find((x) => backupRef(x) === job.label);
  return b ? backupWhen(b, now, h12) : '';
}

// The Backups tab: a save filter (default: the running save) and the rows, newest first.
export function backupGroups(backups, worlds, filter, now = Date.now() / 1000, h12 = false) {
  const all = (backups && backups.backups) || [];
  const names = {};
  for (const x of (worlds && worlds.worlds) || []) names[x.id] = x.name || x.id;
  const ids = [...new Set(all.map((b) => b.world || '').filter(Boolean))];
  const active = worlds && worlds.active;
  if (active && !ids.includes(active)) ids.unshift(active);
  const pick = filter === 'all' || ids.includes(filter) ? filter : (active || ids[0] || 'all');
  const rows = all.filter((b) => pick === 'all' || (b.world || '') === pick).map((b) => ({
    name: b.name,
    ref: backupRef(b),
    world: b.world || '',
    worldName: names[b.world] || b.world || '',
    at: finite(b.at) ? b.at : null,
    when: backupWhen(b, now, h12),
    reason: REASON[b.reason] || b.reason,
    playTime: fmtPlayTime(b.play_time_h),
    size: fmtBytes(b.size),
    // What the save looks like in it, on one line.
    details: [fmtPlayTime(b.play_time_h) && `${fmtPlayTime(b.play_time_h)} played`, fmtBytes(b.size),
      b.compressed === false ? 'plain copy' : '', b.game_version && `game ${b.game_version}`].filter(Boolean).join(' · '),
    legacy: !!b.legacy,
    running: !!(active && b.world === active),
    gone: !!(b.world && !(b.world in names)),
  }));
  return {
    filter: pick,
    options: [...ids.map((id) => ({ id, label: names[id] && names[id] !== id ? `${names[id]} (${id})` : id })),
      { id: 'all', label: 'All saves' }],
    rows,
    keep: backups && backups.keep,
  };
}

// Where the backups are and whether they take much of the storage the saves are on. DISK: state.disk (backups: used,
// total, place, movable). Returns { line, big, advice, steps }: LINE '' when the place is not known. Big: 50 GB, or 10 GB
// that are a fifth of the disk. Only when they share the saves' storage: whether another Unraid share is on the array or on a
// pool cannot be seen from inside the container.
export const BACKUPS_BIG = 50e9;
export function backupsPlace(disk) {
  const b = (disk && disk.backups) || {}, p = b.place;
  if (!p || !finite(b.used)) return { line: '', big: false, advice: '', steps: [] };
  const line = `All backups: ${fmtBytes(b.used)}, in ${placeText(p)}${p.shared ? ', on the same storage as your saves' : ''}.`;
  const big = p.shared === true && (b.used >= BACKUPS_BIG || (b.used >= 10e9 && finite(b.total) && b.used >= b.total / 5));
  const unraid = 'On Unraid, set the template\'s Backups path to a share on the array, such as /mnt/user/backups/dsp-nebula.';
  const other = 'With Docker or Compose, mount a folder on another disk at /backups.';
  if (!big) return { line, big, advice: '', steps: [] };
  return { line, big, advice: 'Your backups take a lot of the storage your saves are on. Keep fewer, or move them to another disk:',
    steps: [p.share ? unraid : `${unraid} ${other}`,
      p.share ? 'Press Apply. The server restarts.' : 'Press Apply on Unraid, or make the container again with Docker. The server restarts.',
      b.movable ? 'Come back here and press "Move them here" to bring the old backups along.'
        : 'Move the old backups by hand: the README says how, under Backups.'] };
}
const placeText = (p) => (p.share ? `the Unraid share ${p.share} (/mnt/user${p.folder})` : p.folder);

// Backups still in the old folder (state.disk.backups.old), once Backups points elsewhere: { text, title, lines, stay } for
// the offer and its dialog, or null (none, or they are being moved now). KEEP: Backups to keep. TEXT '': nothing to
// offer; STAY: the line on those that cannot be moved, or ''.
export function oldBackups(state, keep) {
  const b = (state && state.disk && state.disk.backups) || {}, o = b.old;
  const job = state && state.job;
  const stays = (o && o.stay) || [];
  if (!o || !(o.count || stays.length) || (job && job.running && job.kind === 'move')) return null;
  const stay = stays.length ? `${stays.length} ${o.count ? 'more ' : ''}backup${stays.length === 1 ? '' : 's'} in Appdata cannot be moved: ${leftNames(stays)}.` : '';
  if (!o.count) return { text: '', title: '', lines: [], stay };
  const one = o.count === 1, what = `${o.count} older backup${one ? '' : 's'} (${fmtBytes(o.size)})`;
  return { stay, text: `${what} ${one ? 'is' : 'are'} still in Appdata.`, title: one ? 'Move the old backup here' : 'Move the old backups here',
    lines: [
      `${what} ${one ? 'moves' : 'move'} from ${o.place ? placeText(o.place) : 'the old folder in Appdata'} to ${b.place ? placeText(b.place) : 'the new Backups folder'}.`,
      ...overKeep(o, keep, `${one ? 'It is' : o.over === o.count ? 'All of them are' : `${o.over} of them ${o.over === 1 ? 'is' : 'are'}`}`),
      'Each backup is copied and checked before the old one is deleted. Your saves stay where they are.',
      'The server can keep running, and its own backups go on. Restoring, checking and Back up save now wait until the move ends. You can stop it at any time and go on later.',
    ] };
}

// The sentences on moved backups that will be deleted because of Backups to keep. O: over, over_later; WHO: the subject.
function overKeep(o, keep, who) {
  const out = [];
  if (o.over) out.push(`${who} over Backups to keep${finite(keep) ? ` (${keep})` : ''}: the next backup deletes ${o.over === 1 ? 'it' : 'them'}. To keep ${o.over === 1 ? 'it' : 'them'}, raise Backups to keep first.`);
  if (o.over_later) out.push(`${o.over_later} of other saves ${o.over_later === 1 ? 'is' : 'are'} over it too, and ${o.over_later === 1 ? 'goes' : 'go'} once those saves run.`);
  return out;
}

// The backups a move left, with why: the first three. LEFT: [{ name, why }].
const leftNames = (left) => left.slice(0, 3).map((x) => `${x.name} (${x.why})`).join(', ') + (left.length > 3 ? `, and ${left.length - 3} more (see the log)` : '');

function movedText(r) {
  const n = (x) => `${x} backup${x === 1 ? '' : 's'}`;
  const out = [r.moved ? `Moved ${n(r.moved)} (${fmtBytes(r.bytes)}).` : 'No backups were moved.'];
  if (r.cancelled) out.push('Stopped. Press "Move them here" to go on.');
  if (r.stopped) out.push(`Stopped: ${r.stopped}.`);
  const left = r.left || [];
  if (left.length) {
    out.push(`${n(left.length)} stayed in the old folder: ${leftNames(left)}.`);
  }
  return [...out, ...overKeep(r, NaN, `${r.over} of the moved ones ${r.over === 1 ? 'is' : 'are'}`)].join(' ');
}
const moveProgress = (p) => (!p || !p.count ? '' : `${p.done} of ${p.count} moved, ${fmtBytes(p.bytes)} of ${fmtBytes(p.size)}.${p.waiting ? ' Waiting for a backup to finish.' : ''} `);

// How much the backups of the shown save take now, and what KEEP of them would take: the line under Backups to keep.
// LIST: GET /api/backups' backups; WORLD: the shown save's id, or 'all'; ACTIVE: the running save (only it gets new
// backups, so with 'all' the others count as they are); NAME: what to call the save; KEEP: the field's value; EXTRAS:
// extra backups after big changes are on; COMPRESSED: false when backups are plain copies, undefined when not known;
// FREE: free bytes on the backups disk; RESERVE: what the server keeps free there (state.disk.backups.reserve): it
// skips a backup that would leave less. Returns { text, low }.
// The size: the middle one of the newest three, only of those stored like the newest one (compressed or plain copies).
// Growth: the middle one of the steps between timed backups, so one jump (another compression) does not count as growth.
export const EXTRA_KEEP = 3;             // dsp-backup's ACTIVITY_KEEP
export function keepEstimate({ list, world, active, name, keep, extras, compressed, free, reserve }) {
  const all = (list || []).filter((b) => finite(b.size)).slice()
    .sort((a, b) => String(b.time).localeCompare(String(a.time)));
  const sum = (x) => x.reduce((n, b) => n + b.size, 0);
  const count = (n) => `${n} backup${n === 1 ? '' : 's'}`;
  const own = world === 'all' ? all : all.filter((b) => (b.world || '') === world);
  const who = world === 'all' ? 'All saves' : name || world;
  const now = sum(own);
  const kept = finite(reserve) ? reserve : 0;
  const room = finite(free) ? ` ${fmtBytes(free)} is free on that disk${kept ? `; the server keeps ${fmtBytes(kept)} free` : ''}.` : '';
  const noRoom = ' There is no room for the next one: make room, or point Backups at a bigger disk.';
  const none = finite(free) && free < kept;       // not even a small one: the server skips it
  if (!own.length) {
    const low = none && (world === 'all' || world === active);
    return { text: `${who}: no backups yet. The estimate comes with the first one.${room}${low ? noRoom : ''}`, low };
  }
  let text = `${who}: ${count(own.length)}, ${fmtBytes(now)} now.`;
  if (world !== 'all' && world !== active) return { text: `${text} It gets new backups only while it runs.${room}`, low: false };
  const mine = world === 'all' ? own.filter((b) => b.world && b.world === active) : own;
  if (!Number.isInteger(keep) || keep < 1 || !mine.length) return { text: text + room + (none ? noRoom : ''), low: none };
  const alike = mine.filter((b) => b.compressed === mine[0].compressed);
  const middle = (sizes) => {
    const x = sizes.slice().sort((a, b) => a - b), mid = x.length >> 1;
    return x.length % 2 ? x[mid] : (x[mid - 1] + x[mid]) / 2;
  };
  const one = middle(alike.slice(0, 3).map((b) => b.size));
  const timed = alike.filter((b) => b.reason === 'hourly').map((b) => b.size);
  let growth = 0;
  if (new Set(timed).size >= 4) {
    growth = Math.max(0, middle(timed.slice(1).map((x, i) => timed[i] - x)));
  }
  // Those kept already have their size; each one still to come is a step larger than the one before.
  const more = Math.max(0, keep - mine.filter((b) => !['activity', 'update'].includes(b.reason)).length);
  const extra = extras ? EXTRA_KEEP : Math.min(EXTRA_KEEP, mine.filter((b) => b.reason === 'activity').length);
  const total = (keep + extra + 1) * one + (growth * more * (more + 1)) / 2;
  const others = now - sum(mine);
  // As the server decides: a new backup is written before the oldest one goes, and must leave RESERVE free
  // (room_for); it warns when all of them would leave less than that and one more backup, or less than 10 GB, on a small disk
  // half of the room (space_warning).
  const full = finite(free) && free - one < kept;
  const low = full || (finite(free)
    && free + now - total - others < Math.max(kept + one, Math.min(10e9, (free + now) / 2)));
  text += ` Keeping ${keep}${extra ? `, plus ${extra} after big changes` : ''} and 1 before an update`
    + `${world === 'all' ? ` of ${name || active}, and the other saves' as they are` : ''}: about ${fmtBytes(total + others)}`
    + `${growth >= 1e3 ? ` (growing about ${fmtBytes(growth)} a backup)` : ''}.`;
  if (compressed !== undefined && compressed !== mine[0].compressed) {
    text += ' Compression was changed after the newest backup, so this changes with the next one.';
  }
  const why = full ? noRoom
    : low ? ' That leaves too little room: keep fewer, or point Backups at a bigger disk.' : '';
  return { text: `${text}${room}${why}`, low };
}

const COMPRESSION = ['0: off, full-size copies', '1: fast, 35-75% smaller',
  '2: balanced (default), 40-80% smaller', '3: barely smaller than 2, 3-4 times the CPU work',
  '4: 9-16% smaller than 2, over 50 times the CPU work'];
const SETTING_ROWS = [
  ['backups_on', 'Backups', 'bool', 'While the server runs, at every start and before updates.'],
  ['backup_activity', 'Extra backup after big changes', 'bool', 'One more between the timed ones, after a lot of '
    + 'building or tearing down: the save changed by 1%, and at least 1 MB (roughly 2,000 buildings and belt pieces, more on a large save). '
    + 'At most one every 15 minutes; the newest 3 are kept as extras.'],
  ['backup_every', 'Back up every (minutes)', 'number', 'Taken right after the game\'s own autosave. 0: only at start '
    + 'and before updates.'],
  ['backup_keep', 'Backups to keep', 'number', 'Per save; the newest one before an update is kept as well.'],
  ['backup_compression', 'Compression', 'choice', '2 is best for almost everyone. 3 and 4 use far more CPU for little gain, and that can slow the game: '
    + '3 needs 3-4 times the work for files 2-4% smaller, 4 over 50 times for 9-16%. '
    + 'Applies from the next backup.'],
  ['backup_threads', 'Compression threads', 'threads', 'More threads finish big saves sooner, at the lowest priority. '
    + 'Auto: a quarter of the container\'s CPU threads, 1 to 8 (1 with a CPU limit). Compression 3 uses at most 16, 4 at most 4.'],
];
const THREADS_MAX = 64;
const cpuThreads = (n) => `${n} CPU thread${n === 1 ? '' : 's'}`;
const coresCount = (cores, threads) => `${cores} core${cores === 1 ? '' : 's'}${threads === cores ? '' : ` (${cpuThreads(threads)})`}`;
// What Auto gives in this container (GET /api/settings, cpus), under CPU cores and Compression threads; '' when
// not known.
export function autoNow(key, cpus) {
  const c = cpus || {};
  if (!finite(c.allowed)) return '';
  if (key === 'backup_threads') {
    return finite(c.backup_threads_auto) ? `Auto now: ${c.backup_threads_auto} of ${cpuThreads(c.allowed)}`
      + `${c.quota ? ' (this container has a CPU limit)' : ''}.` : '';
  }
  if (key !== 'workers') return '';
  const cores = c.cores || [], n = cores.length, what = n ? coresCount(n, cores.flat().length) : cpuThreads(c.allowed), apart = (c.isolated || []).length;
  if (apart && !n) return `Auto now: ${what}, all isolated by the host ${ISOLATION}. A game spread over isolated cores ends up on one of them.`;
  if (c.quota) return `Auto now: as much as ${cpuThreads(c.allowed)} (this container has a CPU limit).`;
  if (apart) return `Auto now: the ${what} that the host does not keep isolated.`;
  return c.host > c.allowed ? `Auto now: the ${what} this container may use.` : `Auto now: ${(n || c.allowed) > 1 ? 'all ' : ''}${what}.`;
}
const ISOLATION = '(Unraid: Settings > CPU Pinning > CPU Isolation)';
// The value of a field with a mode and a number (Compression threads).
const modeValue = (value, modes) => {
  const w = String(value == null ? 'auto' : value);
  return modes.includes(w) ? { mode: w, number: '' } : { mode: 'number', number: w };
};

// Settings > Game > CPU cores (the setting "workers"): auto, or cpus:LIST, the CPU threads ticked under Manual. A number or
// "game", which 1.1 had here, stays as it is until something else is chosen (mode keep).
const MAX_CPU = 9999;
// "0-3,8" as [0, 1, 2, 3, 8] and back, as cpu_list and cpu_list_text in bin/dsp-backup.
const cpuList = (text) => [...new Set(String(text).split(',').flatMap((part) => {
  const [a, b = a] = part.split('-').map(Number);
  return a <= b && b <= MAX_CPU ? Array.from({ length: b - a + 1 }, (_, i) => a + i) : [];
}))].sort((x, y) => x - y);
export function cpuText(cpus) {
  const runs = [];
  for (const n of [...cpus].sort((x, y) => x - y)) {
    const last = runs[runs.length - 1];
    if (last && last[1] === n - 1) last[1] = n; else runs.push([n, n]);
  }
  return runs.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(',');
}
// { mode, cpus (ticked; under Auto all of them, so Manual starts there), gone (chosen, but not this container's), keep }.
// A list stays as it is too while the container's cores are not known: there is nothing to tick then.
function coresValue(value, cores) {
  const w = String(value == null ? 'auto' : value), mine = cores.flat();
  if (w.startsWith('cpus:') && mine.length) {
    const all = cpuList(w.slice(5));
    return { mode: 'manual', cpus: all.filter((n) => mine.includes(n)), gone: all.filter((n) => !mine.includes(n)), keep: '' };
  }
  return { mode: w === 'auto' ? 'auto' : 'keep', cpus: mine.sort((x, y) => x - y), gone: [], keep: w === 'auto' ? '' : w };
}
// The choices of the CPU cores row.
export function coresModes(row) {
  const out = [['auto', 'Auto: all cores (recommended)']], { keep } = row.value;
  if (row.cores.length) out.push(['manual', 'Manual: choose the cores']);
  // 1 is the game's word for no worker threads (workers_describe in bin/lib.sh).
  if (keep) out.push(['keep', `Set earlier: ${['game', '0'].includes(keep) ? 'game default' : keep.startsWith('cpus:') ? `CPU threads ${keep.slice(5)}`
    : `${keep === '1' ? 'no' : keep} worker threads`}`]);
  return out;
}
// What stands above the tiles of Manual: { gone (a warning), how (what a tile is and how to use it) }, '' for none. With the
// setting fixed by a variable there is nothing to choose, so nothing says how.
export function coresHelp(row) {
  const { gone, cpus } = row.value, apart = gone.filter((n) => row.isolated.includes(n)), none = gone.filter((n) => !apart.includes(n));
  const which = (list) => `${list.length > 1 ? 'them' : 'it'}: CPU thread${list.length > 1 ? 's' : ''} ${cpuText(list)}.`;
  return {
    gone: [none.length ? `Chosen, but this container does not have ${which(none)}${row.limited ? ' Look at its CPU pinning.' : ''}` : '',
      apart.length ? `Chosen, but the host isolates ${which(apart)}` : '',
      !gone.length || cpus.length ? '' : row.fixed ? `The server runs as with Auto until ${row.fixed} is changed.` : 'Until you choose again, the server runs as with Auto.'].filter(Boolean).join(' '),
    how: [row.cores.some((core) => core.length > 1) ? 'Each tile is one core. One that can do two things at once has two boxes: CPU and HT (its hyperthread).'
      + (row.fixed ? '' : ' Keep the two together: "Both" ticks or unticks them.') : row.fixed ? '' : 'Tick the cores the server may use.',
    row.fixed ? '' : `Too few cores make a big factory slow${row.cores.length > 4 ? '; keep at least 4 if you can' : ''}.`].filter(Boolean).join(' '),
  };
}
// The line under them. FIELD: { mode, cpus } as chosen now; ROW: the setting's row.
export function coresLine(row, field) {
  if (field.mode === 'auto') return row.auto;
  if (field.mode === 'keep') {
    // A list is only shown so when no core can be ticked.
    if (row.value.keep.startsWith('cpus:')) return row.isolated.length ? `The server runs as with Auto. ${row.auto}` : '';
    return `An older kind of value: it sets the number of worker threads and limits no cores. It still works.${row.fixed ? '' : ' Choose Auto or Manual to replace it.'}`;
  }
  const n = row.cores.filter((core) => core.some((c) => field.cpus.includes(c))).length, all = row.cores.flat().length;
  if (!n) return row.fixed ? '' : NO_CORE;
  return `Chosen: ${n} of ${row.cores.length} core${row.cores.length === 1 ? '' : 's'}${all === row.cores.length ? '' : ` (${field.cpus.length} of ${cpuThreads(all)})`}.`
    + (row.quota && field.cpus.length > row.quota ? ` This container has a CPU limit, so it still gets only as much as ${cpuThreads(row.quota)}.` : '');
}
// The small print under that line, for Manual: which cores are not there and why, and what the ticks do not limit.
export function coresNote(row, field) {
  if (field.mode !== 'manual') return '';
  const apart = row.isolated, rest = field.cpus.length && field.cpus.length < row.cores.flat().length;
  return [row.limited ? 'Only the cores this container may use are shown.' : '',
    apart.length ? `Not shown: CPU ${cpuText(apart)}. The host keeps ${apart.length > 1 ? 'them' : 'it'} isolated ${ISOLATION}, and a game spread over isolated cores ends up on one of them.` : '',
    rest ? 'Game updates, and backups you start on this page, may still use the other cores for a while.' : ''].filter(Boolean).join(' ');
}
const NO_CORE = 'Tick at least one core, or choose Auto.';
// A setting its variable fixes (ENV_WINS=on): the page shows it grayed out, with this badge.
const fixedBadge = (name) => `set by ${name}`;
const BADGE = { template: 'seeded from template', webui: 'set here', default: 'default' };

// The backup settings (Backups tab) and the Settings tab (GET /api/settings).
export function settingsView(settings) {
  if (!settings || !settings.values) return null;
  const v = settings.values, o = settings.origin || {}, env = settings.env || {};
  const r = settings.ranges || {}, fixed = settings.fixed || {};
  const row = ([key, label, type, help]) => {
    const e = env[key] || {};
    const from = (o[key] && o[key].from) || 'default';
    return {
      key, label, type, help,
      value: type === 'threads' ? modeValue(v[key], ['auto']) : v[key],
      live: autoNow(key, settings.cpus),
      min: r[key] ? r[key][0] : undefined,
      max: r[key] ? r[key][1] : undefined,
      choices: key === 'backup_compression' ? COMPRESSION.map((text, i) => ({ value: i, text })) : null,
      badge: fixed[key] ? fixedBadge(fixed[key]) : BADGE[from] || from,
      fixed: fixed[key] || '',
      stored: !!(o[key] && o[key].stored),
      templateSays: e.differs ? `Template says ${e.var}=${e.raw} (ignored)` : '',
      useTemplate: !!e.differs,
    };
  };
  const mods = env.mods || {};
  return {
    backups: SETTING_ROWS.map(row),
    mods: {
      text: (v.mods || []).join('\n'),
      badge: fixed.mods ? fixedBadge(fixed.mods) : BADGE[(o.mods && o.mods.from) || 'default'],
      fixed: fixed.mods || '',
      installed: settings.mods_installed || [],
      restartNeeded: !!settings.restart_needed,
      templateSays: mods.differs ? `Template says MODS=${mods.raw} (ignored)` : '',
      useTemplate: !!mods.differs,
      stored: !!(o.mods && o.mods.stored),
    },
    pin: { set: !!(settings.pin && settings.pin.state === 'set'),
      from: (settings.pin && settings.pin.from) || '' },
  };
}

// The line that says why settings are grayed out, when variables fix some of them (ROWS: anything with `fixed`), else
// ''. Which variable: each one's badge.
export function fixedNote(rows) {
  return rows.some((r) => r.fixed) ? 'Grayed out settings are set by variables (ENV_WINS=on). To change one, change its '
    + 'variable and start the container again. Without the variable, this page sets it.' : '';
}

// Settings > Multiplayer: Nebula's own settings (nebula.cfg). SETTINGS: /api/settings (its multiplayer part); the
// passwords come only as set or not set. Returns null while it is not loaded, { error } when the file cannot be read.
const MP_SWITCHES = [
  ['commands_on', 'Player server commands', 'The /server commands in the game chat: login, list, save, load, info. '
    + 'Anyone with the password for commands gets them. load can rewind the running save to one of its own saves.',
  'Advice: Nebula has no per-player admins, so anyone with the commands password gets /server save, load, list and '
    + 'info. Keep player commands off and use this WebUI as the admin panel. Per-player admins are planned.'],
  ['auto_pause', 'Pause when nobody is on', 'The game stops while no player is connected.'],
  ['invincible', "Players can't be hurt", 'Mechas take no damage.'],
];
const MP_PASSWORD_ROWS = [
  ['join_password', 'Join password', 'Players type it when they join.', 'Not set: anyone who can reach the game port can join.'],
  ['commands_password', 'Password for commands', 'Needed when player server commands are on.', 'Not set.'],
];
// The restart that applies settings read only at a start (Multiplayer, and the Game and Updates settings marked
// so): NEEDED (something waits for it), REQ (the restart asked for, data/.restart-request.json, or null). The same
// two buttons on each card: Restart when nobody is on (POST /api/restart idle) and Restart now (only with nobody on).
// A request is shown, with Cancel, on the cards that need it; SHOW also shows it on a card that does not (when no
// card needs a restart anymore, the Game card still shows it, so it can be canceled). While the server waits (waits)
// there is only Restart now (ONLYNOW), and NOWNOTE says what it does.
export function restartBits(needed, req, state, show = false) {
  // One from before the wait asks for the restart that led here, so it does not count: Restart now asks anew.
  if (waits(state)) req = null;
  const running = st(state) === 'server-running';
  const players = playerCount(state);
  return {
    restartNeeded: !!needed,
    showRequest: !!req && (!!needed || !!show),
    restart: req ? { when: req.when, text: st(state) === 'stopped' ? 'The changes apply when the server starts.' : req.when === 'now' ? 'Restarting now.'
      : 'Restart requested: it happens once nobody has been connected for 5 minutes.' } : null,
    canRestartIdle: running && !!needed && !req,
    canRestartNow: (waits(state) || (running && players === 0)) && !!needed && !(req && req.when === 'now'),
    onlyNow: waits(state),
    nowNote: st(state) === 'needs-attention' ? 'Restart now tries the save again with your changes.'
      : waits(state) ? 'Restart now uses your changes. The server may still wait for Nebula after it.' : '',
    nowWhy: running && players ? `${players} player${players === 1 ? ' is' : 's are'} connected.` : '',
  };
}

export function multiplayerView(settings, state) {
  const m = settings && settings.multiplayer;
  if (!m) return null;
  if (m.error) return { error: m.error };
  const v = m.values || {}, pw = m.passwords || {}, fixed = m.fixed || {};
  let status = '';
  if (!m.file) status = 'The server has not started yet. These settings are kept and apply at its first start.';
  else if (m.restart_needed) status = 'Your changes apply at the next restart.';
  return {
    switches: MP_SWITCHES.map(([key, label, help, advice]) => ({ key, label, help, advice: advice || '', value: !!v[key],
      fixed: fixed[key] || '', badge: fixed[key] ? fixedBadge(fixed[key]) : '',
      warn: key === 'commands_on' && m.commands_need_password
        ? `${fixed[key]} is on, but player commands stay off until there is a password for them.` : '' })),
    passwords: MP_PASSWORD_ROWS.map(([key, label, help, unset]) => ({ key, label, help,
      set: !!pw[key], fixed: fixed[key] || '',
      badge: fixed[key] ? fixedBadge(fixed[key]) : pw[key] ? 'set' : 'not set', unsetText: pw[key] ? '' : unset })),
    status,
    ...restartBits(!!(m.file && m.restart_needed), m.restart || null, state),
  };
}

// Settings > Game, Updates and Advanced: the server settings (GET /api/settings). [key, label, type, help].
// Types: bool, number, cores (auto | the CPU threads ticked), version (newest | a pinned version), text. dsp-backup
// checks every value again (setting_check); the limits here are the same.
const SERVER_CARDS = [
  ['game', 'Game', [
    ['workers', 'CPU cores', 'cores', 'Which cores the game runs on. Auto is right for almost everyone: it uses all of them, or those '
      + 'you gave the container under CPU Pinning in Unraid. Manual keeps some free for other things, such as a VM.'],
    ['steam_offline', 'Steam offline mode', 'bool', 'Meant to leave your Steam account free for your own PC. Turn '
      + 'it off only when the server has a Steam account of its own.'],
    ['join_port', 'Game port', 'number', 'The port players join on, and the one to forward on your router. If your '
      + 'template maps it to another host port (e.g. 8460), put that one here: the container cannot see it. This only '
      + 'changes the address shown.'],
  ]],
  ['updates', 'Updates', [
    ['auto_update', 'Automatic updates', 'bool', 'Nebula, its mods and the game stay up to date (the game only '
      + 'moves to a version Nebula supports). Off: never looks.'],
    ['update_check_hours', 'Check every (hours)', 'number', 'How often a running server looks. It restarts for an '
      + 'update once nobody has been connected for 5 minutes. 0: only at a start.'],
    ['nebula_version', 'Nebula version', 'version', 'Newest: kept up to date. A pinned version stays; the game then '
      + 'stays on the version that Nebula is made for.'],
    ['update_notices', 'Show important notices here', 'bool', 'If your version has a serious bug or is far out of date, a message about it '
      + 'shows up on this page. For that the server reads a small public file on this project\'s GitHub page twice a day. There is nothing to '
      + 'sign up for, nothing about your server is sent, and nothing gets updated by itself.'],
  ]],
  ['advanced', 'Advanced', [
    ['stop_wait', 'Stop wait (seconds)', 'number', 'How long a stop waits for the exit save. 90 fits a stop timeout '
      + 'of 150. Too short, and the play since the last autosave is lost. On Unraid, strongly recommended: Settings > '
      + 'Docker > Docker stop timeout 150, and a Shutdown time-out longer than that (README, Stopping).'],
    ['world_load_timeout_min', 'Save load time-out (minutes)', 'number', 'A save that has not loaded this long '
      + 'after a switch counts as failed; the server switches back to the save before. 0: no limit.'],
    ['trash_days', 'Deleted saves kept (days)', 'number', 'A save deleted here waits this many days in '
      + 'saves/trash before it is removed for good. 0: until the next start.'],
    ['steam_wait', 'Steam wait (seconds)', 'number', 'How long a start waits for Steam before it closes Steam and tries once more. Used at '
      + 'the next start.'],
    ['steam_close_windows', 'Close Steam\'s windows while the server runs', 'bool', 'Saves memory. Nobody sees these windows once '
      + 'Steam is signed in, and the next start of Steam has them again. New, so it is off at first.'],
    ['extra_args', 'Extra game arguments', 'text', 'More command line arguments for the game, separated by spaces. '
      + 'Normally empty.'],
  ]],
];
const FRACTION = ['update_check_hours'];
const NEBULA_VERSION = /^\d+\.\d+\.\d+$/;
const EXTRA_ARGS_MAX = 1000;
const LABEL_OF = Object.fromEntries(SERVER_CARDS.flatMap(([, , rows]) => rows.map(([k, l]) => [k, l])));

// One setting row: value, limits, the origin chip and the template's value when it differs (env.differs).
function settingRow(settings, [key, label, type, help], restartKeys, state) {
  const v = settings.values, o = settings.origin || {}, env = (settings.env || {})[key] || {};
  const fixed = (settings.fixed || {})[key] || '';
  const r = (settings.ranges || {})[key];
  const from = (o[key] && o[key].from) || 'default';
  const restart = restartKeys.includes(key);
  let value = v[key];
  // Game port not set: the same fallback as the Server tab (joinPort), so a game port other than 8469 shows here too.
  if (key === 'join_port' && from === 'default') value = joinPort(state);
  const cpus = settings.cpus || {}, cores = cpus.cores || [], isolated = cpus.isolated || [];
  if (type === 'cores') {
    value = coresValue(value, cores);
  } else if (type === 'version') {
    value = value ? { mode: 'pin', version: String(value) } : { mode: 'newest', version: '' };
  }
  return {
    key, label, type, value, restart,
    // isolated: this container's too, but not offered. limited: the host has more than this container may use. quota: the CPU
    // limit, in CPU threads (0: none). auto: the line under Auto.
    ...(type === 'cores' ? { cores, isolated, limited: cpus.host > cores.flat().length + isolated.length, quota: cpus.quota ? cpus.allowed : 0, auto: autoNow(key, cpus) } : {}),
    live: type === 'cores' ? '' : autoNow(key, cpus),
    help: help + (restart ? ' Applies at the next restart.' : ''),
    min: r ? r[0] : undefined,
    max: r ? r[1] : undefined,
    step: FRACTION.includes(key) ? 'any' : 1,
    badge: fixed ? fixedBadge(fixed) : BADGE[from] || from,
    fixed,
    stored: !!(o[key] && o[key].stored),
    templateSays: env.differs ? `Template says ${env.var}=${env.raw} (ignored)` : '',
    useTemplate: !!env.differs,
  };
}

// The cards, each with its rows and its restart part: the rows read only at a start that changed since the server
// started (settings.pending_restart) make it needed; on the Game card also Extra mods that differ from the installed
// ones (settings.restart_needed: a server restart builds them). A restart request that no card needs anymore (the
// setting was put back) still shows on the Game card, with Cancel.
export function serverSettingsView(settings, state) {
  if (!settings || !settings.values) return null;
  const restartKeys = Array.isArray(settings.restart_keys) ? settings.restart_keys : [];
  const pending = Array.isArray(settings.pending_restart) ? settings.pending_restart : [];
  const req = settings.restart || null;
  const cards = SERVER_CARDS.map(([id, title, defs]) => {
    const rows = defs.map((d) => settingRow(settings, d, restartKeys, state));
    const waiting = rows.filter((r) => r.restart && pending.includes(r.key)).map((r) => r.label);
    if (id === 'game' && settings.restart_needed) waiting.push('Extra mods');
    return { id, title, rows, waiting };
  });
  const m = settings.multiplayer;
  const none = !cards.some((c) => c.waiting.length) && !(m && m.file && m.restart_needed);
  return cards.map(({ id, title, rows, waiting }) => ({
    id, title, rows,
    status: waiting.length ? `Changed since the server started: ${waiting.join(', ')}. Applies at the next restart.` : '',
    ...restartBits(waiting.length > 0, req, state, id === 'game' && none),
  }));
}

// A typed value as dsp-backup takes it, or { error }. RAW: what the card's field holds (see serverSettingsView's
// and settingsView's types; cores { mode, cpus }, threads { mode, number }, version { mode, version }, numbers and choices as text).
export function settingValue(row, raw) {
  const bad = (why) => ({ error: `${row.label}: ${why}` });
  const number = (text) => {
    const t = String(text == null ? '' : text).trim();
    const n = Number(t);
    const whole = Number.isInteger(n);
    const what = row.step === 'any' ? 'a number' : 'a whole number';
    if (t === '' || !Number.isFinite(n) || (!whole && row.step !== 'any') || n < row.min || n > row.max) {
      return bad(`${what} from ${row.min} to ${row.max}`);
    }
    return { value: n };
  };
  switch (row.type) {
    case 'bool': return { value: !!raw };
    case 'number': return number(raw);
    case 'choice': return { value: Number(raw) };
    case 'threads': {
      if (raw && raw.mode === 'auto') return { value: 'auto' };
      const t = String((raw && raw.number) == null ? '' : raw.number).trim();
      if (!/^\d{1,2}$/.test(t) || Number(t) < 1 || Number(t) > THREADS_MAX) return bad(`a whole number from 1 to ${THREADS_MAX}, or Auto`);
      return { value: String(Number(t)) };
    }
    case 'cores': {
      if (!raw || raw.mode === 'auto') return { value: 'auto' };
      if (raw.mode === 'keep') return { value: row.value.keep };
      return raw.cpus.length ? { value: `cpus:${cpuText(raw.cpus)}` } : bad(NO_CORE.charAt(0).toLowerCase() + NO_CORE.slice(1, -1));
    }
    case 'version': {
      if (!raw || raw.mode !== 'pin') return { value: '' };
      const t = String(raw.version || '').trim();
      if (!NEBULA_VERSION.test(t)) return bad('a version such as 0.9.27, or Newest');
      return { value: t };
    }
    case 'text': {
      const t = String(raw == null ? '' : raw);
      // eslint-disable-next-line no-control-regex
      if (t.length > EXTRA_ARGS_MAX || /[\x00-\x1f\x7f]/.test(t)) return bad(`up to ${EXTRA_ARGS_MAX} characters on one line`);
      return { value: t.trim().split(/\s+/).filter(Boolean).join(' ') };
    }
    default: return bad('not a setting');
  }
}

// The body to save from one card's fields: { set } with the values that changed, { error } (the first bad field,
// with its key), or { error: '' } when nothing changed.
export function serverSettingsChange(card, fields) {
  const set = {};
  for (const row of card.rows) {
    if (!(row.key in fields) || row.fixed) continue;
    // The same CPU threads as before: no change, also when this container may use none of them now.
    if (row.type === 'cores' && fields[row.key].mode === row.value.mode && cpuText(fields[row.key].cpus) === cpuText(row.value.cpus)) continue;
    const got = settingValue(row, fields[row.key]);
    if (got.error) return { error: got.error, key: row.key };
    const now = settingValue(row, row.value).value;
    if (got.value !== now) set[row.key] = got.value;
  }
  if (!Object.keys(set).length) return { error: '' };
  return { set };
}

export const settingLabel = (key) => LABEL_OF[key] || key;

// The body to save from the card's fields: switches that changed, passwords typed (or removed). Returns
// { set } or { error } (commands on without a password).
export function multiplayerChange(view, fields) {
  const set = {};
  for (const r of view.switches) if (!r.fixed && fields[r.key] !== undefined && fields[r.key] !== r.value) set[r.key] = fields[r.key];
  for (const r of view.passwords) {
    if (r.fixed) continue;
    if (fields[`${r.key}_remove`]) set[r.key] = '';
    else if (fields[r.key]) set[r.key] = fields[r.key];
  }
  const on = 'commands_on' in set ? set.commands_on : view.switches.find((r) => r.key === 'commands_on').value;
  const pwRow = view.passwords.find((r) => r.key === 'commands_password');
  const pwAfter = 'commands_password' in set ? !!set.commands_password : pwRow.set;
  if (on && !pwAfter) return { error: 'Set a password for player commands, or leave them off.' };
  if (!Object.keys(set).length) return { error: '' };
  return { set };
}

const KIND = { import: 'Import', backup: 'Back up save now', restore: 'Restore', verify: CHECK, move: 'Move old backups' };

// The long action under way or just finished, or null. TAB: the open tab; one that went well shows only on the tab it
// belongs to (leave TAB out to always get it). A backup that was skipped did not go well: there is none. Nor did a move
// that left some, or stopped, or an import whose save could not be loaded then (load_error). WHEN: the backup of a check or a
// restore as the list names it (jobBackup): then that is in the title, and what the program calls it is FILE.
export function jobView(job, tab, when) {
  if (!job) return null;
  const res = job.result || {};
  const skipped = !job.running && jobOk(job) && (job.kind === 'backup' ? !res.backup : job.kind === 'import' ? !!res.load_error
    : job.kind === 'move' && !!((res.left || []).length || res.stopped || res.cancelled));
  if (tab && !job.running && jobOk(job) && !skipped
    && tab !== (job.kind === 'import' ? 'saves' : 'backups')) return null;
  const what = `${KIND[job.kind] || job.kind}${job.label && job.label !== 'now' ? `: ${when || job.label}` : ''}`, file = when ? job.label : '';
  if (job.running) return { id: job.id, title: what, file, text: `${moveProgress(job.progress)}Running. You can leave this page.`, tone: 'busy',
    running: true, canDismiss: false, canCancel: !!job.cancellable };
  const r = job.result || {};
  let text;
  if (jobOk(job)) {
    if (job.kind === 'backup') text = r.backup ? `Made ${r.backup}.` : `No backup made: ${r.skipped || 'see the log'}.`;
    else if (job.kind === 'import') text = `Imported as save ${r.id}.${r.load_error ? notLoaded(r.load_error) : ''}`;
    else if (job.kind === 'restore') {
      text = !r.world ? `Made the new save ${r.id} from the backup. Load it from the Saves tab.` : r.done ? `Rolled back ${r.world}.`
        : `The roll back of ${r.world} was requested.`;
    }
    else if (job.kind === 'verify') text = 'This backup is good: everything in it is exactly as it was when the backup was made. You can use it.';
    else if (job.kind === 'move') text = movedText(r);
    else text = 'Done.';
    return { id: job.id, title: what, file, text, tone: skipped ? 'warn' : 'ok', running: false, canDismiss: true };
  }
  // From a check, and from a restore, which does the same check.
  if (r.error === 'damaged') text = 'This backup is damaged and cannot be used. Your saves are separate files and are not changed by this. The disk your backups are on '
    + `may be failing: look at it (Unraid: Main tab, errors and SMART) and check the other backups too. What the check found: ${errorText(r.error, r.message).replace(/^Backups: /, '')}`;
  return { id: job.id, title: what, file, text: text || errorText(r.error, r.message), tone: 'bad', running: false,
    canDismiss: true, error: r.error || '', players: r.players };
}

// [text, tone] for the line under the tabs when a backup or a check asked for on this page has ended; no text where the
// job's card on TAB says it. A check always has one: its button may be far below the card. WHEN: as for jobView.
export function jobNote(job, tab, when) {
  const v = jobView(job), it = `The backup ${when ? `from ${when.replace(/^(?:Today|Yesterday),/, (x) => x.toLowerCase())}` : 'you checked'}`;
  if (job.kind !== 'verify') return [v.tone === 'ok' && tab !== 'backups' ? `Backup made: ${job.result.backup}.` : '', 'ok'];
  return v.tone === 'ok' ? [`${it} is good.`, 'ok']
    : v.error === 'damaged' ? [`${it} is damaged. What to do now is at the top of the Backups tab.`, 'bad'] : [v.text, ''];
}

// The import went well, the load after it was refused (ERR: { error, message }).
const notLoaded = (err) => ` It was not loaded: ${err.error === 'players-connected' ? 'players are connected'
  : errorText(err.error, err.message).replace(/[.!?]$/, '')}. You can load it from the list of saves.`;

const ERRORS = {
  'pin-required': 'Enter the PIN first.',
  'wrong-pin': 'Wrong PIN.',
  'too-many': 'Too many wrong PINs; wait a moment.',
  csrf: 'Refused: reload the page and try again.',
  host: READONLY.host,
  outside: READONLY.outside,
  'settings-unreadable': READONLY.settings,
  busy: 'Another change is under way; try again in a moment.',
  'job-running': 'Another long action is running; wait until it is done.',
  'no-room': 'Not enough free disk space.',
  'no-sign-in': 'The Steam window is only shown while a sign-in needs it.',
  'not-a-save': 'That file is not a Dyson Sphere Program save.',
  'cut-short': 'The upload stopped before the whole file arrived.',
  exists: 'That file is in the import folder already.',
  timeout: 'That took too long; the container log says what happened.',
  network: 'No answer from the container.',
};

// A sentence for an error code; the server's own message when it has one (it names the save or file).
export function errorText(code, message) {
  if (message && !['csrf', 'pin-required', 'network'].includes(code)) return String(message);
  return ERRORS[code] || (message ? String(message) : 'Something went wrong; the container log says what.');
}
