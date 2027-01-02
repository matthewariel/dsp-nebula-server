// The demo's fake server: it answers what bin/dsp-web answers, from data made up in moments.js, and plays a server that
// goes on (players come and go, autosaves, backups, a log). No page code and no network in here: page.js puts it behind
// fetch in the visitor's browser, tests/test-demo.mjs and tests/test_demo.py run it under node.
//
// Nothing runs by itself: what is to happen waits in `todo` with its time, and every request first plays what is due.
// Long things (a start, a switch, a backup) take seconds here instead of minutes.
//
// A new route in bin/dsp-web: add it to GETS or POSTS, write its method, and give the new keys of its answer (or of
// state()) a value. The tests name what is missing. A new way to stop or start: a list for play(), as in goStop().
import { Refuse } from './refuse.js';
import { Settings, Multiplayer, MP_KEYS, DEFAULTS, printable, cpuList } from './settings.js';
import { saveDetails, hours, utcText, tarGz } from './files.js';
import { MOMENTS } from './moments.js';

export const GETS = { '/api/state': 'state', '/api/worlds': 'worldList', '/api/backups': 'backupList', '/api/import': 'scan',
  '/api/log': 'serverLog', '/api/logs.tar.gz': 'bundle', '/api/settings': 'settingsShow' };
// Path: [method, the fields its body may have], as POSTS in bin/dsp-web.
export const POSTS = {
  '/api/login': ['login', ['pin']],
  '/api/logout': ['logout', []],
  '/api/worlds/load': ['load', ['id', 'when', 'force']],
  '/api/worlds/cancel': ['cancel', []],
  '/api/worlds/new': ['newSave', ['id', 'name']],
  '/api/worlds/rename': ['rename', ['id', 'name']],
  '/api/worlds/delete': ['remove', ['id', 'confirm']],
  '/api/worlds/dismiss': ['dismiss', []],
  '/api/worlds/retry': ['retry', []],
  '/api/import': ['importSave', ['name', 'source', 'id', 'display', 'allow_server_mismatch', 'load', 'force']],
  '/api/backups/now': ['backupNow', []],
  '/api/backups/restore': ['restore', ['backup', 'mode', 'id', 'name', 'when', 'force']],
  '/api/backups/verify': ['verify', ['backup']],
  '/api/backups/move': ['move', []],
  '/api/settings': ['settingsSet', ['set', 'reset']],
  '/api/pin': ['pinSet', ['current', 'new', 'remove']],
  '/api/multiplayer': ['multiplayerSet', ['set']],
  '/api/restart': ['restart', ['when']],
  '/api/stop': ['saveStop', []],
  '/api/start': ['startServer', []],
  '/api/steam/switch': ['steamSwitch', ['force']],
  '/api/steam/keep-old': ['steamKeepOld', ['force']],
  '/api/stop/dismiss': ['stopDismiss', []],
  '/api/stop/time-set': ['stopTimeSet', []],
  '/api/job/dismiss': ['jobDismiss', ['id']],
  '/api/job/cancel': ['jobCancel', ['id']],
};
// Not in POSTS there either: the one request whose body is a file.
export const UPLOAD = '/api/upload';

const ID = /^[a-z0-9][a-z0-9_-]{0,39}$/;
const BACKUP = /^(?:[a-z0-9][a-z0-9_-]{0,39}\/)?\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_[a-z]+_[^/\\\x00-\x1f\x7f]{1,200}$/;
const RESERVED = ['import', 'previous', 'trash', 'worlds', 'done', 'rejected', 'saves', 'world', 'kept'];
const ID_TEXT = 'A save\'s id is 1 to 40 characters: a-z, 0-9, - and _, starting with a letter or digit.';
const CLIENT = '192.0.2.50';                       // the visitor, as the log names them (an address for examples)
const AUTOSAVE_S = 120, IDLE_S = 12, PACKED = [1, 0.45, 0.36, 0.355, 0.34];
const STEP_OF = { 'wine-prefix': 'wine', 'steam-install': 'steam-install', starting: 'steam-start', 'waiting-for-sign-in': 'sign-in',
  saving: 'save-sign-in', 'game-download': 'game', 'game-move': 'game', mods: 'mods', 'server-running': 'server-running' };
const STARS = ['altair', 'antares', 'auriga', 'capella', 'carina', 'cepheus', 'corvus', 'cygnus', 'deneb', 'draco', 'hydra', 'lyra',
  'mira', 'orion', 'pavo', 'perseus', 'polaris', 'rigel', 'spica', 'vega'];
const ADJ = ['amber', 'ancient', 'azure', 'cobalt', 'distant', 'faint', 'golden', 'hidden', 'jade', 'pale', 'quiet', 'silent', 'silver', 'swift', 'violet'];
const NOUNS = ['arc', 'belt', 'cascade', 'crossing', 'drift', 'expanse', 'frontier', 'gate', 'harbor', 'horizon', 'lantern', 'passage',
  'reach', 'rift', 'spur', 'verge', 'halo'];

const two = (n) => String(n).padStart(2, '0');
const clockText = (t) => { const d = new Date(t * 1000); return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`; };
export const stamp = (t) => { const d = new Date(t * 1000);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}_${clockText(t).replaceAll(':', '-')}`; };
export const human = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.round(n / 1e3)} kB`);
const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^[-_]+|[-_]+$/g, '').slice(0, 40).replace(/[-_]+$/, '');
const sum = (list, f) => list.reduce((n, x) => n + f(x), 0);
const fail = (...x) => { throw new Refuse(...x); };

export class Demo {
  // CLOCK: seconds since 1970. VERSIONS: { image, game, nebula }. MOMENT: a key of MOMENTS.
  constructor({ clock = () => Date.now() / 1000, versions, moment = 'evening', seed = 1 } = {}) {
    this.clock = clock;
    this.now = clock();
    this.versions = { image: '1.1.0', game: '0.10.35.29659', nebula: '0.9.27', ...versions };
    this.seed = seed;
    this.todo = [];
    this.rev = 1;
    this.lines = [];           // the server's log, and the game's
    this.gameLines = [];
    this.settings = new Settings(Math.floor(this.now) - 40 * 86400);
    this.mp = new Multiplayer();
    this.authed = false;
    this.wrong = [];           // times of the wrong PINs
    this.saves = new Map();    // id: see addSave
    this.active = '';
    this.previous = null;
    this.activeSince = Math.floor(this.now);
    this.backups = [];         // newest first
    this.old = [];             // backups left in the old folder
    this.trash = [];
    this.imports = new Map();  // file name: { size, mtime, details }
    this.request = null;       // a switch or a roll back that was asked for
    this.pending = null;       // the save that is being loaded after a switch
    this.switchFailed = null;
    this.attention = null;
    this.stopAsked = false;    // Save and stop was pressed; it begins in a moment
    this.stopNote = null;      // the last stop was cut off (note in bin/dsp-stop)
    this.ended = null;         // while stopped: how Save and stop ended
    this.steam = { name: 'GuiltySparky', old: null, asked: false };    // name: '' while nobody is signed in; old: the one to go back to
    this.afterSignIn = null;   // what follows a sign-in, when that is not the start of the server (the first start's download)
    this.job = null;
    this.jobs = 0;
    this.run = null;           // while the game runs: { since, tick, at, speeds, saves }
    this.leftAt = 0;           // when the last player left, in this run of the game
    this.people = [];          // connections: { name, n, status, since, hash }
    this.social = false;       // players come and go by themselves
    this.met = 1;
    this.lastTimed = null;
    this.moment = Object.hasOwn(MOMENTS, moment) ? moment : 'evening';
    MOMENTS[this.moment].start(this);
  }

  // ---- time

  random() {                   // the same row of numbers for the same seed (mulberry32)
    this.seed = (this.seed + 0x6D2B79F5) | 0;
    let t = Math.imul(this.seed ^ (this.seed >>> 15), 1 | this.seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  pick(list) { return list[Math.floor(this.random() * list.length)]; }
  after(seconds, tag, fn) { this.todo.push({ at: this.now + seconds, tag, fn }); }
  drop(...tags) { this.todo = this.todo.filter((x) => !tags.includes(x.tag)); }
  // STEPS: [[seconds after the one before, fn], ...]
  // It takes the place of whatever start or stop was under way.
  play(steps) {
    let at = 0;
    this.drop('run');
    for (const [seconds, fn] of steps) { at += seconds; this.after(at, 'run', fn); }
  }
  catchUp() {
    const now = this.clock();
    for (;;) {
      const next = this.todo.reduce((a, b) => (b.at <= now && (!a || b.at < a.at) ? b : a), null);
      if (!next) break;
      this.todo.splice(this.todo.indexOf(next), 1);
      this.now = Math.max(this.now, next.at);
      next.fn();
    }
    this.now = Math.max(this.now, now);
  }
  get seconds() { return Math.floor(this.now); }

  // ---- the log and the status

  log(text, at = this.now) {
    this.lines.push(`[${clockText(at)}] ${text}`);
    if (this.lines.length > 400) this.lines.splice(0, 200);
  }
  web(text) { this.log(`WebUI: ${text}`); }
  game(text, source = 'NebulaMultiplayerMod') {
    this.gameLines.push(`[Info   :${source.padStart(10)}] ${text}`);
    if (this.gameLines.length > 400) this.gameLines.splice(0, 200);
  }
  changed() { this.rev += 1; }

  // status.json, as login_status in bin/lib.sh writes it.
  say(state, detail = '') {
    const old = this.status || {}, step = STEP_OF[state] || 'server-start', now = this.seconds;
    this.status = { state, detail, since: now, step, step_since: step === old.step ? old.step_since : now, last: 'server-running',
      storage: '', storage_path: '', notices: [], world: this.active, switching: state === 'switching' && this.request ? this.request.to || '' : '',
      switch_failed: '', needs_attention: state === 'needs-attention' ? detail : '' };
  }
  get running() { return this.status.state === 'server-running'; }
  get stopped() { return this.status.state === 'stopped'; }
  // From the press of Save and stop to its end: nothing else may stop or start the server then.
  get ending() { return this.stopAsked || this.status.state === 'stopping'; }
  // What waits for nobody to be on comes in seconds (whenIdle), but after Save and stop only at the next start.
  get idleSoon() { return !this.ending && !this.stopped; }

  // ---- answers

  // METHOD, URL (path and query), HEADERS (lower case names), BODY (text; an upload: a Blob) -> { status, headers, json | bytes }.
  async handle(method, url, headers = {}, body = null) {
    this.catchUp();
    const { pathname: path, searchParams } = new URL(url, 'http://192.0.2.10');
    try {
      if (path === UPLOAD && method === 'POST') return this.json(200, await this.upload(searchParams, headers, body));
      if (method === 'GET') return await this.get(path, headers);
      if (method === 'POST') return this.json(...await this.post(path, headers, body));
      return this.json(405, { ok: false, error: 'method', message: 'GET and POST only' });
    } catch (err) {
      if (!(err instanceof Refuse)) throw err;
      return this.json(err.status, { ok: false, error: err.code, message: err.message, ...err.extra });
    }
  }
  json(status, json, headers = {}) {
    // Copied: what the page gets never changes afterwards.
    return { status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers }, json: JSON.parse(JSON.stringify(json)) };
  }
  async get(path, headers) {
    const name = GETS[path] || fail(404, 'not-found', 'no such page');
    if (name === 'bundle') return this.bundle();
    if (name === 'serverLog') {
      this.needWritable();
      const tag = `"log-${this.lines.length}-${this.gameLines.length}-${this.lines.at(-1)}"`.replace(/[^\x21-\x7e]/g, '');
      if (headers['if-none-match'] === tag) return { status: 304, headers: { ETag: tag }, bytes: null };
      return this.json(200, { ok: true, ...this.serverLog() }, { ETag: tag });
    }
    return this.json(200, name === 'state' ? this.state() : { ok: true, ...this[name]() });
  }
  async post(path, headers, text) {
    const [name, fields] = POSTS[path] || fail(404, 'not-found', 'no such action');
    try {
      if (headers['x-dsp-request'] !== '1' || headers['content-type'] !== 'application/json') fail(403, 'csrf', 'Refused: not sent by this page.');
      let body = null;
      try { body = JSON.parse(text); } catch (err) { /* told below */ }
      if (!body || typeof body !== 'object' || Array.isArray(body)) fail(400, 'bad-request', 'Send a JSON object.');
      const extra = Object.keys(body).filter((k) => !fields.includes(k)).sort()[0];
      if (extra) fail(400, 'bad-request', `Unknown field: ${extra}`);
      if (name !== 'login' && name !== 'logout') this.needWritable();
      const got = this[name](body);
      return Array.isArray(got) ? got : [200, { ok: true, ...got }];
    } catch (err) {
      if (err instanceof Refuse) this.web(`${CLIENT} ${path.split('/').pop().replace('now', 'backup')} -> ${err.code}`);
      throw err;
    }
  }

  auth() {
    if (this.settings.pin === null) return { pin_set: false, authed: false, writable: true, why_readonly: '' };
    return { pin_set: true, authed: this.authed, writable: this.authed, why_readonly: this.authed ? '' : 'pin' };
  }
  needWritable() { if (!this.auth().writable) fail(401, 'pin-required', 'Enter the PIN first.'); }

  state() {
    const run = this.running ? this.run : null, port = 8469;
    return { v: 1, now: this.seconds, webui: 'on', status: this.status, auth: this.auth(),
      // Never true here: the demo has no Steam window, only page.js's note in its place.
      vnc: false,
      notice: null, unraid: true, world: this.worldStatus(), players: run ? this.players() : null, port,
      join_port: 'join_port' in this.settings.stored ? this.settings.get('join_port') : port,
      disk: this.disk(), versions: this.versions, job: this.jobNow(), rev: this.rev, speed: run ? this.speed() : null,
      backup_skipped: null, backup_slow: null,
      backup: run && this.settings.get('backups_on') && this.every ? { every: this.every,
        due: this.lastTimed ? Math.floor(this.lastTimed + this.every * 60) : null } : null, stop: this.stopInfo(),
      steam: { another: !!this.steam.name && this.status.state !== 'waiting-for-sign-in', old: !!this.steam.old, asked: this.steam.asked } };
  }
  // stop_info in bin/dsp-web. No hint about slow saves here: the demo's own save takes a few seconds.
  stopInfo() {
    return { note: this.stopNote, hint: null, ended: this.stopped ? this.ended : null, asked: this.stopAsked,
      timeout: Math.max(150, this.settings.get('stop_wait') + 60), unraid: true };
  }
  get every() { return this.settings.get('backup_every'); }
  worldStatus() {
    return { active: this.active, since: this.activeSince, previous: this.previous, request: this.request, pending_load: this.pending,
      switch_failed: this.switchFailed, needs_attention: this.attention, save_override: null, server_running: true };
  }
  players() {
    const rows = [...this.people].sort((a, b) => (a.status === 'joining') - (b.status === 'joining'));
    const playing = rows.filter((x) => x.status === 'playing').length;
    return { count: rows.length, source: playing ? 'log' : 'connections',
      ...(rows.length ? { log: { playing, joining: rows.length - playing }, list: rows.map(({ name, status, since }) => ({ name, status, since })) } : this.leftAt ? { left_at: Math.floor(this.leftAt) } : {}) };
  }
  speed() {
    const { speeds, saves, since } = this.run, last = speeds.at(-1);
    const known = last !== undefined && saves.length > 1;
    return { ups: known ? last : null, paused: false, at: saves.length ? Math.floor(saves.at(-1)) : null,
      from: known ? ['_autosave_0', '_autosave_1'] : [], running_since: since, history: speeds.slice(-24) };
  }
  disk() {
    const used = sum(this.backups, (b) => b.size), old = this.oldInfo();
    return { saves: { free: 611e9, total: 1000e9 },
      backups: { free: Math.floor(5.3e12 - used), total: 12e12, same_disk: false, reserve: 10e9, used,
        place: { folder: '/backups/dsp-nebula', share: 'backups', shared: null }, movable: false, old } };
  }
  oldInfo() {
    return this.old.length ? { count: this.old.length, size: sum(this.old, (b) => b.size), over: 0, over_later: 0, stay: [],
      place: { folder: '/appdata/dsp-nebula/backups', share: null, shared: true } } : null;
  }

  // ---- the lists

  addSave(id, { name = id, source = 'new: the server makes a new game when it loads', created = this.seconds, played = null, size = 0, tick = 0,
    seed = null, stars = null, fog = false, resources = 1, gameName = name, version = this.versions.game, server = true, mods = [],
    file = `${id}.dsv`, broken = '' } = {}) {
    this.saves.set(id, { id, name, source, created, played, size, tick, savedAt: played || created, seed, stars, fog, resources, gameName, version,
      server, mods, file, broken });
    return this.saves.get(id);
  }
  get save() { return this.saves.get(this.active); }
  worldList() {
    const worlds = [...this.saves.values()].sort((a, b) => (a.id < b.id ? -1 : 1)).map((s) => {
      const has = s.size > 0;
      return { id: s.id, name: s.name, running: s.id === this.active, created: s.created, source: s.source, last_played: s.played, size: s.size,
        large: s.size >= 1e9, has_save: has, has_server: has && s.server, mod_files: has ? [...s.mods] : [],
        save: has ? { file: s.file, game_name: s.gameName, saved_with: s.version, game_tick: s.tick, play_time_h: hours(s.tick),
          save_time_utc: utcText(s.savedAt * 1000), galaxy_seed: s.seed, star_count: s.stars, dark_fog: s.fog, resource_multiplier: s.resources,
          length_ok: true } : null,
        galaxy_seed: s.seed, star_count: s.stars, backups: this.backups.filter((b) => b.world === s.id).length };
    });
    const w = this.worldStatus();
    return { active: w.active, since: w.since, worlds_folder: '/appdata/saves', save_override: null, request: w.request, pending_load: w.pending_load,
      switch_failed: w.switch_failed, needs_attention: w.needs_attention, worlds, ignored: [], trash_days: this.settings.get('trash_days') };
  }
  addBackup(list, { world = this.active, reason, at, tick, size, saveSize = size, version = this.versions.game, stem = '_autosave_0', packed = true }) {
    const name = `${stamp(at)}_${reason}_${stem}`;
    const b = { name, world, legacy: false, reason, time: stamp(at), size: Math.floor(size), compressed: packed, game_version: version, stem,
      play_time_h: hours(tick), at: Math.floor(at), tick, saveSize };
    list.push(b);
    list.sort((x, y) => y.at - x.at);
    return b;
  }
  backupList() {
    const backups = this.backups.map(({ tick, saveSize, ...b }) => b);
    return { folder: '/backups', keep: this.settings.get('backup_keep'), backups };
  }
  scan() {
    const sets = [], taken = new Set(this.saves.keys());
    for (const [file, f] of [...this.imports].sort(([a], [b]) => (a < b ? -1 : 1))) if (file.endsWith('.dsv')) sets.push(this.checkSet(file.slice(0, -4), f, taken));
    return { folder: '/appdata/saves/import', installed_game: this.versions.game, sets, ignored: [] };
  }
  setFiles(stem) { return [...this.imports].filter(([n]) => ['.dsv', '.server', '.moddsv'].some((x) => n === stem + x) || n.startsWith(`${stem}.dsv.`)); }
  checkSet(stem, dsv, taken) {
    const files = this.setFiles(stem), names = files.map(([n]) => n).sort(), d = dsv.details, refused = [], warnings = [];
    const newer = (a, b) => { const x = String(a).split('.').map(Number), y = b.split('.').map(Number);
      const i = x.findIndex((v, k) => v !== (y[k] || 0)); return i < 0 ? 0 : x[i] - (y[i] || 0); };
    if (!d.magic_ok) refused.push('not a Dyson Sphere Program save');
    else if (!d.length_ok) refused.push(`incomplete: ${human(d.size)} of ${human(Math.max(0, d.stored_length || 0))} (cut short, or still being copied)`);
    else if (d.header_version < 4) refused.push('saved with a game too old to read here (save header version below 4)');
    else if (d.error) refused.push(`its header cannot be read (${d.error})`);
    else if (newer(d.saved_with, this.versions.game) > 0) {
      refused.push(`saved with game ${d.saved_with}, newer than the ${this.versions.game} installed here. The server keeps the game at the version `
        + 'Nebula supports; it loads this save once Nebula supports a newer game.');
    } else if (newer(d.saved_with, this.versions.game) < 0) {
      warnings.push({ code: 'older', text: `saved with game ${d.saved_with}: it is upgraded when it loads, and may then not open in an older game on a PC` });
    }
    const players = this.imports.get(`${stem}.server`);
    if (!players) {
      warnings.push({ code: 'no-server', text: 'no .server file: players join with fresh mechas, only the one of the player who made the save can come along; factories, research and the galaxy are kept' });
    } else if (players.mtime < dsv.mtime - 600 || players.mtime > dsv.mtime + 5) {
      warnings.push({ code: 'server-mismatch', text: 'the .server file was saved at another time than the .dsv, so it may belong to another save (players\' mechas)' });
    }
    const mods = names.filter((n) => n !== `${stem}.dsv` && n !== `${stem}.server`).map((n) => n.slice(stem.length));
    if (mods.length) {
      warnings.push({ code: 'mods', text: `mods saved data in it (${mods.join(', ')}). Mods are the same for every save (MODS); without those mods their `
        + 'part of the save is lost when it loads' });
    }
    const young = this.now - Math.max(...files.map(([, f]) => f.mtime)) < 60;
    const save = {};
    for (const k of ['game_name', 'saved_with', 'game_tick', 'play_time_h', 'save_time_utc', 'galaxy_seed', 'star_count', 'dark_fog', 'resource_multiplier',
      'created_utc', 'header_version']) if (k in d) save[k] = d[k];
    return { name: stem, source: 'import', files: names, size: sum(files, ([, f]) => f.size), refused, warnings, save, ...(mods.length ? { mod_files: mods } : {}),
      suggested_id: this.freeId(slug(d.game_name || '') || slug(stem) || 'save', taken),
      status: refused.length ? (young ? 'copying' : 'refused') : young ? 'copying' : warnings.some((w) => w.code === 'server-mismatch') ? 'needs-confirm'
        : warnings.length ? 'warn' : 'ok' };
  }
  freeId(base, taken = new Set(this.saves.keys())) {
    if (this.badId(base)) base = 'save';
    let id = base;
    for (let n = 2; taken.has(id); n++) id = `${base.slice(0, 39 - String(n).length)}-${n}`;
    return id;
  }
  galaxyName() {
    for (;;) {
      const id = this.pick([() => [this.pick(STARS), this.pick(NOUNS)], () => [this.pick(ADJ), this.pick(NOUNS)],
        () => [this.pick(ADJ), this.pick(STARS), this.pick(NOUNS)]])().join('-');
      if (!this.saves.has(id) && !this.trash.includes(id) && !this.backups.some((b) => b.world === id)) return id;
    }
  }
  serverLog() { return { server: this.lines.slice(-150), game: this.gameLines.slice(-150), now: this.seconds }; }

  // ---- checks of what the page sends (want_* in bin/dsp-web, id_problem in bin/dsp-backup)

  badId(id) {
    if (!ID.test(id)) return 'a save\'s id is 1 to 40 characters: lower-case letters, digits, - and _, starting with a letter or digit';
    return RESERVED.includes(id) || id.startsWith('restored-') ? `${id} is a reserved name` : '';
  }
  // LATER: a long action finds out by itself that the name is a reserved one.
  wantId(body, need = true, later = false) {
    if ((body.id === undefined || body.id === null) && !need) return '';
    if (typeof body.id !== 'string' || !ID.test(body.id)) fail(400, 'bad-request', ID_TEXT, { field: 'id' });
    if (!later) this.notReserved(body.id);
    return body.id;
  }
  notReserved(id) { if (this.badId(id)) fail(400, 'bad-request', this.badId(id)); }
  wantText(body, key, need = false) {
    const v = body[key];
    if ((v === undefined || v === null) && !need) return '';
    if (typeof v !== 'string' || !v.trim() || v.length > 80 || v.trimStart().startsWith('-') || !printable(v)) {
      fail(400, 'bad-request', `${key}: 1 to 80 characters on one line, not starting with -`, { field: key });
    }
    return v.trim();
  }
  wantFlag(body, key) {
    if (body[key] !== undefined && typeof body[key] !== 'boolean') fail(400, 'bad-request', `${key}: true or false`, { field: key });
    return !!body[key];
  }
  wantChoice(body, key, choices, otherwise) {
    const v = body[key] === undefined ? otherwise : body[key];
    if (!choices.includes(v)) fail(400, 'bad-request', `${key}: one of ${choices.join(', ')}`, { field: key });
    return v;
  }
  wantSave(id) { return this.saves.get(id) || fail(404, 'not-found', `there is no save ${id}`); }
  wantBackup(body) {
    if (typeof body.backup !== 'string' || !BACKUP.test(body.backup)) fail(400, 'bad-request', 'Not a backup name.', { field: 'backup' });
    return body.backup;
  }
  done(action, target, answer) {
    this.changed();
    this.web(`${CLIENT} ${action} ${target || '-'} -> ok`);
    return answer;
  }

  // ---- saves

  // Asks for ACTION ('switch' to a save, 'restore' of a backup), now or once nobody is on.
  ask(fields, now, force) {
    if (this.request && this.request.journal) fail(409, 'busy', 'a switch is under way');
    const n = this.people.length;
    if (now && n && !force) {
      fail(409, 'players-connected', fields.action === 'switch' ? `${n} player(s) are connected; they are disconnected by a switch now` : `${n} player(s) are connected`,
        { players: n });
    }
    this.request = { ...fields, when: now ? 'now' : 'idle', by: 'web', created: this.seconds };
    if (this.ending) return this.request;         // it waits for the end of that stop (goStop)
    if (now || this.attention) this.play([[0, () => (this.stopped ? this.startAgain() : this.goSwitch())]]);
    else if (this.running) this.whenIdle();       // else loaded() goes on with it
    return this.request;
  }
  // What was asked for "when nobody is on". The five minutes without players are seconds here, and the players say
  // good night first.
  whenIdle() {
    this.drop('people', 'idle');
    let wait = 6;
    for (const p of [...this.people]) { this.after(wait, 'idle', () => this.leave(p)); wait += 5; }
    // Nobody on for five minutes, or not at all since the save was loaded: nothing to wait for, as on a real server.
    const free = !this.people.length && !(this.leftAt && this.seconds - this.leftAt < 300);
    this.after(free ? 1 : wait + IDLE_S, 'idle', () => (this.request ? this.goSwitch() : this.goRestart()));
    const what = !this.request ? 'Settings: the restart' : this.request.to ? `Saves: the switch to ${this.request.to}` : 'Saves: the restore';
    this.after(2, 'idle', () => this.log(`${what} happens once nobody has been connected for 5 minutes`));
  }
  notIdle() {
    if (this.request || this.settings.restart || !this.running) return;
    this.drop('idle', 'run');
    this.comeAndGo();
  }

  notWhileStopping() { if (this.status.state === 'stopping') fail(409, 'busy', 'The server is stopping; wait until it has stopped.'); }
  load(body) {
    this.notWhileStopping();
    const id = this.wantId(body), when = this.wantChoice(body, 'when', ['idle', 'now'], 'idle'), force = this.wantFlag(body, 'force');
    this.wantSave(id);
    return this.done('load', `${id} (${when})`, this.askLoad(id, when === 'now', force));
  }
  askLoad(id, now, force) {
    if (id === this.active) fail(409, 'running', `${id} is running already`);
    const requested = this.ask({ action: 'switch', to: id }, now, force);
    this.switchFailed = null;
    this.log(`Saves: switch to ${id} requested by web, ${now ? 'now' : 'once nobody has been connected for 5 minutes'}`);
    return { requested, signalled: now || !!this.attention };
  }
  cancel() {
    const request = this.request;
    if (!request) return this.done('cancel', '', { cancelled: false });
    if (request.journal) fail(409, 'busy', 'the switch is under way and cannot be canceled now');
    this.request = null;
    this.notIdle();
    // The stop for it has begun already: it goes on, and the save that ran is loaded again (goAgain).
    if (this.status.state === 'switching') this.say('server-starting', this.status.detail);
    this.log(`Saves: canceled the pending ${request.action}${request.to ? ` to ${request.to}` : ''}`);
    return this.done('cancel', '', { cancelled: true, request });
  }
  newSave(body) {
    const id = this.wantId(body, false) || this.galaxyName(), name = this.wantText(body, 'name');
    if (this.saves.has(id)) fail(409, 'exists', `there is a save ${id} already`);
    this.addSave(id, { name: name || id });
    this.log(`Saves: made the new save ${id}`);
    return this.done('new', body.id || '(galaxy name)', { id });
  }
  rename(body) {
    const id = this.wantId(body), name = this.wantText(body, 'name', true);
    this.wantSave(id).name = name;
    this.log(`Saves: ${id} is now called '${name}'`);
    return this.done('rename', id, { id, name });
  }
  remove(body) {
    const id = this.wantId(body);
    if (body.confirm !== id) fail(400, 'bad-request', 'Type the save\'s id to confirm.', { field: 'confirm' });
    if (id === this.active) fail(409, 'running', `${id} is running; load another save first`);
    if (this.request && this.request.to === id) fail(409, 'busy', `a switch to ${id} is pending; cancel it first`);
    this.wantSave(id);
    this.saves.delete(id);
    this.trash.push(id);
    this.log(`Saves: moved the save ${id} to trash/ (removed for good after ${this.settings.get('trash_days')} days); its backups are kept`);
    return this.done('delete', id, { id, trash: `${stamp(this.now)}_${id}` });
  }
  dismiss() {
    const had = !!this.switchFailed;
    this.switchFailed = null;
    return this.done('dismiss', '', { dismissed: had });
  }
  retry() {
    if (!this.attention && !(this.request && this.request.journal)) fail(409, 'refused', 'there is nothing to try again');
    this.log('Saves: trying again');
    if (!this.request) {                         // else its switch is under way, and goes on
      this.play([[1, () => this.boot()]]);
      this.say('server-starting', 'Getting ready to start');
    }
    return this.done('retry', '', { signalled: true });
  }

  // ---- long actions, one at a time (a job in the state)

  start(kind, label, seconds, fn, more = {}) {
    if (this.job && this.job.running) fail(409, 'job-running', 'Another long action is running; wait until it is done.');
    const job = { id: this.jobs += 1, kind, label, started: this.seconds, running: true, cancellable: ['backup', 'verify', 'move'].includes(kind), ...more };
    this.job = job;
    this.changed();
    this.web(`${CLIENT} ${kind} ${label} -> started`);
    this.after(seconds, 'job', () => {
      try { this.endJob({ ok: true, ...fn() }, 0); } catch (err) {
        if (!(err instanceof Refuse)) throw err;
        this.endJob({ ok: false, error: err.code, message: err.message, ...err.extra }, err.code === 'players-connected' ? 4 : 2);
      }
    });
    return [202, { ok: true, job }];
  }
  endJob(result, exit) {
    this.job = { ...this.job, running: false, finished: this.seconds, exit, result };
    this.web(`job ${this.job.kind} ${this.job.label} -> ${exit ? result.error : 'ok'}`);
    this.changed();
  }
  jobNow() {
    const { job } = this;
    if (!job || !job.running || job.kind !== 'move' || !this.moving) return job;
    const { size, count, begun, seconds } = this.moving, part = Math.min(0.99, (this.now - begun) / seconds);
    return { ...job, progress: { done: Math.floor(part * count), count, bytes: Math.floor(part * size), size, waiting: false } };
  }
  jobDismiss({ id }) {
    if (!this.job || this.job.id !== id) fail(404, 'not-found', 'No such job.');
    if (this.job.running) fail(409, 'running', 'The job is still running.');
    this.job = null;
    return this.done('job-dismiss', id, {});
  }
  jobCancel({ id }) {
    const { job } = this;
    if (!job || job.id !== id || !job.running) fail(404, 'not-found', 'No such running job.');
    if (!job.cancellable) fail(409, 'refused', 'Only a backup, a check or a move of old backups can be stopped.');
    this.drop('job');
    this.after(1, 'job', () => {
      if (job.kind === 'backup') this.endJob({ ok: false, error: 'refused', message: 'the backup stopped: canceled' }, 1);
      else if (job.kind === 'move') this.endJob({ ok: true, ...this.moveSome(this.jobNow().progress.done), cancelled: true }, 0);
      else this.endJob({ ok: false, error: 'refused', message: 'The check was stopped.' }, 2);
    });
    return this.done('job-cancel', `${id} (${job.kind})`, {});
  }

  // ---- backups

  backupNow() {
    return this.start('backup', 'now', 4, () => {
      if (!this.settings.get('backups_on')) return { backup: null, skipped: 'backups are off' };
      if (!this.save.size) return { backup: null, skipped: 'there is no save to back up yet' };
      if (this.request && this.request.journal) fail(409, 'busy', 'A switch of saves is under way; try again once it is done.');
      return { backup: this.makeBackup('manual').name, skipped: '' };
    });
  }
  // One backup of the running save as it is on the disk now, then the ones over Backups to keep go.
  makeBackup(reason) {
    const s = this.save, step = this.settings.get('backup_compression'), size = s.size * PACKED[step];
    const b = this.addBackup(this.backups, { reason, at: this.now, tick: s.tick, size, saveSize: s.size, version: s.version, stem: s.file.slice(0, -4), packed: step > 0 });
    if (reason !== 'activity') this.lastTimed = this.now;
    const gone = this.prune(s.id);
    this.log(`Backups: ${b.name} (${human(b.size)}${step ? `, ${Math.round(100 - 100 * PACKED[step])}% smaller` : ''}, ${2 + Math.round(s.size / 25e7)} s)`
      + `${gone ? `; removed ${gone} older` : ''}`);
    this.changed();
    return b;
  }
  // The newest BACKUP_KEEP stay, the newest one before an update, and 3 extra ones after big changes. How many went.
  prune(world) {
    const left = { activity: 3, update: 1, other: this.settings.get('backup_keep') };
    const gone = this.backups.filter((x) => x.world === world && (left[x.reason in left ? x.reason : 'other'] -= 1) < 0);
    this.backups = this.backups.filter((x) => !gone.includes(x));
    return gone.length;
  }
  // "<save>/<name>" or a name alone.
  findBackup(ref) {
    const [name, world] = ref.split('/').reverse();
    return this.backups.find((b) => b.name === name && (!world || b.world === world))
      || fail(409, 'refused', `Backups: no backup named '${name}' in /backups. \`dsp-backup list\` shows them.`);
  }
  verify(body) {
    const ref = this.wantBackup(body);
    return this.start('verify', ref, 3, () => {
      const b = this.findBackup(ref);
      this.log(`Backups: ${b.name} is OK (2 files, 3 s)`);
      return { backup: b.name, world: b.world, legacy: false, files: 2, stem: b.stem, game_version: b.game_version };
    });
  }
  restore(body) {
    const ref = this.wantBackup(body), mode = this.wantChoice(body, 'mode', ['new', 'over']);
    if (mode === 'new') {
      const id = this.wantId(body, false, true), name = this.wantText(body, 'name');
      return this.start('restore', ref, 5, () => this.restoreCopy(ref, id, name));
    }
    this.notWhileStopping();
    const when = this.wantChoice(body, 'when', ['idle', 'now'], 'idle'), force = this.wantFlag(body, 'force');
    return this.start('restore', ref, 3, () => this.restoreOver(ref, when === 'now', force));
  }
  restoreCopy(ref, wanted, name) {
    const b = this.findBackup(ref), from = this.saves.get(b.world);
    const day = stamp(this.now).replace(/[^\d]/g, '');
    const id = wanted || this.freeId(`${b.world.slice(0, 17)}-restored-${day.slice(0, 8)}-${day.slice(8, 12)}`);
    this.notReserved(id);
    if (this.saves.has(id)) fail(409, 'exists', `there is a save ${id} already`);
    this.addSave(id, { name: name || wanted || `${from ? from.name : b.world} (restored ${b.time.slice(0, 16)})`, source: `restored from backup ${b.name} of ${b.world}`,
      size: b.saveSize, tick: b.tick, seed: from ? from.seed : 20304050, stars: from ? from.stars : 64, fog: !!from && from.fog,
      gameName: from ? from.gameName : b.world, version: b.game_version });
    this.saves.get(id).savedAt = b.at;
    this.log(`Saves: restored backup ${b.name} as the new save ${id}`);
    return { id, backup: b.name, from_world: b.world };
  }
  restoreOver(ref, now, force) {
    const b = this.findBackup(ref), { world } = b;
    if (world !== this.active) {
      if (!this.saves.has(world)) fail(404, 'not-found', `the save ${world} of that backup is gone; restore it as a new save`);
      this.putBack(this.saves.get(world), b);
      this.log(`Saves: restored backup ${b.name} over the save ${world} (what it had before is in previous/)`);
      return { id: world, world, backup: b.name, done: true };
    }
    this.ask({ action: 'restore', backup: `${world}/${b.name}` }, now, force);
    this.restoring = b;
    this.log(`Saves: restore of ${b.name} over ${world} requested by web, ${now ? 'now' : 'once nobody has been connected for 5 minutes'}`);
    return { id: world, world, backup: b.name, done: false, signalled: now || !!this.attention };
  }
  putBack(save, b) { Object.assign(save, { size: b.saveSize, tick: b.tick, savedAt: b.at, version: b.game_version, broken: '' }); }
  move() {
    if (this.job && this.job.running) fail(409, 'job-running', 'Another long action is running; wait until it is done.');
    const count = this.old.length, seconds = Math.max(1, count * 4), size = sum(this.old, (b) => b.size);
    this.moving = { count, size, begun: this.now, seconds };
    if (count) this.log(`Backups: moving ${count} older backup${count === 1 ? '' : 's'} (${human(size)}) from /appdata/backups to /backups`);
    return this.start('move', 'now', seconds, () => this.moveSome(count));
  }
  moveSome(count) {
    const items = this.old.splice(0, count), bytes = sum(items, (b) => b.size);
    this.backups = [...this.backups, ...items].sort((a, b) => b.at - a.at);
    this.log(`Backups: moved ${items.length} older backup${items.length === 1 ? '' : 's'} (${human(bytes)})`);
    return { moved: items.length, bytes, left: [], stopped: '', cancelled: false, over: 0, over_later: 0 };
  }

  // ---- imports

  // FILE: a Blob. Only its header is read, here in the browser; nothing of it is kept.
  async upload(query, headers, file) {
    const name = query.get('name') || '';
    if (headers['x-dsp-request'] !== '1' || headers['content-type'] !== 'application/octet-stream') fail(403, 'csrf', 'Refused: not sent by this page.');
    if (!name || name.length > 200 || /[/\\\x00-\x1f\x7f:*?"<>|]/.test(name) || /^[. -]|[ .]$/.test(name) || !printable(name)) {
      fail(400, 'bad-request', 'Not a plain file name.', { field: 'name' });
    }
    if (!/.+\.(?:dsv|server|moddsv|dsv\.[A-Za-z0-9_-]{1,40})$/.test(name)) {
      fail(400, 'bad-request', `${name} is not a file of a save: NAME.dsv, and NAME.server, NAME.moddsv or NAME.dsv.<mod> next to it.`, { field: 'name' });
    }
    if (!file.size) fail(400, 'bad-request', `${name} is empty.`);
    this.needWritable();
    if (this.imports.has(name)) {
      fail(409, 'exists', `${name} is in the import folder already. Import it, or delete it there first.`, { field: 'name' });
    }
    const details = name.endsWith('.dsv') ? await saveDetails(file) : null;
    if (details && !details.magic_ok) fail(415, 'not-a-save', `${name} is not a Dyson Sphere Program save.`, { field: 'name' });
    const mtime = Number(query.get('mtime')) / 1000;
    this.imports.set(name, { size: file.size, mtime: mtime > 1420070400 ? Math.min(mtime, this.now) : this.now, details });
    this.changed();
    this.web(`${CLIENT} upload ${name} (${human(file.size)}, 1 s) -> ok`);
    return { ok: true, name, size: file.size };
  }
  importSave(body) {
    const source = this.wantChoice(body, 'source', ['import', 'save-folder'], 'import'), { name } = body;
    if (typeof name !== 'string' || !name || name.startsWith('-') || name.length > 200) fail(400, 'bad-request', 'Not a save in the import folder.', { field: 'name' });
    const set = this.scan().sets.find((s) => s.name === name && s.source === source)
      || fail(404, 'not-found', `${name} is not in the import folder (anymore).`, { field: 'name' });
    const wanted = this.wantId(body, false, true), display = this.wantText(body, 'display'), anyway = this.wantFlag(body, 'allow_server_mismatch');
    const load = this.wantChoice(body, 'load', ['no', 'idle', 'now'], 'no');
    if (load !== 'no') this.notWhileStopping();
    const force = this.wantFlag(body, 'force');
    return this.start('import', name, 5, () => {
      if (set.status === 'copying') fail(409, 'copying', `${name}.dsv changed in the last minute; it may still be being copied`);
      if (set.status === 'refused') fail(409, 'refused', `${name}.dsv was not imported: ${set.refused.join('; ')}`, { check: set });
      if (set.status === 'needs-confirm' && !anyway) fail(409, 'needs-confirm', `${name}.server may belong to another save; confirm to import it anyway`, { check: set });
      const id = wanted || set.suggested_id, s = set.save;
      this.notReserved(id);
      if (this.saves.has(id)) fail(409, 'exists', `there is a save ${id} already`);
      const title = display || (wanted && wanted !== set.suggested_id ? wanted : s.game_name || name);
      this.addSave(id, { name: title, source: `imported from ${name}.dsv`, size: set.size, tick: s.game_tick, seed: s.galaxy_seed, stars: s.star_count, fog: s.dark_fog,
        resources: s.resource_multiplier, gameName: s.game_name, version: s.saved_with, server: set.files.includes(`${name}.server`), mods: set.mod_files || [] });
      for (const [file] of this.setFiles(name)) this.imports.delete(file);
      this.log(`Saves: imported ${name}.dsv as save ${id} (${human(set.size)}, 4 s)${set.warnings.map((w) => `; note: ${w.text}`).join('')}`);
      const mecha = set.files.includes(`${name}.server`)
        ? { way: 'joins', type: '', text: "The host's mecha came along: join from the PC that hosted this save." }
        : { way: 'command', type: '/playerdata load mecha', text: 'The mecha in this save came along. After joining, type /playerdata load mecha in the chat, before picking anything up: it replaces the bag.' };
      this.log(`Saves: ${id}: ${mecha.text}`);
      const answer = { id, name: title, warnings: set.warnings, mecha };
      if (load === 'no') return answer;
      try { return { ...answer, load: this.askLoad(id, load === 'now', force) }; } catch (err) {
        if (!(err instanceof Refuse)) throw err;
        return { ...answer, load_error: { error: err.code, message: err.message } };       // it is imported all the same
      }
    }, { source, save: wanted });
  }

  // ---- settings, passwords, the PIN

  cpus() {
    // threads_for in bin/dsp-backup: a quarter of the threads, at most 8; at most 16 at compression 3 and 4 at 4.
    const allowed = 16, step = this.settings.get('backup_compression');
    return { allowed, host: 24, quota: false, workers_auto: allowed - 1, backup_threads_auto: Math.max(1, Math.min(allowed / 4, 8, { 3: 16, 4: 4 }[step] || 64)),
      cores: Array.from({ length: allowed / 2 }, (_, i) => [i, i + 12]), isolated: [] };       // 8 of the host's 12 cores
  }
  settingsShow() { return { ...this.settings.show(this.cpus()), multiplayer: this.mp.show(this.settings.restart),
    steam: { signed_in: !!this.steam.name, name: this.steam.name } }; }
  settingsSet({ set = {}, reset = [] }) {
    if (!set || typeof set !== 'object' || Array.isArray(set) || !Array.isArray(reset)) fail(400, 'bad-request', 'set is an object, reset a list');
    for (const line of this.settings.change(set, reset, this.seconds)) this.log(line);
    const what = [...Object.keys(set), ...reset.map((k) => `reset:${k}`)].filter((k) => k.replace('reset:', '') in DEFAULTS).sort();
    return this.done('settings', what.join(','), this.settings.show(this.cpus()));
  }
  multiplayerSet({ set }) {
    if (!set || typeof set !== 'object' || Array.isArray(set) || !Object.keys(set).length || Object.keys(set).some((k) => !MP_KEYS.includes(k))) {
      fail(400, 'bad-request', `set: an object of ${MP_KEYS.join(', ')}`);
    }
    for (const line of this.mp.change(set)) this.log(line);
    return this.done('multiplayer', Object.keys(set).sort().join(','), this.mp.show(this.settings.restart));
  }
  restart(body) {
    const when = this.wantChoice(body, 'when', ['idle', 'now', 'cancel'], 'idle');
    if (when !== 'cancel' && (this.stopped || this.status.state === 'stopping')) fail(409, 'refused', 'The server is stopped; the settings apply when it starts.');
    if (when === 'cancel') {
      const had = !!this.settings.restart;
      this.settings.restart = null;
      if (had) { this.notIdle(); this.log('Settings: canceled the restart'); }
      return this.done('restart', when, { cancelled: had });
    }
    const n = this.people.length;
    if (when === 'now' && n) fail(409, 'players-connected', `${n} player(s) are connected; restart once nobody is on.`, { players: n });
    const requested = this.settings.restart = { when, by: 'web', created: this.seconds };
    this.log(`Settings: restart requested by web, ${when === 'now' ? 'now' : 'once nobody has been connected for 5 minutes'}`);
    if (this.attention) this.play([[0, () => this.boot()]]);       // no game runs: at once, and the save is tried again
    else if (when === 'now') this.play([[0, () => this.goRestart()]]);
    else if (this.running) this.whenIdle();
    return this.done('restart', when, { requested, signalled: when === 'now' || !!this.attention });
  }
  checkPin(pin) {
    this.wrong = this.wrong.filter((t) => this.now - t < 60);
    if (this.wrong.length >= 5) {
      const wait = Math.max(1, Math.ceil(this.wrong[0] + 60 - this.now));
      fail(429, 'too-many', `Too many wrong PINs. Try again in ${wait} s.`, { retry_after: wait });
    }
    if (pin === this.settings.pin) return;
    this.wrong.push(this.now);
    fail(401, 'wrong-pin', 'Wrong PIN.', { left: 5 - this.wrong.length });
  }
  login({ pin }) {
    if (this.settings.pin === null) return { pin_set: false };
    if (typeof pin !== 'string') fail(400, 'bad-request', 'Send the PIN.');
    this.checkPin(pin);
    this.authed = true;
    this.web(`${CLIENT} login -> ok`);
    return {};
  }
  logout() { this.authed = false; return {}; }
  pinSet(body) {
    if (this.settings.pin !== null) {
      if (typeof body.current !== 'string') fail(400, 'bad-request', 'Enter the current PIN.', { field: 'current' });
      this.checkPin(body.current);
    }
    const remove = body.remove === true && !('new' in body);
    if (!remove && (typeof body.new !== 'string' || 'remove' in body)) fail(400, 'bad-request', 'Send a new PIN, or "remove".');
    if (!remove && (body.new.length < 4 || body.new.length > 64 || !printable(body.new))) fail(400, 'bad-request', 'a PIN is 4 to 64 characters');
    this.settings.pin = remove ? null : body.new;
    this.settings.pinFrom = 'webui';
    this.authed = !remove;
    this.changed();
    this.log(`Settings: the WebUI PIN was ${remove ? 'removed' : 'set'}`);
    this.web(`${CLIENT} pin -> ok (${remove ? 'removed' : 'set'})`);
    return { pin: { state: remove ? 'off' : 'set', from: 'webui' } };
  }

  // ---- the game: players, autosaves

  join(name, wait = 14) {
    const p = { name: '', n: this.met += 1, status: 'joining', since: this.seconds, hash: Array.from({ length: 32 }, () => Math.floor(this.random() * 16).toString(16)).join('') };
    this.settle();
    this.people.push(p);
    this.game(`Client connected ID: ${p.hash}`);
    this.after(wait, 'run-people', () => { if (this.people.includes(p)) this.arrive(p, name, this.seconds); });
    this.wake();
  }
  arrive(p, name, since) {
    Object.assign(p, { name, status: 'playing', since });
    this.game(`Client${p.n} - ${name} joined`);
  }
  leave(p) {
    if (!this.people.includes(p)) return;
    this.settle();
    this.people.splice(this.people.indexOf(p), 1);
    this.game(`Client disconnected: ${p.hash}, reason: Player left the game`);
    if (p.name) this.game(`Client${p.n} - ${p.name} left`);
    if (!this.people.length) this.leftAt = this.seconds;
  }
  // Somebody new comes, or somebody goes, every minute or two; one or more stay.
  comeAndGo() {
    this.drop('people');
    if (!this.social) return;
    this.after(this.people.length ? 45 + this.random() * 80 : 12, 'people', () => {
      const away = this.friends.filter((f) => !this.people.some((p) => p.name === f)), here = this.people.filter((p) => p.status === 'playing');
      if (away.length && (here.length < 2 || this.random() < 0.5)) this.join(this.pick(away));
      else if (here.length > 1) this.leave(this.pick(here));
      this.comeAndGo();
    });
  }
  // The ticks up to now: Nebula pauses the game while nobody is connected.
  settle() {
    const r = this.run;
    if (!r) return;
    if (this.people.length) r.tick += (this.now - r.at) * (59.1 + this.random() * 0.9);
    else if (r.from) r.from.at += this.now - r.at;       // a pause does not count in the speed
    r.at = this.now;
  }
  wake() {
    if (!this.run || this.todo.some((x) => x.tag === 'autosave')) return;
    this.run.from = { at: this.now, tick: this.run.tick };
    this.after(this.run.saves.length ? AUTOSAVE_S : 40, 'autosave', () => this.autosave());
  }
  autosave() {
    const r = this.run, s = this.save;
    this.settle();
    if (!this.people.length) return;           // no autosave of a paused game; wake() goes on
    const played = this.now - r.from.at;
    if (r.saves.length && played >= 1) r.speeds.push(Math.round((r.tick - r.from.tick) / played * 10) / 10);
    r.saves.push(this.now);
    r.from = { at: this.now, tick: r.tick };
    this.writeSave(s, '_autosave_0.dsv');
    this.game(`Saving server data to _autosave_tmp.server, Revision:8 PlayerCount:${this.people.length}`);
    this.after(AUTOSAVE_S, 'autosave', () => this.autosave());
    if (this.settings.get('backups_on') && this.every && this.now - (this.lastTimed || 0) >= this.every * 60) {
      this.lastTimed = this.now;
      this.after(4, 'backup', () => this.makeBackup('hourly'));
    }
  }
  writeSave(s, file) {
    const grown = (this.run.tick - s.tick) / 3600;       // minutes played since the last save
    s.size = Math.floor(s.size ? s.size + grown * (4000 + s.size / 40000) : 1.9e6);
    Object.assign(s, { tick: Math.floor(this.run.tick), savedAt: this.now, played: this.seconds, file, server: true, version: this.versions.game });
    if (s.seed === null) Object.assign(s, { seed: this.run.seed, stars: 64 });
    this.changed();
  }

  // ---- stops and starts, minutes made into seconds

  // Save and stop, and what refuses it: act_stop in bin/dsp-web, why_not in bin/dsp-stop.
  saveStop() {
    if (this.job && this.job.running && ['import', 'restore'].includes(this.job.kind)) {
      fail(409, 'job-running', 'An import or a restore is running; wait until it is done.');
    }
    if (this.ending || this.stopped) return this.done('stop', '', { already: true });
    const { state, detail } = this.status, { request } = this;
    if (state === 'needs-attention') fail(409, 'refused', 'No save is running, so there is nothing to save.');
    if (state === 'switching') fail(409, 'busy', 'A switch is under way; wait until the save has loaded.');
    if (state === 'server-starting' && /^(Saving|Closing)/.test(detail)) fail(409, 'busy', 'The server is restarting; try again once it runs.');
    if (!this.running) fail(409, 'refused', 'The server has not loaded a save yet, so there is nothing to save.');
    if (request && (request.journal || request.when === 'now')) fail(409, 'busy', 'A switch is under way; wait until the save has loaded.');
    if (this.settings.restart && this.settings.restart.when === 'now') fail(409, 'busy', 'The server is restarting; try again once it runs.');
    this.stopAsked = true;
    this.after(1, 'stop', () => this.goStop());
    this.log('Stop: Save and stop requested by web');
    return this.done('stop', '', { already: false });
  }
  startServer() {
    if (this.status.state === 'stopping') fail(409, 'busy', 'The server is still stopping; wait until it has stopped.');
    const already = !this.stopped;
    if (!already) this.startAgain();
    return this.done('start', '', { already });
  }
  stopDismiss() { this.stopNote = null; return this.done('stop-dismiss', '', {}); }
  stopTimeSet() { return this.done('stop-time-set', '', {}); }
  goStop() {
    this.stopAsked = false;
    this.play([...this.stopping('stopping', 'stop'), [2, () => {
      const { file, savedAt, size } = this.save, save = file.slice(0, -4), at = Math.floor(savedAt);
      this.ended = { ok: true, save, at, size, next: { save, at } };
      this.say('stopped', 'Saved and stopped');
      this.log('Stop: Saved and stopped. The container and the WebUI stay up: press Start server there, or stop the container now or later.');
      if (this.request && this.request.when === 'now') this.startAgain();     // asked for just before the stop began
    }]]);
  }
  // Start server, or a save loaded now, after Save and stop. What waited for nobody to be on is carried out too.
  startAgain() {
    this.stopNote = null;              // that stop had saved
    this.status = null;
    this.log('Starting the server again');
    this.say('server-starting', 'Getting ready to start');
    this.play([[1, () => (this.request ? this.goSwitch(true) : this.goAgain())]]);
  }

  // Another Steam account, and back (bin/dsp-steam). Nobody signs in to anything here: the other account is a made-up name too.
  steamSwitch(body) {
    if (this.steam.old && !this.steam.name) return this.done('steam-switch', '', { already: true });
    if (!this.steam.name) fail(409, 'refused', 'No Steam account is signed in yet. The sign-in page opens by itself.');
    return this.steamAsk('steam-switch', body, 'another account', () => {
      const s = this.steam;
      s.old = s.old || s.name;
      s.name = '';
      this.log('Steam account: the sign-in is set aside. Sign in with another account, or keep the old one');
      this.say('waiting-for-sign-in', 'The demo has no Steam window. It goes on by itself in a moment.');
      this.play([[20, () => {
        this.log('Steam is signed in. Saving the session, about a minute.');
        this.say('saving');
        this.play([[4, () => { s.name = 'NotTheFlood'; this.changed(); (this.afterSignIn || (() => this.boot()))(); }]]);
      }]]);
    });
  }
  steamKeepOld(body) {
    if (!this.steam.old) fail(409, 'refused', 'There is no old account to go back to.');
    return this.steamAsk('steam-keep-old', body, 'the old account', () => {
      Object.assign(this.steam, { name: this.steam.old, old: null });
      this.log('Steam account: the old account is back');
      (this.afterSignIn || (() => this.boot()))();
    });
  }
  steamAsk(action, body, what, then) {
    const n = this.people.length;
    if (this.job && this.job.running && ['import', 'restore'].includes(this.job.kind)) fail(409, 'job-running', 'An import or a restore is running; wait until it is done.');
    if (n && body.force !== true) fail(409, 'players-connected', `${n} player(s) are connected and would be disconnected.`, { players: n });
    this.steam.asked = true;
    this.log(`Steam account: ${what} was asked for by web`);
    this.play([...(this.run ? this.stopping('server-starting', 'Steam account changes') : []), [1, () => { this.steam.asked = false; then(); }]]);
    return this.done(action, '', { already: false });
  }

  // The steps of a stop: before a start (a switch, a restart), or for Save and stop. STATE: what the page shows it as; WHY: "before the ...".
  stopping(state, why, more = '') {
    const s = this.save, playing = !!this.run;
    this.drop('people', 'run-people', 'autosave', 'idle', 'backup');
    this.status = null;
    this.say(state, playing ? `Saving before the ${why}` : 'Stopping the load');
    return [[0, () => {
      if (playing) this.log(`Saves: saving ${s.id} before the ${why}${more}...`);
      this.log(`Stop requested: asking the ${state === 'stopping' ? 'game to save' : `server to ${playing ? 'save and exit' : 'exit'}`}`);
    }], [3, () => {
      if (playing) {
        this.settle();
        this.writeSave(s, '_lastexit_.dsv');
        this.log('Shutdown save is complete');
      }
      this.run = null;
      this.people = [];
      this.leftAt = 0;
      this.log('Closing the game...');
      this.say(state, 'Closing the game');
    }], [2, () => { this.log('Closing Steam...'); this.say(state, 'Closing Steam'); }]];
  }
  goRestart() {
    if (this.ending) return;           // Save and stop wins
    this.play([...this.stopping('server-starting', 'restart'), [2, () => { this.log('Restarting the server for the new settings'); this.goAgain(); }]]);
  }
  // STOPPED: after Save and stop, so nothing runs anymore.
  goSwitch(stopped = false) {
    const req = this.request;
    if (!req || this.ending) return;   // canceled just before, or Save and stop wins
    const { to } = req, waiting = !!this.attention, copy = req.action === 'restore';
    // Without a game that runs (it needs attention) there is nothing to save and close first.
    const stop = waiting || req.back || stopped ? [] : this.stopping('switching', copy ? 'restore' : 'switch', to ? ` to ${to}` : '');
    const text = copy ? 'Restoring the backup' : `Switching saves to ${to}`;
    if (!stop.length) this.say('switching', text);
    this.play([...stop, [2, () => {
      if (this.request !== req) { this.say('server-starting', 'Getting ready to start'); return; }
      if (!stopped) this.log('Restarting the server to switch saves');
      this.say('switching', text);
      if (!copy) req.journal = { from: this.active, set: this.save && this.save.size ? this.save.file.slice(0, -4) : '', files: ['.dsv', '.server'], step: 'picked', kept: [], keep_previous: false, aside: '' };
      this.changed();
    }], [3, () => this.goAgain()]]);
  }
  // The start after a stop. As `world apply` in bin/dsp-backup it looks only now at what is asked for: a request that
  // was canceled during the stop is gone, a newer one counts.
  goAgain() {
    const req = this.request;
    if (req && req.action === 'restore') this.applyRestore();
    else if (req) this.applySwitch(req);
    else if (this.attention) {
      this.settings.restart = null;
      this.needsAttention(this.save, this.attention.error);
      return;
    }
    this.boot();
  }
  applyRestore() {
    const b = this.restoring, s = this.save;
    this.request = null;
    this.attention = null;
    if (s.size && !s.broken && this.settings.get('backups_on')) this.makeBackup('restore');
    this.putBack(s, b);
    s.file = `restored-${b.time.slice(0, 10)}.dsv`;
    this.log(`Backups: restored ${b.name} as ${s.file.slice(0, -4)} (saved with game ${b.game_version})`);
    this.changed();
  }
  applySwitch(req) {
    const from = this.active, s = this.save, to = this.saves.get(req.to);
    if (!to) {                         // refuse_switch in bin/dsp-backup
      const error = `there is no save ${req.to}`;
      this.request = null;
      this.switchFailed = { world: req.to, back_to: from, error, at: this.seconds };
      this.log(`Saves: ERROR: did not switch to ${req.to}: ${error}. ${from} keeps running.`);
      this.changed();
      return;
    }
    this.log(`Saves: switching from ${from} to ${req.to}${s.size ? ` (filing ${s.file.slice(0, -4)} as ${from}.dsv)` : ''}`);
    s.file = `${from}.dsv`;
    this.active = req.to;
    this.activeSince = this.seconds;
    this.previous = from;
    this.request = null;
    this.attention = null;
    this.pending = { world: req.to, from, back: !!req.back, since: this.seconds };
    this.switchFailed = req.back ? { world: req.failed_world, back_to: req.to, error: req.error, at: this.seconds } : null;
    this.log(`Saves: ${req.to} is the running save now${to.size ? '' : ' (a new game: it has no save yet)'}`);
    this.changed();
  }
  // From "Getting ready to start" to "Server is running". A changed list of mods is fetched first, on the setup page.
  boot() {
    const s = this.save, mods = this.settings.get('mods'), { game, nebula } = this.versions;
    const facts = [s.file === `${s.id}.dsv` ? '' : s.file.slice(0, -4), human(s.size)].filter(Boolean).join(', ');
    const detail = s.size ? `Loading the save ${s.id} (${human(s.size)})` : `Creating the new game ${s.id}`;
    const fetching = [...mods].sort().join() !== [...this.settings.installed].sort().join();
    this.say('server-starting', 'Getting ready to start');
    this.play([
      ...(fetching ? [[1, () => { this.say('mods'); this.log(`Mods: building the profile: nebula-NebulaMultiplayerMod ${mods.join(' ')}`.trim()); }],
        [4, () => { this.settings.installed = [...mods]; this.say('server-starting', 'Getting ready to start'); }]] : []),
      [2, () => {
        this.log(`Versions: game ${game}, Nebula ${nebula} (made for game ${game}: a matching pair; this image was tested with the same pair)`);
        for (const line of this.workers()) this.log(line);
        this.log('Starting Steam (-silent)');
        this.log(`Waiting for Steam (${this.settings.get('steam_offline') ? 'offline' : 'online'} mode)`);
        this.say('server-starting', 'Starting Steam');
      }],
      [4, () => {
        this.settings.begin();
        this.mp.begin();
        this.changed();
        this.log(s.size ? `Saves: loading ${s.id} (${facts})...` : `Saves: creating the new game ${s.id}...`);
        this.log(`wine DSPGAME.exe -batchmode -nographics -nebula-server -logFile Z:\\data\\logs\\player.log ${s.size ? `-load ${s.file.slice(0, -4)}` : '-newgame-cfg'}`);
        this.say('server-loading', detail);
        this.gameStarts(s);
      }],
      [5 + Math.min(6, s.size / 3e8), () => (s.broken ? this.loadFailed(s) : this.loaded(s, 5 + Math.min(6, s.size / 3e8)))],
    ]);
  }
  // The log's lines on the CPU cores, in the words of bin/server.sh and workers_pick and workers_describe in bin/lib.sh.
  workers() {
    const { allowed, host, cores } = this.cpus(), out = [];
    let w = this.settings.get('workers'), cpus = allowed;
    if (w.startsWith('cpus:')) {
      const list = cpuList(w.slice(5)), mine = list.filter((c) => cores.flat().includes(c));
      if (mine.length) {
        out.push(`CPU cores: the game and Steam run on the ${mine.length} CPU thread${mine.length === 1 ? '' : 's'} chosen in the settings (${mine})`);
        if (mine.length < list.length) out.push(`WARNING: CPU cores: this container may not use all of the chosen ones (${w.slice(5)}): its CPU pinning leaves some out, or this CPU does not have them`);
        cpus = mine.length;
      } else {
        out.push(`WARNING: CPU cores: this container may use none of the chosen CPU threads (${w.slice(5)}), so Auto applies. Choose again: Settings > Game > CPU cores (without the WebUI: WORKERS)`);
        w = 'auto';
      }
    }
    const n = /^\d+$/.test(w) ? Math.min(Number(w), host - 1) : cpus > 2 ? cpus - 1 : cpus;
    const what = w === 'game' ? 'left to the game' : n === 0 ? `the game's automatic count (host cpus minus 1 = ${host - 1})`
      : n === 1 ? 'no worker threads (main thread only)' : `${n} worker threads`;
    return [...out, `Workers: ${what} (worker threads: ${w}; this container may use ${allowed} of ${host} host cpus)`];
  }
  gameStarts(s) {
    this.gameLines = [];
    this.game('Running under Unity v2022.3.62.1451004', 'BepInEx');
    this.game('7 plugins to load', 'BepInEx');
    this.game(`Loading [NebulaMultiplayerMod ${this.versions.nebula}]`, 'BepInEx');
    this.game('>> Initializing dedicated server');
    this.game(`Loading game version ${this.versions.game}`);
    this.game(s.size ? `Loading save ${s.file.slice(0, -4)}` : 'Starting dedicated server, create new game from parameters:');
    this.game('Listening server on port 8469');
  }
  loaded(s, seconds) {
    this.game('>> AutoPauseEnabled: ' + (this.mp.values.auto_pause ? 'True' : 'False'));
    this.game('==== Game load completed ====');
    this.log(`Saves: ${s.id} is loaded (${Math.round(seconds)} s); players can join`);
    this.pending = null;
    this.attention = null;
    if (this.steam.old) this.log('Steam account: the server runs with the new account; the old sign-in is deleted');
    this.steam.old = this.afterSignIn = null;
    s.played = this.seconds;
    this.run = { since: this.seconds, tick: s.tick, at: this.now, from: null, saves: [], speeds: [], seed: s.seed === null ? Math.floor(this.random() * 1e8) : s.seed };
    if (s.seed === null) Object.assign(s, { seed: this.run.seed, stars: 64 });
    this.lastTimed = null;
    this.say('server-running');
    this.changed();
    const last = this.backups.find((b) => b.world === s.id);
    if (s.size && this.settings.get('backups_on') && (!last || last.tick !== s.tick)) this.after(6, 'backup', () => this.makeBackup('start'));
    else this.lastTimed = this.now;
    if (this.request || this.settings.restart) this.whenIdle();
    else this.comeAndGo();
  }
  // As `world failed` in bin/dsp-backup: back to the save before, or it waits for somebody to pick another one.
  loadFailed(s) {
    const why = `${s.id} did not load: the game ended before it had loaded (exit 1)`, { pending } = this, at = this.seconds;
    this.log('Game process ended (exit 1)');
    if (pending && pending.world === s.id && pending.from && !pending.back && this.saves.has(pending.from)) {
      this.pending = null;
      this.switchFailed = { world: s.id, back_to: pending.from, error: why, at };
      this.request = { action: 'switch', to: pending.from, when: 'now', by: 'switch-back', back: true, failed_world: s.id, error: why, created: at };
      this.log(`Saves: ERROR: ${s.id} did not load (the game ended before it had loaded (exit 1)). Switching back to ${pending.from}.`);
      this.goSwitch();
    } else this.needsAttention(s, why);
    this.changed();
  }
  needsAttention(s, error) {
    this.pending = null;
    this.attention = { world: s.id, error, at: this.seconds };
    this.log(`Saves: ERROR: ${error}. Pick another save (WebUI, or \`dsp-backup world load <id>\` in the console).`);
    this.log('Saves: waiting. Load another save (WebUI, or `dsp-backup world load <id> --now` in the console), or stop the container.');
    this.say('needs-attention', `The save ${s.id} did not load (exit 1). Pick another save.`);
    if (this.request) this.after(IDLE_S, 'run', () => this.goSwitch());      // one asked for "when nobody is on" meanwhile
  }

  // First start: the visitor does not want to wait for the demo to go on by itself.
  goOn() {
    const next = this.todo.find((x) => x.tag === 'run');
    if (this.status.state === 'waiting-for-sign-in' && next) next.at = this.now;
  }

  // ---- Download logs: made here, in the browser

  async bundle() {
    this.needWritable();
    const at = new Date(this.now * 1000).toISOString().replace(/\.\d+/, '').replace(/[-:]/g, '').replace('T', '-');
    const top = `dsp-nebula-logs-demo-${at}`, v = this.versions, show = this.settings.show(this.cpus());
    const files = {
      'README.txt': 'Made by the demo: a pretend server in a browser. Nothing in here is real.\nA real server puts its logs, versions and settings in this file, '
        + 'without passwords and the PIN.\n',
      'summary.txt': `state: ${this.status.state}\nrunning save: ${this.active}\nplayers: ${this.people.length}\n`,
      'versions.txt': `image: dsp-nebula ${v.image}\nnebula: ${v.nebula}\ngame: ${v.game}\n`,
      'settings.json': `${JSON.stringify({ values: show.values, pin: { state: show.pin.state } }, null, 2)}\n`,
      'server.log': `${this.lines.join('\n')}\n`,
      'LogOutput.log': `${this.gameLines.join('\n')}\n`,
    };
    const bytes = await tarGz(top, files, this.seconds);
    if (!bytes) fail(500, 'io', 'This browser cannot make the file. A real server makes it itself.');
    this.web(`logs downloaded by ${CLIENT} (${human(bytes.length)})`);
    return { status: 200, headers: { 'Content-Type': 'application/gzip', 'Content-Disposition': `attachment; filename="${top}.tar.gz"` }, bytes };
  }
}
