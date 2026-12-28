// Files of the demo: what a .dsv says about itself (save_details in bin/dsp-backup), a made-up sample save, and the
// log download as a .tar.gz. A visitor's file is read here, in the browser: its first bytes only, never its factories.
const LIMIT = 16384;         // bytes read behind the save's picture

class Head {
  constructor(buffer) { this.d = new DataView(buffer); this.at = 0; }
  skip(n) { if (this.at + n > this.d.byteLength) throw new Error('it ends too early'); this.at += n; return this.at - n; }
  i32() { return this.d.getInt32(this.skip(4), true); }
  i64() { return Number(this.d.getBigInt64(this.skip(8), true)); }
  f32() { return this.d.getFloat32(this.skip(4), true); }
  flag() { return this.d.getUint8(this.skip(1)) !== 0; }
  text() {                   // a 7-bit length, then UTF-8
    let n = 0, shift = 0, b;
    do { b = this.d.getUint8(this.skip(1)); n |= (b & 127) << shift; shift += 7; } while (b & 128 && shift < 35);
    const at = this.skip(n);
    return new TextDecoder().decode(new Uint8Array(this.d.buffer, at, n));
  }
  account() { this.skip(16); this.text(); }
}
const two = (n) => String(n).padStart(2, '0');
// Milliseconds as "2026-12-21 14:02:11" (UTC), and a .NET time (100 ns since the year 1) as milliseconds.
export const utcText = (ms) => {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())} ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}:${two(d.getUTCSeconds())}`;
};
const NET_EPOCH = 62135596800000;
const netTime = (ticks) => utcText(ticks / 1e4 - NET_EPOCH);
export const hours = (tick) => Math.round(tick / 60 / 3600 * 10) / 10;

// BLOB (a File) -> what its header says, with `error` when it cannot be read.
export async function saveDetails(blob) {
  const out = { size: blob.size, magic_ok: false };
  try {
    let r = new Head(await blob.slice(0, 128).arrayBuffer());
    if (new TextDecoder('latin1').decode(new Uint8Array(r.d.buffer, r.skip(6), 6)) !== 'VFSAVE') throw new Error('not a Dyson Sphere Program save');
    out.magic_ok = true;
    out.stored_length = r.i64();
    out.length_ok = out.stored_length === out.size;
    const hv = out.header_version = r.i32();
    let peace = null;
    if (hv >= 7) { r.flag(); peace = r.flag(); }
    if (hv >= 8) r.flag();
    out.saved_with = Array.from({ length: hv >= 6 ? 4 : 3 }, () => r.i32()).join('.');
    out.game_tick = r.i64();
    out.play_time_h = hours(out.game_tick);
    out.save_time_utc = netTime(r.i64());
    const picture = r.i32();
    if (picture < 0 || picture > 64 << 20) throw new Error(`implausible thumbnail size ${picture}`);
    r = new Head(await blob.slice(r.at + picture, r.at + picture + LIMIT).arrayBuffer());
    if (hv >= 5) { r.account(); r.skip(8); }
    const gdv = r.i32();
    if (gdv >= 4) r.i32();
    if (gdv >= 3) r.account();
    out.game_name = r.text();
    const dv = r.i32();
    out.created_utc = dv >= 3 ? netTime(r.i64()) : '';
    r.skip(dv >= 6 ? 16 : dv >= 5 ? 4 : 0);
    r.i32();
    out.galaxy_seed = r.i32();
    out.star_count = r.i32();
    if (dv >= 10) r.i32();
    r.i32();
    out.resource_multiplier = dv >= 2 ? Math.round(r.f32() * 1000) / 1000 : 1;
    if (dv >= 1) {
      const n = r.i32();
      if (n < 0 || n > 4096) throw new Error(`implausible theme count ${n}`);
      r.skip(4 * n);
    }
    if (dv >= 4) r.flag();
    const own = dv >= 7 ? r.flag() : true;
    out.dark_fog = !(peace === null ? own : peace);
  } catch (err) { out.error = err.message; }
  return out;
}

// A save with every header field and nothing behind it but filler: made up here, not written by the game.
export function sampleSave({ name, seed, stars, tick, version, savedMs, size }) {
  const bytes = [];
  const put = (n, set) => { const b = new Uint8Array(n); set(new DataView(b.buffer)); bytes.push(...b); };
  const i32 = (...x) => x.forEach((v) => put(4, (d) => d.setInt32(0, v, true)));
  const i64 = (v) => put(8, (d) => d.setBigInt64(0, BigInt(v), true));
  const text = (s) => { const b = new TextEncoder().encode(s); bytes.push(b.length, ...b); };
  const account = () => { i32(0, 0); i64(0); text('sample'); };
  const net = (ms) => BigInt(ms + NET_EPOCH) * 10000n;
  const v = version.split('.').map(Number);
  bytes.push(...new TextEncoder().encode('VFSAVE'));
  i64(size); i32(7); bytes.push(0, 0); i32(...v); i64(tick); i64(net(savedMs)); i32(0);
  account(); i64(0);
  i32(4, 0); account(); text(name);
  i32(7); i64(net(savedMs - 40 * 864e5)); i32(...v);
  i32(0, seed, stars, 1); put(4, (d) => d.setFloat32(0, 1, true));
  i32(0); bytes.push(1, 0, 0);
  const filler = new Uint8Array(1 << 20);
  const parts = [new Uint8Array(bytes)];
  for (let left = size - bytes.length; left > 0; left -= filler.length) parts.push(left < filler.length ? filler.subarray(0, left) : filler);
  return parts;
}

// FILES: { name: text } in the folder TOP, as a .tar.gz (a Uint8Array). Null when this browser cannot compress.
export async function tarGz(top, files, now) {
  if (typeof CompressionStream === 'undefined') return null;
  const enc = new TextEncoder(), parts = [];
  for (const [name, body] of Object.entries(files)) {
    const data = enc.encode(body), head = new Uint8Array(512);
    const put = (at, s) => head.set(enc.encode(s), at);
    const octal = (n, width) => `${Math.floor(n).toString(8).padStart(width - 1, '0')}\0`;
    put(0, `${top}/${name}`.slice(0, 100));
    put(100, octal(0o644, 8)); put(108, octal(0, 8)); put(116, octal(0, 8));
    put(124, octal(data.length, 12)); put(136, octal(now, 12));
    put(148, '        '); put(156, '0'); put(257, 'ustar\0'); put(263, '00');
    put(148, `${head.reduce((a, b) => a + b, 0).toString(8).padStart(6, '0')}\0 `);
    parts.push(head, data, new Uint8Array((512 - data.length % 512) % 512));
  }
  parts.push(new Uint8Array(1024));
  const packed = new Blob(parts).stream().pipeThrough(new CompressionStream('gzip'));
  return new Uint8Array(await new Response(packed).arrayBuffer());
}
