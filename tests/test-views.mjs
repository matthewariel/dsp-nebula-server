// Offline checks of the WebUI's view module (web/views.js): which view a state gets, how often the page asks, the
// banners, the Server tab, world cards and what may be done with them, the load dialog, the import rows, the backups
// filter, the Settings tab (where each value comes from, "template says"), jobs, error texts and the formatters.
// Needs node, and python3 for one check (the save header is read as bin/dsp-backup reads it).
// Usage: node tests/test-views.mjs
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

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

// --- feedback: the links, and what the address of a new issue says
{
  const private_ = { active: 'secret-save', request: null };
  const full = S('server-running', { unraid: true, world: private_, host: 'tower', players: { names: ['Keyes'] },
    versions: { image: '1.2.1', game: '0.10.35.29659', nebula: '0.9.27' } });
  const ids = (v) => v.items.map((x) => x.id).join(' ');
  const link = (v, id) => v.items.find((x) => x.id === id).href;
  const asked = (v, id) => Object.fromEntries(new URL(link(v, id)).searchParams);
  const on = V.feedbackView(full);
  eq('feedback: on Unraid, the forum too', 'bug idea forum logs', ids(on));
  eq('feedback: elsewhere GitHub only', 'bug idea logs', ids(V.feedbackView({ ...full, unraid: false })));
  eq('feedback: a bug says this and nothing else', { template: 'bug.yml', image: '1.2.1', game: '0.10.35.29659', nebula: '0.9.27', system: 'Unraid' }, asked(on, 'bug'));
  eq('feedback: an idea says the image only', { template: 'idea.yml', image: '1.2.1' }, asked(on, 'idea'));
  eq('feedback: other Docker', 'Docker', asked(V.feedbackView({ ...full, unraid: false }), 'bug').system);
  eq('feedback: the demo says so', 'Demo', asked(V.feedbackView(full, { demo: true }), 'bug').system);
  eq('feedback: a version with anything else in it is left out', { template: 'bug.yml', nebula: '0.9.27', system: 'Unraid' },
    asked(V.feedbackView({ ...full, versions: { image: 'mine&body=x', game: '/home/me 1', nebula: '0.9.27' } }), 'bug'));
  // The setup page of a container without the WebUI: no game yet, and no logs to download.
  const setup = V.feedbackView(S('failed', { webui: 'setup-only', unraid: true, versions: { image: '1.2.1' } }));
  eq('feedback: setup-only', ['bug idea forum', true], [ids(setup), setup.foot.includes('data/logs/server.log')]);
  eq('feedback: setup in the WebUI has the logs', 'bug idea logs', ids(V.feedbackView(S('game-download'))));
  eq('feedback: no answer, no download', 'bug idea forum', ids(V.feedbackView(full, { lost: true })));
  eq('feedback: before the first answer', ['bug idea', { template: 'bug.yml' }], [ids(V.feedbackView(null)), asked(V.feedbackView(null), 'bug')]);
  const pin = V.feedbackView({ ...full, auth: auth({ pin_set: true, writable: false, why_readonly: 'pin' }) }).items.at(-1);
  eq('feedback: the logs need the PIN', [true, V.READONLY.pin], [pin.off, pin.text]);
  // GitHub fills a field in by its id; a wrong one is ignored without a word.
  for (const id of ['bug', 'idea']) {
    const { template, ...fields } = asked(on, id);
    const form = readFileSync(new URL(`../.github/ISSUE_TEMPLATE/${template}`, import.meta.url), 'utf8');
    for (const f of Object.keys(fields)) eq(`feedback: ${template} has a text field ${f}`, true, new RegExp(`- type: input\\n    id: ${f}\\n`).test(form));
  }
}

// --- polling
eq('poll: hidden stops', null, V.pollDelay(S('server-running'), true));
eq('poll: running and idle is slow', 10000, V.pollDelay(S('server-running'), false));
eq('poll: needs attention is slow', 10000, V.pollDelay(S('needs-attention'), false));
eq('poll: setup is fast', 2000, V.pollDelay(S('game-download'), false));
eq('poll: loading is fast', 2000, V.pollDelay(S('server-loading'), false));
eq('poll: a job is fast', 2000, V.pollDelay(S('server-running', { job: { id: 1, running: true } }), false));
eq('poll: a finished job is slow', 10000, V.pollDelay(S('server-running', { job: { id: 1, running: false } }), false));
eq('poll: a switch now is fast', 2000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', when: 'now' } } }), false));
eq('poll: a switch that waits is fast: the page says how far it is', 2000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', when: 'idle' } } }), false));
eq('poll: a switch under way is fast', 2000, V.pollDelay(S('server-running', { world: { active: 'a', request: { to: 'b', journal: { step: 'picked' } } } }), false));
eq('poll: another Steam account is on its way: fast', 2000, V.pollDelay(S('server-running', { steam: { another: true, old: false, asked: true } }), false));
eq('poll: no answer yet', 3000, V.pollDelay(null, false));

// --- banners
const ids = (b) => b.map((x) => x.id);
eq('banners: none when all is well', [], V.banners(S('server-running')));
const na = V.banners(S('needs-attention', { world: { active: 'b', needs_attention: { world: 'b', error: 'b did not load: x' } } }));
eq('banners: needs attention first, red, try again and worlds', ['needs-attention', 'bad', ['retry', 'worlds']], [na[0].id, na[0].tone, na[0].actions.map((a) => a.id)]);
// ---- another Steam account
const acc = (another, old, asked = false) => ({ steam: { another, old, asked } });
const wayIds = (s) => (V.steamWays(s) || { buttons: [] }).buttons.map((b) => b.id);
eq('steam: no buttons before anybody has signed in', null, V.steamWays(S('waiting-for-sign-in', acc(false, false))));
eq('steam: the wrong account during the download', ['switch'], wayIds(S('game-download', acc(true, false))));
eq('steam: the sign-in page with an old account', ['keep-old'], wayIds(S('waiting-for-sign-in', acc(false, true))));
eq('steam: the new one does not work', ['switch', 'keep-old'], wayIds(S('failed', acc(true, true))));
eq('steam: pressed', [], wayIds(S('server-running', acc(true, true, true))));
eq('steam: read-only has no buttons', null, V.steamWays(S('game-download', { ...acc(true, true), auth: auth({ writable: false, why_readonly: 'pin' }) })));
eq('steam: the setup page alone has none', null, V.steamWays(S('game-download', { webui: 'setup-only' })));
const refused = (detail, steam) => V.banners(S('failed', { ...steam, status: { state: 'failed', step: 'server-start', detail } })).filter((b) => b.id === 'steam-account').map((b) => b.actions.map((a) => a.way));
eq('steam: a start that Steam refused offers it above the tabs', [['switch']], refused('Most likely the Steam account that is signed in does not own Dyson Sphere Program.', acc(true, false)));
eq('steam: another failed start does not blame the account', [], refused('The server stopped while it was starting.', acc(true, false)));
eq('steam: while the old one waits, every failed start offers it', [['switch', 'keep-old']], refused('The server stopped while it was starting.', acc(true, true)));
eq('steam: the dialog counts the players', true, V.steamDialog('switch', S('server-running', { ...acc(true, false), players: { count: 2 } })).text[0].includes('2 players are connected'));
eq('steam: nothing to save during the setup', false, V.steamDialog('switch', S('game-download', acc(true, false))).text.join(' ').includes('saves and stops'));
eq('steam: nobody has signed in yet, so nothing is deleted', [false, true], [false, true].map((another) => V.steamDialog('keep-old', S('waiting-for-sign-in', acc(another, true))).text[0].includes('deleted')));
eq('steam: the card', [{ text: 'Signed in as ', name: 'X' }, { text: 'An account is signed in.', name: '' }, { text: 'No account is signed in.', name: '' }, null],
  [{ signed_in: true, name: 'X' }, { signed_in: true, name: '' }, { signed_in: false, name: '' }, null].map((steam) => V.steamCard({ steam })));
eq('steam: can', [true, false, false, false], [S('server-running', acc(true, false)), S('server-running', acc(false, false)), S('stopping', acc(true, false)),
  S('server-running', { ...acc(true, false), job: { id: 1, kind: 'import', running: true } })].map((s) => V.can(s, 'steam-switch').ok));
eq('steam: can go back', [true, true, true, false, false, false], [S('needs-attention', acc(true, true)), S('stopped', acc(true, true)), S('server-loading', acc(true, true)),
  S('needs-attention', acc(true, false)), S('needs-attention', acc(true, true, true)), S('needs-attention', { ...acc(true, true), auth: auth({ writable: false, why_readonly: 'pin' }) })]
  .map((s) => V.can(s, 'steam-keep-old').ok));
{ // What happened, and once what to do about it.
  const says = (error, x = {}) => V.banners(S('needs-attention', { world: { active: 'b', needs_attention: { world: 'b', error }, ...x } }))[0].text;
  eq('banners: needs attention, and what to do', 'b did not load: x. Load another save, or try again.', na[0].text);
  eq('banners: a save the game refused may be damaged', 'b did not load: the game refused it (y). It may be damaged: restore a backup of it, load another save, or try again.', says('b did not load: the game refused it (y)'));
  const own = 'The save b did not load: the game refused it (y). It may be damaged. Restore a backup of it, or pick another save.';
  eq('banners: what to do is said once', own, says(own));
}
// Update notices (state.notice, bin/dsp-notice)
{
  const DAY = 86400e3, t = 1_800_000_000_000;
  const crit = { id: 'c1', title: 'saves could be lost', text: 'Fixed in 1.1.2 <b>x</b>' };
  const up = (notice, x = {}) => S('server-running', { versions: { image: '1.1.1' }, notice, ...x });
  const one = up({ critical: [crit], info: [], latest: '1.1.2' });
  const [b] = V.banners(one, {}, t);
  eq('notice: a critical one is a red banner', ['update-c1', 'bad', 'Update needed: saves could be lost', crit.text], [b.id, b.tone, b.title, b.text]);
  eq('notice: how to update, on Unraid and with Docker', [true, true], [b.how.some((x) => x.where === 'Unraid:' && x.text.includes('update ready')),
    b.how.some((x) => x.code === 'docker compose pull && docker compose up -d')]);
  eq('notice: the headless file has its own command', true, b.how.some((x) => x.where.includes('docker-compose.headless.yml')
    && x.code === 'docker compose -f docker-compose.headless.yml pull && docker compose -f docker-compose.headless.yml up -d'));
  eq('notice: the link is the fixed releases page', 'https://github.com/matthewariel/dsp-nebula-server/releases', b.link);
  eq('notice: with the banner open, no quiet line on the Server tab', [], V.noticeLines(one, {}, t));
  const hid = V.hideNotice({}, 'c1', t);
  eq('notice: hidden for 7 days, then back', [0, 0, 1], [t, t + 7 * DAY - 1, t + 7 * DAY].map((x) => V.noticeBanners(one, hid, x).length));
  eq('notice: hidden, its quiet line stays', ['Update needed: saves could be lost. Fixed in 1.1.2 <b>x</b>', 'Release 1.1.2 is out; this server runs 1.1.1.'], V.noticeLines(one, hid, t));
  eq('notice: a new id shows again', ['update-c2'], ids(V.noticeBanners(up({ critical: [crit, { ...crit, id: 'c2' }] }), hid, t)));
  eq('notice: a time too far off does not hide it (a wrong clock)', 1, V.noticeBanners(one, { c1: t + 8 * DAY }, t).length);
  eq('notice: junk in the storage does not hide it', [1, 1, 1], [null, { c1: 'x' }, []].map((x) => V.noticeBanners(one, x, t).length));
  eq('notice: hiding one drops those that ran out', { c2: t + 7 * DAY }, V.hideNotice({ c1: t - 1 }, 'c2', t));
  eq('notice: info is a quiet line, no banner', [[], ['New: a thing']], ((s) => [V.banners(s, {}, t), V.noticeLines(s, {}, t)])(up({ critical: [], info: [{ id: 'i', title: 'New', text: 'a thing' }], latest: '' })));
  eq('notice: only a newer release is a quiet line', [[], ['Release 1.1.2 is out; this server runs 1.1.1.']],
    ((s) => [V.banners(s, {}, t), V.noticeLines(s, {}, t)])(up({ critical: [], info: [], latest: '1.1.2' })));
  eq('notice: About shows everything', 2, V.noticeLines(one, {}, t, true).length);
  eq('notice: none (also from an older dsp-web)', [[], [], []], [V.banners(up(null), {}, t), V.noticeLines(up(null), {}, t), V.noticeLines(null, {}, t)]);
  eq('notice: on the setup page too', 1, V.noticeBanners(S('waiting-for-sign-in', { webui: 'setup-only', notice: { critical: [crit] } }), {}, t).length);
}
const sf = V.banners(S('server-running', { world: { active: 'a', switch_failed: { world: 'b', back_to: 'a', error: 'b did not load' } } }));
eq('banners: switch failed with dismiss', ['switch-failed', 'warn', ['dismiss']], [sf[0].id, sf[0].tone, sf[0].actions.map((a) => a.id)]);
eq('banners: switch failed says where it went back to', true, sf[0].text.includes('went back to a'));
eq('banners: a switch has a line of its own (goingView)', [], ids(V.banners(S('switching', { status: { state: 'switching', switching: 'two', detail: 'Saving' } }))));
eq('banners: read-only by host', ['readonly', 'info', []], (([b]) => [b.id, b.tone, b.actions])(V.banners(S('server-running', { auth: auth({ writable: false, why_readonly: 'host' }) }))));
eq('banners: read-only by PIN offers the PIN', ['login'], V.banners(S('server-running', { auth: auth({ pin_set: true, writable: false, why_readonly: 'pin' }) }))[0].actions.map((a) => a.id));
const sv = V.banners(S('server-running', { world: { active: 'a', save_override: { value: 'a', applied: true, at: now - 86400 } } }));
eq('banners: SAVE applied', ['save-var'], ids(sv));
eq('banners: SAVE applied says not again', true, sv[0].text.includes('not applied again'));
eq('banners: SAVE note does not send you to the template (no such field now)', false, sv[0].text.includes('template'));
eq('banners: SAVE not applied yet', true, V.banners(S('server-running', { world: { active: 'a', save_override: { value: 'b', applied: false } } }))[0].text.includes('at the next start'));
const notes = V.banners(S('server-running', { status: { state: 'server-running', storage: 'shfs', notices: ['backup-space', 'steam-sign-in', 'bogus'] } }));
eq('banners: tracker notices (storage first, unknown dropped)', ['Slower on /mnt/user', 'Backups need more room', 'Steam needs a new sign-in'], notes.map((b) => b.title));
eq('banners: order', ['needs-attention', 'switch-failed', 'readonly'], ids(V.banners(S('needs-attention', { world: { active: 'a', needs_attention: { error: 'x' }, switch_failed: { error: 'y' } }, auth: auth({ writable: false, why_readonly: 'host' }) }))));

// --- stops: Save and stop, the banner after a stop that was cut off, the hint (state.stop, bin/dsp-stop)
{
  const stop = (x) => ({ note: null, hint: null, ended: null, asked: false, timeout: 150, unraid: true, ...x });
  const note = (x = {}) => ({ requested: now - 100, by: 'container', why: 'docker', wait: null, world: 'main', save: '_autosave_0', save_at: now - 820,
    lost: 720, loaded: { save: '_autosave_0', at: now - 820, chosen: '' }, ...x });
  const ban = (n, x = {}) => V.banners(S('server-running', { stop: stop({ note: n, ...x }) })).find((b) => b.id === 'stop-cut') || null;
  const at = V.fmtWhen(now - 820).slice(11);
  let b = ban(note());
  eq('cut off: amber, with Dismiss', ['warn', 'The last stop was cut off', ['dismiss-stop']], [b.tone, b.title, b.actions.map((a) => a.id)]);
  eq('cut off: which save, from when, how much', `The container was ended before the game had finished saving. The server loaded _autosave_0 from ${at} instead; up to 12 min of play is lost.`, b.text);
  eq('cut off: on Unraid only its own setting', [true, false], [b.how.some((x) => x.text.includes('Docker stop timeout to 150')), b.how.some((x) => x.code)]);
  b = ban(note(), { unraid: false, timeout: 260 });
  eq('cut off: elsewhere both ways, and a longer Stop wait counts', ['docker stop -t 260 <container>', 'stop_grace_period: 260s'], b.how.filter((x) => x.code).map((x) => x.code));
  eq('cut off: nothing before the start has chosen its save', null, ban(note({ loaded: null })));
  eq('cut off: an idle server lost less', true, ban(note({ lost: 90000 })).text.endsWith('up to 1 day 1 h of play is lost. Less if nobody was playing: the game is paused then.'));
  eq('cut off: no number when it is not known', true, ban(note({ lost: null })).text.endsWith(`from ${at} instead.`));
  eq('cut off: SAVE named another', true, ban(note({ loaded: { save: 'mine', at: 5, chosen: 'SAVE' } })).text
    .endsWith(`The server loaded mine, as the SAVE variable asks. The newest complete save from before is _autosave_0 from ${at}.`));
  eq('cut off: another save runs now', true, ban(note({ loaded: { save: 'two', at: 5, chosen: 'switch' } })).text.endsWith(`Another save runs now. The newest complete save of main is _autosave_0 from ${at}.`));
  eq('cut off: no save at all', true, ban(note({ save: '', loaded: { save: '', at: null, chosen: '' } })).text.endsWith('There was no complete save, so a new game was started.'));
  eq('cut off: a new game was asked for', true, ban(note({ loaded: { save: '', at: null, chosen: 'NEW' } })).text
    .endsWith(`A new game was started, as the NEW_GAME variable asks. The newest complete save from before is _autosave_0 from ${at}.`));
  for (const [why, by, word] of [['wait', 'container', 'Stop wait (90 s)'], ['failed', 'restart', 'at the last restart'], ['interrupted', 'update', 'at the last update']]) {
    b = ban(note({ why, by, wait: 90 }));
    eq(`not saved (${why}): says so, no advice to change Docker`, [true, false], [b.text.includes(word), JSON.stringify(b.how || '').includes('Docker stop timeout')]);
  }
  const hint = (h, x = {}) => V.stopHint(S('server-running', { stop: stop({ hint: h, ...x }) }));
  eq('hint: measured', 'Saving takes about 12 s. Unraid gives a container 10 s to stop unless you change it: set Settings > Docker > Docker stop timeout to 150, or use Save and stop here first.', hint({ took: 12, size: 2e9 }));
  eq('hint: by its size', true, hint({ took: null, size: 2.1e9 }).startsWith('This save is 2.1 GB, so saving it may take 10 s or more.'));
  eq('hint: none', ['', '', ''], [hint(null), V.stopHint(S('server-running')), V.stopHint(null)]);
  const during = (detail) => V.stopView(S('stopping', { status: { state: 'stopping', detail } }), now).steps.map((x) => x.mark[0]).join('');
  eq('stopping: its steps', ['cww', 'dcw', 'ddc'], ['Saving before the stop', 'Closing the game', 'Closing Steam'].map(during));
  const ended = (e, x = {}) => V.serverView(S('stopped', { stop: stop({ ended: e }), ...x }), now, null).stop;
  let v = ended({ ok: true, save: '_lastexit_', at: now - 60, size: 8.6e8 });
  eq('stopped: saved, as what and when, with Start server', ['Saved and stopped', 'ok', true, `main was saved at ${V.fmtWhen(now - 60).slice(11)} as _lastexit_ (860 MB).`], [v.title, v.tone, v.start, v.lines[0]]);
  eq('stopped: the container can be stopped or left', true, v.lines[1].startsWith('You can stop the container now, or leave it as it is.'));
  eq('stopped: not while an action runs', true, ended({ ok: true, save: 'x', at: now }, { job: { running: true, kind: 'backup' } }).lines[1].startsWith('Wait until the action below is done'));
  for (const [why, word] of [['wait', 'Stop wait (90 s)'], ['failed', 'The game ended before']]) {
    v = ended({ ok: false, why, wait: 90, next: { save: '_autosave_0', at: now - 820 } });
    eq(`stopped, not saved (${why}): never "saved"`, ['Stopped, but the game was not saved', 'bad', true, true, false], [v.title, v.tone, v.lines[0].includes(word),
      v.lines[1].startsWith(`The next start loads _autosave_0 from ${at}`), v.lines.some((x) => /was saved|is saved/.test(x))]);
  }
  eq('stopped: how it ended is not known: not called saved', [true, false], ((x) => [x.start, /[Ss]aved/.test(x.title)])(ended(null)));
  const why = (s, x) => V.can(S(s, x), 'save-stop');
  eq('save and stop: offered while it runs', { ok: true, why: '' }, why('server-running'));
  eq('save and stop: not otherwise, with the reason', ['No save is loaded, so there is nothing to save.', 'No save is loaded, so there is nothing to save.', 'No save is loaded, so there is nothing to save.',
    'A switch is under way; wait until the save has loaded.', 'The server is stopping already.', 'The server is stopped.'],
  ['game-download', 'waiting-for-sign-in', 'server-loading', 'switching', 'stopping', 'stopped'].map((s) => why(s).why));
  eq('save and stop: a restart that is saving right now says so', ['The server is restarting; try again once it runs.', 'The server is restarting; try again once it runs.', 'No save is loaded, so there is nothing to save.'],
    ['Saving before the update', 'Closing Steam', 'Starting Steam'].map((detail) => why('server-starting', { status: { state: 'server-starting', detail } }).why));
  eq('save and stop: not twice, not during a switch or an import', [false, false, false, true], [why('server-running', { stop: stop({ asked: true }) }).ok,
    why('server-running', { world: { active: 'a', request: { to: 'b', when: 'now' } } }).ok, why('server-running', { job: { running: true, kind: 'import' } }).ok,
    why('server-running', { job: { running: true, kind: 'backup' }, world: { active: 'a', request: { to: 'b', when: 'idle' } } }).ok]);
  eq('save and stop: names who is connected', [1, '2 players are connected and will be disconnected.'], [V.stopDialog(S('server-running')).text.length, V.stopDialog(S('server-running', { players: 2 })).text[1]]);
  const wait = S('stopped', { world: { active: 'main', request: { action: 'switch', to: 'two', when: 'idle' } } });
  eq('stopped: a pending switch waits for the start, and can be canceled', ['two is waiting to load', 'It waits until the server starts.', ['cancel'], true],
    ((g) => [g.title, g.text, g.actions, V.can(wait, 'cancel').ok])(V.goingView(wait)));
  eq('stopped: loading another save starts the server or waits', ['now', 'idle'], V.loadDialog({ id: 'two' }, S('stopped')).options.map((o) => o.when));
  eq('stopping: no load, no roll back', [false, false], [V.can(S('stopping'), 'load', { id: 'two' }).ok, V.can(S('stopping'), 'restore').ok]);
  eq('stopped: no restart is promised', 'The changes apply when the server starts.', V.restartBits(true, { when: 'idle' }, S('stopped'), true).restart.text);
  eq('stop: polls fast while it stops, slowly once stopped', [2000, 10000, 2000], [V.pollDelay(S('stopping'), false), V.pollDelay(S('stopped'), false), V.pollDelay(S('server-running', { stop: stop({ asked: true }) }), false)]);
  eq('stop: the badge', ['Stopping', 'Stopped'], ['stopping', 'stopped'].map((s) => V.headerView(S(s), now, 'h', false).badge.label));
  eq('stop: the live line', { text: 'Saved and stopped', time: '', still: true }, V.liveLine(S('stopped', { status: { state: 'stopped', detail: 'Saved and stopped', since: now } }), now));
}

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
const loading = V.serverView(S('server-loading', { players: null }), now, null);
eq('server: loading shows the steps', [true, 'busy', null], [loading.rows.length > 0, loading.tone, loading.players]);
eq('server: world from the state alone', { id: 'main', name: 'main', gameName: '' }, loading.world);
{ // the save on its way in: told without a gap from the request until players can join, on every tab (Matthew, 2026-12-24: minutes with no word)
  const at = now - 65;
  const G = (s, world, x = {}, more = {}) => V.goingView({ now, status: { state: s, step_since: at, ...x }, world, ...more });
  const req = { action: 'switch', to: 'two', when: 'idle' }, free = { players: { count: 0 } }, wait5 = 'It waits until nobody has been connected for 5 minutes.';
  const g = (v) => v && [v.phase, v.to, v.title, v.text, v.begun];
  eq('going: nothing while a save just runs', null, G('server-running', { active: 'main' }, {}, free));
  eq('going: waits, nobody on', ['waits', 'two', 'two is waiting to load', 'Nobody is connected. It starts in a moment.', null], g(G('server-running', { active: 'main', request: req }, {}, free)));
  eq('going: waits, players on, or not known', [`${wait5} 2 players are connected.`, wait5], [{ count: 2 }, null].map((players) => G('server-running', { active: 'main', request: req }, {}, { players }).text));
  eq('going: waits, the last player left a while ago', ['The last player left just now. It starts in about 5 min, unless somebody joins.', 'The last player left 3 min ago. It starts in about 2 min, unless somebody joins.', 'Nobody is connected. It starts in a moment.'],
    [10, 200, 301].map((ago) => G('server-running', { active: 'main', request: req }, {}, { players: { count: 0, left_at: now - ago } }).text));
  eq('going: load now or cancel while it waits', ['now', 'cancel'], G('server-running', { active: 'main', request: req }, {}, free).actions);
  eq('going: now, before the server has begun', ['loads', 'two', 'Loading two', 'Asking the server to save and restart...', null], g(G('server-running', { active: 'main', request: { ...req, when: 'now' } })));
  // The states server.sh goes through, with its own words: the request goes once the switch is filed, pending_load stays until the game has loaded.
  const coming = { active: 'two', previous: 'main', request: null, pending_load: { world: 'two', from: 'main', since: at + 8 } };
  const step = (text, begun = at) => ['loads', 'two', 'Loading two', text, begun];
  eq('going: every step of a switch', [step('Saving before the switch...'), step('Switching saves to two...'), step('Getting ready to start...'), step('Checking for updates...', at + 8), step('Starting Steam...', at + 8), step('Loading the save two (130 MB)...', at + 8), null],
    [G('switching', { active: 'main', request: { ...req, when: 'now' } }, { detail: 'Saving before the switch', switching: 'two' }), G('switching', { active: 'main', request: { ...req, journal: {} } }, { detail: 'Switching saves to two', switching: 'two' }),
      G('server-starting', coming, { detail: 'Getting ready to start' }), G('update-check', coming, { step_since: now }), G('server-starting', coming, { detail: 'Starting Steam', step_since: now - 1 }),
      G('server-loading', coming, { detail: 'Loading the save two (130 MB)', step_since: now - 1 }), G('server-running', { active: 'two' })].map(g));
  eq('going: no buttons once it is under way', [[], []], [G('switching', { active: 'main', request: req }), G('server-loading', coming)].map((v) => v.actions));
  // A start or a restart that nobody asked a save for; "Saving" is only said while something is saved.
  eq('going: a start without a switch', [['The server is starting', 'Checking for updates...'], ['The server is starting', 'Getting ready to start...'], ['Loading main', 'Loading the save...'], ['The server is restarting', 'Saving before the restart...'], ['The server is starting', 'Updating the game...']],
    [['update-check'], ['server-starting'], ['server-loading'], ['server-starting', 'Saving before the restart'], ['game-update']].map(([s, detail = '']) => ((v) => [v.title, v.text])(G(s, { active: 'main' }, { detail }))));
  // Asked for while another save loads: that one is loading, this one waits, and can be canceled.
  eq('going: asked for while another save loads', ['waits', 'two', 'two is waiting to load', 'main is loading first. After that it waits until nobody has been connected for 5 minutes.', ['cancel']],
    ((v) => [v.phase, v.to, v.title, v.text, v.actions])(G('server-loading', { active: 'main', request: req }, { detail: 'Loading the save main (2.1 GB)' })));
  eq('going: a restart that saves right now carries it out', 'Loading two', G('server-starting', { active: 'main', request: req }, { detail: 'Closing the game' }).title);
  // A switch cut short by a full disk keeps its journal for "Try again": the banner tells that, and nothing says that it loads.
  const half = { active: 'main', request: { ...req, journal: {} }, needs_attention: { world: 'two', error: 'the switch stopped halfway: No space left on device.' } };
  eq('going: never beside "No save could be loaded"', [null, null], [half, { active: 'main', needs_attention: { world: 'main', error: 'x' } }].map((w) => G('needs-attention', w)));
  eq('banners: a switch cut short offers what works', [['retry'], true], ((b) => [b.actions.map((a) => a.id), b.text.endsWith('Put that right, then try again.')])(V.banners(S('needs-attention', { world: half }))[0]));
  const back = { action: 'restore', backup: 'main/2026-12-20_10-00-00_hourly_x', when: 'idle' };
  eq('going: a roll back', [['waits', 'main', 'The roll back of main is waiting', ['cancel']], ['loads', 'main', 'Rolling back main', []]],
    [G('server-running', { active: 'main', request: back }, {}, free), G('switching', { active: 'main', request: { ...back, journal: {} } })].map((v) => [v.phase, v.to, v.title, v.actions]));
  eq('going: no answer yet', null, V.goingView(null));
  eq('server: its card names the save that loads', ['Loading two', 'Server is starting'], [coming, { active: 'main' }].map((world) => V.serverView(S('server-starting', { world }), now, null).title));
  const card = (s, world, x = {}) => Object.fromEntries(V.worldCards(list, { now, status: { state: s, ...x }, world, ...free }).map((c) => [c.id, [c.badges[0], c.going]]));
  const two = (c) => [c.main, c.two];
  eq('going: the cards say which save is next', [['RUNNING', ''], ['LOADS NEXT', 'waits']], two(card('server-running', { active: 'main', request: req })));
  eq('going: and which one closes and loads', [['CLOSING', ''], ['LOADING', 'loads']], two(card('switching', { active: 'main', request: req })));
  eq('going: asked for while another loads: both cards say what is true', [['LOADING', ''], ['LOADS NEXT', 'waits']], two(card('server-loading', { active: 'main', request: req })));
  eq('going: a waiting roll back leaves the save running', ['RUNNING', ''], card('server-running', { active: 'main', request: back }).main);
  eq('going: a start, a restart and a failed start', [['LOADING', 'loads'], ['CLOSING', ''], ['CURRENT', '']], [card('server-loading', { active: 'main' }), card('server-starting', { active: 'main' }, { detail: 'Closing Steam' }), card('failed', { active: 'main' })].map((c) => c.main));
}
eq('server: needs attention is red', 'bad', V.serverView(S('needs-attention'), now, list).tone);
eq('server: nothing reported yet', 'Waiting for the server', V.serverView(S(null), now, null).title);

// --- can
const ro = S('server-running', { auth: auth({ writable: false, why_readonly: 'host' }) });
eq('can: read-only says why', false, V.can(ro, 'load', list.worlds[1]).ok);
eq('can: read-only names the PIN', true, V.can(ro, 'load', list.worlds[1]).why.includes('PIN'));
const ok = S('server-running');
eq('can: load another world', true, V.can(ok, 'load', list.worlds[1]).ok);
eq('can: not the running one', 'This save is running.', V.can(ok, 'load', list.worlds[0]).why);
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
eq('cards: badges', [['RUNNING'], ['new game'], ['large save']], cards.map((c) => c.badges));
eq('cards: in-game name only when it differs', ['Iron Belt', '', ''], cards.map((c) => c.gameName));
eq('cards: facts of the running world', ['seed 123 · 64 stars · Dark Fog', 'Play time 12.3 h', 'Saved with game 0.10.35.29659', 'Size 250 MB', '3 backups'], cards[0].lines);
eq('cards: a large world says so, and the missing .server', true, cards[2].lines.some((l) => l.includes('large: loading')) && cards[2].lines.some((l) => l.includes('fresh mechas')));
eq('cards: last played', true, cards[2].lines.includes('Last played 2 h ago'));
eq('cards: peaceful', true, cards[2].lines[0].endsWith('peaceful'));
eq('cards: actions', [[false, true, false], [true, true, true], [true, true, true]], cards.map((c) => [c.load.ok, c.rename.ok, c.delete.ok]));
eq('cards: the save is running only while a game is', ['RUNNING', 'CURRENT', 'CURRENT', 'CURRENT'], ['server-running', 'stopped', 'needs-attention', 'waiting-for-nebula']
  .map((s) => V.worldCards(list, S(s)).find((c) => c.running).badges[0]));
eq('cards: no list', [], V.worldCards(null, ok));

// --- load dialog
const ld = V.loadDialog(list.worlds[1], S('server-running', { players: 3 }));
eq('load: idle first and checked', ['idle', true], [ld.options[0].when, ld.options[0].checked]);
eq('load: now names the players', 'Now (3 players will be disconnected)', ld.options[1].label);
eq('load: large save note', true, ld.text.includes('large save'));
eq('load: confirm text', '1 player is connected and will be disconnected. Load now anyway?', ld.confirmNow(1));
{ // nobody on: nothing to choose, it goes right ahead; only when somebody left a moment ago there are two ways
  const d = (players) => V.loadDialog(list.worlds[2], S('server-running', { players }));
  eq('load: nobody on: at once, without a question', [['now'], true], [d({ count: 0 }).options.map((o) => o.when), d({ count: 0 }).text.startsWith('Nobody is connected, so it goes right ahead: the server saves')]);
  eq('load: the last one left over 5 minutes ago: the same', ['now'], d({ count: 0, left_at: now - 300 }).options.map((o) => o.when));
  eq('load: somebody left a moment ago: now is chosen, or wait for the rest', [['now', 'Now (nobody is connected)', true], ['idle', 'Once nobody has been connected for 5 minutes (in about 3 min)', false]],
    d({ count: 0, left_at: now - 130 }).options.map((o) => [o.when, o.label, o.checked]));
}
eq('load: not known who is on: not at once', ['idle', true], ((o) => [o.when, o.checked])(V.loadDialog(list.worlds[2], S('server-loading', { players: null })).options[0]));
// No game runs while the server waits: nothing to wait for or to save first, so there is one choice.
for (const [state, text, label] of [
  ['needs-attention', 'No save is running. The server starts with two now.', 'Start the server with it now'],
  ['waiting-for-nebula', 'No save is running: the server waits for Nebula. It loads two once it starts.', 'Once the server starts (it still waits for Nebula)']]) {
  eq(`load: ${state}: one choice`, [text, [{ when: 'now', label, checked: true }]], ((d) => [d.text, d.options])(V.loadDialog({ id: 'two' }, S(state))));
}
{ // what the Roll back dialog promises is what dsp-backup does: previous/ only for a save that is not running, a backup only with backups on
  const b = { world: 'two', worldName: 'Two', when: 'yesterday 10:00' }, run = { ...b, running: true };
  const all = 'Two goes back to this backup: yesterday 10:00. Everything built after that is undone.', backed = ' What you have now is backed up first, so you can come back to it from this list.';
  eq('roll back: a save that is not running, backups on or off', [0, 12].map(() => `${all} What the save has now is kept in its previous/ folder.`), [0, 12].map((keep) => V.rollBackText(b, ok, keep)));
  eq('roll back: the running save', `${all}${backed} The server restarts to load it.`, V.rollBackText(run, ok, 12));
  eq('roll back: the running save, backups off', `${all} Backups are off, so what you have now is NOT backed up first. The server restarts to load it.`, V.rollBackText(run, ok, 0));
  for (const s of ['stopped', 'needs-attention', 'waiting-for-nebula']) eq(`roll back: ${s}, no restart is promised`, all + backed, V.rollBackText(run, S(s), 12));
  eq('roll back: no promise of a backup when the last one was skipped', true, V.rollBackText(run, S('server-running', { backup_skipped: { since: 1 } }), 12).includes('backed up first if there is room; the last backup was skipped.'));
  eq('backups: the two ways, and a backup first only where there is one', [true, false, false, true], [V.backupWays(true, 12), V.backupWays(true, 0), V.backupWays(false, 12)].map((w) => w[0][1].endsWith('What you have now is backed up first.'))
    .concat(V.backupWays(true, 0)[0][1].endsWith('Backups are off, so what you have now is not backed up first.')));
  // The third one, Check backup: what it does, why anybody would need it, and that it changes nothing. The other two check too,
  // but a roll back of the running save only when the players are off already: said where that save is in the list.
  for (const [w, late] of [[V.backupWays(true, 12), true], [V.backupWays(false, 0), false], [V.backupWays(false, 12, true), true]]) {
    eq('backups: a line for each button of a backup', [V.ROLL_BACK, V.NEW_FROM, 'Check backup'], w.map(([name]) => name));
    eq('backups: what the check is', [true, true, true, true, late], [/^Finds out if the backup is still good\./, /failing disk/, /Nothing is changed\./, /The other two check it too/,
      /, but a roll back of the running save does so only once the server has stopped, so check it here first\.$/].map((x) => x.test(w[2][1])));
  }
}

eq('delete: how long the trash keeps it', ['after 14 days', 'after 14 days', 'after 1 day', 'at the next start'].map((x) =>
  `The save moves to saves/trash and is removed for good ${x}. Its backups are kept. Type two to confirm.`), [undefined, 14, 1, 0].map((n) => V.deleteText('two', n)));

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
eq('import: a save that settles says so', ['Checking', 'Checking that it is complete, up to a minute. Then you can import it.', ''], [rows[2].statusText, rows[2].hint, rows[2].ask]);
eq('import: an old save in the Save folder waits for nobody', ['', true, true], [rows[4].ask, rows[4].hint.startsWith('It can stay where it is.'), rows[4].canImport]);
eq('import: what a row waits for', ['Not imported yet. Choose a name, then press Import.', 'Not imported yet. Tick the box, choose a name, then press Import.', '', ''], rows.slice(0, 4).map((r) => r.ask));
{
  const ups = [['mysave.dsv', 'mysave', 'done'], ['mysave.server', 'mysave', 'failed'], ['mm.dsv', 'mm', 'done'], ['mysave.moddsv', 'mysave', 'sending']].map(([name, stem, state]) => ({ name, stem, state }));
  const left = V.importStarted(ups, scan, 'mysave', 'import');
  eq('import started: finished uploads and the row go', [['mysave.server', 'mm.dsv', 'mysave.moddsv'], ['mm', 'big', 'new', 'old']], [left.uploads.map((u) => u.name), left.scan.sets.map((x) => x.name)]);
  eq('import started: from the Save folder, the uploads stay', [4, 4], ((l) => [l.uploads.length, l.scan.sets.length])(V.importStarted(ups, scan, 'old', 'save-folder')));
  eq('import started: no list', null, V.importStarted([], null, 'x', 'import').scan);
}
eq('import: nothing', [], V.importRows({ sets: [] }));
// The import that runs or just ended: its line stands where the save's row was.
{
  const J = (x) => ({ id: 7, kind: 'import', label: 'mm', source: 'import', save: 'my-mm', running: false, exit: 0, result: { ok: true, id: 'my-mm' }, ...x });
  const names = (j) => V.importRows(scan, j).map((r) => r.name);
  const run = J({ running: true, exit: undefined, result: undefined });
  eq('import now: runs: its line, and no row for it, although the folder still holds it', [{ tone: 'busy', text: 'Importing my-mm...', id: null }, ['mysave', 'big', 'new', 'old']],
    [V.importNow(run, scan), names(run)]);
  eq('import now: no name typed: the file\'s', 'Importing mm...', V.importNow(J({ running: true, save: '' }), scan).text);
  eq('import now: one of that name in the other folder keeps its row', 5, names({ ...run, source: 'save-folder' }).length);
  eq('import now: done', { tone: 'ok', text: 'Imported as save my-mm.', id: 7 }, V.importNow(J(), scan));
  // Imported to be loaded: the line goes on with it until players can join (it said "Loading it was requested." and no more).
  const loads = J({ result: { ok: true, id: 'my-mm', load: { signalled: false } } });
  const at = (s, world, x = {}) => V.importNow(loads, scan, { now, status: { state: s, ...x }, world, players: { count: 0 } });
  eq('import now: to be loaded: every step until it runs', [
    ['busy', 'Imported as save my-mm. Nobody is connected. It starts in a moment.'],
    ['busy', 'Imported as save my-mm. Loading it now...'], ['busy', 'Imported as save my-mm. Loading it now...'],
    ['ok', 'Imported as save my-mm. It is loaded: players can join.'], ['ok', 'Imported as save my-mm.']],
  [at('server-running', { active: 'old', request: { to: 'my-mm', when: 'idle' } }), at('switching', { active: 'old', request: { to: 'my-mm', when: 'now' } }),
    at('server-loading', { active: 'my-mm', pending_load: { world: 'my-mm', from: 'old' } }), at('server-running', { active: 'my-mm' }), at('server-running', { active: 'old' })].map((x) => [x.tone, x.text]));
  // Imported, but the load asked for with it was refused: that is told, never "Not imported".
  const unloaded = (error, message) => J({ result: { ok: true, id: 'my-mm', load_error: { error, message } } });
  const players = unloaded('players-connected', '2 player(s) are connected; they are disconnected by a switch now');
  eq('import now: imported, not loaded', { tone: 'warn', text: 'Imported as save my-mm. It was not loaded: players are connected. You can load it from the list of saves.', id: 7 },
    V.importNow(players, scan));
  eq('import now: imported, not loaded: the server\'s reason', 'Imported as save my-mm. It was not loaded: a switch is under way. You can load it from the list of saves.',
    V.importNow(unloaded('busy', 'a switch is under way'), scan).text);
  eq('import now: imported, not loaded: on every tab, and no row says it failed', [['warn', 'warn'], ['', '', '', '', '']],
    [['server', 'saves'].map((t) => V.jobView(players, t).tone), V.importRows(scan, players).map((r) => r.error)]);
  // What became of the mecha in the save comes last, in every state; one that did not come along is amber.
  const typed = { way: 'command', type: '/playerdata load mecha', text: 'After joining, type /playerdata load mecha.' };
  const withMecha = (mecha, x = {}) => J({ result: { ok: true, id: 'my-mm', mecha, ...x } });
  eq('import now: the mecha in it', [
    ['ok', 'Imported as save my-mm. After joining, type /playerdata load mecha.'], ['warn', 'Imported as save my-mm. It did not come along.'],
    ['ok', 'Imported as save my-mm.'], ['ok', 'Imported as save my-mm. It is loaded: players can join. After joining, type /playerdata load mecha.']],
  [V.importNow(withMecha(typed), scan), V.importNow(withMecha({ way: 'left', text: 'It did not come along.' }), scan), V.importNow(withMecha({ way: 'server', text: '' }), scan),
    V.importNow(withMecha(typed, { load: { signalled: false } }), scan, { now, status: { state: 'server-running' }, world: { active: 'my-mm' }, players: { count: 0 } })].map((x) => [x.tone, x.text]));
  const bad = J({ exit: 2, result: { ok: false, error: 'exists', message: 'there is a save my-mm already' } });
  eq('import now: failed: told on its row, which comes first', [null, ['mm', 'mysave', 'big', 'new', 'old'], 'Not imported: there is a save my-mm already.', ''],
    [V.importNow(bad, scan), names(bad), ...V.importRows(scan, bad).slice(0, 2).map((r) => r.error)]);
  eq('import now: failed and the row is gone', { tone: 'bad', text: 'Not imported: there is a save my-mm already.', id: 7 }, V.importNow(bad, { sets: [] }));
  eq('import now: nothing, or another action', [null, null, 5], [V.importNow(null, scan), V.importNow({ ...bad, kind: 'backup' }, scan), names({ ...bad, kind: 'verify' }).length]);
}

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
// Where the backups are, and when they take too much of the saves' storage.
const BP = (used, place, total = 1e12) => { const x = V.backupsPlace({ backups: { used, total, place } }); return [x.big, x.line, x.steps.join().includes('On Unraid'), x.steps.join().includes('at /backups')]; };
const inShare = { folder: '/appdata/dsp-nebula/backups', share: 'appdata', shared: true };
eq('backups place: the saves\' share, small', [false, `All backups: ${V.fmtBytes(4e9)}, in the Unraid share appdata (/mnt/user/appdata/dsp-nebula/backups), on the same storage as your saves.`, false, false], BP(4e9, inShare));
eq('backups place: big there', [true, true, false], ((x) => [x[0], x[2], x[3]])(BP(50e9, inShare)));
eq('backups place: a fifth of a small disk', [true, false, false], [BP(12e9, inShare, 60e9)[0], BP(12e9, inShare, 100e9)[0], BP(9e9, inShare, 20e9)[0]]);
eq('backups place: another share or disk is never warned about', [false, false], [BP(900e9, { folder: '/backups/x', share: 'backups', shared: null })[0], BP(900e9, { folder: '/srv/b', share: null, shared: false })[0]]);
eq('backups place: plain Docker gets both ways', [true, true, true], ((x) => [x[0], x[2], x[3]])(BP(60e9, { folder: '/srv/dsp/backups', share: null, shared: true })));
eq('backups place: not known', { line: '', big: false, advice: '', steps: [] }, V.backupsPlace({ backups: { used: 9e12, total: 1, place: null } }));
eq('backups place: the last step fits where they are', [true, false], [true, false].map((movable) => V.backupsPlace({ backups: { used: 60e9, total: 1e12, place: inShare, movable } }).steps[2].includes('Move them here')));
// Old backups that can be moved to the folder in use.
const OLD = (old, more = {}) => S('server-running', { disk: { backups: { free: 1e12, total: 2e12, place: { folder: '/backups/dsp', share: 'backups', shared: null }, old } }, ...more });
const old6 = { count: 6, size: 29e9, over: 0, over_later: 0, place: inShare };
eq('old backups: none', [null, null, null], [V.oldBackups(null), V.oldBackups(OLD(null)), V.oldBackups(OLD({ count: 0, size: 0 }))]);
eq('old backups: the offer', '6 older backups (29.0 GB) are still in Appdata.', V.oldBackups(OLD(old6), 12).text);
eq('old backups: one', '1 older backup (5.0 GB) is still in Appdata.', V.oldBackups(OLD({ ...old6, count: 1, size: 5e9 }), 12).text);
eq('old backups: from and to', '6 older backups (29.0 GB) move from the Unraid share appdata (/mnt/user/appdata/dsp-nebula/backups) to the Unraid share backups (/mnt/user/backups/dsp).', V.oldBackups(OLD(old6), 12).lines[0]);
eq('old backups: nothing over the limit, nothing said', 3, V.oldBackups(OLD(old6), 12).lines.length);
eq('old backups: over the limit', ['4 of them are over Backups to keep (12): the next backup deletes them. To keep them, raise Backups to keep first.', '1 of other saves is over it too, and goes once those saves run.'],
  V.oldBackups(OLD({ ...old6, over: 4, over_later: 1 }), 12).lines.slice(1, 3));
eq('old backups: some cannot be moved', ['6 older backups (29.0 GB) are still in Appdata.', '1 more backup in Appdata cannot be moved: main/x (it is odd).'],
  ((o) => [o.text, o.stay])(V.oldBackups(OLD({ ...old6, stay: [{ name: 'main/x', why: 'it is odd' }] }), 12)));
eq('old backups: only such ones: no offer', ['', '2 backups in Appdata cannot be moved: a (w), b (w).'],
  ((o) => [o.text, o.stay])(V.oldBackups(OLD({ ...old6, count: 0, size: 0, stay: [{ name: 'a', why: 'w' }, { name: 'b', why: 'w' }] }), 12)));
eq('old backups: all can be moved', '', V.oldBackups(OLD({ ...old6, stay: [] }), 12).stay);
eq('old backups: all over', true, V.oldBackups(OLD({ ...old6, over: 6 }), 12).lines[1].startsWith('All of them are over'));
eq('old backups: no offer while they are moved', [null, false], [V.oldBackups(OLD(old6, { job: { id: 1, kind: 'move', running: true } })), V.oldBackups(OLD(old6, { job: { id: 1, kind: 'verify', running: true } })) === null]);
const MV = (r, more = {}) => V.jobView({ id: 1, kind: 'move', label: '', running: false, exit: 0, result: { ok: true, moved: 6, bytes: 29e9, left: [], stopped: '', cancelled: false, over: 0, over_later: 0, ...r }, ...more }, 'server');
eq('move: progress', 'Move old backups | 2 of 6 moved, 9.1 GB of 29.0 GB. Running. You can leave this page. | true', ((j) => [j.title, j.text, j.canCancel].join(' | '))(MV({}, { running: true, cancellable: true, progress: { done: 2, count: 6, bytes: 9.1e9, size: 29e9 } })));
eq('move: waits', true, MV({}, { running: true, progress: { done: 0, count: 6, bytes: 0, size: 29e9, waiting: true } }).text.includes('Waiting for a backup to finish.'));
eq('move: went well: on the Backups tab only', [null, 'Moved 6 backups (29.0 GB).', 'ok'], [MV({}), ...((j) => [j.text, j.tone])(V.jobView({ id: 1, kind: 'move', running: false, exit: 0, result: { ok: true, moved: 6, bytes: 29e9, left: [], over: 0 } }, 'backups'))]);
eq('move: some left: amber, everywhere', ['warn', 'Moved 5 backups (29.0 GB). 1 backup stayed in the old folder: main/x (it is a link).'], ((j) => [j.tone, j.text])(MV({ moved: 5, left: [{ name: 'main/x', why: 'it is a link' }] })));
eq('move: many left', true, MV({ left: [1, 2, 3, 4, 5].map((x) => ({ name: `b${x}`, why: 'w' })) }).text.includes('b3 (w), and 2 more (see the log).'));
eq('move: stopped', ['warn', 'No backups were moved. Stopped: no room.'], ((j) => [j.tone, j.text])(MV({ moved: 0, bytes: 0, stopped: 'no room' })));
eq('move: canceled', 'Moved 1 backup (1.0 GB). Stopped. Press "Move them here" to go on. 1 of the moved ones is over Backups to keep: the next backup deletes it. To keep it, raise Backups to keep first.', MV({ moved: 1, bytes: 1e9, cancelled: true, over: 1 }).text);
eq('can: move, as restore', [true, false, false], [V.can(S('server-running'), 'move').ok, V.can(S('server-running', { job: { running: true } }), 'move').ok, V.can({ ...S('server-running'), auth: { writable: false } }, 'move').ok]);
eq('server: the disk line turns amber', [['Backups', true]], V.serverView(S('server-running', { disk: { backups: { free: 1e12, total: 2e12, same_disk: true, used: 60e9, place: inShare } } }), now, list).disk.map((x) => [x.label, x.low]));
// Times: this browser's clock, 12 or 24 hours, and how long ago.
const at0 = new Date(2026, 11, 21, 17, 30).getTime() / 1000, at1 = at0 + 240;
eq('clock: 12 and 24 h', [['Today', '5:30 PM'], ['Today', '17:30']], [true, false].map((x) => Object.values(V.fmtClock(at0, at1, x))));
eq('clock: midnight and noon', ['12:05 AM', '12:00 PM', '00:05'], [V.fmtClock(new Date(2026, 11, 21, 0, 5) / 1000, at1, true).time,
  V.fmtClock(new Date(2026, 11, 21, 12, 0) / 1000, at1, true).time, V.fmtClock(new Date(2026, 11, 21, 0, 5) / 1000, at1, false).time]);
eq('clock: days', ['Yesterday', 'Dec 19', 'Dec 31, 2025', null], [V.fmtClock(new Date(2026, 11, 20, 23, 59) / 1000, at1, true).day,
  V.fmtClock(new Date(2026, 11, 19, 1, 0) / 1000, at1, true).day, V.fmtClock(new Date(2025, 11, 31) / 1000, at1, true).day, V.fmtClock(null, at1, true)]);
const bt = V.backupGroups({ keep: 12, backups: [{ name: 'n', world: 'main', reason: 'hourly', time: '2026-12-21_17-30-00', at: at0, size: 5e7,
  compressed: true, game_version: '0.10.35.29659', play_time_h: 90.6 }] }, null, 'main', at1, true).rows[0];
eq('backups: when and details', ['Today, 5:30 PM', at0, '90.6 h played · 50 MB · game 0.10.35.29659'], [bt.when, bt.at, bt.details]);
eq('backups: no time from the server: the one in its name', '2026-12-21 17:30', V.backupGroups({ backups: [{ name: 'n', world: 'main', reason: 'hourly', time: '2026-12-21_17-30-00', size: 1 }] }, null, 'main').rows[0].when);
eq('backups: all', 4, V.backupGroups(backups, list, 'all').rows.length);
eq('backups: another world', ['2026-12-19_10-00-00_start_two'], V.backupGroups(backups, list, 'two').rows.map((r) => r.name));
eq('backups: a deleted world is marked', true, V.backupGroups(backups, list, 'gone').rows[0].gone);
eq('backups: unknown filter falls back', 'main', V.backupGroups(backups, list, 'nope').filter);
eq('backups: an extra backup after big changes', 'after big changes', V.backupGroups({ keep: 12, backups: [
  { name: '2026-12-20_10-20-00_activity__autosave_0', world: 'main', legacy: false, reason: 'activity', time: '2026-12-20_10-20-00', size: 1e8 }] },
list, '').rows[0].reason);
eq('backups: keep', 12, g.keep);
eq('backups: nothing yet', [], V.backupGroups(null, null, '').rows);

// --- settings
const settings = {
  values: { backups_on: true, backup_keep: 12, backup_every: 60, backup_compression: 2, backup_activity: true, mods: ['A-B', 'C-D-1.2.3'] },
  origin: { backups_on: { from: 'template', stored: true }, backup_keep: { from: 'webui', stored: true }, backup_every: { from: 'default', stored: false },
    backup_compression: { from: 'template', stored: true }, backup_activity: { from: 'default', stored: false }, mods: { from: 'webui', stored: true } },
  env: { backups_on: { var: 'BACKUP_KEEP', raw: '24', valid: true, value: true, differs: false },
    backup_keep: { var: 'BACKUP_KEEP', raw: '24', valid: true, value: 24, differs: true },
    backup_every: { var: 'BACKUP_EVERY', raw: '', valid: false, differs: false },
    backup_compression: { var: 'BACKUP_COMPRESSION', raw: '2', valid: true, value: 2, differs: false },
    backup_activity: { var: 'BACKUP_ACTIVITY', raw: '', valid: false, differs: false },
    mods: { var: 'MODS', raw: 'X-Y', valid: true, value: ['X-Y'], differs: true } },
  ranges: { backup_keep: [1, 1000], backup_every: [0, 100000], backup_compression: [0, 4] },
  pin: { state: 'set', from: 'webui' }, mods_installed: ['A-B'], restart_needed: true,
};
const sv2 = V.settingsView(settings);
eq('settings: rows', ['backups_on', 'backup_activity', 'backup_every', 'backup_keep', 'backup_compression', 'backup_threads'], sv2.backups.map((r) => r.key));
eq('settings: badges', ['seeded from template', 'default', 'default', 'set here', 'seeded from template', 'default'], sv2.backups.map((r) => r.badge));
eq('settings: template says (ignored)', ['', '', '', 'Template says BACKUP_KEEP=24 (ignored)', '', ''], sv2.backups.map((r) => r.templateSays));
eq('settings: use template value only where it differs', [false, false, false, true, false, false], sv2.backups.map((r) => r.useTemplate));
eq('settings: ranges', [1, 1000], [sv2.backups[3].min, sv2.backups[3].max]);
eq('settings: compression has five choices with help', [5, true], [sv2.backups[4].choices.length, sv2.backups[4].choices[0].text.startsWith('0: off')]);
eq('settings: mods', { text: 'A-B\nC-D-1.2.3', badge: 'set here', fixed: '', installed: ['A-B'], restartNeeded: true, templateSays: 'Template says MODS=X-Y (ignored)', useTemplate: true, stored: true }, sv2.mods);
eq('settings: pin', { set: true, from: 'webui' }, sv2.pin);
eq('settings: extra backup after big changes is a switch', ['bool', true], [sv2.backups[1].type, sv2.backups[1].value]);
const svF = V.settingsView({ ...settings, fixed: { backups_on: 'BACKUP_KEEP', backup_keep: 'BACKUP_KEEP', mods: 'MODS' } });
eq('settings: fixed by a variable', [['set by BACKUP_KEEP', 'BACKUP_KEEP'], ['default', ''], ['set by BACKUP_KEEP', 'BACKUP_KEEP'], ['set by MODS', 'MODS']],
  [svF.backups[0], svF.backups[1], svF.backups[3], svF.mods].map((r) => [r.badge, r.fixed]));
eq('settings: a fixed one is never sent', { set: { backup_every: 30 } }, V.serverSettingsChange({ rows: svF.backups }, { backup_keep: '99', backup_every: '30' }));
eq('settings: the note only when a variable sets one', [true, ''],
  [V.fixedNote(svF.backups).startsWith('Grayed out settings are set by variables (ENV_WINS=on).'), V.fixedNote(sv2.backups)]);
eq('settings: none yet', null, V.settingsView(null));

// --- jobs
eq('job: none', null, V.jobView(null));
eq('job: running', ['Import: mysave', true, false, 'busy'], ((j) => [j.title, j.running, j.canDismiss, j.tone])(V.jobView({ id: 1, kind: 'import', label: 'mysave', running: true })));
eq('job: import done', 'Imported as save iron-belt.', V.jobView({ id: 1, kind: 'import', label: 'x', running: false, exit: 0, result: { ok: true, id: 'iron-belt' } }).text);
eq('job: backup done', 'Made 2026-12-20_10-00-00_manual_x.', V.jobView({ id: 2, kind: 'backup', label: 'now', running: false, exit: 0, result: { ok: true, backup: '2026-12-20_10-00-00_manual_x', skipped: '' } }).text);
eq('job: backup skipped', 'No backup made: backups are off.', V.jobView({ id: 2, kind: 'backup', label: 'now', running: false, exit: 0, result: { ok: true, backup: null, skipped: 'backups are off' } }).text);
eq('job: restore as new', 'Made the new save x-restored from the backup. Load it from the Saves tab.', V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'x-restored', from_world: 'x' } }).text);
eq('job: restore over, done', 'Rolled back two.', V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'two', world: 'two', done: true } }).text);
eq('job: restore over, requested', true, V.jobView({ id: 3, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'main', world: 'main', done: false } }).text.startsWith('The roll back of main was requested'));
const jf = V.jobView({ id: 4, kind: 'import', label: 'x', running: false, exit: 2, result: { ok: false, error: 'no-room', message: 'not enough room for 12 GB' } });
eq('job: failed', ['bad', 'not enough room for 12 GB', 'no-room', true], [jf.tone, jf.text, jf.error, jf.canDismiss]);
eq('job: players connected passes the count', 3, V.jobView({ id: 5, kind: 'restore', label: 'b', running: false, exit: 4, result: { ok: false, error: 'players-connected', players: 3 } }).players);

// A job that went well shows only on the tab it belongs to; running and failed ones on every tab.
{
  const J = (kind, x) => ({ id: 1, kind, label: 'x', running: false, exit: 0, result: { ok: true }, ...x });
  const on = (j) => ['server', 'saves', 'backups', 'settings'].filter((t) => V.jobView(j, t));
  eq('job: done, its own tab only', [['saves'], ['backups'], ['backups'], ['backups']],
    [J('import'), J('backup', { result: { ok: true, backup: 'x' } }), J('restore'), J('verify')].map(on));
  const none = J('backup', { result: { ok: true, backup: null, skipped: 'backups are off' } });
  eq('job: a skipped backup did not go well: on every tab, amber', [4, 'warn'], [on(none).length, V.jobView(none, 'server').tone]);
  eq('job: running and failed ones on every tab', [4, 4, 4], [J('import', { running: true }), J('backup', { exit: 1, result: { ok: false } }),
    J('import', { result: { ok: false } })].map((j) => on(j).length));
  eq('job: titles', ['Back up save now', 'Check backup: x'], [J('backup', { label: 'now' }), J('verify')].map((j) => V.jobView(j).title));

  // Check backup: what the result means, in words. Only the program's word "damaged" says that a backup is bad.
  const C = (error, message, exit = 2) => J('verify', { exit, result: { ok: false, error, ...(message ? { message } : {}) } });
  const good = J('verify', { result: { ok: true, backup: 'x', files: 3 } });
  eq('check: good', ['ok', 'This backup is good: everything in it is exactly as it was when the backup was made. You can use it.'], ((v) => [v.tone, v.text])(V.jobView(good)));
  const bad = C('damaged', 'Backups: x.tar.zst does not match its own list of files (damaged)');
  const advice = 'This backup is damaged and cannot be used. Your saves are separate files and are not changed by this. The disk your backups are on may be failing: look at it (Unraid: Main tab, '
    + 'errors and SMART) and check the other backups too. What the check found: ';
  eq('check: damaged: what now, and what was found', ['bad', `${advice}x.tar.zst does not match its own list of files (damaged)`, 'damaged'], ((v) => [v.tone, v.text, v.error])(V.jobView(bad)));
  eq('check: damaged, found by a restore: the same advice', ['bad', `${advice}x is damaged`], ((v) => [v.tone, v.text])(V.jobView(J('restore', { exit: 2, result: { ok: false, error: 'damaged', message: 'Backups: x is damaged' } }))));
  eq('check: a file too many is not a failing disk', 'x holds Thumbs.db', V.jobView(C('refused', 'x holds Thumbs.db')).text);
  const other = [['refused', 'The check was stopped.'], ['refused', "Backups: no backup named 'x' in /backups."], ['io', 'dsp-backup gave no answer (exit -9); the container log says why'], ['busy', '']].map((x) => C(...x));
  eq('check: anything else says nothing about the backup', ['The check was stopped.', "Backups: no backup named 'x' in /backups.", 'dsp-backup gave no answer (exit -9); the container log says why',
    'Another change is under way; try again in a moment.'], other.map((j) => V.jobView(j).text));
  eq('check: damaged and the others on every tab', [4, 4, 4, 4, 4], [bad, ...other].map((j) => on(j).length));
  // Which backup it was: the day and time of its row, and what the program calls it.
  const at = Date.UTC(2026, 11, 20, 12) / 1000, there = { backups: [{ name: 'a', world: 'main', at, reason: 'hourly' }, { name: 'b', world: '', time: '2026-12-19_10-32-55', reason: 'hourly' }] };
  const named = (label, x = {}) => V.jobBackup({ ...good, label, ...x }, there, at + 60, false), row = V.backupGroups(there, null, 'all', at + 60, false).rows;
  eq('check: named as its row is', [row[0].when, row[1].when, '2026-12-19 10:32'], [named('main/a'), named('b'), named('b')]);
  eq('check: not in the list, no list, another long action: no name', ['', '', '', ''], [named('main/x'), V.jobBackup(good, null), V.jobBackup(null, there), named('main/a', { kind: 'import' })]);
  eq('check: the title, and the file', [['Check backup: Yesterday, 5:12', 'x'], ['Check backup: x', '']], [V.jobView(good, 'backups', 'Yesterday, 5:12'), V.jobView(good, 'backups', '')].map((v) => [v.title, v.file]));
  // The line under the tabs, when what this page asked for has ended. A check always tells how it went: its button may be far below the card.
  eq('note: a check', [['The backup you checked is good.', 'ok'], ['The backup you checked is damaged. What to do now is at the top of the Backups tab.', 'bad'], ['The check was stopped.', '']],
    [good, bad, other[0]].map((j) => V.jobNote(j, 'backups')));
  eq('note: a check, by the time of its backup', ['The backup from yesterday, 5:01 AM is good.', 'The backup from Dec 20, 17:30 is damaged. What to do now is at the top of the Backups tab.'],
    [V.jobNote(good, 'backups', 'Yesterday, 5:01 AM')[0], V.jobNote(bad, 'saves', 'Dec 20, 17:30')[0]]);
  const made = J('backup', { result: { ok: true, backup: 'x' } });
  eq('note: a backup, where its card does not show', [['', 'ok'], ['Backup made: x.', 'ok'], ['', 'ok'], ['', 'ok']],
    [V.jobNote(made, 'backups'), V.jobNote(made, 'server'), V.jobNote(none, 'server'), V.jobNote(J('backup', { exit: 1, result: { ok: false } }), 'server')]);
}

// --- the live line under the Server log
{
  const L = (state, x = {}, n = now) => V.liveLine(S(state, { status: { state, detail: '', since: now - 12, step_since: now - 95, ...x } }), n);
  eq('live: gone while it runs, or with nothing reported', [null, null, null], [L('server-running'), V.liveLine(S(null), now), V.liveLine(null, now)]);
  eq('live: the detail and the time', { text: 'Saving before the switch...', still: false, time: '12 s' }, L('switching', { detail: 'Saving before the switch' }));
  eq('live: one set of dots', ['Loading x (130 MB)...', 'Closing Steam...', 'Closing Steam...'], ['Loading x (130 MB)...', 'Closing Steam…', 'Closing Steam.'].map((detail) => L('server-loading', { detail }).text));
  eq('live: no detail, the state in words', 'Switching saves...', L('switching').text);
  eq('live: a percentage counts from the start of the step', '1 min 35 s', L('game-update', { detail: '40% of 1.9 GB' }).time);
  eq('live: waiting for somebody: no dots, no clock', { text: 'No save could be loaded', time: '', still: true }, L('needs-attention', { detail: 'x' }));
  eq('live: no or future since', ['', ''], [L('switching', { since: null }).time, L('switching', { since: now + 60 }).time]);
}

// --- how much the backups take (the line under Backups to keep)
{
  const MB = 1e6;
  const mk1 = (sizes, x = {}) => sizes.map((size, i) => ({ name: `b${i}`, world: 'main', reason: 'hourly', compressed: true,
    time: `2026-12-20_${String(23 - i).padStart(2, '0')}-00-00`, size: size * MB, ...x }));   // newest first
  const K = (list, x = {}) => V.keepEstimate({ list, world: 'main', active: 'main', name: 'Main', keep: 12, extras: true, compressed: true, free: 100e9, ...x });
  eq('keep: none yet', { text: 'Main: no backups yet. The estimate comes with the first one. 100.0 GB is free on that disk.', low: false }, K([]));
  eq('keep: one (12, the 3 extra and the one before an update)', { text: 'Main: 1 backup, 100 MB now. Keeping 12, plus 3 after big changes and 1 before an update: about 1.6 GB. 100.0 GB is free on that disk.', low: false }, K(mk1([100])));
  eq('keep: the extra ones off', true, K(mk1([100]), { extras: false }).text.includes('Keeping 12 and 1 before an update: about 1.3 GB.'));
  // 4 backups, 3 MB more each: the middle of the newest three is 106; 8 to come: 16 x 106 + 3 x (1 + ... + 8) = 1804.
  eq('keep: a trend', true, K(mk1([109, 106, 103, 100])).text.includes('about 1.8 GB (growing about 3 MB a backup).'));
  eq('keep: one odd backup does not set the size', true, K(mk1([1, 100, 100])).text.includes('about 1.6 GB.'));
  eq('keep: too few, or of one size: no trend', [false, false], [K(mk1([109, 106, 103])), K(mk1([5, 5, 5, 5, 5]))].map((e) => /growing/.test(e.text)));
  eq('keep: a trend needs timed backups', false, /growing/.test(K(mk1([109, 106, 103, 100], { reason: 'manual' })).text));
  eq('keep: shrinking counts as no growth', [false, true], ((t) => [/growing|-/.test(t), t.includes('about 1.6 GB.')])(K(mk1([97, 100, 103, 106])).text));
  // Another level: one jump down between two steady runs is not a trend, and the newest ones set the size.
  eq('keep: compression changed to another level', [true, true], ((t) => [t.includes('about 808 MB'), t.includes('growing about 1 MB')])(K(mk1([53, 52, 51, 102, 101, 100, 99]), { keep: 14, extras: false }).text));
  const plain = [...mk1([100]), ...mk1([400, 400, 400], { compressed: false }).map((b) => ({ ...b, time: `2026-12-19${b.time.slice(10)}` }))];
  eq('keep: compression turned on: only those like the newest one count', true, K(plain).text.includes('about 1.6 GB.'));
  eq('keep: compression changed, no backup since', [true, false], [K(mk1([100]), { compressed: false }), K(mk1([100]))].map((e) => /Compression was changed/.test(e.text)));
  const two = [...mk1([100]), ...mk1([500, 500], { world: 'two' }), ...mk1([7], { world: '' })];
  eq('keep: all saves: the running one grows, the others stay', 'All saves: 4 backups, 1.1 GB now. Keeping 12, plus 3 after big changes and 1 before an update of Main, and the other saves\' as they are: about 2.6 GB. 100.0 GB is free on that disk.',
    K(two, { world: 'all' }).text);
  eq('keep: all saves, none runs', 'All saves: 4 backups, 1.1 GB now. 100.0 GB is free on that disk.', K(two, { world: 'all', active: '' }).text);
  eq('keep: another save', true, K(two, { world: 'two', name: 'Two' }).text.startsWith('Two: 2 backups, 1.0 GB now.'));
  eq('keep: unknown disk', { text: 'Main: 1 backup, 100 MB now. Keeping 12, plus 3 after big changes and 1 before an update: about 1.6 GB.', low: false }, K(mk1([100]), { free: undefined }));
  eq('keep: another save gets no new ones, and is never amber', { text: 'Two: 2 backups, 1.0 GB now. It gets new backups only while it runs. 100 MB is free on that disk.', low: false },
    K(two, { world: 'two', name: 'Two', keep: 100, free: 1e8 }));
  // What they take now counts as room, and one more is written before the oldest goes. The server keeps 5 GB free here:
  // 1.6 GB (and 0.1) against 6.5 + 0.1 - 5, then 6.6 + 0.1 - 5.
  const fit = (free, reserve) => ((e) => [e.low, / That leaves too little room/.test(e.text), /no room for the next one/.test(e.text)])(K(mk1([100]), { free, reserve }));
  eq('keep: the room the server keeps free counts', [[true, true, false], [false, false, false]], [fit(6.5e9, 5e9), fit(6.6e9, 5e9)]);
  eq('keep: the server already skips the next one', [true, false, true], fit(5.05e9, 5e9));
  const first = (world) => V.keepEstimate({ list: [], world, active: 'm', name: 'M', keep: 12, extras: true, compressed: true, free: 7e9, reserve: 10e9 });
  eq('keep: no backups yet and no room for the first one', [true, true, true, false], [first('m').low, first('m').text.endsWith('point Backups at a bigger disk.'), first('all').low, first('old').low]);
  eq('keep: the review\'s case: 7 GB free of 200', [true, true], ((e) => [e.low, e.text.includes('7.0 GB is free on that disk; the server keeps 10.0 GB free. There is no room')])(K(mk1([545, 542, 539, 536]), { free: 7e9, reserve: 10e9 })));
  // Without that number: amber when the server would warn (space_warning): less than half of a small disk's room left.
  eq('keep: too little room left', [[true, true, false], [false, false, false]], [fit(3.0e9), fit(3.4e9)]);
  eq('keep: nothing sensible typed', ['Main: 1 backup, 100 MB now.', 'Main: 1 backup, 100 MB now.'], [NaN, 0].map((keep) => K(mk1([100]), { keep, free: null }).text));
  eq('keep: no list', false, K(null).low);
}

// --- what Auto gives (settings.cpus)
{
  const cpus = { allowed: 32, host: 32, workers_auto: 31, backup_threads_auto: 8 };
  const pairs = (n, by = n) => Array.from({ length: n }, (_, i) => [i, i + by]), W = (c) => V.autoNow('workers', c);
  eq('auto now', ['Auto now: all 32 CPU threads.', 'Auto now: 8 of 32 CPU threads.', ''], ['workers', 'backup_threads', 'stop_wait'].map((k) => V.autoNow(k, cpus)));
  eq('auto now: one CPU thread', ['Auto now: the 1 CPU thread this container may use.', 'Auto now: 1 of 1 CPU thread.'],
    ['workers', 'backup_threads'].map((k) => V.autoNow(k, { allowed: 1, host: 8, workers_auto: 1, backup_threads_auto: 1 })));
  eq('auto now: in cores', ['Auto now: all 16 cores (32 CPU threads).', 'Auto now: all 12 cores.', 'Auto now: 1 core (2 CPU threads).'], [W({ ...cpus, cores: pairs(16) }),
    W({ allowed: 12, host: 12, cores: pairs(12).map(([a]) => [a]) }), W({ allowed: 2, host: 2, cores: [[0, 1]] })]);
  eq('auto now: only a part of the host', ['Auto now: the 4 cores (8 CPU threads) this container may use.', 'Auto now: the 1 core this container may use.'],
    [W({ allowed: 8, host: 32, cores: pairs(4, 16) }), W({ allowed: 1, host: 32, cores: [[3]] })]);
  eq('auto now: a CPU limit, whatever the cores are', 'Auto now: as much as 4 CPU threads (this container has a CPU limit).', W({ allowed: 4, host: 32, quota: true, cores: pairs(16) }));
  eq('auto now: some of them isolated on the host', 'Auto now: the 4 cores (8 CPU threads) that the host does not keep isolated.', W({ allowed: 16, host: 16, cores: pairs(4, 8), isolated: [4, 5, 6, 7, 12, 13, 14, 15] }));
  eq('auto now: all of them isolated', 'Auto now: 4 CPU threads, all isolated by the host (Unraid: Settings > CPU Pinning > CPU Isolation). A game spread over isolated cores ends up on one of them.',
    W({ allowed: 4, host: 8, cores: [], isolated: [4, 5, 6, 7] }));
  eq('auto now: a CPU limit is named', 'Auto now: 1 of 8 CPU threads (this container has a CPU limit).', V.autoNow('backup_threads', { allowed: 8, quota: true, backup_threads_auto: 1 }));
  eq('auto now: not known, no line', ['', ''], [undefined, {}].map(W));
  eq('auto now: on the rows', ['', 'Auto now: 8 of 32 CPU threads.'], [settings, { ...settings, cpus }].map((x) => V.settingsView(x).backups[5].live));
  const T = (backup_threads) => V.settingsView({ ...settings, values: { ...settings.values, backup_threads } }).backups;
  eq('threads: the field', [{ mode: 'auto', number: '' }, { mode: 'auto', number: '' }, { mode: 'number', number: '4' }], [undefined, 'auto', '4'].map((x) => T(x)[5].value));
  const save = (mode, number, was = 'auto') => V.serverSettingsChange({ rows: T(was) }, { backup_threads: { mode, number } });
  eq('threads: saved as text', [{ set: { backup_threads: '8' } }, { set: { backup_threads: 'auto' } }, { error: '' }], [save('number', '08'), save('auto', '', '4'), save('auto', '')]);
  eq('threads: 1 to 64', ['backup_threads', 'backup_threads', 'backup_threads', undefined], ['0', '65', '', '64'].map((n) => save('number', n).key));
  eq('backup settings: what changed only', { set: { backup_keep: 20, backup_compression: 3 } },
    V.serverSettingsChange({ rows: T('auto') }, { backups_on: true, backup_activity: true, backup_every: '60', backup_keep: '20', backup_compression: '3' }));
  eq('backup settings: a bad number', 'Backups to keep: a whole number from 1 to 1000', V.serverSettingsChange({ rows: T('auto') }, { backup_keep: '0' }).error);
}

// --- wording: users say save, not world (ids and the API keep world)
eq('wording: needs attention', ['No save could be loaded', 'Saves'], (([b]) => [b.title, b.actions[1].label])(na));
eq('wording: id rule', true, V.ID_RULE.startsWith("A save's id"));
eq('wording: backups filter', 'All saves', g.options[g.options.length - 1].label);
eq('wording: keep per save', true, sv2.backups[3].help.startsWith('Per save'));
eq('wording: switching', 'Switching saves', V.goingView({ now, status: { state: 'switching' } }).title);
{
  // Every string the views give the page, but ids, names from the test data and the API's own keys.
  const texts = [];
  const walk = (x, key) => {
    if (typeof x === 'string') { if (!['id', 'name', 'ref', 'world', 'worldName'].includes(key) && !x.includes('Main world')) texts.push(x); }
    else if (Array.isArray(x)) x.forEach((y) => walk(y, key));
    else if (x && typeof x === 'object') for (const [k, v] of Object.entries(x)) walk(v, k);
  };
  walk([V.banners(S('needs-attention', { world: { active: 'b', needs_attention: { error: 'x' } } })),
    V.banners(S('switching', { status: { state: 'switching' } })), V.worldCards(list, ok), V.loadDialog(list.worlds[1], ok),
    V.backupGroups(backups, list, 'all'), V.settingsView(settings), V.can(ok, 'load', list.worlds[0]),
    V.can(ok, 'delete', list.worlds[0]), V.can(S('server-running', { world: { active: 'main', request: { to: 'two' } } }), 'load', list.worlds[1]),
    V.serverView(S('server-running'), now, list), V.jobView({ id: 1, kind: 'restore', label: 'b', running: false, exit: 0, result: { ok: true, id: 'x' } })], '');
  eq('wording: no "world" in any shown text', [], texts.filter((t) => /world/i.test(t)));
}

// --- game speed and uptime (state.speed from dsp-web)
eq('speed: not running', '', V.speedText(null));
eq('speed: not known yet', 'not known yet (it needs two autosaves of this run)', V.speedText({ ups: null, paused: false, at: null }));
eq('speed: paused', 'paused (nobody connected)', V.speedText({ ups: 0, paused: true, at: now }));
const at = new Date(now * 1000);
const hhmm = `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
eq('speed: full', `about 60 ticks per second (60 is full speed), from the last two autosaves, ${hhmm}`, V.speedText({ ups: 59.8, paused: false, at: now }, 1, now));
eq('speed: slow, one decimal', true, V.speedText({ ups: 7.04, paused: false, at: now }).startsWith('about 7 ticks'));
eq('speed: slower', true, V.speedText({ ups: 4.26, paused: false, at: now }).startsWith('about 4.3 ticks'));
const run = V.serverView(S('server-running', { players: 1, speed: { ups: 30, paused: false, at: now, running_since: now - 3 * 3600 - 20 * 60 } }), now, list);
eq('server: game speed line', true, run.speed.startsWith('about 30 ticks per second'));
eq('server: running for', true, run.uptime.startsWith('3 h 20 min (since '));
eq('server: no speed while loading', ['', ''], ((v) => [v.speed, v.uptime])(V.serverView(S('server-loading'), now, list)));
// Nobody connected: Nebula pauses the game and no autosave comes, so the last number is shown as an old one.
eq('speed: nobody connected, last measured', `paused while nobody is connected (last measured: about 60 ticks per second, ${hhmm})`,
  V.speedText({ ups: 59.8, paused: false, at: now }, 0, now));
eq('speed: nobody connected, nothing measured', 'paused while nobody is connected', V.speedText({ ups: null, paused: false, at: null }, 0, now));
eq('speed: an old measurement has its date', true, V.speedText({ ups: 59.8, paused: false, at: now - 2 * 86400 }, 0, now)
  .endsWith(`, ${V.fmtWhen(now - 2 * 86400)})`));
eq('speed: players connected', true, V.speedText({ ups: 59.8, paused: false, at: now }, 2, now).startsWith('about 60 ticks'));
const idle = V.serverView(S('server-running', { players: 0, speed: { ups: 57, paused: false, at: now - 3600, running_since: now - 7200 } }), now, list);
eq('server: speed with nobody connected', true, idle.speed.startsWith('paused while nobody is connected (last measured: about 57'));
// --- the players and game speed contract (docs/how-it-works.md): 1.1 sends the count, a later stats plugin adds rows.
eq('players: an object counts', 3, V.playerCount({ players: { count: 3, source: 'connections' } }));
eq('players: a bare number counts', 2, V.playerCount({ players: 2 }));
eq('players: none while not running', null, V.playerCount({ players: null }));
eq('players card: count only, no names in the log yet', { count: '2', rows: [], note: 'No names in the game\'s log yet.', source: 'connections' },
  V.playersCard({ count: 2, source: 'connections' }));
eq('players card: nobody', 'Nobody connected.', V.playersCard({ count: 0, source: 'connections' }).note);
eq('players card: not running', { count: '–', rows: [], note: 'Shown while the server runs.', source: '' }, V.playersCard(null));
eq('players card: a list from the plugin, known values first, then any others',
  { count: '2', rows: [{ name: 'Matt', values: ['18 ms', 'Eta Lupi III', 'building', 'zz mecha 3'] }, { name: 'Sam', values: ['42 ms', 'in space'] }], note: '', source: 'plugin' },
  V.playersCard({ count: 2, source: 'plugin', list: [{ name: 'Matt', ping_ms: 18.2, planet: 'Eta Lupi III', status: 'building', zz: 'mecha 3', nested: { x: 1 } }, { name: 'Sam', ping_ms: 42, planet: 'in space' }] }));
eq('players card: other keys show with their name, a true flag as its name',
  [{ name: 'Ann', values: ['afk', 'deaths 3', 'last planet Lupus II'] }],
  V.playersCard({ count: 1, source: 'plugin', list: [{ name: 'Ann', deaths: 3, afk: true, muted: false, last_planet: 'Lupus II' }] }).rows);
{
  const odd = { toString: 1, valueOf: 1 };
  let out = null, err = null;
  try {
    out = [V.playersCard({ count: 1, source: 'plugin', list: [{ name: odd, planet: { a: 1 }, ping_ms: 'x', status: odd, ups: NaN, x: odd }, { name: 42, ping_ms: NaN }] }),
      V.speedCard({ ups: 60, at: now, history: [], planets: [{ name: { a: 1 }, ups: 'z' }, { name: 'P', ups: null }] }, 1, now, true)];
  } catch (e) { err = String(e); }
  eq('rows: values of the wrong type do not break the view', null, err);
  const shown = JSON.stringify(out);
  eq('rows: no NaN, null or [object Object] shown', false, /NaN|null UPS|object Object/.test(shown));
  eq('rows: wrong types are left out', [{ name: '', values: [] }, { name: '42', values: [] }], out && out[0].rows);
  eq('planets: wrong types are left out', [{ name: '', values: [] }, { name: 'P', values: [] }], out && out[1].planets);
}
// Names from the game's log (dsp-web PlayerLog): playing and joining rows, "since HH:MM", the count from the network.
{
  const t = now - 600;
  const hm = (x) => (V.fmtWhen(x).slice(0, 10) === V.fmtWhen(now).slice(0, 10) ? V.fmtWhen(x).slice(11) : V.fmtWhen(x));
  const pc = V.playersCard({ count: 2, source: 'log', log: { playing: 1, joining: 1 }, list: [
    { name: 'Matt', status: 'playing', since: t }, { name: '', status: 'joining', since: now - 5 }] }, now);
  eq('players card: names from the log', { count: '2', rows: [{ name: 'Matt', values: [`since ${hm(t)}`] },
    { name: '', values: [`since ${hm(now - 5)}`], joining: true }], note: '', source: 'log' }, pc);
  eq('players card: a replayed entry has no since', [{ name: 'Old', values: [] }],
    V.playersCard({ count: 1, source: 'log', list: [{ name: 'Old', status: 'playing', since: null }] }, now).rows);
  eq('players card: since on another day shows the date', `since ${V.fmtWhen(now - 3 * 86400)}`,
    V.playersCard({ count: 1, list: [{ name: 'A', status: 'playing', since: now - 3 * 86400 }] }, now).rows[0].values[0]);
  const mm = V.playersCard({ count: 3, source: 'log', log: { playing: 1, joining: 0 }, list: [{ name: 'Matt', status: 'playing' }] }, now);
  eq('players card: log and network differ: the count is the network\'s, both shown', ['3', 1,
    'The game\'s log lists 1, the network shows 3 connected; the count is the network\'s.'], [mm.count, mm.rows.length, mm.note]);
  eq('players card: list but nobody connected', ['0', 1], ((c) => [c.count, c.rows.length])(
    V.playersCard({ count: 0, source: 'log', list: [{ name: 'Ghost', status: 'playing' }] }, now)));
  eq('players card: empty list, nobody', { count: '0', rows: [], note: 'Nobody connected.', source: 'connections' },
    V.playersCard({ count: 0, source: 'connections', list: [] }, now));
  const evil = '<img src=x onerror=alert(1)>&"\'' + 'x'.repeat(40);
  const ev = V.playersCard({ count: 1, source: 'log', list: [{ name: evil, status: 'playing', since: 'soon' }] }, now).rows[0];
  eq('players card: a name is kept as plain text, cut at 32', [evil.slice(0, 32), []], [ev.name, ev.values]);
  eq('players card: a plugin status other than playing/joining still shows', [{ name: 'B', values: ['building'] }],
    V.playersCard({ count: 1, source: 'plugin', list: [{ name: 'B', status: 'building' }] }, now).rows);
  eq('server view: the players card gets the names', ['Matt'], V.serverView(S('server-running', { players: { count: 1,
    source: 'log', list: [{ name: 'Matt', status: 'playing', since: now }] } }), now, list).playersCard.rows.map((r) => r.name));
}
eq('players card: junk in the list is skipped', [], V.playersCard({ count: 1, list: [null, 5, 'x'] }).rows);
const sc = V.speedCard({ ups: 59.94, paused: false, at: now, history: [60, 59.8, 'x', 59.9] }, 2, now, true);
eq('speed card: one decimal, the line, the history', ['59.9', 'UPS', `Full speed is 60 · from the last two autosaves, ${hhmm}`, [60, 59.8, 59.9], []],
  [sc.value, sc.unit, sc.line, sc.history, sc.planets]);
eq('speed card: planets from the plugin', [{ name: 'Eta Lupi III', values: ['57.8 UPS', 'load factory'] }, { name: 'Lupus II', values: ['60.0 UPS'] }],
  V.speedCard({ ups: 60, at: now, history: [], planets: [{ name: 'Eta Lupi III', ups: 57.8, load: 'factory' }, { name: 'Lupus II', ups: 60 }] }, 1, now, true).planets);
eq('speed card: nobody connected', ['Paused', true, `Nebula pauses the game while nobody is connected · last measured 57 UPS, ${hhmm}`],
  ((c) => [c.value, c.dim, c.line])(V.speedCard({ ups: 57, at: now }, 0, now, true)));
eq('speed card: not known yet', ['–', 'Not known yet: it needs two autosaves of this run.'], ((c) => [c.value, c.line])(V.speedCard({ ups: null, at: null }, 1, now, true)));
eq('speed card: not running', ['–', 'Shown while the server runs.'], ((c) => [c.value, c.line])(V.speedCard(null, null, now, false)));
eq('speed card: paused', 'Paused', V.speedCard({ ups: 0, paused: true, at: now }, 1, now, true).value);
eq('spark: needs two values', '', V.sparkPoints([60]));
eq('spark: steady is a flat middle line', '0,20.0 200,20.0 400,20.0', V.sparkPoints([60, 60, 60]));
eq('spark: a drop goes down', true, ((p) => Number(p.split(' ')[1].split(',')[1]) > 20)(V.sparkPoints([60, 40, 60])));
eq('save card: seed, stars, size, autosave', { name: 'Main world', id: 'main', facts: `seed 123 · 64 stars · 250 MB · autosaved ${hhmm}` },
  V.saveCard('main', list.worlds[0], { at: now }, now));
eq('save card: a new game, seed from world.json', 'seed 777 · 64 stars', V.saveCard('fresh', { id: 'fresh', name: 'fresh', has_save: false, galaxy_seed: 777, star_count: 64, save: null }, null, now).facts);
eq('save card: a new game, nothing known', 'a new game: no save yet', V.saveCard('fresh', { id: 'fresh', name: 'fresh', has_save: false, save: null }, null, now).facts);
eq('save card: none', 'No save is running.', V.saveCard('', null, null, now).facts);
const hv = V.headerView(S('server-running', { versions: { image: '1.1.0', game: '0.10.35.29659', nebula: '0.9.27' },
  speed: { running_since: now - 3 * 3600 - 12 * 60 }, backup: { every: 60, due: now + 22 * 60 } }), now, 'tower');
eq('header: facts, versions, badge', { facts: 'tower · port 8469 · up 3h 12m · next backup in 22 min', image: 'dsp-nebula 1.1.0', nebula: 'Nebula 0.9.27 · for DSP 0.10.35.29659', badge: { label: 'Running', tone: 'ok' } }, hv);
// The game port: the setting (state.join_port) wins over the game's own port; the header and the Server tab use it.
eq('brand: only dev-... is a dev build', [true, false, false, false, false, false],
  ['dev-cc0893c', '1.2.0', '', 'my-dev-build', null, 7].map((image) => V.brandView({ versions: { image } }).dev));
eq('brand: before the first answer', false, V.brandView(null).dev);
eq('brand: the tab says it too', ['DEV · DSP Nebula server', 'DSP Nebula server'], ['dev-1', '1.2.0'].map((image) => V.brandView({ versions: { image } }).title));
eq('brand: gold and blue marks', [true, true], [['dev-1', 'ffd75e'], ['1.2.0', '38c8ff']].map(([image, c]) => {
  const i = V.brandView({ versions: { image } }).icon; return i.startsWith('data:image/svg+xml,') && i.includes(`%23${c}`) && !/[#"\n]/.test(i); }));
eq('header: the game port', 'tower · port 8460', V.headerView(S('server-starting', { port: 8469, join_port: 8460 }), now, 'tower').facts);
eq('game port: setting, game port, default', [8460, 8470, 8469, 8469],
  [V.joinPort({ port: 8469, join_port: 8460 }), V.joinPort({ port: 8470 }), V.joinPort(null), V.joinPort({ port: 0, join_port: 'x' })]);
eq('server: the card port is the game port', 8460, V.serverView(S('server-running', { join_port: 8460 }), now, null).port);
eq('join: address, copyable', { address: '192.168.1.10:8460', port: 8460, copyable: true },
  ((j) => ({ address: j.address, port: j.port, copyable: j.copyable }))(V.joinView({ port: 8469, join_port: 8460 }, '192.168.1.10')));
eq('join: a host name', 'tower.local:8469', V.joinView({ port: 8469 }, 'tower.local').address);
eq('join: IPv6 in brackets', '[fd00::5]:8469', V.joinView({ port: 8469 }, 'fd00::5').address);
eq('join: localhost is not an address for players', [false, '<server IP>:8469'],
  ((j) => [j.copyable, j.address])(V.joinView({ port: 8469 }, 'localhost')));
eq('join: 127.0.0.1 and [::1] too', [false, false],
  [V.joinView(null, '127.0.0.1').copyable, V.joinView(null, '[::1]').copyable]);
eq('join: a name gets the proxy hint, an IP does not', [true, false, false],
  [/proxy/.test(V.joinView(null, 'dsp.example.com').note), /proxy/.test(V.joinView(null, '192.168.1.10').note),
    /proxy/.test(V.joinView(null, 'fd00::5').note)]);
eq('join: note says Join Game', true, /Join Game/.test(V.joinView(null, '10.0.0.2').note));
eq('header: backup due', 'next backup at the next autosave', V.headerView(S('server-running', { backup: { every: 60, due: null } }), now, 'h').facts.split(' · ').pop());
eq('header: badges', ['Starting', 'Switching', 'Needs attention', 'Stopped', 'Stopped', 'Needs attention'],
  [S('server-loading'), S('switching'), S('needs-attention'), S('waiting-for-nebula'), null, S('failed')].map((x) => V.headerView(x, now, 'h').badge.label));
{ // Backups that were due could not be made: since when, why, and what helps.
  const skipped = (x) => V.banners(S('server-running', { backup_skipped: x })).map((b) => [b.id, b.tone, b.title, b.text]);
  const help = 'Free some room, keep fewer backups, or choose another folder for them. Lowering "Backups to keep" makes room at the next backup.';
  eq('backups skipped: the banner', [['backup-skipped', 'warn', `No backup could be made since ${hhmm}`, `The last one was skipped: the backups disk has only 3.0 GB free. ${help}`]],
    skipped({ since: now, at: now + 3600, why: 'the backups disk has only 3.0 GB free' }));
  eq('backups skipped: another day, no reason', [`No backup could be made since ${V.fmtWhen(now - 3 * 86400)}`, help], skipped({ since: now - 3 * 86400, at: now, why: '' })[0].slice(2));
  eq('backups skipped: which advice goes with which reason', ['room', 'room', 'folder', 'folder'], ['it would leave less than 5.0 GB free on the disk the game saves to',
    'No space left on device', 'cannot use the backups folder (Permission denied)', 'Read-only file system'].map((why) => /Check the Backups folder/
    .test(skipped({ since: now, at: now, why })[0][3]) ? 'folder' : 'room'));
  eq('backups skipped: none', [[], []], [skipped(null), skipped(undefined)]);
}
{ // A backup that does not end: since when, and what to look at.
  const slow = (x) => V.banners(S('server-running', { backup_slow: x })).map((b) => [b.id, b.tone, b.title, b.text]);
  eq('a backup that does not end: the banner', [['backup-slow', 'warn', 'A backup does not end', `It began ${hhmm}, and no other one is made until it is done. `
    + 'Does the disk with the Backups folder still answer? If it does, restart the container: the next backup begins anew.']], slow({ since: now }));
  eq('a backup that does not end: none', [[], []], [slow(null), slow(undefined)]);
}
{ // The container gives no answer: nothing in the header says that it runs, and a banner says from when the page is.
  const s = S('server-running', { speed: { running_since: now - 7200 }, backup: { every: 60, due: now + 600 } });
  eq('header: no answer', ['h · port 8469', { label: 'No answer', tone: 'warn' }], ((x) => [x.facts, x.badge])(V.headerView(s, now, 'h', true)));
  eq('header: no answer during a switch', 'No answer', V.headerView(S('switching'), now, 'h', true).badge.label);
  eq('lost: the banner names the time of the last answer', ['warn', true], ((b) => [b.tone, b.text.startsWith(`This page shows how things were at ${hhmm}. `)])(V.lostBanner(s, now + 60)));
  eq('lost: and its date on another day', true, V.lostBanner(s, now + 3 * 86400).text.includes(`were at ${V.fmtWhen(now)}. `));
}
eq('header: no versions yet', ['dsp-nebula', ''], ((x) => [x.image, x.nebula])(V.headerView(S('server-starting'), now, 'h')));
eq('fmtShort', ['1m', '45m', '3h 12m', '2d 4h', ''], [10, 2700, 11520, 187200, -1].map(V.fmtShort));
eq('server view: the three cards', ['59.9', 'Main world', '2'], ((v) => [v.speedCard.value, v.saveCard.name, v.playersCard.count])(
  V.serverView(S('server-running', { players: { count: 2, source: 'connections' }, speed: { ups: 59.9, at: now, history: [] } }), now, list)));
eq('server view: no cards data while loading', ['–', '–'], ((v) => [v.speedCard.value, v.playersCard.count])(V.serverView(S('server-loading'), now, list)));
// The tab's redraw key: the clock alone (every poll) does not redraw it; the minute and real changes do.
const k0 = V.tabKey('saves', { now: 600, rev: 1 }, null);
eq('tabKey: same minute, no redraw', k0, V.tabKey('saves', { now: 659, rev: 1 }, null));
eq('tabKey: next minute redraws', false, k0 === V.tabKey('saves', { now: 660, rev: 1 }, null));
eq('tabKey: a change redraws', false, k0 === V.tabKey('saves', { now: 600, rev: 2 }, null));
eq('tabKey: no state', JSON.stringify(['server', null]), V.tabKey('server', null));
eq('fmtDuration', ['1 min', '45 min', '2 h', '3 h 5 min', '1 day', '2 days 4 h', ''], [10, 2700, 7200, 11100, 86400, 187200, -1].map(V.fmtDuration));

// --- the Server log panel
eq('log: loading', { lines: [], empty: 'Loading…' }, V.logView(null, 'server'));
eq('log: server lines', { lines: ['[10:00:00] a', 'b'], empty: '' }, V.logView({ server: ['[10:00:00] a', 'b'], game: [] }, 'server'));
eq('log: game empty', 'The game has not written anything yet.', V.logView({ server: ['x'], game: [] }, 'game').empty);
eq('log: server empty', 'Nothing logged yet.', V.logView({ server: [], game: [] }, 'server').empty);
eq('bundle name: from the header', 'dsp-nebula-logs-1.2.1-20261221-101500Z.tar.gz',
  V.bundleFileName('attachment; filename="dsp-nebula-logs-1.2.1-20261221-101500Z.tar.gz"'));
eq('bundle name: nothing odd gets through', 'dsp-nebula-logs.tar.gz', V.bundleFileName('attachment; filename="../x/evil.tar.gz"'));
eq('bundle name: no header', 'dsp-nebula-logs.tar.gz', V.bundleFileName(null));
eq('download logs: with write access', true, V.can(S('server-running'), 'logs').ok);
eq('download logs: read-only', false, V.can(S('server-running', { auth: auth({ pin_set: true, writable: false, why_readonly: 'pin' }) }), 'logs').ok);
eq('log: needs the PIN', { lines: [], empty: 'Enter the PIN to see the log.' }, V.logView({ ok: false, error: 'pin-required' }, 'server'));
eq('log: read-only address', V.READONLY.host, V.logView({ ok: false, error: 'host', message: 'x' }, 'server').empty);

// --- uploads: which files go, in which order, and why not
const P = (files, inImport, free) => V.uploadPlan(files.map(([name, size]) => ({ name, size })), inImport, free);
const up = P([['My Save.dsv', 1e9], ['My Save.server', 2e6], ['My Save.moddsv', 1e5], ['My Save.dsv.mymod', 10]], [], 50e9);
eq('upload: a whole save goes, the .dsv last', ['My Save.moddsv', 'My Save.server', 'My Save.dsv.mymod', 'My Save.dsv'].sort(), up.send.map((x) => x.name).slice().sort());
eq('upload: the .dsv is sent last', 'My Save.dsv', up.send[up.send.length - 1].name);
eq('upload: stems', ['My Save'], [...new Set(up.send.map((x) => x.stem))]);
eq('upload: total', 1e9 + 2e6 + 1e5 + 10, up.total);
const bad = P([['../x.dsv', 5], ['a/b.dsv', 5], ['.hidden.dsv', 5], ['notes.txt', 5], ['empty.dsv', 0], ['orphan.server', 5], ['ok.dsv', 5], ['ok.server', 5]], ['ok.dsv.x'], 50e9);
eq('upload: refusals', ['not a plain file name', 'not a plain file name', 'not a plain file name', 'not a file of a save (NAME.dsv, NAME.server, NAME.moddsv)', 'empty', 'no orphan.dsv with it: drop the .dsv together with it', '', ''], bad.items.map((x) => x.error));
eq('upload: a .server next to a .dsv already in the import folder', '', P([['old.server', 5]], ['old.dsv'], 50e9).items[0].error);
eq('upload: already there', 'in the import folder already', P([['x.dsv', 5]], ['x.dsv'], 50e9).items[0].error);
eq('upload: no room for it', true, P([['big.dsv', 10e9]], [], 10.5e9).items[0].error.startsWith('not enough free disk space'));
// Room for the upload, its copy at the import, and 5 GB that stays free.
eq('upload: no room for the import after it', 'not enough free disk space: 25.0 GB is needed (the upload, its copy when it is imported, and 5 GB that stays free for the game\'s saves), 24.0 GB is free',
  P([['big.dsv', 10e9]], [], 24e9).items[0].error);
eq('upload: room for it', '', P([['big.dsv', 10e9]], [], 26e9).items[0].error);
eq('upload: a file next to a save over 2 GB', 'larger than 2 GB; the files next to a save are small', P([['x.dsv', 5], ['x.server', 3e9]], [], 50e9).items[1].error);
// Files next to a save that went in while their .dsv did not.
const U = (...rows) => rows.map(([name, stem, dsv, state]) => ({ name, stem, dsv, state }));
eq('upload leftovers: none', '', V.uploadLeftovers(U(['a.server', 'a', false, 'done'], ['a.dsv', 'a', true, 'done'])));
eq('upload leftovers: the .dsv canceled', 'a.server, a.moddsv are still in saves/import without a.dsv: drop the .dsv again, or delete them there.',
  V.uploadLeftovers(U(['a.server', 'a', false, 'done'], ['a.moddsv', 'a', false, 'done'], ['a.dsv', 'a', true, 'cancelled'], ['b.dsv', 'b', true, 'done'])));
eq('upload leftovers: one', 'a.server is still in saves/import without a.dsv: drop the .dsv again, or delete it there.',
  V.uploadLeftovers(U(['a.server', 'a', false, 'done'], ['a.dsv', 'a', true, 'failed'])));
eq('upload: free unknown', '', P([['big.dsv', 10e9]], [], undefined).items[0].error);
eq('upload: nothing', { items: [], send: [], total: 0 }, V.uploadPlan([], [], 1));
// --- the save finder
const { SAVE_FOLDERS: SF } = V;
eq('os guess', ['windows', 'linux', 'phone', 'phone', 'windows', 'windows'], ['Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 'Mozilla/5.0 (X11; Linux x86_64; rv:140.0)',
  'Mozilla/5.0 (Linux; Android 15; Pixel) Mobile', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18)', 'Mozilla/5.0 (Macintosh)', undefined].map(V.guessOs));
eq('save folders: the buttons', ['Windows', 'Linux'], [SF.windows.label, SF.linux.label]);
eq('save folders', ['%USERPROFILE%\\Documents\\Dyson Sphere Program\\Save', true], [SF.windows.path, SF.linux.path.endsWith('/1366540/pfx/drive_c/users/steamuser/Documents/Dyson Sphere Program/Save')]);
// The same bytes through read_header of bin/dsp-backup and readSaveHeader.
const mk = (hv, { size = 5000, shot = 100, len = size, tick = 216000n } = {}) => {
  const b = Buffer.alloc(64);
  b.write('VFSAVE'); b.writeBigInt64LE(BigInt(len), 6); b.writeInt32LE(hv, 14);
  let p = 18 + (hv >= 7 ? 2 : 0) + (hv >= 8 ? 1 : 0);
  for (const x of [0, 10, 35, 29659].slice(0, hv >= 6 ? 4 : 3)) { b.writeInt32LE(x, p); p += 4; }
  b.writeBigInt64LE(tick, p); b.writeBigInt64LE(638000000000000000n, p + 8);
  b.writeInt32LE(shot, p + 16);
  return b;
};
const py = `import sys, struct, json, tempfile, os
from importlib.machinery import SourceFileLoader
sys.dont_write_bytecode = True
m = SourceFileLoader("b", sys.argv[1]).load_module()
out = []
for a in sys.argv[2:]:
    with tempfile.NamedTemporaryFile() as f:
        f.write(bytes.fromhex(a)); f.truncate(5000); f.flush()
        h = m.read_header(f.name)
        out.append([h["complete"], h["version"], h["tick"]] if h else None)
print(json.dumps(out))`;
const blobs = [mk(4), mk(5), mk(6), mk(7), mk(8), mk(7, { len: 0 }), mk(7, { tick: 9n }), Buffer.from('NOTASAVE'.repeat(8))];
const fromPy = JSON.parse(execFileSync('python3', ['-c', py, fileURLToPath(new URL('../bin/dsp-backup', import.meta.url)), ...blobs.map((b) => b.toString('hex'))]));
eq('header: the same as dsp-backup reads', fromPy, blobs.map((b) => { const x = V.readSaveHeader(new Uint8Array(b), 5000); return x && [x.complete, x.version, x.tick]; }));
eq('header: where the picture is', [{ start: 56, end: 156 }, { start: 57, end: 157 }], [7, 8].map((hv) => V.readSaveHeader(new Uint8Array(mk(hv)), 5000).shot));
eq('header: no picture past the end, too big, negative or empty', [null, null, null, null], [5000, 3e6, -5, 0].map((shot) => V.readSaveHeader(new Uint8Array(mk(7, { shot })), shot === 3e6 ? 9e6 : 5000).shot));
eq('header: short, empty, none', [null, null, null], [V.readSaveHeader(new Uint8Array(mk(7)).slice(0, 40), 40), V.readSaveHeader(new Uint8Array(0), 0), V.readSaveHeader(null, 0)]);
const png = (w, hh) => { const b = Buffer.alloc(24); Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]).copy(b); b.writeUInt32BE(w, 16); b.writeUInt32BE(hh, 20); return new Uint8Array(b); };
eq('picture: a PNG of a sane size only', [true, false, false, false, false], [png(480, 270), png(50000, 50000), png(0, 5), new Uint8Array(24), null].map(V.pngOk));
const F = (...rows) => rows.map(([path, mtime, size = 10]) => ({ path, mtime, size }));
const FS = (...rows) => { const r = V.folderSaves(F(...rows)); return [r.saves.map((s) => s.stem), r.more, r.elsewhere]; };
eq('finder: newest first, subfolders and other files left out', [['new', 'old'], 0, 1], FS(['Save/old.dsv', 1], ['Save/new.dsv', 5], ['Save/x/deep.dsv', 9], ['Save/notes.txt', 9], ['Save/alone.server', 9]));
eq('finder: a folder above it', [['a'], 0, 1], FS(['Documents/Dyson Sphere Program/Save/a.dsv', 5], ['Documents/other/z.dsv', 9]));
eq('finder: two users, the newest save wins', [['b'], 0, 1], FS(['Users/x/Documents/Dyson Sphere Program/Save/a.dsv', 5], ['Users/y/Documents/Dyson Sphere Program/Save/b.dsv', 9]));
eq('finder: only elsewhere, none, nothing', [[[], 0, 1], [[], 0, 0], [[], 0, 0]], [FS(['Stuff/x/a.dsv', 5]), FS(['Stuff/a.txt', 5]), FS()]);
eq('finder: names that are object keys', ['__proto__', 'constructor'], V.folderSaves(F(['Save/__proto__.dsv', 2], ['Save/constructor.dsv', 1])).saves.map((s) => s.stem));
const fset = F(['Save/_lastexit_.dsv', 9, 100], ['Save/_lastexit_.server', 9, 20], ['Save/_lastexit_.dsv.mod', 9, 5], ['Save/_autosave_0.dsv', 8, 50], ['Save/.odd.dsv', 7, 5], ['Save/none.dsv', 6, 0]);
const fl = V.folderSaves(fset).saves;
eq('finder: a save with its files', [[0, 1, 2], 125, 0], [fl[0].files, fl[0].size, fl[0].dsv]);
eq('finder: titles', ['Last exit', 'Autosave 1', '.odd', 'none'], fl.map((s) => s.title));
eq('finder: what cannot be uploaded says why', ['', '', 'not a plain file name', 'empty'], fl.map((s) => s.error));
const many = V.folderSaves(Array.from({ length: 502 }, (_, i) => ({ path: `Save/s${i}.dsv`, size: 1, mtime: i })));
eq('finder: at most 500', [500, 2, 's501'], [many.saves.length, many.more, many.saves[0].stem]);
const H = (x = {}) => ({ complete: true, old: false, version: '0.10.35.29659', tick: 216000 * 5, shot: null, ...x });
const FR = (i, head, game = '0.10.35.29659') => V.finderRow(fl[i], head, game, fset);
eq('finder row', [[V.fmtBytes(125), true, 'game 0.10.35.29659', 'with its players'], '_lastexit_.dsv', ''], ((r) => [[r.facts[0], r.facts[1].startsWith('play time '), ...r.facts.slice(2)], r.file, r.blocked])(FR(0, H())));
eq('finder row: single-player', 'single-player', FR(1, H()).facts.at(-1));
eq('finder row: blocked', ['not a Dyson Sphere Program save', 'incomplete: cut short, or the game is still writing it', 'saved with a game too old to read here',
  "saved with game 0.10.36.1, newer than the server's 0.10.35.29659", '', '', ''],
[null, H({ complete: false }), H({ old: true }), H({ version: '0.10.36.1' }), H({ version: '0.9.99.99999' }), undefined, H()].map((x) => FR(0, x).blocked));
eq('finder row: the server\'s game not known', '', FR(0, H({ version: '9.9.9.9' }), '').blocked);
eq('finder row: an empty .server has no players', 'single-player', V.finderRow(V.folderSaves(F(['Save/a.dsv', 1], ['Save/a.server', 1, 0])).saves[0], H(), '', F(['Save/a.dsv', 1], ['Save/a.server', 1, 0])).facts.at(-1));
const FT = (rows, info = { count: 5 }, busy = false) => V.finderStatus({ busy, found: rows && V.folderSaves(F(...rows)), info });
eq('finder status: nothing chosen, reading', ['', 'Reading the folder…'], [FT(null), FT([], {}, true)]);
eq('finder status: no saves', ['That folder is empty.', true, true, true, true], [FT([], { count: 0 }), FT([]).startsWith('No saves (.dsv files)'),
  FT([['S/x/a.dsv', 1]]).includes('folders inside it'), FT([], { count: 20000, cut: true }).includes('too big'), FT([], { count: 0, unreadable: true }).includes('could not be read')]);
eq('finder status: saves', '1 save found, newest first. Tick the ones to bring over. 1 more .dsv file in other folders is not listed: choose the folder that holds them.',
  FT([['S/a.dsv', 1], ['T/b.dsv', 2]]));
eq('error: upload codes', ['That file is not a Dyson Sphere Program save.', 'The upload stopped before the whole file arrived.'], [V.errorText('not-a-save', ''), V.errorText('cut-short', '')]);

// --- errors and formatters
eq('error: the server message wins', 'there is no save x', V.errorText('not-found', 'there is no save x'));
eq('error: csrf has its own text', 'Refused: reload the page and try again.', V.errorText('csrf', 'Refused: not sent by this page.'));
eq('error: known code', 'Not enough free disk space.', V.errorText('no-room', ''));
eq('error: unknown', 'Something went wrong; the container log says what.', V.errorText('zzz', ''));
eq('validId', [true, true, false, false, false, false], ['main', 'a-b_1', '-a', 'A', 'x'.repeat(41), 'a.b'].map(V.validId));
{
  const at = (h, m) => new Date(2026, 11, 23, h, m).getTime() / 1000;
  const all = () => [at(0, 7), at(9, 5), at(12, 0), at(23, 59)].map(V.fmtWhen);
  eq('fmtWhen: 24 hours', ['2026-12-23 00:07', '2026-12-23 09:05', '2026-12-23 12:00', '2026-12-23 23:59'], all());
  V.setClock(true);
  eq('fmtWhen: 12 hours', ['2026-12-23 12:07 AM', '2026-12-23 9:05 AM', '2026-12-23 12:00 PM', '2026-12-23 11:59 PM'], all());
  V.setClock(false);
}
eq('fmtBytes', ['12 kB', '860 MB', '1.2 GB', '12.5 TB', ''], [12345, 860e6, 1.2e9, 12.5e12, -1].map(V.fmtBytes));
eq('fmtAgo', ['just now', '5 min ago', '3 h ago', '2 days ago', ''], [now - 10, now - 300, now - 3 * 3600, now - 2 * 86400, 0].map((t) => V.fmtAgo(t, now)));
eq('fmtPlayTime', ['30 min', '1.5 h', '120 h', ''], [0.5, 1.5, 120, null].map(V.fmtPlayTime));

// --- Settings > Multiplayer
const MP = (m) => ({ values: {}, multiplayer: { values: { commands_on: false, auto_pause: true, invincible: false },
  passwords: { join_password: false, commands_password: false }, file: true, pending: false, restart_needed: false,
  restart: null, ...m } });
eq('mp: not loaded', null, V.multiplayerView(null, S('server-running')));
eq('mp: unreadable', { error: 'x' }, V.multiplayerView({ multiplayer: { error: 'x' } }, S('server-running')));
let mv = V.multiplayerView(MP(), S('server-running', { players: { count: 0 } }));
eq('multiplayer: advice under player commands only', [true, false, false],
  mv.switches.map((r) => /no per-player admins.*Keep player commands off and use this WebUI as the admin panel/.test(r.advice)));
eq('mp: switches', [['commands_on', false], ['auto_pause', true], ['invincible', false]], mv.switches.map((r) => [r.key, r.value]));
eq('mp: passwords not set', [['join_password', 'not set'], ['commands_password', 'not set']], mv.passwords.map((r) => [r.key, r.badge]));
eq('mp: open server warned', true, mv.passwords[0].unsetText.includes('anyone'));
eq('mp: nothing to restart', [false, false, ''], [mv.canRestartIdle, mv.canRestartNow, mv.status]);
mv = V.multiplayerView(MP({ restart_needed: true, passwords: { join_password: true, commands_password: false } }), S('server-running', { players: { count: 0 } }));
eq('mp: restart offered, nobody on', [true, true, 'Your changes apply at the next restart.', 'set'], [mv.canRestartIdle, mv.canRestartNow, mv.status, mv.passwords[0].badge]);
mv = V.multiplayerView(MP({ restart_needed: true }), S('server-running', { players: { count: 2 } }));
eq('mp: restart now needs nobody on', [true, false, '2 players are connected.'], [mv.canRestartIdle, mv.canRestartNow, mv.nowWhy]);
mv = V.multiplayerView(MP({ restart_needed: true, restart: { when: 'idle' } }), S('server-running', { players: { count: 1 } }));
eq('mp: restart requested', [false, 'idle'], [mv.canRestartIdle, mv.restart.when]);
mv = V.multiplayerView(MP({ file: false, pending: true }), S('server-starting'));
eq('mp: before the first start', [true, false], [mv.status.includes('first start'), mv.canRestartNow]);
mv = V.multiplayerView(MP(), S('server-running'));
eq('mp: change nothing', { error: '' }, V.multiplayerChange(mv, { commands_on: false, auto_pause: true, invincible: false, join_password: '', commands_password: '' }));
eq('mp: commands without a password', 'Set a password for player commands, or leave them off.', V.multiplayerChange(mv, { commands_on: true }).error);
eq('mp: commands with a password', { set: { commands_on: true, commands_password: 'pw' } }, V.multiplayerChange(mv, { commands_on: true, commands_password: 'pw' }));
mv = V.multiplayerView(MP({ values: { commands_on: true, auto_pause: true, invincible: false }, passwords: { join_password: true, commands_password: true } }), S('server-running'));
eq('mp: remove the join password', { set: { join_password: '' } }, V.multiplayerChange(mv, { commands_on: true, join_password_remove: true }));
eq('mp: cannot remove the commands password while on', true, !!V.multiplayerChange(mv, { commands_on: true, commands_password_remove: true }).error);
eq('mp: off and removed together', { set: { commands_on: false, commands_password: '' } }, V.multiplayerChange(mv, { commands_on: false, commands_password_remove: true }));

mv = V.multiplayerView(MP({ fixed: { join_password: 'JOIN_PASSWORD_FILE', commands_on: 'PLAYER_COMMANDS' }, commands_need_password: true,
  passwords: { join_password: true, commands_password: false } }), S('server-running'));
eq('mp: fixed by variables', ['set by JOIN_PASSWORD_FILE', 'not set', 'set by PLAYER_COMMANDS', ''],
  [mv.passwords[0].badge, mv.passwords[1].badge, mv.switches[0].badge, mv.switches[1].badge]);
eq('mp: commands wait for a password', 'PLAYER_COMMANDS is on, but player commands stay off until there is a password for them.', mv.switches[0].warn);
eq('mp: fixed ones are never sent', { set: { invincible: true } },
  V.multiplayerChange(mv, { commands_on: true, join_password: 'x', join_password_remove: true, invincible: true }));

// --- Settings > Game, Updates, Advanced (the settings that moved from the template)
const SRV_DEFAULTS = { auto_update: true, update_check_hours: 6, nebula_version: '', workers: 'auto',
  steam_offline: true, stop_wait: 90, world_load_timeout_min: 30, trash_days: 14, steam_wait: 180, steam_close_windows: false, extra_args: '',
  update_notices: true, join_port: 8469 };
const SRV = (x = {}) => {
  const values = { ...SRV_DEFAULTS, ...(x.values || {}) };
  const origin = Object.fromEntries(Object.keys(SRV_DEFAULTS).map((k) => [k, { from: 'default', stored: false }]));
  const env = Object.fromEntries(Object.keys(SRV_DEFAULTS).map((k) => [k, { var: k.toUpperCase(), raw: '', valid: false, differs: false }]));
  return { values, origin: { ...origin, ...(x.origin || {}) }, env: { ...env, ...(x.env || {}) },
    ranges: { update_check_hours: [0, 720], stop_wait: [5, 3600], world_load_timeout_min: [0, 1440],
      trash_days: [0, 100000], steam_wait: [10, 3600], join_port: [1, 65535] },
    restart_keys: ['nebula_version', 'workers', 'steam_offline', 'steam_close_windows', 'extra_args'],
    pending_restart: x.pending || [], restart: x.restart || null, ...(x.extra || {}) };
};
eq('server settings: not loaded', null, V.serverSettingsView(null, S('server-running')));
let scards = V.serverSettingsView(SRV(), S('server-running', { players: { count: 0 } }));
eq('server settings: three scards', ['game', 'updates', 'advanced'], scards.map((c) => c.id));
eq('server settings: game rows', ['workers', 'steam_offline', 'join_port'], scards[0].rows.map((r) => r.key));
eq('server settings: game port is a number from 1 to 65535, no restart', [8469, 1, 65535, 1, false],
  ((r) => [r.value, r.min, r.max, r.step, r.restart])(scards[0].rows[2]));
eq('server settings: game port, its label and help: forward it, and the host port', ['Game port', true, true, true], ((r) => [r.label, /forward on your router/.test(r.help), /host port/.test(r.help),
  /only changes the address shown/.test(r.help)])(scards[0].rows[2]));
eq('server settings: game port change', { set: { join_port: 8460 } }, V.serverSettingsChange(scards[0], { join_port: '8460' }));
eq('server settings: game port out of range', 'join_port', V.serverSettingsChange(scards[0], { join_port: '70000' }).key);
// Game port not set: the row shows the same port as the Server tab (the game's own, from the log); a stored one wins.
eq('server settings: game port default follows the game port', [8471, 8471],
  [V.serverSettingsView(SRV(), S('server-running', { port: 8471 }))[0].rows[2].value,
    V.joinView(S('server-running', { port: 8471 }), '10.0.0.2').port]);
eq('server settings: a stored game port wins over the game port', 8460,
  V.serverSettingsView(SRV({ values: { join_port: 8460 }, origin: { join_port: { from: 'webui', stored: true } } }),
    S('server-running', { port: 8471 }))[0].rows[2].value);
eq('server settings: game port default unchanged is no change', { error: '' },
  ((c) => V.serverSettingsChange(c, { join_port: '8471' }))(V.serverSettingsView(SRV(), S('server-running', { port: 8471 }))[0]));
eq('server settings: CPU cores: what Auto is, and what Manual is for', ['CPU cores', true], ((r) => [r.label, /Auto is right for almost everyone.*CPU Pinning in Unraid.*Manual keeps some free/.test(r.help)])(scards[0].rows[0]));
// Ticks per second is gone (Nebula's -ups never holds on a dedicated server): no field for it on any card.
eq('server settings: no ticks per second field', [false, false, 'ups'],
  [scards.some((c) => c.rows.some((r) => r.key === 'ups' || r.type === 'ups')), scards.some((c) => c.rows.some((r) => /tick/i.test(r.label + r.help))),
    V.settingLabel('ups')]);
eq('server settings: an old ups in the values shows nothing', ['workers', 'steam_offline', 'join_port'],
  V.serverSettingsView(SRV({ values: { ups: 90 } }), S('server-running'))[0].rows.map((r) => r.key));
eq('server settings: updates rows', ['auto_update', 'update_check_hours', 'nebula_version', 'update_notices'], scards[1].rows.map((r) => r.key));
eq('server settings: advanced rows', ['stop_wait', 'world_load_timeout_min', 'trash_days', 'steam_wait', 'steam_close_windows', 'extra_args'], scards[2].rows.map((r) => r.key));
eq('server settings: every row has a one-line help', true, scards.every((c) => c.rows.every((r) => r.help && !r.help.includes('\n'))));
eq('server settings: restart rows say so', ['workers', 'steam_offline', 'nebula_version', 'steam_close_windows', 'extra_args'],
  scards.flatMap((c) => c.rows.filter((r) => r.help.endsWith('Applies at the next restart.')).map((r) => r.key)));
eq('server settings: badges default', true, scards.every((c) => c.rows.every((r) => r.badge === 'default')));
eq('server settings: field values', [{ mode: 'auto', cpus: [], gone: [], keep: '' }, true, { mode: 'newest', version: '' }],
  [scards[0].rows[0].value, scards[0].rows[1].value, scards[1].rows[2].value]);
eq('server settings: limits and steps', [5, 3600, 1, 'any', 0, 720], [scards[2].rows[0].min, scards[2].rows[0].max, scards[2].rows[0].step,
  scards[1].rows[1].step, scards[1].rows[1].min, scards[1].rows[1].max]);
eq('server settings: nothing waits', [false, false, false, ''], [scards[0].restartNeeded, scards[0].canRestartIdle, scards[0].canRestartNow, scards[0].status]);
scards = V.serverSettingsView(SRV({ values: { workers: '6', nebula_version: '0.9.27', update_check_hours: 0.5 },
  origin: { workers: { from: 'webui', stored: true }, steam_offline: { from: 'template', stored: true } },
  env: { workers: { var: 'WORKERS', raw: '4', valid: true, value: '4', differs: true } }, pending: ['workers', 'steam_offline'] }),
S('server-running', { players: { count: 0 } }));
eq('server settings: origin chips', ['set here', 'seeded from template', 'default'], [scards[0].rows[0], scards[0].rows[1], scards[1].rows[0]].map((r) => r.badge));
eq('server settings: template says, use template value', ['Template says WORKERS=4 (ignored)', true, false],
  [scards[0].rows[0].templateSays, scards[0].rows[0].useTemplate, scards[0].rows[1].useTemplate]);
eq('server settings: stored values in the fields', [{ mode: 'keep', cpus: [], gone: [], keep: '6' }, { mode: 'pin', version: '0.9.27' }, 0.5],
  [scards[0].rows[0].value, scards[1].rows[2].value, scards[1].rows[1].value]);
eq('server settings: a change waits for the restart (game card only)', [true, true, true, false],
  [scards[0].restartNeeded, scards[0].canRestartIdle, scards[0].canRestartNow, scards[1].restartNeeded]);
eq('server settings: status names what waits', 'Changed since the server started: CPU cores, Steam offline mode. Applies at the next restart.', scards[0].status);
scards = V.serverSettingsView(SRV({ pending: ['workers'], restart: { when: 'idle' } }), S('server-running', { players: { count: 2 } }));
eq('server settings: restart requested, players on', [false, false, 'idle', '2 players are connected.'],
  [scards[0].canRestartIdle, scards[0].canRestartNow, scards[0].restart.when, scards[0].nowWhy]);
eq('server settings: the request shows where it is needed', [true, false, false], scards.map((c) => c.showRequest));
// A request that nothing needs anymore (the setting was put back) still shows, on the Game card, so it can be canceled.
scards = V.serverSettingsView(SRV({ restart: { when: 'idle' } }), S('server-running', { players: { count: 0 } }));
eq('server settings: an unneeded request shows on the Game card only', [[true, false, false], [false, false, false]],
  [scards.map((c) => c.showRequest), scards.map((c) => c.restartNeeded)]);
scards = V.serverSettingsView(SRV({ restart: { when: 'idle' }, extra: { multiplayer: { file: true, restart_needed: true } } }), S('server-running'));
eq('server settings: a request Multiplayer needs is left to that card', [false, false, false], scards.map((c) => c.showRequest));
eq('mp: shows the request it needs', true, V.multiplayerView(MP({ restart_needed: true, restart: { when: 'idle' } }), S('server-running')).showRequest);
eq('mp: no request, nothing shown', false, V.multiplayerView(MP({ restart_needed: true }), S('server-running')).showRequest);
// Extra mods that differ from the installed ones: the Game card offers the restart (a server restart builds them).
scards = V.serverSettingsView(SRV({ extra: { restart_needed: true } }), S('server-running', { players: { count: 0 } }));
eq('server settings: changed mods wait for a restart on the Game card', [true, true, true, false],
  [scards[0].restartNeeded, scards[0].canRestartIdle, scards[0].canRestartNow, scards[1].restartNeeded]);
eq('server settings: status names Extra mods', 'Changed since the server started: Extra mods. Applies at the next restart.', scards[0].status);
scards = V.serverSettingsView(SRV({ pending: ['workers'] }), S('server-starting'));
eq('server settings: no restart buttons while it is not running', [true, false, false], [scards[0].restartNeeded, scards[0].canRestartIdle, scards[0].canRestartNow]);
for (const s of ['needs-attention', 'waiting-for-nebula']) {
  const of = (x) => V.restartBits(true, null, S(x, { players: null }));
  eq(`restart: ${s}: only now, and what it does`, [true, false, true, true], ((r) => [r.onlyNow, r.canRestartIdle, r.canRestartNow, r.nowNote.startsWith('Restart now ')])(of(s)));
  // A request from before the wait is still there: a new one takes its place.
  eq(`restart: ${s}: an old request does not hide it`, [false, true], ((r) => [r.showRequest, r.canRestartNow])(V.restartBits(true, { when: 'now' }, S(s, { players: null }), true)));
  eq('restart: both while it runs', [false, true, ''], ((r) => [r.onlyNow, r.canRestartIdle, r.nowNote])(of('server-running')));
}
// What a card saves: only what changed, checked as dsp-backup checks it.
scards = V.serverSettingsView(SRV({ values: { workers: '8' }, extra: { fixed: { workers: 'WORKERS' } } }), S('server-running'));
eq('server settings: fixed by a variable', ['set by WORKERS', 'WORKERS', 'default'], [scards[0].rows[0].badge, scards[0].rows[0].fixed, scards[0].rows[1].badge]);
scards = V.serverSettingsView(SRV(), S('server-running'));
const [game, upd, adv] = scards;
const same = { workers: { mode: 'auto', cpus: [] }, steam_offline: true };
eq('change: nothing', { error: '' }, V.serverSettingsChange(game, same));
eq('change: a stray ups field is not sent', { error: '' }, V.serverSettingsChange(game, { ...same, ups: '90' }));
eq('change: steam online', { set: { steam_offline: false } }, V.serverSettingsChange(game, { ...same, steam_offline: false }));

// --- CPU cores (the setting workers): Auto, Manual with a box per CPU thread, or what 1.1 had here
{
  eq('cpus: as text', ['', '0', '0-1', '0-3,8,10-11', '0-3,16-19', '9-10,100'], [[], [0], [1, 0], [11, 10, 8, 3, 2, 1, 0], [0, 16, 1, 17, 2, 18, 3, 19], [100, 9, 10]].map(V.cpuText));
  const list = [3, 1, 2];
  V.cpuText(list);
  eq('cpus: the list itself stays as it is', [3, 1, 2], list);
  const HT = Array.from({ length: 8 }, (_, i) => [i, i + 8]), PLAIN = Array.from({ length: 12 }, (_, i) => [i]), all = Array.from({ length: 16 }, (_, i) => i);
  // The row and its card for a stored VALUE on a host with these CORES. CORES null: an answer without them.
  const card = (value, cores = HT, x = {}) => V.serverSettingsView(SRV({ values: { workers: value }, extra: { cpus: { allowed: 16, host: 16, quota: false, workers_auto: 15, ...(cores ? { cores } : {}), ...x.cpus }, ...x.extra } }), S('server-running'))[0];
  const row = (...x) => card(...x).rows[0];
  const texts = (r) => V.coresModes(r).map(([, text]) => text);

  let r = row('auto');
  eq('cores: Auto: everything is ticked when Manual is chosen', [{ mode: 'auto', cpus: all, gone: [], keep: '' }, HT, false], [r.value, r.cores, r.limited]);
  eq('cores: the choices', [['auto', 'Auto: all cores (recommended)'], ['manual', 'Manual: choose the cores']], V.coresModes(r));
  eq('cores: the line, not twice', ['Auto now: all 8 cores (16 CPU threads).', ''], [V.coresLine(r, { mode: 'auto', cpus: [] }), r.live]);
  r = row('cpus:0-3,8-11');
  eq('cores: a list', [{ mode: 'manual', cpus: [0, 1, 2, 3, 8, 9, 10, 11], gone: [], keep: '' }, 2], [r.value, V.coresModes(r).length]);
  r = row('cpus:2-5,20', HT.slice(0, 4));
  eq('cores: some are not this container\'s anymore', { mode: 'manual', cpus: [2, 3], gone: [4, 5, 20], keep: '' }, r.value);
  eq('cores: and that is said', 'Chosen, but this container does not have them: CPU threads 4-5,20. Look at its CPU pinning.', V.coresHelp(r).gone);
  eq('cores: one that this host does not have: nothing about pinning', 'Chosen, but this container does not have it: CPU thread 30.', V.coresHelp(row('cpus:0,30')).gone);
  r = row('cpus:4-7', HT.slice(0, 4).map(([a]) => [a]));
  eq('cores: none of them is left: the server runs as with Auto', [[], true], [r.value.cpus, V.coresHelp(r).gone.endsWith('Until you choose again, the server runs as with Auto.')]);
  eq('cores: nothing gone, nothing said', ['', ''], [row('auto'), row('cpus:0-3')].map((x) => V.coresHelp(x).gone));

  // What 1.1 had here stays until something else is chosen.
  eq('cores: old values', [['keep', 'game'], ['keep', '6'], ['keep', '0']], ['game', '6', '0'].map((v) => ((x) => [x.mode, x.keep])(row(v).value)));
  eq('cores: old values, their choice', ['Set earlier: game default', 'Set earlier: game default', 'Set earlier: no worker threads', 'Set earlier: 6 worker threads'], ['game', '0', '1', '6'].map((v) => texts(row(v))[2]));
  eq('cores: old values, Manual starts with all', all, row('game').value.cpus);
  eq('cores: old values, the line', 'An older kind of value: it sets the number of worker threads and limits no cores. It still works. Choose Auto or Manual to replace it.', V.coresLine(row('6'), { mode: 'keep', cpus: all }));

  // No cores in the answer: nothing to tick, so no Manual, and a stored list is shown and kept.
  for (const [value, mode, choices] of [['auto', 'auto', ['Auto: all cores (recommended)']], ['cpus:0-3,8', 'keep', ['Auto: all cores (recommended)', 'Set earlier: CPU threads 0-3,8']]]) {
    const c = card(value, null), x = c.rows[0];
    eq(`cores: not known, ${value}`, [mode, [], choices], [x.value.mode, x.cores, texts(x)]);
    eq(`cores: not known, ${value}: saving something else leaves it alone`, { set: { steam_offline: false } }, V.serverSettingsChange(c, { workers: { mode, cpus: [] }, steam_offline: false }));
  }
  eq('cores: no cpus in the answer at all', ['auto', [], ''], ((x) => [x.value.mode, x.cores, V.coresLine(x, x.value)])(V.serverSettingsView(SRV(), S('server-running'))[0].rows[0]));

  // The line under the tiles.
  const L = (cpus, cores) => V.coresLine(row('auto', cores), { mode: 'manual', cpus });
  eq('cores: what is chosen', ['Chosen: 8 of 8 cores (16 of 16 CPU threads).', 'Chosen: 1 of 8 cores (2 of 16 CPU threads).', 'Chosen: 2 of 8 cores (3 of 16 CPU threads).', 'Chosen: 1 of 8 cores (1 of 16 CPU threads).'],
    [L(all), L([0, 8]), L([0, 8, 9]), L([8])]);
  eq('cores: without hyperthreads', ['Chosen: 5 of 12 cores.', 'Chosen: 1 of 1 core.'], [L([0, 1, 2, 3, 11], PLAIN), L([0], [[0]])]);
  eq('cores: nothing ticked', 'Tick at least one core, or choose Auto.', L([]));
  const limit = row('auto', HT, { cpus: { quota: true, allowed: 4 } });
  eq('cores: a CPU limit, where it is less than what is ticked', [' This container has a CPU limit, so it still gets only as much as 4 CPU threads.', ''],
    [[0, 8, 1, 9, 2], [0, 8, 1, 9]].map((cpus) => V.coresLine(limit, { mode: 'manual', cpus }).split('CPU threads).')[1]));
  // What a tile is: only where there are pairs. How many are enough: only where there are more.
  const how = (...x) => V.coresHelp(row(...x)).how, HINT = 'Too few cores make a big factory slow; keep at least 4 if you can.';
  eq('cores: how to use the tiles', ['Each tile is one core. One that can do two things at once has two boxes: CPU and HT (its hyperthread). Keep the two together: "Both" ticks or unticks them. ' + HINT,
    `Tick the cores the server may use. ${HINT}`, true], [how('auto'), how('auto', PLAIN), how('auto', HT.slice(0, 4)).endsWith('Too few cores make a big factory slow.')]);

  // The small print under the line: only what applies.
  const N = (cpus, x = {}, cores = HT, mode = 'manual') => V.coresNote(row('auto', cores, { cpus: x }), { mode, cpus });
  const OTHERS = 'Game updates, and backups you start on this page, may still use the other cores for a while.', SHOWN = 'Only the cores this container may use are shown.';
  eq('cores: what is not limited, once a core is left free', [OTHERS, '', ''], [N([0, 8]), N(all), N([])]);
  eq('cores: only a part of the host', [`${SHOWN} ${OTHERS}`, SHOWN], [N([0], { host: 32 }), N(all, { host: 32 })]);
  eq('cores: nothing of that under Auto and an old value', ['', ''], ['auto', 'keep'].map((mode) => N([0], { host: 32, isolated: [4] }, HT, mode)));
  const APART = { isolated: [4, 5, 6, 7, 12, 13, 14, 15] }, part = [0, 1, 2, 3].map((n) => [n, n + 8]);
  eq('cores: isolated ones are not shown, and why', 'Not shown: CPU 4-7,12-15. The host keeps them isolated (Unraid: Settings > CPU Pinning > CPU Isolation), and a game spread over isolated cores ends up on one of them.',
    N(part.flat(), APART, part));
  eq('cores: a single isolated one', true, N([0], { isolated: [7], host: 9 }, part).startsWith('Not shown: CPU 7. The host keeps it isolated ('));
  r = row('cpus:0-5,20', part, { cpus: APART });
  eq('cores: chosen, but isolated', 'Chosen, but this container does not have it: CPU thread 20. Chosen, but the host isolates them: CPU threads 4-5.', V.coresHelp(r).gone);
  eq('cores: only isolated ones chosen', 'Chosen, but the host isolates them: CPU threads 4-7. Until you choose again, the server runs as with Auto.', V.coresHelp(row('cpus:4-7', part, { cpus: APART })).gone);
  // All of them isolated: no core to tick, so no Manual; a stored list stays and does nothing.
  const none = { cpus: { allowed: 4, host: 8, isolated: [4, 5, 6, 7] } };
  eq('cores: all isolated', [['Auto: all cores (recommended)'], ['Auto: all cores (recommended)', 'Set earlier: CPU threads 4-7'], true],
    [texts(row('auto', [], none)), texts(row('cpus:4-7', [], none)), V.coresLine(row('cpus:4-7', [], none), { mode: 'keep' }).startsWith('The server runs as with Auto. Auto now: 4 CPU threads, all isolated by the host')]);

  // Fixed by a variable (ENV_WINS=on): nothing tells to choose or to click.
  const F = (value) => row(value, HT, { extra: { fixed: { workers: 'WORKERS' } } });
  eq('cores: fixed, an old value', 'An older kind of value: it sets the number of worker threads and limits no cores. It still works.', V.coresLine(F('6'), { mode: 'keep' }));
  eq('cores: fixed, a list', ['', 'Each tile is one core. One that can do two things at once has two boxes: CPU and HT (its hyperthread).', 'Chosen: 2 of 8 cores (2 of 16 CPU threads).'],
    ((x) => [V.coresHelp(x).gone, V.coresHelp(x).how, V.coresLine(x, x.value)])(F('cpus:0-1')));
  eq('cores: fixed, nothing of the list is there', ['Chosen, but this container does not have them: CPU threads 32-35. The server runs as with Auto until WORKERS is changed.', ''],
    ((x) => [V.coresHelp(x).gone, V.coresLine(x, x.value)])(F('cpus:32-35')));
  eq('cores: fixed, without hyperthreads: no line at all', '', V.coresHelp(row('cpus:0', PLAIN, { extra: { fixed: { workers: 'WORKERS' } } })).how);

  // What is saved.
  const save = (value, workers, cores) => V.serverSettingsChange(card(value, cores), { workers, steam_offline: true, join_port: '8469' });
  const manual = (...cpus) => ({ mode: 'manual', cpus });
  eq('change: cores: chosen', { set: { workers: 'cpus:0-1,8-9' } }, save('auto', manual(0, 8, 1, 9)));
  eq('change: cores: all of them is a choice too', { set: { workers: 'cpus:0-15' } }, save('auto', manual(...HT.flat())));
  eq('change: cores: back to Auto', [{ set: { workers: 'auto' } }, { set: { workers: 'auto' } }], [save('cpus:0-3', { mode: 'auto', cpus: [0, 1, 2, 3] }), save('game', { mode: 'auto', cpus: all })]);
  eq('change: cores: an old value stays, or is replaced', [{ error: '' }, { error: '' }, { set: { workers: 'cpus:0,8' } }], [save('game', { mode: 'keep', cpus: all }), save('6', { mode: 'keep', cpus: [1] }), save('6', manual(0, 8))]);
  eq('change: cores: nothing changed, in any order', [{ error: '' }, { error: '' }, { error: '' }], [save('cpus:0-1,8-9', manual(0, 8, 1, 9)), save('cpus:0-1,8-9', manual(9, 8, 1, 0)), save('auto', { mode: 'auto', cpus: [3] })]);
  eq('change: cores: nothing ticked', { error: 'CPU cores: tick at least one core, or choose Auto', key: 'workers' }, save('auto', manual()));
  eq('change: cores: nothing ticked anymore', 'workers', save('cpus:0-1', manual()).key);
  // A choice this container can only use a part of, or nothing: another setting can be saved, and the list stays as it was stored.
  for (const value of ['cpus:2-5', 'cpus:20-23']) {
    const c = card(value, HT.slice(0, 4).map(([a]) => [a]));
    eq(`change: cores: ${value} untouched`, { set: { join_port: 8500 } }, V.serverSettingsChange(c, { workers: { mode: 'manual', cpus: c.rows[0].value.cpus }, join_port: '8500' }));
  }
  eq('change: cores: fixed by a variable is never sent', { error: '' }, V.serverSettingsChange(card('auto', HT, { extra: { fixed: { workers: 'WORKERS' } } }), { workers: manual(0) }));
}
eq('change refused: the message names the setting and the limits', 'Stop wait (seconds): a whole number from 5 to 3600',
  V.serverSettingsChange(adv, { stop_wait: '4' }).error);
const usame = { auto_update: true, update_check_hours: '6', nebula_version: { mode: 'newest', version: '' } };
eq('change: updates off, half-hourly, pinned', { set: { auto_update: false, update_check_hours: 0.5, nebula_version: '0.9.28' } },
  V.serverSettingsChange(upd, { auto_update: false, update_check_hours: '0.5', nebula_version: { mode: 'pin', version: ' 0.9.28 ' } }));
eq('change: newest ignores the typed version', { error: '' }, V.serverSettingsChange(upd, { ...usame, nebula_version: { mode: 'newest', version: 'x' } }));
for (const [name, f, key] of [['hours -1', { update_check_hours: '-1' }, 'update_check_hours'], ['hours 721', { update_check_hours: '721' }, 'update_check_hours'],
  ['hours empty', { update_check_hours: '' }, 'update_check_hours'], ['version 0.9', { nebula_version: { mode: 'pin', version: '0.9' } }, 'nebula_version'],
  ['version empty pin', { nebula_version: { mode: 'pin', version: '' } }, 'nebula_version']]) {
  eq(`change refused: ${name}`, key, V.serverSettingsChange(upd, { ...usame, ...f }).key);
}
const asame = { stop_wait: '90', world_load_timeout_min: '30', trash_days: '14', steam_wait: '180', steam_close_windows: false, extra_args: '' };
eq('change: advanced', { set: { stop_wait: 120, world_load_timeout_min: 0, extra_args: '-a -b' } },
  V.serverSettingsChange(adv, { ...asame, stop_wait: '120', world_load_timeout_min: '0', extra_args: '  -a   -b ' }));
for (const [name, f, key] of [['stop 4', { stop_wait: '4' }, 'stop_wait'], ['stop 1.5', { stop_wait: '1.5' }, 'stop_wait'],
  ['load 1441', { world_load_timeout_min: '1441' }, 'world_load_timeout_min'], ['trash -1', { trash_days: '-1' }, 'trash_days'],
  ['steam 9', { steam_wait: '9' }, 'steam_wait'], ['args line break', { extra_args: 'a\nb' }, 'extra_args'],
  ['args too long', { extra_args: 'x'.repeat(1001) }, 'extra_args']]) {
  eq(`change refused: ${name}`, key, V.serverSettingsChange(adv, { ...asame, ...f }).key);
}
eq('change: close Steam\'s windows', { set: { steam_close_windows: true } }, V.serverSettingsChange(adv, { ...asame, steam_close_windows: true }));
eq('settingLabel', ['Stop wait (seconds)', 'nope'], [V.settingLabel('stop_wait'), V.settingLabel('nope')]);
eq('restartBits: the multiplayer card uses it too', Object.keys(V.restartBits(true, null, S('server-running'))),
  Object.keys(V.multiplayerView(MP(), S('server-running'))).filter((k) => !['switches', 'passwords', 'status'].includes(k)));

if (fails) { console.log(`${fails} of ${checks} checks failed`); process.exit(1); }
console.log(`All ${checks} checks passed`);
