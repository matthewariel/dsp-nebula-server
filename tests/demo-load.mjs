// Loads the demo's fake server (demo/) and the page's view modules (web/) for the tests, as modules whatever node makes
// of a .js file: copied into a folder of its own that says so.
// As a program, for tests/test_demo.py: a JSON list of runs on stdin, [{ moment, steps: [{ wait, method, path, body }] }],
// gives a JSON list with the answers of each run, [{ status, json }], and the fixed tables. The clock is made up.
// The headers of a request are the ones web/app.js sends, read from its text.
import { cpSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const script = readFileSync(join(root, 'web', 'app.js'), 'utf8');
const pairs = (text, re) => Object.fromEntries([...text.matchAll(re)].map(([, k, v]) => [k.toLowerCase(), v]));
export const SENT = {
  post: pairs((/async function post\([\s\S]*?headers: \{([^}]*)\}/.exec(script) || [])[1] || '', /'([^']+)': '([^']+)'/g),
  upload: pairs(script, /setRequestHeader\('([^']+)', '([^']+)'\)/g),
};
export async function load() {
  const dir = mkdtempSync(join(tmpdir(), 'dsp-demo-'));
  try {
    writeFileSync(join(dir, 'package.json'), '{"type":"module"}');
    mkdirSync(join(dir, 'demo'));
    for (const f of ['server.js', 'settings.js', 'files.js', 'moments.js', 'refuse.js']) cpSync(join(root, 'demo', f), join(dir, 'demo', f));
    for (const f of ['views.js', 'tracker.js']) cpSync(join(root, 'web', f), join(dir, f));
    const get = (f) => import(pathToFileURL(join(dir, f)).href);
    return { ...await get('demo/server.js'), ...await get('demo/moments.js'), settings: await get('demo/settings.js'), files: await get('demo/files.js'),
      views: await get('views.js'), tracker: await get('tracker.js') };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

// A demo with a clock of its own: ask() waits (seconds, played by the server at the next request), then asks.
export function demoAt(D, moment, versions) {
  let now = 1_800_000_000;
  const demo = new D.Demo({ clock: () => now, moment, versions });
  const ask = async ({ wait = 0, method = 'GET', path, body, file }) => {
    now += wait;
    const headers = file ? SENT.upload : method === 'POST' ? SENT.post : {};
    const got = await demo.handle(method, path, { ...headers }, file || (body === undefined ? null : JSON.stringify(body)));
    return { status: got.status, json: got.json === undefined ? null : got.json, bytes: got.bytes, headers: got.headers };
  };
  return { demo, ask, now: () => now };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const D = await load(), runs = [];
  for (const { moment, versions, steps } of JSON.parse(readFileSync(0, 'utf8'))) {
    const { ask } = demoAt(D, moment, versions), answers = [];
    for (const s of steps) {
      // file: a path; its bytes are what the page would upload.
      const { status, json } = await ask(s.file ? { ...s, file: new Blob([readFileSync(s.file)]) } : s);
      answers.push({ status, json });
    }
    runs.push(answers);
  }
  const { DEFAULTS, ENV, RANGE, RESTART, MP_KEYS, check } = D.settings;
  const checks = JSON.parse(process.env.DEMO_CHECKS || '[]').map(([k, v]) => check(k, v));
  console.log(JSON.stringify({ runs, gets: Object.keys(D.GETS), upload: D.UPLOAD, posts: Object.fromEntries(Object.entries(D.POSTS).map(([k, v]) => [k, v[1]])),
    settings: { DEFAULTS, ENV, RANGE, RESTART, MP_KEYS }, checks, moments: Object.keys(D.MOMENTS) }));
}
