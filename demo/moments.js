// What the demo starts from: one entry per moment in the bar's menu. Everything in here is made up: the saves, the
// players, the sizes. Addresses are ones reserved for examples (192.0.2.x).
import { human, stamp } from './server.js';

const HOUR = 3600, DAY = 24 * HOUR, TICKS = 60 * HOUR;       // ticks of play in an hour
const MAIN = 'ancient-halo';

// The saves of a server that has been used for some weeks.
function saves(s) {
  const at = (hoursAgo) => s.seconds - Math.round(hoursAgo * HOUR);
  s.addSave(MAIN, { created: at(38 * 24), played: at(0.03), size: 742e6, tick: 96.4 * TICKS,
    seed: 41870263, stars: 64, file: '_autosave_0.dsv' });
  s.addSave('quarantine-zone', { source: 'imported from quarantine zone.dsv', created: at(21 * 24), played: at(4.2 * 24), size: 214e6, tick: 31.7 * TICKS,
    seed: 70250418, stars: 48, fog: true, resources: 2, gameName: 'Delta Halo' });
  s.addSave('silent-cartographer', { created: at(50), played: at(47), size: 8.6e6, tick: 1.8 * TICKS, seed: 15503977, stars: 64 });
  // Imported and never loaded here: this server would have written a .server file next to it.
  s.addSave('lone-wolf', { source: 'imported from lone wolf.dsv', created: at(37 * 24), size: 2.31e9, tick: 212 * TICKS,
    seed: 90817, stars: 64, server: false, mods: ['.moddsv'] });
}

// Backups of the save ID, newest first: ROWS of [hours ago, reason, hours of play since then].
function backups(s, id, rows, list = s.backups) {
  const save = s.saves.get(id);
  let built = 1;                       // an extra backup means the save had grown by a twentieth
  for (const [ago, reason, played] of rows) {
    const saveSize = save.size * built * (1 - played / 220);
    if (reason === 'activity') built *= 0.95;
    s.addBackup(list, { world: id, reason, at: s.now - ago * HOUR, tick: Math.floor(save.tick - played * TICKS), size: saveSize * 0.36, saveSize,
      stem: reason === 'manual' || reason === 'start' ? '_lastexit_' : '_autosave_0' });
  }
}
// LATEST: hours since the newest timed backup of the running save.
function allBackups(s, latest) {
  backups(s, MAIN, [
    ...[0, 1.02].map((i) => [latest + i, 'hourly', latest + i]), [latest + 1.4, 'activity', latest + 1.4], [latest + 2.17, 'start', latest + 2.17],
    [22.4, 'hourly', 4.1], [23.4, 'hourly', 5.1], [24.4, 'hourly', 6.1], [24.9, 'activity', 6.6], [25.4, 'hourly', 7.1], [25.6, 'manual', 7.3],
    [26.4, 'hourly', 8.1], [47.2, 'hourly', 9.2], [48.2, 'hourly', 10.2], [71.5, 'hourly', 12.9], [71.9, 'update', 13.3]]);
  backups(s, 'quarantine-zone', [[4.2 * 24, 'hourly', 0.1], [4.3 * 24, 'hourly', 1.1], [4.35 * 24, 'activity', 1.6], [4.4 * 24, 'start', 2.1], [8 * 24, 'hourly', 5.4]]);
  backups(s, 'silent-cartographer', [[47.1, 'hourly', 0.2], [48.3, 'hourly', 1.2]]);
}

// The log of the start this run began with, SINCE seconds ago.
function startLog(s, since, { file = '_lastexit_', warning = '' } = {}) {
  const t = s.now - since, { image, game, nebula } = s.versions, save = s.save, size = human(save.size);
  s.log(`Container started (image ${image})`, t - 74);
  s.log('WebUI: listening on port 6080', t - 73);
  s.log(`Versions: game ${game}, Nebula ${nebula} (made for game ${game}: a matching pair; this image was tested with the same pair)`, t - 70);
  s.log(`Backups: ${s.backups.filter((b) => b.world === save.id && b.at < t).length} kept in /backups/${save.id}; keeping 12, every 60 min while the server runs, compression 2 (zstd 3), 4 threads`, t - 70);
  if (warning) s.log(warning, t - 69);
  for (const line of s.workers()) s.log(line, t - 69);
  s.log('Starting Steam (-silent)', t - 69);
  s.log('Waiting for Steam (offline mode)', t - 69);
  s.log(`Saves: loading ${save.id} (${file}, ${size})...`, t - 48);
  s.log(`wine DSPGAME.exe -batchmode -nographics -nebula-server -logFile Z:\\data\\logs\\player.log -load ${file}`, t - 48);
  s.gameStarts({ ...save, file: `${file}.dsv` });
  if (save.broken) return;
  s.log(`Saves: ${save.id} is loaded (48 s); players can join`, t);
  s.game('>> AutoPauseEnabled: True');
  s.game('==== Game load completed ====');
  for (const b of [...s.backups].reverse()) {
    if (b.world === save.id && b.at > t) s.log(`Backups: ${b.name} (${human(b.size)}, 64% smaller, 5 s)`, b.at);
  }
}

// A server that has been running since SINCE seconds ago; the last autosave was AGO seconds ago.
function runs(s, since, ago, speeds) {
  const { tick } = s.save, at = s.now - ago;
  s.active = MAIN;
  s.activeSince = s.seconds - 6 * DAY;
  s.run = { since: s.seconds - since, tick, at: s.now, from: { at, tick: tick - ago * 60 }, saves: [at - 120, at], speeds, seed: s.save.seed };
  s.save.savedAt = at;
  s.say('server-running');
  Object.assign(s.status, { since: s.seconds - since, step_since: s.seconds - since });
}
const SPEEDS = [59.8, 59.9, 59.7, 59.9, 60, 59.8, 59.6, 59.9, 59.8, 59.1, 58.6, 58.9, 59.4, 59.7, 59.9, 59.8, 59.9, 60, 59.7, 59.8, 59.9, 59.5, 59.7, 59.8];

// The download's speed and the time left, as game_speed in bin/lib.sh writes them: none at the first reading, no time
// for the last seconds.
function speedText(percent, mbps) {
  if (!mbps) return '';
  const left = (100 - percent) / 100 * 1.9e9 * 8 / (mbps * 1e6);
  return ` · ${mbps} Mbps${left < 5 ? '' : ` · about ${Math.max(10, Math.round(left / 10) * 10)} s left`}`;
}

export const MOMENTS = {
  evening: { label: 'Normal evening',
    start(s) {
      saves(s);
      s.active = MAIN;
      s.friends = ['xX_Sierra118_Xx', 'WortWortWort', 'ODSTeve', 'Grunts & Ammo', 'FloodInsurance'];
      s.social = true;
      // The hour of the timed backup is over at the first autosave, so one is made while somebody looks.
      const last = 59.6;
      allBackups(s, last / 60);
      startLog(s, 3.2 * HOUR);
      runs(s, 3.2 * HOUR, 85, [...SPEEDS]);
      s.lastTimed = s.now - last * 60;
      for (const [name, minutes] of [['xX_Sierra118_Xx', 148], ['WortWortWort', 36]]) {
        s.join(name);
        s.arrive(s.people.at(-1), name, s.seconds - minutes * 60);
      }
      s.drop('run-people', 'autosave');
      s.after(35, 'autosave', () => s.autosave());
      s.after(18, 'people', () => { s.join('ODSTeve'); s.comeAndGo(); });
    } },

  'first-start': { label: 'First start', note: 'The first start, with its minutes made into seconds.',
    start(s) {
      s.friends = ['xX_Sierra118_Xx', 'WortWortWort'];
      s.active = 'ancient-halo';
      s.addSave(s.active);
      s.mp.file = false;
      const download = [[3], [17, 236], [29, 241], [42, 243], [58, 240], [71, 238], [86, 242], [97, 239]].map(([n, mbps], i) => [i ? 1.6 : 2, () => {
        const text = `${n}% of 1.9 GB${speedText(n, mbps)}`;
        s.say('game-download', text);
        s.log(`Game: ${text}`);
      }]);
      s.log(`Container started (image ${s.versions.image})`);
      s.log('WebUI: listening on port 6080');
      s.log('Saves: no save yet; the new game is the save ancient-halo');
      s.log('Setup: open the WebUI of this container (port 6080 inside the container) and sign in to Steam (QR code or password).');
      s.log('Creating Wine prefix at /data/wine');
      s.say('wine-prefix');
      s.steam.name = '';
      s.afterSignIn = () => s.play([
        [0, () => { s.log('Game: downloading with Steam (about 2 GB, 5 GB on disk)'); s.say('game-download', 'Starting Steam'); }],
        ...download,
        [2, () => { s.log('Game: download complete'); s.say('game-move', 'Moving the game into place'); }],
        [2, () => { s.log(`Game: version ${s.versions.game} is in /game`); s.say('mods'); }],
        [4, () => { s.log('Setup: done'); s.social = true; s.boot(); }],
      ]);
      s.play([
        [4, () => { s.log('Installing the Steam client into the prefix'); s.say('steam-install'); }],
        [4, () => { s.log('Starting Steam'); s.say('starting'); }],
        [4, () => { s.say('waiting-for-sign-in', 'The demo has no Steam window. It goes on by itself in a moment.'); }],
        [20, () => {
          s.play([
            [0, () => { s.log('Steam is signed in. Saving the session, about a minute.'); s.say('saving'); }],
            [4, () => { s.steam.name = 'GuiltySparky'; s.afterSignIn(); }],
          ]);
        }],
      ]);
    } },

  empty: { label: 'Nobody online',
    start(s) {
      saves(s);
      s.active = MAIN;
      allBackups(s, 2.3);
      // Backups from before the Backups path was changed: the page offers to move them.
      backups(s, MAIN, [[9 * 24, 'hourly', 31], [9.1 * 24, 'hourly', 33]], s.old);
      startLog(s, 4.5 * HOUR);
      runs(s, 4.5 * HOUR, 1.4 * HOUR, [...SPEEDS]);
      s.lastTimed = s.now - 2.3 * HOUR;
      s.game('Client2 - xX_Sierra118_Xx joined');
      s.game('Client2 - xX_Sierra118_Xx left');
    } },

  'cut-off': { label: 'After a cut-off stop', note: 'The container was stopped before the game had finished saving.',
    start(s) {
      saves(s);
      s.active = MAIN;
      s.friends = ['xX_Sierra118_Xx', 'WortWortWort', 'ODSTeve'];
      s.social = true;
      allBackups(s, 0.6);
      // The stop came some minutes ago, a while after the last autosave; the server is up again since then.
      const since = 420, asked = s.seconds - since - 170, lost = 120, { save } = s;
      const whole = { save: '_autosave_0', at: asked - lost };
      s.stopNote = { requested: asked, by: 'container', why: 'docker', wait: null, world: MAIN, save: whole.save, save_at: whole.at, lost,
        loaded: { ...whole, chosen: '' } };
      const played = (since - 20) / HOUR;
      s.addBackup(s.backups, { reason: 'start', at: s.now - since + 6, tick: Math.floor(save.tick - played * TICKS), size: save.size * 0.36, saveSize: save.size });
      s.prune(MAIN);
      startLog(s, since, { file: whole.save, warning: 'WARNING: Stop: the last stop was cut off before the game had finished saving; loading '
        + `${whole.save} from ${stamp(whole.at).slice(0, 16).replace('_', ' ').replace(/-(?=\d\d$)/, ':')} instead, so up to ${Math.round(lost / 60)} min of play is lost. Set Settings > Docker > Docker stop timeout to 150.` });
      runs(s, since, 60, [59.6, 59.8]);
      s.lastTimed = s.now - since + 6;
      for (const [name, minutes] of [['xX_Sierra118_Xx', 6], ['WortWortWort', 4]]) {
        s.join(name);
        s.arrive(s.people.at(-1), name, s.seconds - minutes * 60);
      }
      s.drop('run-people', 'autosave');
      s.after(60, 'autosave', () => s.autosave());
      s.comeAndGo();
    } },

  trouble: { label: 'Something went wrong', note: 'A save that did not load. Load another one, or roll it back to a backup.',
    start(s) {
      saves(s);
      s.friends = ['xX_Sierra118_Xx', 'WortWortWort', 'ODSTeve'];
      s.social = true;
      s.active = 'quarantine-zone';
      s.activeSince = s.seconds - 260;
      s.previous = MAIN;
      Object.assign(s.saves.get(MAIN), { file: `${MAIN}.dsv`, played: s.seconds - 9 * HOUR });
      allBackups(s, 9.2);
      const save = s.save;
      save.broken = 'its save file is damaged';
      save.file = '_lastexit_.dsv';
      startLog(s, 210);
      const { now } = s;
      s.now -= 205;                    // it happened a few minutes ago
      s.log('Game process ended (exit 1)');
      s.needsAttention(save, `${save.id} did not load: the game ended before it had loaded (exit 1)`);
      s.now = now;
    } },
};
