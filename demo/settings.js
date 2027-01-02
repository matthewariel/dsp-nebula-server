// The demo's settings: the names, limits, checks and error texts of bin/dsp-backup (SETTINGS_*, setting_check,
// Multiplayer), so the page refuses the same things for the same reasons. tests/test_demo.py compares both.
import { Refuse } from './refuse.js';
import { cpuText } from '../views.js';

export const DEFAULTS = { backups_on: true, backup_keep: 12, backup_every: 60, backup_compression: 2, backup_threads: 'auto',
  backup_activity: true, mods: [], auto_update: true, update_check_hours: 6, nebula_version: '', workers: 'auto',
  steam_offline: true, stop_wait: 90, world_load_timeout_min: 30, trash_days: 14, steam_wait: 180, steam_close_windows: false, extra_args: '',
  update_notices: true, join_port: 8469 };
export const ENV = { backups_on: 'BACKUP_KEEP', backup_keep: 'BACKUP_KEEP', backup_every: 'BACKUP_EVERY',
  backup_compression: 'BACKUP_COMPRESSION', backup_threads: 'BACKUP_THREADS', backup_activity: 'BACKUP_ACTIVITY', mods: 'MODS',
  auto_update: 'AUTO_UPDATE', update_check_hours: 'UPDATE_CHECK_HOURS', nebula_version: 'NEBULA_VERSION', workers: 'WORKERS',
  steam_offline: 'STEAM_OFFLINE', stop_wait: 'STOP_WAIT', world_load_timeout_min: 'WORLD_LOAD_TIMEOUT_MIN',
  trash_days: 'TRASH_DAYS', steam_wait: 'STEAM_WAIT', steam_close_windows: 'STEAM_CLOSE_WINDOWS',
  extra_args: 'EXTRA_ARGS', update_notices: 'UPDATE_NOTICES' };
export const RANGE = { backup_keep: [1, 1000], backup_every: [0, 100000], backup_compression: [0, 4],
  update_check_hours: [0, 720], stop_wait: [5, 3600], world_load_timeout_min: [0, 1440], trash_days: [0, 100000],
  steam_wait: [10, 3600], join_port: [1, 65535] };
const BOOL = ['backups_on', 'auto_update', 'steam_offline', 'steam_close_windows', 'backup_activity', 'update_notices'];
const FRACTION = ['update_check_hours'];
export const RESTART = ['nebula_version', 'workers', 'steam_offline', 'steam_close_windows', 'extra_args'];
const MOD = /^[A-Za-z0-9_.]+-[A-Za-z0-9_.]+(-\d[A-Za-z0-9_.]*)?$/;
const MODS_MAX = 30, THREADS_MAX = 64, ARGS_MAX = 1000;
// As Python's str.isprintable: no control characters, no space but the plain one.
export const printable = (s) => !/\p{C}|(?! )\p{Z}/u.test(s);

// The variables of the demo's template (as an install that began with 1.0 has them): the value each one gives.
export const TEMPLATE = { BACKUP_KEEP: '12', BACKUP_EVERY: '60', AUTO_UPDATE: 'on', WORKERS: 'auto', STEAM_OFFLINE: '1' };
const TEMPLATE_VALUE = { backups_on: true, backup_keep: 12, backup_every: 60, auto_update: true, workers: 'auto', steam_offline: true };

// cpu_list in bin/dsp-backup: the CPU threads of "0-3,8", or null when it is not such a list.
export function cpuList(text) {
  const out = new Set();
  for (const part of text.split(',')) {
    const m = /^\s*(\d{1,4})\s*(?:-\s*(\d{1,4})\s*)?$/.exec(part);
    if (!m || Number(m[2] || m[1]) < Number(m[1])) return null;
    for (let n = Number(m[1]); n <= Number(m[2] || m[1]); n += 1) out.add(n);
  }
  return [...out];
}

// A value as the page sends it: [true, clean value] or [false, why].
export function check(key, value) {
  if (BOOL.includes(key)) return typeof value === 'boolean' ? [true, value] : [false, 'on or off'];
  if (key in RANGE) {
    const [lo, hi] = RANGE[key], fraction = FRACTION.includes(key);
    const number = typeof value === 'number' && Number.isFinite(value) && (fraction || Number.isInteger(value));
    return number && value >= lo && value <= hi ? [true, value]
      : [false, `${fraction ? 'a number' : 'a whole number'} from ${lo} to ${hi}`];
  }
  const word = (typeof value === 'string' || Number.isInteger(value)) ? String(value).trim().toLowerCase() : null;
  if (key === 'nebula_version') {
    const v = typeof value === 'string' ? value.trim() : null;
    if (v !== null && ['', 'latest'].includes(v.toLowerCase())) return [true, ''];
    return v !== null && /^\d+\.\d+\.\d+$/.test(v) ? [true, v] : [false, 'empty for the newest, or a version such as 0.9.27'];
  }
  if (key === 'workers') {
    if (word === 'auto' || word === 'game') return [true, word];
    if (word !== null && /^\d{1,3}$/.test(word)) return [true, String(Number(word))];
    const list = word !== null && word.startsWith('cpus:') ? cpuList(word.slice(5)) : null;
    return list ? [true, `cpus:${cpuText(list)}`] : [false, 'auto, or at least one CPU thread, as cpus:0-3,8-11'];
  }
  if (key === 'backup_threads') {
    if (word === 'auto') return [true, word];
    return word !== null && /^\d{1,3}$/.test(word) && Number(word) >= 1 && Number(word) <= THREADS_MAX ? [true, String(Number(word))]
      : [false, `auto or a whole number from 1 to ${THREADS_MAX}`];
  }
  if (key === 'extra_args') {
    return typeof value === 'string' && value.length <= ARGS_MAX && printable(value)
      ? [true, value.split(/\s+/).filter(Boolean).join(' ')] : [false, `up to ${ARGS_MAX} characters on one line`];
  }
  if (key === 'mods') {
    const text = Array.isArray(value) && value.every((x) => typeof x === 'string') ? value.join(' ') : value;
    const items = typeof text === 'string' ? text.split(/[\s,]+/).filter(Boolean) : null;
    return items && items.length <= MODS_MAX && items.every((x) => MOD.test(x)) ? [true, [...new Set(items)]]
      : [false, `one Thunderstore package per line, as Author-Name or Author-Name-1.2.3 (at most ${MODS_MAX})`];
  }
  return [false, 'not a setting'];
}

// A value for a log line.
export function text(key, value) {
  if (BOOL.includes(key)) return value ? 'on' : 'off';
  if (key === 'mods') return value.join(' ') || 'none';
  if (key === 'nebula_version') return value || 'newest';
  if (key === 'extra_args') return value || 'none';
  return String(value);
}

export class Settings {
  constructor(now) {
    this.stored = {};          // key: { value, from, at }
    for (const [k, value] of Object.entries(TEMPLATE_VALUE)) this.stored[k] = { value, from: 'template', at: now };
    this.pin = null;           // typed into the page; stays in this object
    this.pinFrom = null;
    this.installed = [];       // the extra mods the running server has
    this.started = this.restartValues();
    this.restart = null;       // a restart asked for: { when, by, created }
  }
  get(key) {
    if (key in this.stored) return this.stored[key].value;
    return key in TEMPLATE_VALUE ? TEMPLATE_VALUE[key] : DEFAULTS[key];
  }
  from(key) { return key in this.stored ? this.stored[key].from : key in TEMPLATE_VALUE ? 'template' : 'default'; }
  restartValues() { return Object.fromEntries(RESTART.map((k) => [k, this.get(k)])); }
  // The server starts: it reads everything anew.
  begin() {
    this.started = this.restartValues();
    this.installed = [...this.get('mods')];
    this.restart = null;
  }

  show(cpus) {
    const values = {}, origin = {}, env = {};
    for (const k of Object.keys(DEFAULTS)) {
      const has = k in this.stored, valid = k in TEMPLATE_VALUE;
      values[k] = this.get(k);
      origin[k] = { from: this.from(k), stored: has, ...(has ? { at: this.stored[k].at } : {}) };
      env[k] = { var: ENV[k] || '', raw: TEMPLATE[ENV[k]] || '', valid, value: valid ? TEMPLATE_VALUE[k] : null,
        differs: has && valid && TEMPLATE_VALUE[k] !== values[k] };
    }
    return { values, origin, env, fixed: {}, defaults: { ...DEFAULTS }, ranges: { ...RANGE }, cpus,
      pin: { state: this.pin === null ? 'off' : 'set', from: this.pinFrom }, mods_installed: [...this.installed],
      restart_needed: [...this.installed].sort().join() !== [...values.mods].sort().join(), restart_keys: [...RESTART],
      pending_restart: RESTART.filter((k) => this.started[k] !== values[k]), restart: this.restart };
  }

  // { set: { key: value }, reset: [key] }: all or nothing. Returns the lines for the log.
  change(set, reset, now) {
    const clean = {};
    for (const [k, v] of Object.entries(set)) {
      if (!(k in DEFAULTS)) throw new Refuse(400, 'bad-request', `${k} is not a setting`);
      const [ok, got] = check(k, v);
      if (!ok) throw new Refuse(400, 'bad-request', `${k}: ${got}`, { key: k });
      clean[k] = got;
    }
    for (const k of reset) {
      if (!(k in DEFAULTS) || k in clean) throw new Refuse(400, 'bad-request', `cannot reset ${k}`);
    }
    for (const [k, value] of Object.entries(clean)) this.stored[k] = { value, from: 'webui', at: now };
    for (const k of reset) delete this.stored[k];
    const lines = [];
    if (Object.keys(clean).length) lines.push(`Settings: ${Object.entries(clean).map(([k, v]) => `${k} = ${text(k, v)}`).join(', ')}`);
    if (reset.length) lines.push(`Settings: back to the template's value (or the default): ${reset.join(', ')}`);
    return lines;
  }
}

// Nebula's own settings (nebula.cfg). A password is kept only as "set"; what was typed is dropped at once.
export const MP_KEYS = ['join_password', 'commands_on', 'commands_password', 'auto_pause', 'invincible'];
const MP_PASSWORDS = ['join_password', 'commands_password'];
export class Multiplayer {
  constructor() {
    this.values = { commands_on: false, auto_pause: true, invincible: false };
    this.passwords = { join_password: false, commands_password: false };
    this.file = true;          // false before the game has started once
    this.changed = false;
  }
  begin() { this.file = true; this.changed = false; }
  show(restart) {
    return { values: { ...this.values }, passwords: { ...this.passwords }, fixed: {}, commands_need_password: false,
      file: this.file, pending: this.changed, restart_needed: this.changed, restart };
  }
  change(set) {
    for (const [k, v] of Object.entries(set)) {
      if (MP_PASSWORDS.includes(k)) {
        if (typeof v !== 'string' || v.length > 64 || !printable(v) || v !== v.trim()) {
          throw new Refuse(400, 'bad-request', 'A password is up to 64 characters on one line, with no spaces at either end.', { field: k });
        }
      } else if (typeof v !== 'boolean') throw new Refuse(400, 'bad-request', `${k}: true or false`, { field: k });
    }
    const after = (k) => (k in set ? !!set[k] : k in this.passwords ? this.passwords[k] : this.values[k]);
    if (after('commands_on') && !after('commands_password')) {
      throw new Refuse(400, 'bad-request', 'Set a password for player commands, or leave them off.', { field: 'commands_password' });
    }
    // A typed password always counts as a change: what it was before is not kept here.
    const now = Object.entries(set).filter(([k, v]) => (k in this.passwords ? v !== '' || this.passwords[k] : this.values[k] !== v));
    for (const [k, v] of now) if (k in this.passwords) this.passwords[k] = v !== ''; else this.values[k] = v;
    if (!now.length) return [];
    this.changed = true;
    return [`Multiplayer: ${now.map(([k, v]) => (k in this.passwords ? `${k} ${v ? 'set' : 'removed'}` : `${k} ${v ? 'on' : 'off'}`)).join(', ')}`
      + ` (applies at the ${this.file ? 'next' : 'first'} start)`];
  }
}
