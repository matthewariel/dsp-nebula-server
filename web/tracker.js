// The setup page's list of steps: which step a state belongs to, and what each row shows. No page code in here, so
// tests/test-tracker.mjs can run it under node. The container writes status.json (bin/lib.sh, login_status):
//   { state, detail, since, step, step_since, last, storage, notices }
// Older containers write only state, detail and since; the step then comes from STEP_OF.

// Every step of a first start, in order. Later starts skip what is already there; skipped steps show as done.
export const STEPS = [
  { id: 'wine', label: 'Prepare Wine' },
  { id: 'steam-install', label: 'Install Steam' },
  { id: 'steam-start', label: 'Start Steam' },
  { id: 'sign-in', label: 'Sign in to Steam' },
  { id: 'save-sign-in', label: 'Save the sign-in' },
  { id: 'update', label: 'Check for updates' },
  { id: 'game', label: 'Download the game' },
  { id: 'mods', label: 'Get the mods' },
  { id: 'server-start', label: 'Start the server' },
  { id: 'server-running', label: 'Server running' },
];

// State -> step. The same table as status_step in bin/lib.sh (tests/test-lib.sh compares them).
export const STEP_OF = {
  'wine-prefix': 'wine',
  'steam-install': 'steam-install',
  'starting': 'steam-start',
  'waiting-for-sign-in': 'sign-in',
  'saving': 'save-sign-in',
  'signed-in': 'save-sign-in',
  'update-check': 'update',
  'backup': 'update',
  'waiting-for-nebula': 'update',
  'game-download': 'game',
  'game-move': 'game',
  'game-update': 'game',
  'mods': 'mods',
  'server-starting': 'server-start',
  'server-loading': 'server-start',
  'rolled-back': 'server-start',
  'switching': 'server-start',
  'needs-attention': 'server-start',
  'stopping': 'server-start',
  'stopped': 'server-start',
  'server-running': 'server-running',
};

// Title and the text shown when the container sends no detail of its own.
export const TEXT = {
  'wine-prefix': ['Preparing Wine',
    'Only on the first start. The window may say that the Wine configuration is being updated.'],
  'steam-install': ['Installing Steam', 'Only on the first start: Steam is downloaded from Valve and installed.'],
  'starting': ['Starting Steam', 'On the first start Steam also updates itself before its window appears.'],
  'waiting-for-sign-in': ['Waiting for you to sign in',
    'Scan the QR code or type your account name and password in the Steam window.'],
  'saving': ['Signed in', 'Saving your sign-in so the server can start by itself from now on, also after restarts.'],
  'signed-in': ['Signed in', 'Saved. The server starts without signing in again, also after restarts. You can close this page.'],
  'update-check': ['Checking for updates', 'Nebula and the game, from Thunderstore.'],
  'backup': ['Backing up the save', 'Before the update. The server starts afterwards.'],
  'waiting-for-nebula': ['Waiting for Nebula',
    'The game was updated, and Nebula does not support the new version yet. The server starts by itself once a '
    + 'Nebula release for it is out. Players who have not updated their game yet cannot join a server either way.'],
  'game-download': ['Downloading the game', 'About 2 GB.'],
  'game-update': ['Updating the game', 'About 2 GB. The server starts afterwards.'],
  'game-move': ['Downloading the game', 'Moving it into place.'],
  'mods': ['Getting the mods', 'Nebula and what it needs, from Thunderstore.'],
  'server-starting': ['Server is starting', 'Setup is done. You can close this page; the server goes on by itself.'],
  'server-loading': ['Server is starting', 'Loading the game.'],
  'rolled-back': ['The update did not load; went back',
    'The previous game and mods are back, and the server starts with them. The next Nebula release is tried by itself.'],
  'switching': ['Switching saves', 'Saving the game, then loading the next save. Large saves take a few minutes.'],
  'needs-attention': ['No save could be loaded', 'Pick another save on the Saves tab, or look at the container log.'],
  // Save and stop, from the Server tab, which draws both itself (stopView in views.js).
  'stopping': ['Saving and stopping', 'The game is saved, then the game and Steam are closed.'],
  'stopped': ['The server is stopped', 'Press Start server on the Server tab to start it again.'],
  'server-running': ['Server is running', 'Players can join now. You can close this page.'],
  'failed': ['Setup stopped', 'Look at the container log, then start the container again.'],
  'steam-stopped': ['Steam stopped before anyone signed in',
    'Start this container again and reload this page. If it keeps happening, look at logs/steam-wine.log in the data folder.'],
  // Page only: before the first reply, and when the container stops answering.
  'checking': ['Checking the container', 'One moment.'],
  'lost': ['No answer from the container',
    'This container may have been stopped. If you had not finished, start it again and reload this page.'],
};

// Rough times, only where they were measured or are plain: the sign-in is saved by a fixed wait, and on a test
// server the game listened and had loaded about a minute after the setup (new game up to an 860 MB save).
export const USUALLY = {
  'save-sign-in': 'about a minute',
  'server-start': 'usually about a minute',
};

// Past this many seconds in the step the rough time is clearly wrong: a calm note takes its place.
export const SLOW_AFTER = {
  'save-sign-in': 180,
  'server-start': 600,
};
export const SLOW = {
  'save-sign-in': 'Taking longer than usual. The container log shows what is happening.',
  'server-start': 'Taking longer than usual. Big saves take longer; the container log shows what the server is doing.',
};

// A note above the list, from the container's storage field ("shfs": its folders are on an Unraid user share,
// storage_check in bin/lib.sh). Not an error: everything works, the first start is only much slower.
// More notes come in the notices list (login_status in bin/lib.sh, notice_add): ids only, the texts are here.
export const NOTICE = {
  'backup-space': ['Backups need more room',
    'The backups that are kept would not fit on the backups disk. Keep fewer (Backups to keep), or point Backups at '
    + 'a bigger disk. The container log has the numbers.'],
  'steam-sign-in': ['Steam needs a new sign-in',
    'The game could not be updated because Steam asks for a new sign-in. Restart the container and open this page to '
    + 'sign in; the update then goes on.'],
  shfs: ['Slower on /mnt/user', shfsText('')],
};
// The storage note, naming this container's own folder as a pool path when the container could tell it
// (status.storage_path, storage_pool_path in bin/lib.sh); the log line says the same.
export function shfsText(poolPath) {
  const to = typeof poolPath === 'string' && /^\/mnt\/[^"\\<>\u0000-\u001f]+$/.test(poolPath)
    ? poolPath : 'the same folder under /mnt/cache instead of /mnt/user';
  return 'The appdata folder is on /mnt/user, which goes through Unraid\'s share layer. That works, but the first '
    + 'start writes many small files and is much slower there: about 23 minutes on one server, against about 1 minute '
    + `on a pool path. To speed it up, set the Appdata path to ${to} (your pool's name in place of cache), `
    + 'when the appdata share is kept on that pool only. It is the same folder, so nothing is lost or downloaded again.';
}
// Added to the "taking longer" note when the folders are on a user share.
export const SLOW_STORAGE = {
  shfs: 'The appdata folder on /mnt/user makes it slower too; see the note about it on this page.',
};

// Steps that wait for the person at the page: marked "Needs you" until they are done, so nobody leaves the page
// expecting the setup to go on by itself.
export const NEEDS_YOU = ['sign-in'];
// The whole first start, shown under the page's title. Measured: Wine, Steam and the server about 5 minutes on a
// pool path, less on a fast server; the game is 1.9 GB to download (3 minutes at 100 Mbps). The 17 GB is disk space:
// the game unpacked, the one before it, Steam and the mods.
export const ETA = 'A first start takes about 10 minutes, plus your Steam sign-in. The game is a download of about 2 GB: '
  + 'about 3 minutes at 100 Mbps, 10 minutes at 25 Mbps. Everything together takes about 17 GB of disk space.';
export const ETA_SHFS = 'On /mnt/user, up to about 25 minutes more (see the note below).';

// Shown under a finished step.
export const DONE_NOTE = {
  'save-sign-in': 'Saved, so restarts need no new sign-in.',
};

// States after which nothing more happens on this page: a container that stops answering then is expected.
export const FINAL = ['signed-in', 'server-running'];
// States whose message stays on screen when the container stops answering afterwards.
export const STICKY = ['failed', 'steam-stopped', ...FINAL];
// States with a Steam window worth looking at. In every other state the window is covered.
export const WINDOW = ['wine-prefix', 'steam-install', 'starting', 'waiting-for-sign-in', 'steam-stopped', 'lost'];

// "45 s", "3 min 05 s", "1 h 02 min".
export function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, '0')} s`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
}

// What the page shows for one status. `now` is the container's clock in seconds (the page takes it from the Date
// header of the status reply), so a phone with another time does not change the times shown.
//   rows: [{ id, label, mark: done|current|waiting|failed|stopped, note }], only up to the run's last step
//   title, text, elapsed ('' when not counting), usually, slow (a note once the step takes far longer than
//   usually; then usually is ''), percent (0-100 from a text like "40% of 1.9 GB · 240 Mbps · about 40 s left", else
//   null), stepNo (1-based, 0 for none), total, tone, covered, final, notices ([{ title, text }], the storage
//   note first), notice (the first of them, or null), eta (the whole first start, under the title; '' once done)
//   rows[].needs: the step waits for the person at the page (NEEDS_YOU) and is not done yet
export function view(status, now) {
  const state = status && TEXT[status.state] ? status.state : 'starting';
  const detail = (status && typeof status.detail === 'string' && status.detail) || '';
  const lastId = status && STEPS.some((s) => s.id === status.last) ? status.last : 'server-running';
  const steps = STEPS.slice(0, STEPS.findIndex((s) => s.id === lastId) + 1);
  let stepId = status && steps.some((s) => s.id === status.step) ? status.step : STEP_OF[state];
  if (!stepId && state === 'steam-stopped') stepId = 'sign-in';
  const at = steps.findIndex((s) => s.id === stepId);
  const final = FINAL.includes(state);
  const broken = state === 'failed' || state === 'steam-stopped';
  const here = final ? 'done' : broken ? 'failed' : state === 'lost' ? 'stopped' : 'current';
  const rows = steps.map((s, i) => {
    const mark = at < 0 ? (final ? 'done' : 'waiting') : i < at ? 'done' : i === at ? here : 'waiting';
    return { id: s.id, label: s.label, mark, note: mark === 'done' ? DONE_NOTE[s.id] || '' : '',
      needs: NEEDS_YOU.includes(s.id) && mark !== 'done' };
  });
  const begun = status && Number.isFinite(status.step_since) ? status.step_since : NaN;
  const counting = here === 'current' && Number.isFinite(begun) && Number.isFinite(now) && now >= begun - 5;
  const slow = counting && SLOW_AFTER[stepId] !== undefined && now - begun >= SLOW_AFTER[stepId];
  const [title, fallback] = TEXT[state];
  const pct = /(?:^|: )(\d{1,3})% /.exec(detail);
  const known = (id) => typeof id === 'string' && Object.prototype.hasOwnProperty.call(NOTICE, id);
  const storage = status && status.storage === 'shfs' ? 'shfs' : '';
  const ids = [storage, ...(status && Array.isArray(status.notices) ? status.notices : [])]
    .filter((id, i, all) => id && (id === 'shfs') === (i === 0) && known(id) && all.indexOf(id) === i);
  const notices = ids.map((id) => ({ title: NOTICE[id][0],
    text: id === 'shfs' ? shfsText(status && status.storage_path) : NOTICE[id][1] }));
  return {
    rows,
    title,
    text: detail || fallback,
    elapsed: counting ? duration(now - begun) : '',
    usually: here === 'current' && !slow ? USUALLY[stepId] || '' : '',
    slow: slow ? [SLOW[stepId], SLOW_STORAGE[storage]].filter(Boolean).join(' ') : '',
    percent: here === 'current' && pct ? Math.min(100, Number(pct[1])) : null,
    stepNo: at < 0 ? 0 : at + 1,
    total: steps.length,
    tone: final ? 'ok' : broken ? 'bad' : state === 'lost' ? 'lost' : 'busy',
    covered: !WINDOW.includes(state),
    final,
    notices,
    notice: notices[0] || null,
    eta: final || lastId !== 'server-running' ? '' : [ETA, storage ? ETA_SHFS : ''].filter(Boolean).join(' '),
  };
}
