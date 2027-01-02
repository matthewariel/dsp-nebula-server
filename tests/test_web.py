#!/usr/bin/env python3
"""Offline checks for bin/dsp-web, the WebUI: static files and path tricks, security headers and ETags, /api/state,
the CSRF rules, the Host rule (DNS rebinding), the PIN (set in the WebUI only, sessions, rate limits, a change
ending old sessions), the server log, the support bundle (logs download) and the game speed, uploads of saves (auth, names, limits, cut short), every action's exact dsp-backup command line and the mapping of its answer, input checks,
long jobs, the real dsp-backup end to end (a switch request and SIGHUP to a stand-in server.sh, players connected,
cancel, rename, delete, settings), stops: the whole server.sh with a stand-in game (cut off at different moments, Save and
stop), what dsp-stop makes of it, another Steam account (the files of a sign-in, cut off at every step, and the whole
server.sh with a stand-in Steam), the relay to the Steam window, --setup-only, and what it costs at rest (cpu,
wake-ups, memory, nice 19, too many connections, a connection that never sends).
Each test starts dsp-web on a free port with its own folders. A stand-in dsp-backup records what it was asked.
Usage: python3 tests/test_web.py"""
import base64
import fcntl
import hashlib
import hmac
import importlib.machinery
import importlib.util
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from importlib.machinery import SourceFileLoader
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "bin" / "dsp-web"
BACKUP = ROOT / "bin" / "dsp-backup"
STEAM = ROOT / "bin" / "dsp-steam"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_backup import bk, dsv, full_dsv  # noqa: E402  (a save with every header field)

STUB = r'''#!/usr/bin/env python3
import json, os, sys, time
d = os.environ["STUB_DIR"]
data = sys.stdin.read() if not sys.stdin.isatty() else ""
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "stdin": data}) + "\n")
try:
    rules = json.load(open(os.path.join(d, "replies.json")))
except OSError:
    rules = []
line = " ".join(sys.argv[1:])
for r in rules:
    if line.startswith(r["match"]):
        time.sleep(r.get("sleep", 0))
        if "out" in r:
            print(json.dumps(r["out"]) if not isinstance(r["out"], str) else r["out"])
        sys.exit(r.get("exit", 0))
print(json.dumps({"ok": True}))
'''


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Web(unittest.TestCase):
    stub = True        # a stand-in dsp-backup (False: the real one)
    args = ()          # ("--setup-only",)
    env_extra = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        b = Path(self.tmp.name)
        self.b = b
        self.data, self.worlds, self.backups, self.saves = b / "data", b / "saves", b / "backups", b / "Save"
        for d in (self.data, self.worlds / "import", self.backups, self.saves, b / "stub", b / "novnc" / "core",
                  b / "novnc" / "vendor" / "pako"):
            d.mkdir(parents=True)
        (b / "novnc" / "core" / "rfb.js").write_text("export default class RFB {}\n")
        (b / "novnc" / "vendor" / "pako" / "x.js").write_text("// x\n")
        (b / "secret.txt").write_text("not for you\n")
        self.web_root = b / "web"
        shutil.copytree(ROOT / "web", self.web_root)
        self.status = b / "status.json"
        self.stub_dir = b / "stub"
        stub = b / "stub" / "dsp-backup"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.glog = b / "LogOutput.log"
        self.port = free_port()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("DSP_", "BACKUP_", "WEBUI", "SAVE"))}
        self.env.update({
            "NOVNC_PORT": str(self.port), "DSP_WEB_BIND": "127.0.0.1", "DSP_WEB_ROOT": str(self.web_root),
            "DSP_NOVNC_ROOT": str(b / "novnc"), "DSP_LAST_LEFT_FILE": str(b / "last-left"), "DSP_STATUS_FILE": str(self.status), "DSP_DATA": str(self.data),
            "DSP_WORLDS": str(self.worlds), "DSP_BACKUPS": str(self.backups), "DSP_SAVES": str(self.saves),
            "DSP_SERVER_PIDFILE": str(b / "server.pid"), "DSP_WEB_PIDFILE": str(b / "web.pid"),
            "DSP_WEB_JOBS": str(b / "jobs"), "DSP_GAME_LOG": str(self.glog), "DSP_GAME_DIR": str(b / "game"),
            "DSP_MODS_DIR": str(b / "mods"), "DSP_BACKUP_LIB": str(BACKUP), "STUB_DIR": str(self.stub_dir),
            "DSP_BACKUP_CMD": str(stub) if self.stub else str(BACKUP), "DSP_IMAGE_VERSION": "1.1.0",
            "DSP_VNC_WS": "127.0.0.1:1", "DSP_BACKUP_AS_ROOT": "1", "DSP_OLD_BACKUPS": str(b / "old"),
        })
        self.env.update(self.env_extra)
        self.proc = None

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def start(self, *args, **env):
        self.env.update({k: str(v) for k, v in env.items()})
        self.log_path = self.b / f"web-{time.monotonic_ns()}.log"
        self.log_file = open(self.log_path, "w")
        self.proc = subprocess.Popen([sys.executable, "-I", str(WEB), *(args or self.args)], env=self.env,
                                     stderr=self.log_file, stdout=subprocess.DEVNULL)
        for _ in range(200):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                if self.proc.poll() is not None:
                    self.fail(f"dsp-web ended: {self.log()}")
                time.sleep(0.05)
        self.fail("dsp-web did not listen")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.proc:
            self.log_file.close()
        self.proc = None

    def log(self):
        self.log_file.flush()
        return self.log_path.read_text()

    # -- requests

    def req(self, method, path, body=None, headers=None, host=None, origin=True, source=None, raw=None):
        """(status, headers {lower: value}, JSON or bytes). POSTs carry the page's headers unless told otherwise."""
        host = host or f"127.0.0.1:{self.port}"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15,
                                       source_address=(source, 0) if source else None)
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        c.putheader("Host", host)
        h = {}
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if method == "POST":
            h.update({"Content-Type": "application/json", "X-DSP-Request": "1"})
            if origin:
                h["Origin"] = f"http://{host}"
        if data is not None:
            h["Content-Length"] = str(len(data))
        h.update(headers or {})
        for k, v in h.items():
            if v is not None:
                c.putheader(k, v)
        c.endheaders(data)
        r = c.getresponse()
        out = r.read()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        if out and hdrs.get("content-type", "").startswith("application/json"):
            out = json.loads(out)
        return r.status, hdrs, out

    def post(self, path, body=None, **kw):
        return self.req("POST", path, {} if body is None else body, **kw)

    def calls(self):
        p = self.stub_dir / "calls.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def replies(self, *rules):
        (self.stub_dir / "replies.json").write_text(json.dumps(list(rules)))

    def set_pin(self, pin):
        """A PIN as the WebUI's Settings set it (dsp-backup settings pin), before dsp-web starts."""
        env = dict(self.env, DSP_DATA=str(self.data))
        p = subprocess.run([sys.executable, "-I", str(BACKUP), "settings", "pin", "--json"], input=json.dumps({"new": pin}),
                           env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def set_status(self, state, **extra):
        self.status.write_text(json.dumps({"state": state, "detail": "", "since": int(time.time()), "step": "",
                                           "step_since": int(time.time()), "notices": [], **extra}) + "\n")


class Static(Web):
    def test_files_headers_etag_and_traversal(self):
        self.start()
        st, h, body = self.req("GET", "/")
        self.assertEqual((st, h["content-type"], h["cache-control"]), (200, "text/html; charset=utf-8", "no-cache"))
        self.assertIn(b'<script type="module" src="app.js">', body)
        for k, v in (("x-content-type-options", "nosniff"), ("x-frame-options", "DENY"),
                     ("referrer-policy", "no-referrer")):
            self.assertEqual(h[k], v)
        self.assertIn("script-src 'self'", h["content-security-policy"])
        self.assertIn("frame-ancestors 'none'", h["content-security-policy"])
        self.assertEqual(h["connection"], "close")
        for p in ("/index.html", "/app.js", "/views.js", "/tracker.js"):
            self.assertEqual(self.req("GET", p)[0], 200, p)
        self.assertEqual(self.req("GET", "/app.js")[1]["content-type"], "text/javascript; charset=utf-8")
        st, h, _ = self.req("GET", "/core/rfb.js")
        self.assertEqual((st, h["cache-control"]), (200, "max-age=86400"))
        self.assertEqual(self.req("GET", "/vendor/pako/x.js")[0], 200)
        st, h2, _ = self.req("GET", "/core/rfb.js", headers={"If-None-Match": h["etag"]})
        self.assertEqual((st, h2.get("content-length")), (304, "0"))
        os.symlink(self.b / "secret.txt", self.b / "novnc" / "core" / "link.js")
        for p in ("/core/../../secret.txt", "/core/%2e%2e/%2e%2e/secret.txt", "/core/..%2f..%2fsecret.txt",
                  "/vendor/../../secret.txt", "/core//../secret.txt", "/../secret.txt", "/core/link.js",
                  "/secret.txt", "/web/index.html", "/core/", "/status.json.tmp", "/api/nothing"):
            st, _, body = self.req("GET", p)
            self.assertEqual(st, 404, p)
            self.assertNotIn(b"not for you", body if isinstance(body, bytes) else json.dumps(body).encode())

    def test_fonts(self):
        self.start()
        for name in ("inter", "exo-2", "jetbrains-mono"):
            st, h, body = self.req("GET", f"/fonts/{name}.woff2")
            self.assertEqual((st, h["content-type"], h["cache-control"], body[:4]), (200, "font/woff2", "max-age=86400", b"wOF2"))
            st, h, body = self.req("GET", f"/fonts/{name}-OFL.txt")
            self.assertEqual(st, 200)
            self.assertIn(b"SIL Open Font License", body)
        for p in ("/fonts/../index.html", "/fonts/x.js", "/fonts/", "/fonts/%2e%2e/app.js", "/fonts/Inter.woff2"):
            self.assertEqual(self.req("GET", p)[0], 404, p)
        html = self.req("GET", "/")[2].decode()
        self.assertNotIn("fonts.googleapis", html)
        self.assertIn("url(fonts/inter.woff2)", html)

    def test_methods(self):
        self.start()
        for m in ("PUT", "DELETE", "OPTIONS", "HEAD", "PATCH"):
            st, h, _ = self.req(m, "/api/state")
            self.assertEqual(st, 405, m)
            self.assertNotIn("access-control-allow-origin", h)
        st, _, _ = self.req("BREW", "/")
        self.assertEqual(st, 405)


class State(Web):
    def test_unraid(self):
        """Unraid tells its containers, and the page's Feedback links go by it: on the setup page, too."""
        for args, host_os, want in (((), None, False), ((), "Unraid", True), (("--setup-only",), "Unraid", True), ((), "Debian", False)):
            with self.subTest(args=args, host_os=host_os):
                self.env.pop("HOST_OS", None)
                self.start(*args, **({"HOST_OS": host_os} if host_os else {}))
                self.assertIs(self.req("GET", "/api/state")[2]["unraid"], want)
                self.stop()

    def test_state_with_and_without_status(self):
        self.start()
        st, h, s = self.req("GET", "/api/state")
        self.assertEqual((st, h["cache-control"]), (200, "no-store"))
        self.assertEqual(set(s), {"v", "now", "webui", "status", "world", "players", "port", "join_port", "disk",
                                  "versions", "job", "auth", "vnc", "rev", "speed", "backup", "backup_skipped",
                                  "backup_slow", "notice", "stop", "unraid", "steam"})
        self.assertEqual((s["webui"], s["status"], s["vnc"], s["players"], s["port"], s["join_port"], s["job"]),
                         ("on", None, False, None, 8469, 8469, None))
        self.assertEqual(s["auth"], {"pin_set": False, "authed": False, "writable": True, "why_readonly": ""})
        self.assertEqual(s["versions"]["image"], "1.1.0")
        self.assertIn("free", s["disk"]["saves"])
        # What the server keeps free on the backups disk (the same disk as the Save folder here): 5 GB at least.
        self.assertGreaterEqual(s["disk"]["backups"]["reserve"], 5e9)
        self.set_status("waiting-for-sign-in", world="main")
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["status"]["state"], s["vnc"]), ("waiting-for-sign-in", True))
        st, h, body = self.req("GET", "/status.json")
        self.assertEqual((st, body["state"], h["cache-control"]), (200, "waiting-for-sign-in", "no-store"))
        self.set_status("server-running")
        self.glog.write_text("[Info] Listening server on port 8471\n")
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["vnc"], s["port"], s["players"]), (False, 8471, {"count": 0, "source": "connections"}))
        (self.b / "last-left").write_text("1766570000\n")  # the keeper's note: when the last player left
        self.assertEqual(self.req("GET", "/api/state")[2]["players"], {"count": 0, "source": "connections", "left_at": 1766570000})
        (self.b / "last-left").unlink()
        # Names from the game's log (read again at most every few seconds): the count stays the connections.
        with open(self.glog, "a") as f:
            f.write("[Info   :NebulaMultiplayerMod] Client connected ID: ab12\n"
                    "[Info   :NebulaMultiplayerMod] Client2 - Matt joined\n"
                    "[Info   :NebulaMultiplayerMod] Client connected ID: cd34\n")
        time.sleep(3.2)
        p = self.req("GET", "/api/state")[2]["players"]
        # The log's own numbers stay in "log"; joining rows only up to count - playing (here none).
        self.assertEqual({k: v for k, v in p.items() if k != "list"},
                         {"count": 0, "source": "log", "log": {"playing": 1, "joining": 1}})
        self.assertEqual([(r["name"], r["status"]) for r in p["list"]], [("Matt", "playing")])
        self.assertTrue(all(isinstance(r["since"], int) for r in p["list"]))
        # A page that may not read the lists (another web site's name for this server) gets no names, only the numbers.
        q = self.req("GET", "/api/state", host=f"evil.example:{self.port}")[2]["players"]
        self.assertEqual(q, {k: v for k, v in p.items() if k != "list"})
        # Not set: players join on the game's own port. Set (Settings > Game, Game port): that port, at once.
        self.assertEqual(s["join_port"], 8471)
        p = subprocess.run([sys.executable, "-I", str(BACKUP), "settings", "set", "--json"],
                           input=json.dumps({"set": {"join_port": 8460}}), env=dict(self.env, DSP_DATA=str(self.data)),
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["port"], s["join_port"]), (8471, 8460))
        # The next scheduled backup: the default (every 60 min) after the last one; none yet: at the next autosave.
        self.assertEqual(s["backup"], {"every": 60, "due": None})
        (self.data / ".backup-state.json").write_text(json.dumps({"last_at": 1_800_000_000}))
        self.assertEqual(self.req("GET", "/api/state")[2]["backup"], {"every": 60, "due": 1_800_003_600})
        # An extra backup after big changes (last_at) does not move the next timed one (last_timed_at).
        (self.data / ".backup-state.json").write_text(json.dumps({"last_at": 1_800_001_200,
                                                                  "last_timed_at": 1_800_000_000}))
        self.assertEqual(self.req("GET", "/api/state")[2]["backup"], {"every": 60, "due": 1_800_003_600})
        # Backups that could not be made (dsp-backup note_skip): since when, the latest one and why.
        self.assertIsNone(self.req("GET", "/api/state")[2]["backup_skipped"])
        cfg = SimpleNamespace(state=self.data / ".backup-state.json", last_skip="")
        bk.note_skip(cfg, "hourly", "no room")
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["backup_skipped"]["why"], s["backup_skipped"]["since"]), ("no room", s["backup_skipped"]["at"]))
        self.assertLess(abs(s["backup_skipped"]["at"] - time.time()), 60)
        # A backup that does not end (dsp-backup note_slow): since when. Only while the game runs: the keeper ends with it.
        self.assertIsNone(s["backup_slow"])
        bk.state_write(SimpleNamespace(state=self.data / ".backup-state.json"), slow={"since": 1_800_000_000})
        self.assertEqual(self.req("GET", "/api/state")[2]["backup_slow"], {"since": 1_800_000_000})
        self.set_status("needs-attention")
        self.assertIsNone(self.req("GET", "/api/state")[2]["backup_slow"])
        rev = s["rev"]
        self.post("/api/worlds/cancel")
        self.assertNotEqual(self.req("GET", "/api/state")[2]["rev"], rev)


class Csrf(Web):
    def test_refused_without_the_page_headers(self):
        self.start()
        h = f"127.0.0.1:{self.port}"
        bad = [
            {"X-DSP-Request": None},
            {"X-DSP-Request": "0"},
            {"Content-Type": "text/plain"},
            {"Content-Type": "application/x-www-form-urlencoded"},
            {"Origin": None},
            {"Origin": "http://evil.example"},
            {"Origin": f"http://{h}.evil.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ]
        for extra in bad:
            st, _, body = self.post("/api/worlds/new", {"id": "x"}, headers=extra)
            self.assertEqual((st, body["error"]), (403, "csrf"), extra)
        st, _, body = self.post("/api/login", {"pin": "1234"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(self.req("GET", "/api/worlds/new")[0], 404)  # an action is never a GET
        st, _, _ = self.post("/api/worlds/new", {"id": "x"}, headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(st, 200)
        self.assertEqual(len(self.calls()), 1)


class HostRule(Web):
    def test_no_pin_only_local_names(self):
        self.start()
        st, _, body = self.post("/api/worlds/cancel", host=f"evil.example:{self.port}")
        self.assertEqual((st, body["error"]), (403, "host"))
        s = self.req("GET", "/api/state", host=f"evil.example:{self.port}")[2]
        self.assertEqual(s["auth"], {"pin_set": False, "authed": False, "writable": False, "why_readonly": "host"})
        for host in (f"192.168.1.20:{self.port}", f"tower:{self.port}", f"tower.local:{self.port}",
                     f"tower.home.arpa:{self.port}", f"[::1]:{self.port}", f"localhost:{self.port}", "tower.lan"):
            st, _, _ = self.post("/api/worlds/cancel", host=host)
            self.assertEqual(st, 200, host)
        self.assertEqual(len(self.calls()), 7)
        # The Steam window follows the same rule.
        self.set_status("waiting-for-sign-in")
        st, _, body = self.req("GET", "/websockify", host=f"evil.example:{self.port}",
                               headers={"Upgrade": "websocket", "Connection": "Upgrade",
                                        "Origin": f"http://evil.example:{self.port}"})
        self.assertEqual((st, body["error"]), (403, "host"))


class Pin(Web):
    stub = False

    def login(self, pin, **kw):
        return self.post("/api/login", {"pin": pin}, **kw)

    def cookie_of(self, headers):
        return headers["set-cookie"].split(";")[0]

    def test_no_pin_from_the_environment(self):
        self.start(WEBUI_PIN="246810")  # the variable of the first 1.1 builds: not read anymore
        self.assertFalse(self.req("GET", "/api/state")[2]["auth"]["pin_set"])
        self.assertFalse((self.data / "settings.json").exists())
        self.assertEqual(self.post("/api/worlds/new", {"id": "two"})[0], 200)

    def test_login_cookie_change_and_never_logged(self):
        self.set_pin("246810")
        self.start()
        settings = json.loads((self.data / "settings.json").read_text())
        self.assertEqual((settings["pin"]["state"], settings["pin"]["from"]), ("set", "webui"))
        self.assertEqual(oct((self.data / "settings.json").stat().st_mode & 0o777), "0o600")
        st, _, body = self.post("/api/worlds/new", {"id": "two"})
        self.assertEqual((st, body["error"]), (401, "pin-required"))
        self.assertEqual(self.req("GET", "/api/state")[2]["auth"]["why_readonly"], "pin")
        self.assertEqual(self.req("GET", "/api/worlds")[0], 200)  # reading stays open
        st, h, body = self.login("246810")
        self.assertEqual(st, 200)
        sc = h["set-cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=2592000"):
            self.assertIn(part, sc)
        self.assertTrue(sc.startswith(f"dsp_session_{self.port}="))
        cookie = self.cookie_of(h)
        st, _, body = self.post("/api/worlds/new", {"id": "two"}, headers={"Cookie": cookie})
        self.assertEqual((st, body["id"]), (200, "two"))
        self.assertTrue(self.req("GET", "/api/state", headers={"Cookie": cookie})[2]["auth"]["authed"])
        # With a PIN, any host name works (the cookie is per host name).
        st, _, _ = self.post("/api/worlds/rename", {"id": "two", "name": "Zwei"}, headers={"Cookie": cookie},
                             host=f"dsp.example.com:{self.port}")
        self.assertEqual(st, 200)
        # A forged cookie, an expired one with a good signature, and none.
        for bad in (f"dsp_session_{self.port}=" + base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("="),
                    f"dsp_session_{self.port}=" + self.expired_cookie(), "", f"dsp_session_{self.port}=x"):
            st, _, body = self.post("/api/worlds/cancel", headers={"Cookie": bad})
            self.assertEqual((st, body["error"]), (401, "pin-required"), bad)
        # A change of PIN: the old session ends, the one that changed it gets a new one.
        st, _, body = self.post("/api/pin", {"new": "13579"}, headers={"Cookie": cookie})
        self.assertEqual((st, body["error"]), (400, "bad-request"))  # the current PIN is asked for
        st, _, body = self.post("/api/pin", {"current": "000000", "new": "13579"}, headers={"Cookie": cookie})
        self.assertEqual((st, body["error"]), (401, "wrong-pin"))
        st, h, body = self.post("/api/pin", {"current": "246810", "new": "13579"}, headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        new_cookie = self.cookie_of(h)
        self.assertEqual(self.post("/api/worlds/cancel", headers={"Cookie": cookie})[0], 401)
        self.assertEqual(self.post("/api/worlds/cancel", headers={"Cookie": new_cookie})[0], 200)
        self.assertEqual(self.login("246810")[0], 401)
        self.assertEqual(self.login("13579")[0], 200)
        # Remove it: the page is open again.
        st, h, _ = self.post("/api/pin", {"current": "13579", "remove": True}, headers={"Cookie": new_cookie})
        self.assertEqual((st, h["set-cookie"].split(";")[0]), (200, f"dsp_session_{self.port}="))
        self.assertEqual(self.post("/api/worlds/cancel")[0], 200)
        self.assertFalse(self.req("GET", "/api/state")[2]["auth"]["pin_set"])
        log = self.log()
        for secret in ("246810", "13579", "000000"):
            self.assertNotIn(secret, log)
        self.assertIn("127.0.0.1 login -> ok", log)

    def expired_cookie(self):
        rec = json.loads((self.data / "settings.json").read_text())["pin"]
        key = (self.data / ".web-secret").read_bytes()[:32]
        raw = (int(time.time()) - 10).to_bytes(8, "big")
        mac = hmac.new(key, raw + f"{rec['ver']}:{rec['salt']}".encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(raw + mac).decode().rstrip("=")

    def test_rate_limits(self):
        self.set_pin("246810")
        self.start()
        for left in (4, 3, 2, 1, 0):
            st, _, body = self.login("999999")
            self.assertEqual((st, body["error"], body["left"]), (401, "wrong-pin", left))
        st, h, body = self.login("246810")  # the right PIN, but this address has to wait
        self.assertEqual((st, body["error"]), (429, "too-many"))
        self.assertTrue(0 < int(h["retry-after"]) <= 60)
        # Another address still may, until 10 failures in all: then nobody signs in for 10 minutes.
        self.assertEqual(self.login("246810", source="127.0.0.2")[0], 200)
        for _ in range(5):
            self.assertEqual(self.login("999999", source="127.0.0.3")[0], 401)
        st, h, _ = self.login("246810", source="127.0.0.3")  # an address that failed waits out the lock
        self.assertEqual(st, 429)
        self.assertTrue(500 < int(h["retry-after"]) <= 600)
        # An address that had not failed keeps 3 tries, so one host cannot lock the owner out for good.
        self.assertEqual(self.login("246810", source="127.0.0.4")[0], 200)
        for _ in range(2):
            self.assertEqual(self.login("999999", source="127.0.0.5")[0], 401)
        self.assertEqual(self.login("246810", source="127.0.0.5")[0], 200)
        self.assertEqual(self.login("246810", source="127.0.0.5")[0], 429)  # its 3 are used
        self.assertNotIn("999999", self.log())

    def test_parallel_tries_count_before_the_hash(self):
        """16 wrong PINs sent at once from one address: only 5 are checked, the rest wait (429)."""
        self.set_pin("246810")
        self.start()
        out = []

        def one():
            try:
                out.append(self.login("999999", source="127.0.0.6")[0])
            except OSError:  # too many at once: hung up on (dsp-web's busy) before all was sent, so this 503 was not read
                out.append(503)
        threads = [threading.Thread(target=one) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertLessEqual(out.count(401), 5, out)
        self.assertEqual(out.count(401) + out.count(429) + out.count(503), 16, out)


class Actions(Web):
    def test_each_endpoint_argv(self):
        self.start()
        full_dsv(self.worlds / "import" / "mysave.dsv")
        cases = [
            ("/api/worlds/load", {"id": "two"}, ["world", "load", "two", "--by", "web", "--json"]),
            ("/api/worlds/load", {"id": "two", "when": "now"}, ["world", "load", "two", "--by", "web", "--json", "--now"]),
            ("/api/worlds/load", {"id": "two", "when": "now", "force": True},
             ["world", "load", "two", "--by", "web", "--json", "--now", "--force"]),
            ("/api/worlds/cancel", {}, ["world", "cancel", "--json"]),
            ("/api/worlds/new", {"id": "two"}, ["world", "new", "two", "--json"]),
            ("/api/worlds/new", {"id": "two", "name": "My world"}, ["world", "new", "two", "--json", "--name=My world"]),
            ("/api/worlds/new", {}, ["world", "new", "--json"]),  # no id: dsp-backup picks a galaxy name
            ("/api/worlds/rename", {"id": "two", "name": "Zweite Welt"}, ["world", "rename", "two", "Zweite Welt", "--json"]),
            ("/api/worlds/delete", {"id": "two", "confirm": "two"}, ["world", "delete", "two", "--confirm=two", "--json"]),
            ("/api/worlds/dismiss", {}, ["world", "dismiss", "--json"]),
            ("/api/worlds/retry", {}, ["world", "retry", "--json"]),
            ("/api/restart", {}, ["restart", "--by", "web", "--json"]),
            ("/api/restart", {"when": "now"}, ["restart", "--by", "web", "--now", "--json"]),
            ("/api/restart", {"when": "cancel"}, ["restart", "--by", "web", "--cancel", "--json"]),
            ("/api/multiplayer", {"set": {"join_password": "pw-x"}}, ["multiplayer", "set", "--json"]),
            ("/api/settings", {"set": {"backup_keep": 5}}, ["settings", "set", "--json"]),
        ]
        for path, body, argv in cases:
            st, _, out = self.post(path, body)
            self.assertEqual(st, 200, (path, body, out))
            self.assertEqual(self.calls()[-1]["argv"], argv, path)
        self.assertEqual(json.loads(self.calls()[-1]["stdin"]), {"set": {"backup_keep": 5}, "reset": []})
        self.assertEqual(json.loads(self.calls()[-2]["stdin"]), {"set": {"join_password": "pw-x"}})  # stdin, not argv
        self.assertNotIn("pw-x", self.log())
        jobs = [
            ("/api/import", {"name": "mysave"}, ["world", "import", "mysave", "--source=import", "--by", "web", "--json"]),
            ("/api/import", {"name": "mysave", "source": "import", "id": "iron", "display": "Iron", "allow_server_mismatch": True,
                             "load": "now", "force": True},
             ["world", "import", "mysave", "--source=import", "--id=iron", "--name=Iron", "--allow-server-mismatch",
              "--load", "--now", "--force", "--by", "web", "--json"]),
            ("/api/import", {"name": "mysave", "load": "idle"},
             ["world", "import", "mysave", "--source=import", "--load", "--by", "web", "--json"]),
            ("/api/backups/now", {}, ["now", "manual", "--json"]),
            ("/api/backups/restore", {"backup": "main/2026-12-20_10-00-00_hourly__autosave_0", "mode": "new"},
             ["world", "restore", "main/2026-12-20_10-00-00_hourly__autosave_0", "--new", "--json"]),
            ("/api/backups/restore", {"backup": "2026-12-20_10-00-00_start_x", "mode": "new", "id": "r1", "name": "Old"},
             ["world", "restore", "2026-12-20_10-00-00_start_x", "--new", "--id=r1", "--name=Old", "--json"]),
            ("/api/backups/restore", {"backup": "two/2026-12-20_10-00-00_start_two", "mode": "over"},
             ["world", "restore", "two/2026-12-20_10-00-00_start_two", "--over", "--by", "web", "--json"]),
            ("/api/backups/restore", {"backup": "two/2026-12-20_10-00-00_start_two", "mode": "over", "when": "now", "force": True},
             ["world", "restore", "two/2026-12-20_10-00-00_start_two", "--over", "--by", "web", "--now", "--force", "--json"]),
            ("/api/backups/verify", {"backup": "two/2026-12-20_10-00-00_start_two"},
             ["world", "verify", "two/2026-12-20_10-00-00_start_two", "--json"]),
            ("/api/backups/move", {}, ["world", "move-backups", "--json"]),
        ]
        for path, body, argv in jobs:
            st, _, out = self.post(path, body)
            self.assertEqual((st, out["ok"]), (202, True), (path, out))
            self.wait_job(out["job"]["id"])
            self.assertEqual(self.calls()[-1]["argv"], argv, path)
            self.post("/api/job/dismiss", {"id": out["job"]["id"]})

    def wait_job(self, jid):
        for _ in range(200):
            job = self.req("GET", "/api/state")[2]["job"]
            if job and job["id"] == jid and not job["running"]:
                return job
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_exit_codes_map(self):
        self.start()
        self.replies({"match": "world load a", "exit": 2, "out": {"ok": False, "error": "not-found", "message": "no a"}},
                     {"match": "world load b", "exit": 4, "out": {"ok": False, "error": "players-connected", "players": 3,
                                                                  "message": "3 on"}},
                     {"match": "world load c", "exit": 5, "out": {"ok": False, "error": "busy", "message": "busy"}},
                     {"match": "world load d", "exit": 2, "out": {"ok": False, "error": "no-room", "message": "full"}},
                     {"match": "world load e", "exit": 2, "out": {"ok": False, "error": "bad-request", "message": "x"}},
                     {"match": "world load f", "exit": 1, "out": "Traceback"},
                     {"match": "world load g", "exit": 2, "out": {"ok": False, "error": "io", "message": "EIO"}},
                     {"match": "world load h", "exit": 0, "out": {"ok": True, "requested": {}, "signalled": True}})
        want = {"a": (404, "not-found"), "b": (409, "players-connected"), "c": (409, "busy"), "d": (507, "no-room"),
                "e": (400, "bad-request"), "f": (500, "io"), "g": (500, "io")}
        for wid, (code, err) in want.items():
            st, _, body = self.post("/api/worlds/load", {"id": wid})
            self.assertEqual((st, body["ok"], body["error"]), (code, False, err), wid)
        self.assertEqual(self.post("/api/worlds/load", {"id": "b"})[2]["players"], 3)
        st, _, body = self.post("/api/worlds/load", {"id": "h"})
        self.assertEqual((st, body["signalled"]), (200, True))

    def test_validation(self):
        self.start()
        bad = [
            ("/api/worlds/load", {"id": "-x"}), ("/api/worlds/load", {"id": "Two"}), ("/api/worlds/load", {"id": "a" * 41}),
            ("/api/worlds/load", {"id": "a/b"}), ("/api/worlds/load", {"id": 5}), ("/api/worlds/load", {}),
            ("/api/worlds/load", {"id": "two", "when": "later"}), ("/api/worlds/load", {"id": "two", "force": "yes"}),
            ("/api/worlds/load", {"id": "two", "path": "/etc"}), ("/api/worlds/new", {"id": "two", "name": "-rf"}), ("/api/worlds/new", {"id": "Two Words"}),
            ("/api/worlds/new", {"id": "two", "name": "x" * 81}), ("/api/worlds/rename", {"id": "two", "name": ""}),
            ("/api/worlds/rename", {"id": "two", "name": "--json"}), ("/api/worlds/delete", {"id": "two", "confirm": "one"}),
            ("/api/worlds/delete", {"id": "two"}),
            ("/api/backups/restore", {"backup": "../../etc/passwd", "mode": "new"}),
            ("/api/backups/restore", {"backup": "main/x/2026-12-20_10-00-00_start_x", "mode": "new"}),
            ("/api/backups/restore", {"backup": "2026-12-20_10-00-00_start_a/b", "mode": "new"}),
            ("/api/backups/restore", {"backup": "-2026-12-20_10-00-00_start_x", "mode": "new"}),
            ("/api/backups/restore", {"backup": "2026-12-20_10-00-00_start_x", "mode": "sideways"}),
            ("/api/backups/verify", {"backup": "../x"}), ("/api/import", {"name": "-x"}),
            ("/api/settings", {"set": [1]}), ("/api/pin", {"new": 5}), ("/api/pin", {}),
        ]
        for path, body in bad:
            st, _, out = self.post(path, body)
            self.assertEqual((st, out["error"]), (400, "bad-request"), (path, body))
        st, _, out = self.post("/api/import", {"name": "notthere"})
        self.assertEqual((st, out["error"]), (404, "not-found"))
        st, _, out = self.post("/api/worlds/new", raw=b"x" * 5000)
        self.assertEqual((st, out["error"]), (413, "too-large"))
        st, _, out = self.post("/api/worlds/new", raw=b"[1, 2]")
        self.assertEqual(st, 400)
        st, _, out = self.post("/api/worlds/new", raw=b"{nope")
        self.assertEqual(st, 400)
        c = socket.create_connection(("127.0.0.1", self.port))
        c.sendall(f"POST /api/worlds/new HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                  f"X-DSP-Request: 1\r\nOrigin: http://127.0.0.1:{self.port}\r\n\r\n".encode())
        self.assertIn(b" 411 ", c.recv(4096))
        c.close()
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.post("/api/job/dismiss", {"id": 99})[0], 404)

    def test_jobs(self):
        self.start()
        self.replies({"match": "now manual", "sleep": 1.5, "out": {"ok": True, "backup": "2026-12-20_10-00-00_manual_x",
                                                                   "skipped": ""}})
        st, _, out = self.post("/api/backups/now")
        self.assertEqual(st, 202)
        jid = out["job"]["id"]
        t0 = time.monotonic()
        s = self.req("GET", "/api/state")[2]
        self.assertLess(time.monotonic() - t0, 0.5)  # a slow job never holds up the page
        self.assertEqual((s["job"]["running"], s["job"]["kind"]), (True, "backup"))
        st, _, out = self.post("/api/backups/now")
        self.assertEqual((st, out["error"]), (409, "job-running"))
        self.assertEqual(self.post("/api/job/dismiss", {"id": jid})[2]["error"], "running")
        self.assertEqual(self.post("/api/worlds/cancel")[0], 200)  # quick actions still go
        job = Actions.wait_job(self, jid)
        self.assertEqual((job["exit"], job["result"]["backup"]), (0, "2026-12-20_10-00-00_manual_x"))
        self.assertEqual(self.post("/api/job/dismiss", {"id": jid})[0], 200)
        self.assertIsNone(self.req("GET", "/api/state")[2]["job"])
        self.assertEqual(list((self.b / "jobs").iterdir()), [])
        # Stop: a backup (or verify) only; an import moves files and is never stopped halfway.
        self.replies({"match": "now manual", "sleep": 20, "out": {"ok": True}})
        jid = self.post("/api/backups/now")[2]["job"]["id"]
        self.assertTrue(self.req("GET", "/api/state")[2]["job"]["cancellable"])
        t0 = time.monotonic()
        self.assertEqual(self.post("/api/job/cancel", {"id": jid})[0], 200)
        job = Actions.wait_job(self, jid)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertNotEqual(job["exit"], 0)
        self.post("/api/job/dismiss", {"id": jid})
        (self.worlds / "import" / "x.dsv").write_bytes(b"x")
        self.replies({"match": "world import", "sleep": 1.0, "out": {"ok": True, "id": "x"}})
        rev = self.req("GET", "/api/state")[2]["rev"]
        st, _, out = self.post("/api/import", {"name": "x", "id": "my-x"})
        self.assertEqual(st, 202, out)
        # Which save it is and its new id, for the row on the Saves tab; the lists are read again after it (rev).
        self.assertEqual([out["job"][k] for k in ("label", "source", "save")], ["x", "import", "my-x"])
        st, _, out = self.post("/api/job/cancel", {"id": out["job"]["id"]})
        self.assertEqual((st, out["error"]), (409, "refused"))
        Actions.wait_job(self, jid + 1)
        self.assertNotEqual(self.req("GET", "/api/state")[2]["rev"], rev)
        # One quick action at a time.
        self.replies({"match": "world cancel", "sleep": 1.0, "out": {"ok": True}})
        results = []
        ts = [threading.Thread(target=lambda: results.append(self.post("/api/worlds/cancel")[0])) for _ in range(2)]
        for t in ts:
            t.start()
            time.sleep(0.2)
        for t in ts:
            t.join()
        self.assertEqual(sorted(results), [200, 409])

    def test_logging(self):
        self.start()
        self.req("GET", "/api/state")
        self.req("GET", "/")
        self.post("/api/worlds/new", {"id": "two"})
        self.post("/api/worlds/load", {"id": "-x"})
        self.post("/api/worlds/new", {"id": "x"}, headers={"X-DSP-Request": None})
        lines = [x for x in self.log().splitlines() if "WebUI: 127.0.0.1" in x]
        self.assertEqual([x.split("WebUI: ")[1] for x in lines],
                         ["127.0.0.1 new two -> ok", "127.0.0.1 load -> bad-request", "127.0.0.1 new -> csrf"])
        self.assertNotIn("GET", self.log())


class RealBackend(Web):
    """The real dsp-backup behind dsp-web: what the page does reaches the worlds."""
    stub = False

    def setUp(self):
        super().setUp()
        full_dsv(self.saves / "_lastexit_.dsv")
        (self.saves / "_lastexit_.server").write_bytes(b"server")
        # As the game leaves them: a .server that is much newer than its .dsv is a save halfway, and a backup waits.
        shutil.copystat(self.saves / "_lastexit_.dsv", self.saves / "_lastexit_.server")
        env = dict(self.env)
        subprocess.run([sys.executable, "-I", str(BACKUP), "world", "init"], env=env, check=True,
                       stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    def test_switch_request_players_cancel_rename_delete_settings(self):
        fake = self.b / "server.sh"
        mark, ready = self.b / "hup", self.b / "ready"
        fake.write_text(f"#!/bin/bash\ntrap 'echo hup >{mark}; exit 0' HUP\n: >{ready}\nwhile :; do sleep 0.1; done\n")
        fake.chmod(0o755)
        server = subprocess.Popen([str(fake)])
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        # A player: an open connection to the game's port.
        lsock = socket.socket()
        lsock.bind(("127.0.0.1", 0))
        lsock.listen(1)
        game_port = lsock.getsockname()[1]
        self.glog.write_text(f"Listening server on port {game_port}\n")
        player = socket.create_connection(("127.0.0.1", game_port))
        conn, _ = lsock.accept()
        try:
            (self.b / "server.pid").write_text(f"{server.pid}\n")
            self.start()
            st, _, w = self.req("GET", "/api/worlds")
            self.assertEqual((st, w["active"], [x["id"] for x in w["worlds"]], w["trash_days"]), (200, "main", ["main"], 14))
            self.assertEqual(self.post("/api/worlds/new", {"id": "two", "name": "Second"})[0], 200)
            st, _, out = self.post("/api/worlds/load", {"id": "two", "when": "now"})
            self.assertEqual((st, out["error"], out["players"]), (409, "players-connected", 1))
            self.assertFalse((self.data / ".world-request.json").exists())
            # Import and load now, with the player on: imported all the same, and the answer says both.
            full_dsv(self.worlds / "import" / "third.dsv")
            st, _, out = self.post("/api/import", {"name": "third", "id": "third", "load": "now"})
            job = Actions.wait_job(self, out["job"]["id"])
            self.assertEqual((job["exit"], job["result"]["ok"], job["result"]["id"]), (0, True, "third"))
            self.assertEqual(job["result"]["load_error"], {"error": "players-connected", "message":
                             "1 player(s) are connected; they are disconnected by a switch now"})
            self.assertIn("third", [x["id"] for x in self.req("GET", "/api/worlds")[2]["worlds"]])
            st, _, out = self.post("/api/worlds/load", {"id": "two"})
            self.assertEqual((st, out["requested"]["when"], out["requested"]["by"], out["signalled"]), (200, "idle", "web", False))
            s = self.req("GET", "/api/state")[2]
            self.assertEqual((s["world"]["request"]["to"], s["world"]["server_running"]), ("two", True))
            st, _, out = self.post("/api/worlds/cancel")
            self.assertEqual((st, out["cancelled"]), (200, True))
            st, _, out = self.post("/api/worlds/load", {"id": "two", "when": "now", "force": True})
            self.assertEqual((st, out["signalled"]), (200, True))
            server.wait(10)
            self.assertEqual(mark.read_text(), "hup\n")
            self.assertEqual(json.loads((self.data / ".world-request.json").read_text())["to"], "two")
            self.assertEqual(self.post("/api/worlds/cancel")[0], 200)
            self.assertEqual(self.post("/api/worlds/rename", {"id": "two", "name": "Zweite"})[2]["name"], "Zweite")
            st, _, out = self.post("/api/worlds/delete", {"id": "main", "confirm": "main"})
            self.assertEqual((st, out["error"]), (409, "running"))
            st, _, out = self.post("/api/worlds/delete", {"id": "two", "confirm": "two"})
            self.assertEqual(st, 200)
            self.assertTrue((self.worlds / "trash" / out["trash"]).is_dir())
            st, _, out = self.post("/api/worlds/dismiss")
            self.assertEqual((st, out["dismissed"]), (200, False))
            st, _, out = self.post("/api/worlds/retry")
            self.assertEqual((st, out["error"]), (409, "refused"))
            # Settings: set, the env says otherwise (ignored, shown), reset back to it.
            st, _, out = self.post("/api/settings", {"set": {"backup_keep": 30, "mods": ["A-B", "C-D-1.0.0"]}})
            self.assertEqual((st, out["values"]["backup_keep"], out["origin"]["backup_keep"]["from"]), (200, 30, "webui"))
            st, _, out = self.post("/api/settings", {"set": {"backup_keep": 0}})
            self.assertEqual((st, out["error"]), (400, "bad-request"))
            st, _, out = self.req("GET", "/api/settings")
            self.assertEqual((out["values"]["mods"], out["values"]["backup_every"]), (["A-B", "C-D-1.0.0"], 60))
            # The CPU threads here, and what the two "auto" settings give with them (bin/lib.sh's rules).
            cpus = out["cpus"]
            self.assertEqual(set(cpus), {"allowed", "host", "quota", "workers_auto", "backup_threads_auto", "cores", "isolated"})
            self.assertTrue(all(isinstance(n, int) for k, n in cpus.items() if k not in ("cores", "isolated")) and cpus["allowed"] >= 1)
            # The cores to choose from, and those the host keeps isolated: each CPU thread once, at least as many as a CPU quota
            # lets it use.
            ticks = [n for core in cpus["cores"] for n in core] + cpus["isolated"]
            self.assertTrue(all(isinstance(n, int) for n in ticks) and len(ticks) == len(set(ticks)) >= cpus["allowed"], cpus)
            self.assertEqual(out["values"]["backup_threads"], "auto")
            st, _, out = self.post("/api/settings", {"set": {"backup_threads": "65"}})
            self.assertEqual((st, out["error"], out["key"]), (400, "bad-request", "backup_threads"))
            st, _, out = self.post("/api/settings", {"reset": ["backup_keep"]})
            self.assertEqual((out["values"]["backup_keep"], out["origin"]["backup_keep"]["from"]), (12, "default"))
            # The server settings (Settings > Game, Updates, Advanced): set, checked, and which wait for a restart.
            # The started file is from a 1.1 test build that still had ups (ticks per second): it does no harm.
            (self.data / ".settings-started.json").write_text(json.dumps({"values": {
                "nebula_version": "", "ups": None, "workers": "auto", "steam_offline": True, "extra_args": ""}}))
            st, _, out = self.post("/api/settings", {"set": {"workers": "game", "stop_wait": 120,
                                                             "auto_update": False, "nebula_version": "0.9.27"}})
            self.assertEqual((st, out["values"]["workers"], out["values"]["stop_wait"],
                              out["origin"]["workers"]["from"]), (200, "game", 120, "webui"))
            self.assertEqual(out["pending_restart"], ["nebula_version", "workers"])
            self.assertNotIn("ups", out["values"])
            # Ticks per second is not a setting anymore (Nebula's -ups never holds on a dedicated server).
            st, _, out = self.post("/api/settings", {"set": {"ups": 90, "stop_wait": 60}})
            self.assertEqual((st, out["error"]), (400, "bad-request"))
            st, _, out = self.post("/api/settings", {"reset": ["ups"]})
            self.assertEqual((st, out["error"]), (400, "bad-request"))
            st, _, out = self.req("GET", "/api/settings")
            self.assertEqual((out["values"]["stop_wait"], out["restart_keys"][:2], out["restart"],
                              "ups" in out["values"]), (120, ["nebula_version", "workers"], None, False))
            st, _, out = self.post("/api/settings", {"reset": ["workers", "nebula_version"]})
            self.assertEqual((out["values"]["workers"], out["origin"]["workers"]["from"], out["pending_restart"]),
                             ("auto", "default", []))
            # CPU cores: the chosen ones, kept in one form; none chosen is refused and changes nothing.
            st, _, out = self.post("/api/settings", {"set": {"workers": "cpus:3,1,0,2,16"}})
            self.assertEqual((st, out["values"]["workers"], out["pending_restart"]), (200, "cpus:0-3,16", ["workers"]))
            st, _, out = self.post("/api/settings", {"set": {"workers": "cpus:"}})
            self.assertEqual((st, out["error"], out["key"]), (400, "bad-request", "workers"))
            st, _, out = self.req("GET", "/api/settings")
            self.assertEqual(out["values"]["workers"], "cpus:0-3,16")
            st, _, out = self.post("/api/settings", {"reset": ["workers"]})
            self.assertEqual((out["values"]["workers"], out["pending_restart"]), ("auto", []))
            # A backup now, through the job slot.
            st, _, out = self.post("/api/backups/now")
            job = Actions.wait_job(self, out["job"]["id"])
            self.assertEqual(job["exit"], 0)
            self.assertTrue(str(job["result"].get("backup")).endswith("_manual__lastexit_"), job)
            self.assertEqual(len(self.req("GET", "/api/backups")[2]["backups"]), 1)
            st, _, out = self.post("/api/backups/verify", {"backup": "main/" + job["result"]["backup"]})
            job = Actions.wait_job(self, out["job"]["id"])
            self.assertEqual((job["exit"], job["result"]["stem"]), (0, "_lastexit_"))
            st, _, scan = self.req("GET", "/api/import")
            self.assertEqual((st, scan["sets"]), (200, []))
            # A backup whose save has a name of its own, in any language: checked and restored by its name.
            full_dsv(self.saves / "\u6211\u7684 [v2].dsv", age=0)
            job = Actions.wait_job(self, self.post("/api/backups/now")[2]["job"]["id"])
            name = f"main/{job['result']['backup']}"
            self.assertTrue(name.endswith("_manual_\u6211\u7684 [v2]"), name)
            for path, body in (("verify", {}), ("restore", {"mode": "new", "id": "fourth"})):
                job = Actions.wait_job(self, self.post(f"/api/backups/{path}", {"backup": name, **body})[2]["job"]["id"])
                self.assertEqual((path, job["exit"]), (path, 0), job)
            # Damaged since: the check says so with a code of its own (the page has a text for it), a restore says the same.
            file = next(p for p in (self.backups / "main").iterdir() if p.name.split(".tar")[0] == name[5:])
            data = file / "backup.json" if file.is_dir() else file
            data.write_bytes(data.read_bytes()[:-30])
            for path, body in (("verify", {}), ("restore", {"mode": "new", "id": "fifth"})):
                st, _, out = self.post(f"/api/backups/{path}", {"backup": name, **body})
                job = Actions.wait_job(self, out["job"]["id"])
                self.assertEqual((path, st, job["exit"], job["result"]["ok"], job["result"]["error"]), (path, 202, 2, False, "damaged"), job)
                self.assertIn("is damaged", job["result"]["message"])
            self.assertFalse((self.worlds / "worlds" / "fifth").exists())
        finally:
            player.close()
            conn.close()
            lsock.close()
            server.kill()
            server.wait()


class MultiplayerSettings(Web):
    """Settings > Multiplayer: nebula.cfg through the real dsp-backup; the passwords never come back."""
    stub = False

    def cfg_path(self):
        return self.data / "game" / "BepInEx" / "config" / "nebula.cfg"

    def test_set_show_and_never_echo(self):
        p = self.cfg_path()
        p.parent.mkdir(parents=True)
        p.write_text("[Nebula - Settings]\nServerPassword = \nRemoteAccessEnabled = false\nRemoteAccessPassword = \n"
                     "AutoPauseEnabled = true\nEnableInvincibleMode = false\n")
        self.start()
        st, _, out = self.req("GET", "/api/settings")
        m = out["multiplayer"]
        self.assertEqual((m["file"], m["values"], m["passwords"], m["restart_needed"]),
                         (True, {"commands_on": False, "auto_pause": True, "invincible": False},
                          {"join_password": False, "commands_password": False}, False))
        rev = self.req("GET", "/api/state")[2]["rev"]
        st, _, out = self.post("/api/multiplayer", {"set": {"commands_on": True}})
        self.assertEqual((st, out["error"], out["field"]), (400, "bad-request", "commands_password"))
        st, _, out = self.post("/api/multiplayer", {"set": {"join_password": "Joinme-77", "commands_on": True,
                                                            "commands_password": "Cmd-secret-88", "invincible": True}})
        self.assertEqual((st, out["passwords"], out["values"]["commands_on"], out["restart_needed"]),
                         (200, {"join_password": True, "commands_password": True}, True, True))
        self.assertIn("ServerPassword = Joinme-77", p.read_text())
        self.assertNotEqual(self.req("GET", "/api/state")[2]["rev"], rev)  # the page reads the list again
        bodies = [out, self.req("GET", "/api/settings")[2], self.req("GET", "/api/state")[2]]
        logs = self.log() + "".join(x.read_text() for x in self.b.rglob("*.log") if x.is_file())
        for secret in ("Joinme-77", "Cmd-secret-88"):
            self.assertNotIn(secret, json.dumps(bodies))
            self.assertNotIn(secret, logs)
        self.assertIn("multiplayer commands_on,commands_password,invincible,join_password -> ok", self.log())
        # A restart: the server is not running here.
        st, _, out = self.post("/api/restart", {"when": "idle"})
        self.assertEqual((st, out["error"]), (409, "refused"))
        st, _, out = self.post("/api/restart", {"when": "cancel"})
        self.assertEqual((st, out["cancelled"]), (200, False))
        self.assertEqual(self.post("/api/restart", {"when": "later"})[0], 400)
        self.assertEqual(self.post("/api/multiplayer", {"set": {"Nickname": "x"}})[0], 400)
        self.assertEqual(self.post("/api/multiplayer", {"set": {}})[0], 400)

    def test_before_the_first_start(self):
        self.start()
        st, _, out = self.post("/api/multiplayer", {"set": {"join_password": "first-pw"}})
        self.assertEqual((st, out["file"], out["pending"], out["passwords"]["join_password"]), (200, False, True, True))
        self.assertFalse(self.cfg_path().exists())
        self.assertNotIn("first-pw", json.dumps(self.req("GET", "/api/settings")[2]))

    def test_env_wins(self):
        secret = Path(self.tmp.name) / "cmd.txt"
        secret.write_text('Cmd"file-99\n')
        logs = self.data / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "server.log").write_text('a line with Env-join-42 and Cmd"file-99 in it\n')
        wine = self.stub_dir / "wine"  # says how many of the password variables it was given
        wine.write_text('#!/bin/sh\necho "wine-stub passwords=$(env | grep -c "^\\(JOIN\\|COMMANDS\\)_PASSWORD=")"\n')
        wine.chmod(0o755)
        self.start(ENV_WINS="on", BACKUP_KEEP="5", JOIN_PASSWORD="Env-join-42", COMMANDS_PASSWORD_FILE=str(secret),
                   COMMANDS_PASSWORD=" not usable ", PATH=f"{self.stub_dir}:{os.environ['PATH']}", DSP_LOG_FILE=logs / "server.log")
        out = self.req("GET", "/api/settings")[2]
        self.assertEqual((out["fixed"], out["values"]["backup_keep"]), ({"backups_on": "BACKUP_KEEP", "backup_keep": "BACKUP_KEEP"}, 5))
        self.assertEqual(out["multiplayer"]["fixed"], {"join_password": "JOIN_PASSWORD", "commands_password": "COMMANDS_PASSWORD_FILE"})
        bodies = [out, self.req("GET", "/api/state")[2]]
        for path, body in (("/api/settings", {"set": {"backup_keep": 9}}), ("/api/settings", {"reset": ["backup_keep"]}),
                           ("/api/multiplayer", {"set": {"join_password": ""}})):
            st, _, r = self.post(path, body)
            self.assertEqual((st, r["error"]), (409, "fixed"))
            bodies.append(r)
        self.assertEqual(self.post("/api/settings", {"set": {"backup_every": 9}})[0], 200)
        self.assertEqual(self.post("/api/multiplayer", {"set": {"invincible": True}})[0], 200)
        import io
        import tarfile
        st, _, raw = self.req("GET", "/api/logs.tar.gz")
        self.assertEqual(st, 200)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
            files = {m.name.split("/", 1)[1]: t.extractfile(m).read().decode() for m in t.getmembers()}
        self.assertIn("wine: wine-stub passwords=0", files["versions.txt"])
        self.assertIn("set by variables (ENV_WINS=on): BACKUP_KEEP, JOIN_PASSWORD, COMMANDS_PASSWORD_FILE", files["summary.txt"])
        self.assertIn("a line with (removed) and (removed) in it", files["server.log"])
        for value in ("Env-join-42", "file-99"):
            self.assertNotIn(value, json.dumps(bodies) + "".join(files.values()))

    def test_same_auth_as_other_changes(self):
        self.set_pin("4321abcd")
        self.start()
        st, _, out = self.post("/api/multiplayer", {"set": {"invincible": True}})
        self.assertEqual((st, out["error"]), (401, "pin-required"))
        self.assertEqual(self.post("/api/restart", {"when": "now"})[0], 401)
        self.assertEqual(self.post("/api/multiplayer", {"set": {"invincible": True}}, origin=False)[0], 403)
        self.assertFalse(self.cfg_path().exists())
        self.assertFalse((self.data / ".multiplayer-pending.json").exists())


class Relay(Web):
    def echo_server(self):
        """A stand-in for websockify: echoes whatever it gets."""
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        self.addCleanup(srv.close)

        def serve():
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return

                def echo(c=c):
                    with c:
                        while data := c.recv(65536):
                            c.sendall(data)
                threading.Thread(target=echo, daemon=True).start()
        threading.Thread(target=serve, daemon=True).start()
        return srv.getsockname()[1]

    def upgrade(self, origin=True, cookie=None, host=None):
        host = host or f"127.0.0.1:{self.port}"
        c = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        head = (f"GET /websockify HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n"
                + (f"Origin: http://{host}\r\n" if origin is True else f"Origin: {origin}\r\n" if origin else "")
                + (f"Cookie: {cookie}\r\n" if cookie else "") + "\r\n").encode()
        c.sendall(head)
        return c, head

    def recv_all(self, c, n, t=5):
        c.settimeout(t)
        got = b""
        while len(got) < n:
            d = c.recv(65536)
            if not d:
                break
            got += d
        return got

    def test_relay(self):
        self.env["DSP_VNC_WS"] = f"127.0.0.1:{self.echo_server()}"
        self.start()
        self.set_status("server-running")
        c, head = self.upgrade()
        self.assertIn(b" 403 ", c.recv(4096))  # no sign-in, no window
        self.assertIn(b"no-sign-in", b"" if False else b"no-sign-in")
        c.close()
        self.set_status("waiting-for-sign-in")
        c, head = self.upgrade()
        self.assertEqual(self.recv_all(c, len(head)), head)  # the upgrade request reaches websockify as it was
        c.sendall(b"hello, steam")
        self.assertEqual(self.recv_all(c, 12), b"hello, steam")
        c.close()
        c, _ = self.upgrade(origin="http://evil.example")
        self.assertIn(b" 403 ", c.recv(4096))
        c.close()
        c, _ = self.upgrade(origin=False)
        self.assertIn(b" 403 ", c.recv(4096))
        c.close()
        # At most 4 at once.
        open_ = [self.upgrade() for _ in range(4)]
        for c, head in open_:
            self.assertEqual(self.recv_all(c, len(head)), head)
        c, _ = self.upgrade()
        self.assertIn(b" 503 ", c.recv(4096))
        c.close()
        for c, _ in open_:
            c.close()
        time.sleep(0.3)
        c, head = self.upgrade()
        self.assertEqual(self.recv_all(c, len(head)), head)
        c.close()
        self.assertIn("steam-window -> ok", self.log())

    def test_relay_needs_the_pin(self):
        self.env["DSP_VNC_WS"] = f"127.0.0.1:{self.echo_server()}"
        self.env["DSP_BACKUP_CMD"] = str(BACKUP)
        self.set_pin("4321")
        self.start()
        self.set_status("waiting-for-sign-in")
        c, _ = self.upgrade()
        self.assertIn(b" 401 ", c.recv(4096))
        c.close()
        st, h, _ = self.post("/api/login", {"pin": "4321"})
        c, head = self.upgrade(cookie=h["set-cookie"].split(";")[0])
        self.assertEqual(self.recv_all(c, len(head)), head)
        c.close()

    def test_no_websockify(self):
        self.start()
        self.set_status("waiting-for-sign-in")
        c, _ = self.upgrade()
        self.assertIn(b" 502 ", c.recv(4096))
        c.close()


class UpdateNotice(Web):
    """notice in /api/state: what bin/dsp-notice stored, for this release and while the setting is on."""
    stub = False
    NOTICE = {"id": "n1", "level": "critical", "below": "1.1.1", "title": "Bad\u202e <b>bug</b>", "text": "Update\x1b[31m now."}
    WANT = {"critical": [{"id": "n1", "title": "Bad <b>bug</b>", "text": "Update [31m now."}], "info": [], "latest": "1.1.1"}

    def put(self, **kw):
        (self.data / ".notice.json").write_text(json.dumps({"v": 1, "latest": "1.1.1", "notices": [self.NOTICE], **kw}))

    def notice(self):
        return self.req("GET", "/api/state")[2]["notice"]

    def test_shown_changed_and_off(self):
        self.start()
        self.assertIsNone(self.notice())
        self.put()  # checked again on reading, whatever is in the file
        self.assertEqual(self.notice(), self.WANT)
        self.post("/api/settings", {"set": {"update_notices": False}})
        self.assertIsNone(self.notice())
        self.post("/api/settings", {"set": {"update_notices": True}})
        self.assertEqual(self.notice(), self.WANT)
        (self.data / "settings.json").write_text("{")  # it may say off
        self.assertIsNone(self.notice())
        (self.data / "settings.json").unlink()
        self.put(latest="1.1.0", notices=[])
        self.assertIsNone(self.notice())
        (self.data / ".notice.json").write_text("[" * 100000)
        self.assertIsNone(self.notice())

    def test_env_wins(self):
        self.put()
        (self.data / "settings.json").write_text(json.dumps({"version": 1, "values": {"update_notices": True}}))
        self.start(ENV_WINS="on", UPDATE_NOTICES="off")
        self.assertIsNone(self.notice())
        self.assertEqual(self.req("GET", "/api/settings")[2]["fixed"], {"update_notices": "UPDATE_NOTICES"})
        st, _, r = self.post("/api/settings", {"set": {"update_notices": True}})
        self.assertEqual((st, r["error"]), (409, "fixed"))
        self.stop()
        (self.data / "settings.json").write_text(json.dumps({"version": 1, "values": {"update_notices": False}}))
        self.start(ENV_WINS="on", UPDATE_NOTICES="on")
        self.assertEqual(self.notice(), self.WANT)

    def test_dev_build_variable_off_and_missing_program(self):
        self.put()
        for env in ({"DSP_IMAGE_VERSION": "dev-abc1234"}, {"DSP_IMAGE_VERSION": "1.1.1"},
                    {"DSP_IMAGE_VERSION": "1.1.0", "UPDATE_NOTICES": "off"},
                    {"UPDATE_NOTICES": "", "DSP_NOTICE_LIB": "/nonexistent"}):
            with self.subTest(env=env):
                self.start(**env)
                self.assertIsNone(self.notice())
                self.stop()

    def test_setup_only_page(self):
        self.put()
        self.set_status("waiting-for-sign-in")
        self.start("--setup-only")
        self.assertEqual(self.notice(), self.WANT)


class SetupOnly(Web):
    args = ("--setup-only",)

    def test_setup_only(self):
        port = Relay.echo_server(self)
        self.env["DSP_VNC_WS"] = f"127.0.0.1:{port}"
        self.start()
        self.set_status("waiting-for-sign-in")
        self.assertEqual(self.req("GET", "/")[0], 200)
        self.assertEqual(self.req("GET", "/status.json")[2]["state"], "waiting-for-sign-in")
        st, _, s = self.req("GET", "/api/state")
        self.assertEqual((st, s["webui"], s["vnc"], set(s)), (200, "setup-only", True,
                                                              {"v", "now", "webui", "status", "auth", "vnc", "rev", "notice", "versions", "unraid"}))
        self.assertEqual(set(s["versions"]), {"image"})
        for p in ("/api/worlds", "/api/backups", "/api/import", "/api/settings"):
            self.assertEqual(self.req("GET", p)[0], 404, p)
        for p in ("/api/worlds/new", "/api/worlds/load", "/api/backups/now", "/api/settings", "/api/pin"):
            self.assertEqual(self.post(p, {"id": "x"})[0], 404, p)
        self.assertEqual(self.post("/api/login", {"pin": "x"})[2], {"ok": True, "pin_set": False})
        c, head = Relay.upgrade(self)
        self.assertEqual(Relay.recv_all(self, c, len(head)), head)
        c.close()
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.b / "web.pid").exists())


class MoveBackups(RealBackend):
    """"Move them here": the offer, the job with its progress, Stop, and that it needs what every change needs."""
    test_switch_request_players_cancel_rename_delete_settings = None  # RealBackend's own

    def setUp(self):
        super().setUp()
        self.old = self.b / "old"
        (self.old / "main").mkdir(parents=True)

    def old_backup(self, hour, size=3000):
        p = self.old / "main" / f"2026-12-20_{hour:02}-00-00_hourly__autosave_0.tar.zst"
        with open(p, "wb") as f:
            f.write(b"backup %d" % hour)
            f.truncate(size)
        return p

    def init(self):  # as at every start of the server
        subprocess.run([sys.executable, "-I", str(BACKUP), "world", "init"], env=self.env, check=True,
                       stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    def disk(self):
        return self.req("GET", "/api/state")[2]["disk"]["backups"]

    def test_offer_move_and_result(self):
        for h in range(3):
            self.old_backup(h)
        self.start(BACKUP_KEEP=3)
        self.assertIsNone(self.disk()["old"])  # before the server has looked at the folders
        self.assertFalse(self.disk()["movable"])  # the backups in use are not the old folder
        self.init()
        before = sorted(p.name for p in self.b.rglob("*"))
        d = self.disk()["old"]
        self.assertEqual((d["count"], d["size"], d["over"], d["over_later"]), (3, 9000, 1, 0))
        self.assertIn("place", d)
        self.assertEqual(sorted(p.name for p in self.b.rglob("*")), before)  # asking writes nothing
        st, _, out = self.post("/api/backups/move", {"x": 1})
        self.assertEqual((st, out["error"]), (400, "bad-request"))
        self.assertEqual(self.post("/api/backups/move", headers={"X-DSP-Request": None})[2]["error"], "csrf")
        st, _, out = self.post("/api/backups/move")
        self.assertEqual((st, out["job"]["kind"], out["job"]["cancellable"]), (202, "move", True))
        job = Actions.wait_job(self, out["job"]["id"])
        self.assertEqual((job["exit"], job["result"]["moved"], job["result"]["left"], job["result"]["over"]), (0, 3, [], 1))
        self.assertIsNone(self.disk()["old"])
        self.assertEqual(len(self.req("GET", "/api/backups")[2]["backups"]), 3)
        self.assertEqual((list(self.old.iterdir()), list((self.b / "jobs").iterdir())), ([], []))
        self.stop()
        self.start(DSP_OLD_BACKUPS=self.backups)  # the default: the backups in use are in the old folder
        self.assertEqual((self.disk()["movable"], self.disk()["old"]), (True, None))

    def test_progress_stop_and_the_end_of_dsp_web(self):
        for h in range(3):
            self.old_backup(h, 80 << 20)
        self.init()
        self.start()
        jid = self.post("/api/backups/move")[2]["job"]["id"]
        self.assertEqual(self.post("/api/backups/now")[2]["error"], "job-running")
        deadline = time.time() + 60
        while time.time() < deadline:
            p = self.req("GET", "/api/state")[2]["job"].get("progress")
            if p and p["bytes"]:
                break
            time.sleep(0.05)
        self.assertEqual((p["count"], p["size"], p["waiting"]), (3, 240 << 20, False))
        self.assertEqual(self.post("/api/job/cancel", {"id": jid})[0], 200)
        job = Actions.wait_job(self, jid)
        self.assertTrue(job["result"]["cancelled"])
        self.assertNotIn("progress", job)
        d = self.disk()["old"]
        self.assertEqual(d["count"] + job["result"]["moved"], 3)
        # dsp-web ends during a move: the move stops as well, with nothing half done.
        self.post("/api/backups/move")
        deadline, seen = time.time() + 60, []
        while time.time() < deadline and not seen:
            seen = list(self.backups.glob("main/.*.moving"))
            time.sleep(0.02)
        self.assertTrue(seen, "no move was under way")
        self.stop()
        with open(self.data / ".move.lock") as lock:  # the move has it until it has ended, at its next safe point
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.time(), deadline, "the move goes on")
                    time.sleep(0.02)
        have = [p.name for d in (self.old, self.backups) for p in (d / "main").iterdir()]
        self.assertEqual(sorted(have), sorted(f"2026-12-20_{h:02}-00-00_hourly__autosave_0.tar.zst" for h in range(3)))


class BackupsPlace(unittest.TestCase):
    """Where the backups are, from mountinfo: an Unraid share, a pool or disk, a volume; and whether the saves share it."""

    def test_places(self):
        web = SourceFileLoader("dsp_web_place", str(WEB)).load_module()
        base = "600 500 0:61 / / rw - overlay overlay rw\n"
        shfs = "70{} 600 0:52 {} {} rw,noatime - fuse.shfs shfs rw\n"
        disk = "70{} 600 {} {} {} rw shared:1 - {} {} rw\n"
        cases = {
            "one share": (base + shfs.format(0, "/appdata/dsp-nebula", "/appdata") + shfs.format(1, "/appdata/dsp-nebula/backups", "/backups"),
                          {"folder": "/appdata/dsp-nebula/backups", "share": "appdata", "shared": True}),
            "two shares": (base + shfs.format(0, "/appdata/dsp-nebula", "/appdata") + shfs.format(1, "/my\\040backups/dsp", "/backups"),
                           {"folder": "/my backups/dsp", "share": "my backups", "shared": None}),
            "pool and share": (base + disk.format(0, "0:40", "/appdata/dsp-nebula", "/appdata", "btrfs", "/dev/nvme0n1p1")
                               + shfs.format(1, "/backups/dsp", "/backups"), {"folder": "/backups/dsp", "share": "backups", "shared": None}),
            "one disk": (base + disk.format(0, "8:1", "/srv/dsp", "/appdata", "ext4", "/dev/sda1")
                         + disk.format(1, "8:1", "/srv/dsp/backups", "/backups", "ext4", "/dev/sda1"),
                         {"folder": "/srv/dsp/backups", "share": None, "shared": True}),
            "two disks": (base + disk.format(0, "8:1", "/srv/dsp", "/appdata", "ext4", "/dev/sda1")
                          + disk.format(1, "8:17", "/", "/backups", "ext4", "/dev/sdb1"), {"folder": "/", "share": None, "shared": False}),
            "one zfs pool": (base + disk.format(0, "0:50", "/dsp-nebula", "/appdata", "zfs", "cache/appdata")
                             + disk.format(1, "0:51", "/dsp", "/backups", "zfs", "cache/backups"), {"folder": "/dsp", "share": None, "shared": True}),
            "two zfs pools": (base + disk.format(0, "0:50", "/", "/appdata", "zfs", "fast/a") + disk.format(1, "0:51", "/", "/backups", "zfs", "slow/b"),
                              {"folder": "/", "share": None, "shared": False}),
            "not mounted at all": (base, None),
            "nothing readable": ("junk\n\n - \n", None),
        }
        with tempfile.TemporaryDirectory() as d:
            for name, (text, want) in cases.items():
                f = Path(d) / "mi"
                f.write_text(text)
                self.assertEqual(web.backups_place("/appdata/saves", "/backups", str(f)), want, name)
            f.write_text(cases["one share"][0].splitlines()[1] + "\n")  # no /backups path: the folder in Appdata
            self.assertEqual(web.backups_place("/appdata/saves", "/appdata/backups", str(f)),
                             {"folder": "/appdata/dsp-nebula/backups", "share": "appdata", "shared": True})
            self.assertIsNone(web.backups_place("/appdata/saves", "/backups", d + "/none"))


class BackupTimes(Web):
    """/api/backups gives each backup's time as seconds too, read in the container's time zone (summer time as well)."""

    def test_epoch(self):
        web = SourceFileLoader("dsp_web_times", str(WEB)).load_module()
        old = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/New_York"
            time.tzset()
            got = web.with_epoch({"backups": [{"time": "2026-12-21_17-30-00"}, {"time": "2026-07-01_12-00-00"}, {"time": "x"}, {}]})
        finally:
            os.environ.pop("TZ") if old is None else os.environ.__setitem__("TZ", old)
            time.tzset()
        self.assertEqual([b["at"] for b in got["backups"]], [1797892200, 1782921600, None, None])


class Resources(Web):
    def proc_stat(self):
        f = Path(f"/proc/{self.proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
        status = dict(x.split(":", 1) for x in Path(f"/proc/{self.proc.pid}/status").read_text().splitlines() if ":" in x)
        # fields after the name: state is [0]; utime [11], stime [12], nice [16]
        return int(f[11]) + int(f[12]), int(f[16]), int(status["voluntary_ctxt_switches"]), int(status["VmRSS"].split()[0])

    def test_idle_memory_nice_overload_slowloris(self):
        self.start()
        for _ in range(5):
            self.req("GET", "/api/state")
        time.sleep(0.5)
        ticks0, nice, sw0, _ = self.proc_stat()
        time.sleep(3)
        ticks1, _, sw1, rss = self.proc_stat()
        self.assertLessEqual(ticks1 - ticks0, 1, "cpu at rest")
        self.assertLessEqual(sw1 - sw0, 2, "wake-ups at rest")
        self.assertEqual(nice, 19)
        self.assertLess(rss, 64 * 1024, f"VmRSS {rss} kB")
        # 40 connections that send nothing: 16 are taken (and dropped after the 10 s timeout), the rest get a 503.
        socks = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(40)]
        time.sleep(0.5)
        busy = 0
        for s in socks:
            s.settimeout(0.2)
            try:
                if b" 503 " in s.recv(200):
                    busy += 1
            except socket.timeout:
                pass
        self.assertGreater(busy, 0)
        slow = socks[0]
        # One header byte every second never trips a per-recv timeout; the request's deadline closes it anyway.
        slow.sendall(b"GET / HTTP/1.1\r\nHo")
        slow.settimeout(1)
        t0 = time.monotonic()
        closed = False
        while time.monotonic() - t0 < 16 and not closed:
            try:
                slow.sendall(b"x")
                if slow.recv(4096) == b"":
                    closed = True
            except socket.timeout:
                pass
            except (ConnectionResetError, BrokenPipeError):
                closed = True
        self.assertTrue(closed, "a request that trickles in is closed")
        self.assertLess(time.monotonic() - t0, 13, "a connection that never finishes is dropped after about 10 s")
        for s in socks:
            s.close()
        time.sleep(0.3)
        self.assertEqual(self.req("GET", "/api/state")[0], 200)
        self.assertIsNone(self.proc.poll())


class Hardening(Web):
    stub = False

    def test_settings_unreadable_fails_closed(self):
        self.set_pin("1234")
        self.start()
        good = (self.data / "settings.json").read_bytes()
        (self.data / "settings.json").write_bytes(good[:-5])  # a write cut short, a hand edit
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["auth"]["writable"], s["auth"]["why_readonly"]), (False, "settings"))
        st, _, body = self.post("/api/worlds/new", {"id": "pwned"})
        self.assertEqual((st, body["error"]), (503, "settings-unreadable"))
        self.assertEqual(self.post("/api/login", {"pin": "1234"})[0], 503)
        self.assertEqual(self.req("GET", "/api/settings")[0], 503)
        self.assertFalse((self.worlds / "worlds" / "pwned").exists())
        self.assertEqual((self.data / "settings.json").read_bytes(), good[:-5])  # never written over
        # The console's recovery: moved aside, and no PIN until one is set in the WebUI again.
        env = dict(self.env, DSP_DATA=str(self.data))
        p = subprocess.run([sys.executable, "-I", str(BACKUP), "settings", "reset", "pin"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(list(self.data.glob("settings.json.bad-*")))
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["auth"]["pin_set"], s["auth"]["writable"]), (False, True))
        self.assertEqual(self.post("/api/pin", {"new": "5678"})[0], 200)
        self.assertTrue(self.req("GET", "/api/state")[2]["auth"]["pin_set"])

    def test_lists_follow_the_host_rule_and_control_characters(self):
        self.start()
        evil = f"evil.example:{self.port}"
        for path in ("/api/worlds", "/api/backups", "/api/import", "/api/settings"):
            st, _, body = self.req("GET", path, host=evil)
            self.assertEqual((st, body["error"]), (403, "host"), path)
            self.assertEqual(self.req("GET", path)[0], 200, path)
        self.assertEqual(self.req("GET", "/api/state", host=evil)[0], 200)
        st, _, body = self.post("/api/backups/verify", {"backup": "2026-01-01_00-00-00_manual_x\n[12:00:00] forged"})
        self.assertEqual((st, body["error"]), (400, "bad-request"))
        st, _, body = self.post("/api/worlds/new", {"id": "a", "name": "x\ny"})
        self.assertEqual((st, body["error"]), (400, "bad-request"))
        self.assertNotIn("forged", self.log())

    def test_starts_with_a_broken_settings_file(self):
        (self.data / "settings.json").write_text("{not json")
        self.start()
        s = self.req("GET", "/api/state")[2]
        self.assertEqual((s["auth"]["writable"], s["auth"]["why_readonly"]), (False, "settings"))
        self.assertIn("the settings file cannot be read", self.log())


class LogAndSpeed(Web):
    def test_log_needs_write_access(self):
        # The log names client addresses and every action: with a PIN set, only a session reads it, also by IP.
        self.set_pin("8642")
        self.start()
        for host in (f"127.0.0.1:{self.port}", f"203.0.113.7:{self.port}", f"dsp.local:{self.port}"):
            st, _, body = self.req("GET", "/api/log", host=host)
            self.assertEqual((st, body["error"]), (401, "pin-required"), host)
        _, h, _ = self.post("/api/login", {"pin": "8642"})
        st, _, body = self.req("GET", "/api/log", headers={"Cookie": h["set-cookie"].split(";")[0]})
        self.assertEqual((st, body["ok"]), (200, True))

    def test_log_moves_aside_and_refusals_are_counted(self):
        slog = self.b / "logs" / "server.log"
        slog.parent.mkdir()
        slog.write_bytes(b"x" * ((4 << 20) + 10))
        self.start(DSP_LOG_FILE=slog)
        for _ in range(100):  # the first line, which moves it, comes just after the port opens
            if slog.with_name("server.log.1").exists() and slog.exists():
                break
            time.sleep(0.05)
        self.assertEqual(slog.with_name("server.log.1").stat().st_size, (4 << 20) + 10)
        self.assertLess(slog.stat().st_size, 1000)
        for _ in range(60):  # refused before any check of who it is: at most 20 lines a minute from one address
            self.post("/api/worlds/new", {"id": "x"}, headers={"X-DSP-Request": None})
        self.assertEqual(slog.read_text().count("new -> csrf"), 20)
        # An upload's name is not logged before it passes the checks.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/upload?name=INJECTED%20TEXT.dsv", body=b"VFSAVE",
                  headers={"Content-Type": "application/octet-stream", "Origin": "http://evil.example"})
        self.assertEqual(c.getresponse().status, 403)
        c.close()
        self.assertNotIn("INJECTED", self.log())

    def test_server_log_tail_noise_and_secrets(self):
        slog = self.b / "logs" / "server.log"
        slog.parent.mkdir()
        self.start(DSP_LOG_FILE=slog)
        self.assertEqual(len(self.req("GET", "/api/log")[2]["server"]), 1)  # only "listening on port"
        big = "".join(f"[10:00:00] Backups: line {i} {'x' * 60}\n" for i in range(80000))  # about 6 MB
        slog.write_text(big + "[10:01:00] Saves: main is the running save now\n")
        self.glog.write_text("[Info   :   BepInEx] Loading [Nebula 0.9.27]\n"
                             + "".join(f"[Info   : Nebula] Registering {i}PacketProcessor\n" for i in range(300))
                             + "[Info   : Nebula] Server password: hunter2\n\n[Message: Nebula] Listening server on port 8469\n")
        t0 = time.monotonic()
        st, _, body = self.req("GET", "/api/log")
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(st, 200)
        self.assertEqual(len(body["server"]), 150)
        self.assertEqual(body["server"][-1], "[10:01:00] Saves: main is the running save now")
        self.assertEqual(body["game"], ["[Info   :   BepInEx] Loading [Nebula 0.9.27]",
                                        "(a line about a password or key, not shown here)",
                                        "[Message: Nebula] Listening server on port 8469"])
        self.assertNotIn("hunter2", json.dumps(body))
        # A short log: the one before (server.log.1) fills it up.
        slog.with_name("server.log.1").write_text("[09:00:00] older\n")
        slog.write_text("[10:02:00] newer\n")
        self.assertEqual(self.req("GET", "/api/log")[2]["server"], ["[09:00:00] older", "[10:02:00] newer"])
        # The lists' Host rule.
        self.assertEqual(self.req("GET", "/api/log", host=f"evil.example:{self.port}")[0], 403)
        # dsp-web's own lines land in it too.
        self.post("/api/worlds/cancel")
        self.assertIn("WebUI: 127.0.0.1 cancel", slog.read_text())

    def test_game_speed_trend_fills_with_no_page_open(self):
        # dsp-web samples the autosaves on its own: autosaves made while nobody asks for /api/state still count.
        self.start(DSP_SPEED_SAMPLE_S="0.1")
        t = int(time.time()) - 3600
        self.set_status("server-running", step_since=t)
        tick, when = 60_000, t + 600
        os.utime(dsv(self.saves / "_autosave_0.dsv", tick=tick), (when, when))
        for i in range(4):
            os.rename(self.saves / "_autosave_0.dsv", self.saves / "_autosave_1.dsv")
            tick, when = tick + 480 * (60 - i * 10), when + 480
            os.utime(dsv(self.saves / "_autosave_0.dsv", tick=tick), (when, when))
            time.sleep(0.5)
        self.assertEqual(self.req("GET", "/api/state")[2]["speed"]["history"], [60.0, 50.0, 40.0, 30.0])

    def test_log_etag(self):
        slog = self.b / "logs" / "server.log"
        slog.parent.mkdir(parents=True, exist_ok=True)
        slog.write_text("[10:00:00] one\n")
        self.start(DSP_LOG_FILE=slog)
        st, hd, body = self.req("GET", "/api/log")
        tag = hd.get("etag")
        self.assertEqual((st, body["server"][0]), (200, "[10:00:00] one"))
        self.assertTrue(tag)
        st, hd, body = self.req("GET", "/api/log", headers={"If-None-Match": tag})
        self.assertEqual((st, hd.get("etag"), body), (304, tag, b""))
        with open(slog, "a") as f:
            f.write("[10:00:01] two\n")
        st, hd, body = self.req("GET", "/api/log", headers={"If-None-Match": tag})
        self.assertEqual((st, body["server"][-1]), (200, "[10:00:01] two"))
        self.assertNotEqual(hd.get("etag"), tag)

    def test_game_speed_from_the_autosaves(self):
        self.start()
        t = int(time.time()) - 3600
        self.set_status("server-running", step_since=t)
        self.assertEqual(self.req("GET", "/api/state")[2]["speed"],
                         {"ups": None, "paused": False, "at": None, "from": [], "running_since": t, "history": []})
        for name, tick, when in (("_autosave_1", 60_000, t + 600), ("_autosave_0", 60_000 + 480 * 60, t + 1080),
                                 ("_autosave_2", 10, t - 600)):
            os.utime(dsv(self.saves / f"{name}.dsv", tick=tick), (when, when))
        sp = self.req("GET", "/api/state")[2]["speed"]
        self.assertEqual((sp["ups"], sp["paused"], sp["at"], sp["from"]), (60.0, False, t + 1080, ["_autosave_0", "_autosave_1"]))
        self.assertEqual(sp["history"], [60.0])
        self.assertEqual(self.req("GET", "/api/state")[2]["speed"]["history"], [60.0])  # one value per autosave
        # The next autosave: a second value; the trend keeps the last 24.
        tick, when = 60_000 + 480 * 60, t + 1080
        for i in range(30):
            os.rename(self.saves / "_autosave_0.dsv", self.saves / "_autosave_1.dsv")
            tick, when = tick + 480 * 30, when + 480
            os.utime(dsv(self.saves / "_autosave_0.dsv", tick=tick), (when, when))
            sp = self.req("GET", "/api/state")[2]["speed"]
        self.assertEqual((len(sp["history"]), sp["history"][0], sp["history"][-1]), (24, 30.0, 30.0))
        # A save loaded again in the running game (/server load: the keeper writes loaded_at): the speed and its
        # trend start over from there; the uptime stays.
        self.set_status("server-running", step_since=t, loaded_at=when + 10)
        sp = self.req("GET", "/api/state")[2]["speed"]
        self.assertEqual((sp["ups"], sp["history"], sp["running_since"]), (None, [], t))
        os.rename(self.saves / "_autosave_0.dsv", self.saves / "_autosave_1.dsv")
        os.utime(self.saves / "_autosave_1.dsv", (when + 500, when + 500))
        os.utime(dsv(self.saves / "_autosave_0.dsv", tick=tick + 480 * 45), (when + 980, when + 980))
        sp = self.req("GET", "/api/state")[2]["speed"]
        self.assertEqual((sp["ups"], sp["history"]), (45.0, [45.0]))
        # A new run of the game starts a new trend.
        self.set_status("server-running", step_since=t + 50000)
        self.assertEqual(self.req("GET", "/api/state")[2]["speed"]["history"], [])
        self.set_status("server-loading")
        self.assertIsNone(self.req("GET", "/api/state")[2]["speed"])
        self.assertIsNone(self.req("GET", "/api/state")[2]["backup"])


class Upload(Web):
    env_extra = {"DSP_UPLOAD_MARGIN": str(1 << 20)}  # the 5 GB that stay free: 1 MiB here (a test disk is small)

    def up(self, name, data, headers=None, host=None, mtime=None, step=1 << 20, gap=0.0, stop_after=None, length=None):
        """POST /api/upload as the page sends it: (status, JSON). STOP_AFTER bytes: the connection is closed there
        (a cancel); then (None, None)."""
        host = host or f"127.0.0.1:{self.port}"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        path = f"/api/upload?name={urllib.parse.quote(name)}" + (f"&mtime={mtime}" if mtime else "")
        c.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
        h = {"Host": host, "Origin": f"http://{host}", "X-DSP-Request": "1", "Content-Type": "application/octet-stream",
             "Content-Length": str(len(data) if length is None else length)}
        h.update(headers or {})
        for k, v in h.items():
            if v is not None:
                c.putheader(k, v)
        c.endheaders()
        try:
            for i in range(0, len(data), step):
                if stop_after is not None and i >= stop_after:
                    c.close()
                    return None, None
                c.send(data[i:i + step])
                if gap:
                    time.sleep(gap)
        except OSError:
            pass
        try:
            r = c.getresponse()
            out = r.read()
        except OSError:
            return None, None
        finally:
            c.close()
        return r.status, (json.loads(out) if out else None)

    def save_bytes(self, size=3 << 20):
        return full_dsv(self.b / "src.dsv", size=size).read_bytes()

    def imp(self):
        return sorted(p.name for p in (self.worlds / "import").iterdir())

    def test_upload_lands_whole_in_the_import_list(self):
        (self.worlds / "import" / ".uploading-old").mkdir()  # left by a dsp-web that ended mid-upload
        self.start()
        self.assertNotIn(".uploading-old", self.imp())
        data = self.save_bytes()
        mtime = 1_700_000_000_123
        st, body = self.up("My Save.server", b"players' mechas", mtime=mtime)
        self.assertEqual((st, body), (200, {"ok": True, "name": "My Save.server", "size": 15}))
        st, body = self.up("My Save.dsv", data, mtime=mtime)
        self.assertEqual((st, body["ok"], body["size"]), (200, True, len(data)), body)
        self.assertEqual(self.imp(), ["My Save.dsv", "My Save.server"])
        self.assertEqual((self.worlds / "import" / "My Save.dsv").read_bytes(), data)
        self.assertEqual(int((self.worlds / "import" / "My Save.dsv").stat().st_mtime), mtime // 1000)
        sets = self.req("GET", "/api/import")[2]["sets"]
        self.assertEqual([(x["name"], x["status"]) for x in sets], [("My Save", "ok")])
        st, body = self.up("My Save.dsv", data)
        self.assertEqual((st, body["error"]), (409, "exists"))
        self.assertIn(f"upload My Save.dsv (3 MB", self.log())

    def test_refusals(self):
        self.start()
        data = self.save_bytes(4096)
        for name in ("../x.dsv", "a/b.dsv", ".x.dsv", "-x.dsv", "x.txt", "x", "x.dsv\x01", "a\\b.dsv", "x" * 201 + ".dsv"):
            st, body = self.up(name, data)
            self.assertEqual((st, body["error"]), (400, "bad-request"), name)
        st, body = self.up("x.dsv", b"PK\x03\x04" + b"\0" * 5000)
        self.assertEqual((st, body["error"]), (415, "not-a-save"))
        st, body = self.up("x.dsv", b"", length=(64 << 30) + 1)
        self.assertEqual((st, body["error"]), (413, "too-large"))
        st, body = self.up("x.dsv", b"")
        self.assertEqual((st, body["error"]), (400, "bad-request"))
        # The page's headers: X-DSP-Request, Origin, the content type; Content-Length.
        for h in ({"X-DSP-Request": None}, {"Origin": "http://evil.example"}, {"Origin": None},
                  {"Content-Type": "application/json"}, {"Sec-Fetch-Site": "cross-site"}):
            st, body = self.up("x.dsv", data, headers=h)
            self.assertEqual((st, body["error"]), (403, "csrf"), h)
        st, body = self.up("x.dsv", data, headers={"Content-Length": None, "Transfer-Encoding": "chunked"})
        self.assertEqual(st, 411)
        # Who may change things: a Host that is not a home-network name, or a PIN without its session.
        st, body = self.up("x.dsv", data, host=f"dsp.example.com:{self.port}")
        self.assertEqual((st, body["error"]), (403, "host"))
        self.assertEqual([p for p in self.imp() if p not in ("done", "rejected")], [])
        self.assertEqual(self.req("GET", "/api/state")[2]["auth"]["writable"], True)

    def test_needs_the_pin(self):
        self.set_pin("97531")
        self.start()
        st, body = self.up("x.dsv", self.save_bytes(4096))
        self.assertEqual((st, body["error"]), (401, "pin-required"))
        _, h, _ = self.post("/api/login", {"pin": "97531"})
        st, body = self.up("x.dsv", self.save_bytes(4096), headers={"Cookie": h["set-cookie"].split(";")[0]})
        self.assertEqual(st, 200)

    def test_no_room(self):
        self.start(DSP_UPLOAD_MARGIN=10 ** 18)
        st, body = self.up("x.dsv", self.save_bytes(4096))
        self.assertEqual((st, body["error"]), (507, "no-room"))
        self.assertEqual(self.imp(), [])

    def test_room_for_the_import_too(self):
        # The import copies the save into saves/worlds (same disk here): the upload needs twice its size, plus the
        # room that stays free. 1 GiB announced, with room for 1.5 GiB: refused before any byte is read.
        (self.worlds / "worlds").mkdir()
        st = os.statvfs(self.worlds / "import")
        free = st.f_bavail * st.f_frsize
        if free < 2 << 30:
            self.skipTest("needs 2 GiB free on the test disk")
        self.start(DSP_UPLOAD_MARGIN=free - (3 << 29))
        st, body = self.up("big.dsv", b"", length=1 << 30)
        self.assertEqual((st, body["error"]), (507, "no-room"), body)
        self.assertIn("its copy when it is imported", body["message"])
        # The files next to a save are capped lower than the .dsv.
        self.stop()
        self.start()
        st, body = self.up("big.server", b"", length=(2 << 30) + 1)
        self.assertEqual((st, body["error"]), (413, "too-large"))

    def test_refusal_reaches_a_sender_still_sending(self):
        (self.worlds / "import" / "dup.dsv").write_bytes(b"mine")
        self.start()
        data = self.save_bytes(64 << 20)
        # As a browser sends: the whole body first (a send that fails is what the page sees), then the answer.
        c = socket.create_connection(("127.0.0.1", self.port))
        c.sendall(f"POST /api/upload?name=dup.dsv HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:"
                  f"{self.port}\r\nX-DSP-Request: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: "
                  f"{len(data)}\r\n\r\n".encode())
        c.settimeout(15)
        c.sendall(data)  # raised ConnectionResetError / BrokenPipeError when the rest was not read
        answer = b""
        while chunk := c.recv(65536):
            answer += chunk
        c.close()
        self.assertTrue(answer.startswith(b"HTTP/1.1 409"), answer[:100])
        self.assertIn(b'"error":"exists"', answer)
        self.assertEqual((self.worlds / "import" / "dup.dsv").read_bytes(), b"mine")

    def test_time_from_the_browser_is_clamped(self):
        self.start()
        data = self.save_bytes(4096)
        ahead = int((time.time() + 5 * 3600) * 1000)
        self.assertEqual(self.up("a.dsv", data, mtime=ahead)[0], 200)
        self.assertLessEqual((self.worlds / "import" / "a.dsv").stat().st_mtime, time.time() + 1)
        self.assertEqual(self.up("b.dsv", data, mtime=1000)[0], 200)  # 1970: not a real time, the upload's own
        self.assertGreater((self.worlds / "import" / "b.dsv").stat().st_mtime, time.time() - 60)

    def test_a_dripping_sender_is_dropped(self):
        self.start(DSP_UPLOAD_IDLE_S=3, DSP_UPLOAD_GRACE_S=2, DSP_UPLOAD_MIN_RATE=65536)
        c = socket.create_connection(("127.0.0.1", self.port))
        c.sendall(f"POST /api/upload?name=drip.dsv HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:"
                  f"{self.port}\r\nX-DSP-Request: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: 100000"
                  "\r\n\r\nVFSAVE".encode())
        c.setblocking(False)
        t0, answer = time.monotonic(), b""
        while time.monotonic() - t0 < 12 and b"cut-short" not in answer:
            try:
                c.send(b"x")
            except OSError:
                pass
            time.sleep(0.5)
            try:
                answer += c.recv(4096)
            except BlockingIOError:
                pass
            except OSError:
                break
        c.close()
        self.assertIn(b"cut-short", answer)
        self.assertLess(time.monotonic() - t0, 8)
        self.assertEqual(self.up("next.dsv", self.save_bytes(4096))[0], 200)  # the slot is free again

    def test_cancel_one_at_a_time_and_slow_bodies(self):
        # Only the headers have the request time-out (here 2 s); the body may take longer, with pauses under the
        # idle time-out (here 3 s).
        self.start(DSP_WEB_REQUEST_S=2, DSP_UPLOAD_IDLE_S=3)
        data = self.save_bytes(2 << 20)
        results = {}
        t = threading.Thread(target=lambda: results.update(slow=self.up("slow.dsv", data, step=256 << 10, gap=0.6)))
        t.start()
        time.sleep(0.8)
        st, body = self.up("other.dsv", data)
        self.assertEqual((st, body["error"]), (409, "busy"))
        t.join(30)
        self.assertEqual(results["slow"][0], 200, results)  # about 5 s for the body
        self.assertIn("slow.dsv", self.imp())
        # Canceled halfway: nothing is left, and the next upload goes.
        self.assertEqual(self.up("cut.dsv", data, step=256 << 10, stop_after=512 << 10), (None, None))
        for _ in range(50):
            if "upload cut.dsv -> " in self.log():
                break
            time.sleep(0.1)
        self.assertIn("upload cut.dsv -> cut-short", self.log())
        self.assertEqual([p for p in self.imp() if p.startswith(".uploading") or p == "cut.dsv"], [])
        # A body that stops without closing: dropped after the idle time-out, nothing left.
        c = socket.create_connection(("127.0.0.1", self.port))
        c.sendall(f"POST /api/upload?name=idle.dsv HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:"
                  f"{self.port}\r\nX-DSP-Request: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: 100000"
                  "\r\n\r\n".encode() + data[:1000])
        c.settimeout(10)
        t0 = time.monotonic()
        answer = b""
        while True:  # the headers and the body may come in two reads (the answer ends with the connection)
            part = c.recv(4096)
            if not part:
                break
            answer += part
        c.close()
        self.assertTrue(2.5 < time.monotonic() - t0 < 8, time.monotonic() - t0)
        self.assertIn(b"cut-short", answer)
        self.assertEqual([p for p in self.imp() if p.startswith(".uploading") or p == "idle.dsv"], [])
        # Headers that do not arrive whole in time are still cut at 2 s.
        c = socket.create_connection(("127.0.0.1", self.port))
        c.sendall(b"POST /api/upload?name=h.dsv HTTP/1.1\r\nHost: 127.0.0.1\r\n")
        c.settimeout(10)
        t0 = time.monotonic()
        self.assertEqual(c.recv(4096), b"")
        self.assertLess(time.monotonic() - t0, 4)
        c.close()

    def test_setup_only_has_no_upload(self):
        self.start("--setup-only")
        st, body = self.up("x.dsv", self.save_bytes(4096))
        self.assertEqual(st, 404)


class LogBundle(Web):
    """GET /api/logs.tar.gz: the support bundle (logs, versions, summary, settings and nebula.cfg without secrets)."""

    def bundle(self, **kw):
        st, hd, body = self.req("GET", "/api/logs.tar.gz", **kw)
        if st != 200:
            return st, hd, body, None
        import io
        import tarfile
        files = {}
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as t:
            for m in t.getmembers():
                files[m.name] = t.extractfile(m).read()
        return st, hd, body, files

    def fill(self):
        logs = self.data / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "server.log.1").write_text("[09:00:00] older part\n")
        (logs / "server.log").write_text("[10:00:00] Saves: main is the running save now\n")
        self.glog.write_text("[Info   :   BepInEx] Loading [Nebula 0.9.27]\n"
                             "[Info   : Nebula] Server password: hunter2\n"
                             "[Info   :NebulaMultiplayerMod] >> RemoteAccessPassword: Protected\n"
                             "[Info   :NebulaMultiplayerMod] >> RemoteAccessPassword: hunter2\n"
                             "[Message: Nebula] Listening server on port 8469\n")
        cfg = self.glog.parent / "config"
        cfg.mkdir()
        (cfg / "nebula.cfg").write_text("[Server]\n\n## The password\n# Setting type: String\n"
                                        "ServerPassword = sw0rdfish\nRemoteAccessPassword = r3mote\n"
                                        "Port = 8469\nEnableUPnp = false\n")
        mods = self.b / "mods"
        (mods / "user").mkdir(parents=True)
        (mods / "profile.lock").write_text("xiaoye97-BepInEx-5.4.17\nnebula-NebulaMultiplayerMod-0.9.27\n")
        (mods / "user" / "MyMod.dll").write_bytes(b"MZ")

    def test_contents_and_redaction(self):
        self.fill()
        self.set_pin("13579")
        # Values a future version may add (the Multiplayer settings): every secret name goes, whatever its place.
        s = json.loads((self.data / "settings.json").read_text())
        pin_rec = s["pin"]
        s.setdefault("values", {}).update({"server_password": "letmein", "remote_access_password": "adm1n",
                                           "ServerPassword": "letmein2", "api_token": "tok3n", "empty_password": "",
                                           "backup_keep": 7})
        s["extra"] = {"nested": [{"RemoteAccessPassword": "deep-secret", "webuiPin": "2468", "Ping": 42}]}
        (self.data / "settings.json").write_text(json.dumps(s))
        self.start(DSP_LOG_FILE=self.data / "logs" / "server.log")
        st, _, body = self.req("GET", "/api/logs.tar.gz")
        self.assertEqual((st, body["error"]), (401, "pin-required"))
        _, h, _ = self.post("/api/login", {"pin": "13579"})
        cookie = {"Cookie": h["set-cookie"].split(";")[0]}
        st, hd, raw, files = self.bundle(headers=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(hd["content-type"], "application/gzip")
        self.assertRegex(hd["content-disposition"],
                         r'^attachment; filename="dsp-nebula-logs-1\.1\.0-\d{8}-\d{6}Z\.tar\.gz"$')
        top = hd["content-disposition"].split('"')[1][:-len(".tar.gz")]
        names = sorted(n.split("/", 1)[1] for n in files)
        self.assertTrue(all(n.startswith(top + "/") for n in files))
        # Not the computer's name: with host networking that is the name somebody gave the server.
        self.assertNotIn(socket.gethostname(), hd["content-disposition"] + "".join(files))
        self.assertEqual(names, ["LogOutput.log", "README.txt", "nebula.cfg", "server.log", "server.log.1",
                                 "settings.json", "summary.txt", "versions.txt"])
        f = {n.split("/", 1)[1]: v.decode() for n, v in files.items()}
        self.assertEqual(f["server.log.1"], "[09:00:00] older part\n")
        self.assertIn("[10:00:00] Saves: main is the running save now", f["server.log"])
        self.assertIn("Listening server on port 8469", f["LogOutput.log"])
        self.assertIn("(a line about a password or key, removed)", f["LogOutput.log"])
        # Nebula's own "is a password set" line stays: it never holds a password and helps support.
        self.assertIn(">> RemoteAccessPassword: Protected", f["LogOutput.log"])
        # No secret anywhere in the bundle.
        blob = raw.decode("latin-1") + "".join(f.values())
        for secret in ("hunter2", "sw0rdfish", "r3mote", "letmein", "adm1n", "tok3n", "deep-secret", "2468",
                       pin_rec["hash"], pin_rec["salt"]):
            self.assertNotIn(secret, blob, secret)
        self.assertIn("ServerPassword = (removed)", f["nebula.cfg"])
        self.assertIn("RemoteAccessPassword = (removed)", f["nebula.cfg"])
        self.assertIn("Port = 8469", f["nebula.cfg"])
        js = json.loads(f["settings.json"])
        self.assertEqual(js["pin"]["state"], "set")
        self.assertTrue(all(v == "(removed)" for k, v in js["pin"].items() if k != "state"), js["pin"])
        for k in ("server_password", "remote_access_password", "ServerPassword", "api_token"):
            self.assertEqual(js["values"][k], "(removed)", k)
        self.assertEqual((js["values"]["empty_password"], js["values"]["backup_keep"]), ("", 7))
        self.assertEqual(js["extra"]["nested"][0], {"RemoteAccessPassword": "(removed)", "webuiPin": "(removed)",
                                                    "Ping": 42})
        # versions.txt and summary.txt.
        for want in ("image: dsp-nebula 1.1.0", "nebula: 0.9.27", "wine: ", "nebula-NebulaMultiplayerMod-0.9.27",
                     "MyMod.dll"):
            self.assertIn(want, f["versions.txt"])
        for want in ("running save: ", "players: ", "free disk, saves: ", "free disk, backups: ", "memory: ",
                     "cpus: ", "uptime: "):
            self.assertIn(want, f["summary.txt"])
        self.assertIn("available", f["summary.txt"])
        # One line in the server log, with the address (written once the last byte is sent).
        for _ in range(50):
            if "WebUI: logs downloaded by 127.0.0.1" in (self.data / "logs" / "server.log").read_text():
                break
            time.sleep(0.1)
        else:
            self.fail("no log line")

    def test_home_network_rule_without_a_pin(self):
        self.fill()
        self.start()
        self.assertEqual(self.bundle()[0], 200)
        for host in (f"evil.example:{self.port}", f"dsp.example.com:{self.port}"):
            st, _, body, _ = self.bundle(host=host)
            self.assertEqual((st, body["error"]), (403, "host"), host)
        # Only GET.
        self.assertEqual(self.post("/api/logs.tar.gz")[0], 404)

    def test_broken_settings_and_missing_files(self):
        (self.data / "settings.json").write_text('{"pin": {"state": "set", "hash": "abc"')
        self.start()
        # A settings file that cannot be read makes everything read-only, the bundle too.
        self.assertEqual(self.bundle()[0], 503)
        self.stop()
        (self.data / "settings.json").unlink()
        self.start()
        st, _, _, files = self.bundle()
        names = sorted(n.split("/", 1)[1] for n in files)
        self.assertEqual(names, ["README.txt", "summary.txt", "versions.txt"])
        readme = next(v for n, v in files.items() if n.endswith("README.txt")).decode()
        self.assertIn("settings.json: not there", readme)

    def test_caps(self):
        self.fill()
        logs = self.data / "logs"
        line = "[10:00:00] Backups: " + "x" * 80 + "\n"
        (logs / "server.log").write_text("FIRST LINE\n" + line * 30000 + "[10:00:01] the last line\n")  # about 3 MB
        self.glog.write_text("[Info] game start\n" + line * 30000 + "[Info] game end\n")
        (logs / "server.log.1").write_text(line * 30000)
        self.start(DSP_LOGS_FILE_MAX=1 << 20, DSP_LOGS_TOTAL_MAX=(2 << 20) + (512 << 10))
        st, _, raw, files = self.bundle()
        f = {n.split("/", 1)[1]: v for n, v in files.items()}
        self.assertLessEqual(len(f["server.log"]), 1 << 20)
        self.assertGreater(len(f["server.log"]), 1000 << 10)
        s = f["server.log"].decode()
        self.assertTrue(s.startswith("(the start of this log is left out"))
        self.assertNotIn("FIRST LINE", s)
        self.assertTrue(s.endswith("[10:00:01] the last line\n"))
        self.assertTrue(all(x == "" or x.startswith("[10:00:0") or x.startswith("(the start") for x in s.split("\n")))
        self.assertTrue(f["LogOutput.log"].decode().endswith("[Info] game end\n"))
        # The whole bundle is capped: the oldest part gets what is left.
        logs_total = sum(len(f[n]) for n in f if ".log" in n)
        self.assertLessEqual(logs_total, (2 << 20) + (512 << 10))
        self.assertLess(len(f.get("server.log.1", b"")), 600 << 10)
        self.assertLess(len(raw), 1 << 20)  # it is compressed

    def test_one_at_a_time_and_streamed(self):
        self.fill()
        (self.data / "logs" / "server.log").write_bytes(os.urandom(3 << 20).hex().encode()[:6 << 20])
        self.start(DSP_LOGS_FILE_MAX=6 << 20)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.putrequest("GET", "/api/logs.tar.gz", skip_host=True, skip_accept_encoding=True)
        c.putheader("Host", f"127.0.0.1:{self.port}")
        c.endheaders()
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIsNone(r.getheader("Content-Length"))  # streamed, no size up front
        self.assertEqual(r.getheader("Transfer-Encoding"), "chunked")
        r.read(1000)
        st, _, body = self.req("GET", "/api/logs.tar.gz")
        self.assertEqual((st, body["error"]), (409, "busy"))
        r.read()
        c.close()
        for _ in range(50):
            if self.bundle()[0] == 200:
                break
            time.sleep(0.1)
        else:
            self.fail("the second download was refused")


    def files_of(self, files):
        return {n.split("/", 1)[1]: v.decode("utf-8", "replace") for n, v in files.items()}

    def test_server_log_secrets(self):
        """The server's own logs: a line with a secret name and a value goes, and a configured secret value goes
        from every log, wherever it shows; other lines about the PIN stay (they help)."""
        self.fill()
        s = {"values": {}}
        s["values"].update({"server_password": "letmein-77", "remote_access_password": "adm1n-88",
                                           "pin": "2468"})
        (self.data / "settings.json").write_text(json.dumps(s))
        logs = self.data / "logs"
        (logs / "server.log").write_text("[10:00:00] WebUI: 3 wrong PINs from 10.0.0.5\n"
                                         "[10:00:01] Settings: ServerPassword=hunter3 saved\n"
                                         "[10:00:02] Settings: remote_access_password: 'x9y8z7'\n"
                                         "[10:00:03] Nebula: joined with letmein-77 by mistake\n"
                                         "[10:00:04] Nebula: admin adm1n-88\n"
                                         "[10:00:05] Saves: main is the running save now\n")
        (logs / "server.log.1").write_text("[09:00:00] api_token = abcdef\n[09:00:01] older part\n")
        self.glog.write_text("[Info   : Nebula] remote: adm1n-88\n[Message: Nebula] Listening server on port 8469\n")
        self.start(DSP_LOG_FILE=logs / "server.log")
        _, _, raw, files = self.bundle()
        f = self.files_of(files)
        blob = raw.decode("latin-1") + "".join(f.values())
        for secret in ("hunter3", "x9y8z7", "letmein-77", "adm1n-88", "abcdef", "sw0rdfish", "r3mote"):
            self.assertNotIn(secret, blob, secret)
        self.assertIn("WebUI: 3 wrong PINs from 10.0.0.5", f["server.log"])
        self.assertIn("Nebula: joined with (removed) by mistake", f["server.log"])
        self.assertIn("Saves: main is the running save now", f["server.log"])
        self.assertEqual(f["server.log"].count("(a line about a password or key, removed)"), 2)
        self.assertEqual(f["server.log.1"], "(a line about a password or key, removed)\n[09:00:01] older part\n")
        self.assertIn("Listening server on port 8469", f["LogOutput.log"])

    def test_the_join_password_of_a_handshake(self):
        """Nebula logs the whole request of a player who joins, with the join password in base64: in the bundle and on the
        Server tab neither that line's value nor the same text anywhere else."""
        self.fill()
        sent = base64.b64encode(b"nebula-player:sw0rdfish").decode()
        wrong = base64.b64encode(b"nebula-player:my-other-password").decode()
        pad = " " * 28
        self.glog.write_text("[Info   :NebulaMultiplayerMod] WebSocket.acceptHandshake|A handshake request from [::ffff:(IPv4 Address)]:42574:\n"
                             f"{pad}GET /socket HTTP/1.1\r\n{pad}Authorization: Basic {sent}\r\n{pad}Upgrade: websocket\r\n"
                             f"{pad}proxy-authorization: Basic {wrong}\n"
                             f"[Info   : SomeMod] got {sent} and {base64.b64encode(b'sw0rdfish').decode()}\n")
        self.start(DSP_LOG_FILE=self.data / "logs" / "server.log")
        log = self.files_of(self.bundle()[3])["LogOutput.log"]
        tab = "\n".join(self.req("GET", "/api/log")[2]["game"])
        self.assertIn(f"{pad}Authorization: (removed)\r\n{pad}Upgrade: websocket\r\n", log)
        self.assertIn("got (removed) and (removed)", log)
        self.assertIn("Authorization: (removed)", tab)
        for where, text in (("bundle", log), ("tab", tab.split("SomeMod")[0])):
            for secret in (sent, wrong):
                self.assertNotIn(secret, text, where)

    def test_a_join_password_with_a_quote(self):
        """BepInEx writes a quote and a backslash into nebula.cfg with a backslash before it. The game sends the password without."""
        self.fill()
        password = 'sword"fish\\new'
        written = password.replace("\\", "\\\\").replace('"', '\\"')
        cfg = self.glog.parent / "config" / "nebula.cfg"
        cfg.write_text(cfg.read_text() + f"\n[Network]\nServerPassword = {written}\n")
        sent = [base64.b64encode(text.encode()).decode() for text in (password, f"nebula-player:{password}")]
        self.glog.write_text("".join(f"[Info   : SomeMod] got {text} here\n" for text in (password, written, *sent)))
        self.start(DSP_LOG_FILE=self.data / "logs" / "server.log")
        self.assertEqual(self.files_of(self.bundle()[3])["LogOutput.log"], "[Info   : SomeMod] got (removed) here\n" * 4)

    def test_addresses_that_a_proxy_adds(self):
        """Behind a proxy or a tunnel a request names the player's address and the server's name in headers of their own."""
        self.fill()
        lines = [
            ("   X-Forwarded-For: 203.0.113.7, 192.168.1.2, 2001:db8::9,[2001:db8::9]:44\r", "   X-Forwarded-For: (public address 1), 192.168.1.2, (public address 2),[(public address 2)]:44\r"),
            ("   x-forwarded-host: play.example.org:8479\r", "   x-forwarded-host: (server name 3):8479\r"),
            ("   X-Real-IP: 203.0.113.7\r", "   X-Real-IP: (public address 1)\r"),
            ("   CF-Connecting-IP: 2001:db8::9\r", "   CF-Connecting-IP: (public address 2)\r"),
            ('   Forwarded: for="[2001:db8::9]:4711";proto=https;by=203.0.113.43:80;host=play.example.org, for=10.0.0.5',
             '   Forwarded: for="[(public address 2)]:4711";proto=https;by=(public address 4):80;host=(server name 3), for=10.0.0.5'),
            ("   Origin: https://play.example.org:8443", "   Origin: https://(server name 3):8443"),
            ("   Origin: http://192.168.1.5:8479", "   Origin: http://192.168.1.5:8479"),
            ("   Origin: null", "   Origin: null"),
            ("   Referer: https://me:pw@play.example.org/a?x=play.example.org", "   Referer: https://(server name 3)"),
            ("   X-Forwarded-For: (IPv4 Address), ::ffff:(IPv4 Address), (IPv6 Address), unknown", "   X-Forwarded-For: (IPv4 Address), ::ffff:(IPv4 Address), (IPv6 Address), unknown"),
            ("[Info] 2001:db8::9: gone, 2001:db8:1:2:3:4:5:6:42574 and ::ffff:203.0.113.7 came.", "[Info] (public address 2): gone, (public address 5):42574 and (public address 1) came."),
            ("[Info] fe80::1%3 fd00::1 ::1 ::ffff:192.168.1.2 at 12:34:56, game 0.10.35.29659, std::dead", "[Info] fe80::1%3 fd00::1 ::1 ::ffff:192.168.1.2 at 12:34:56, game 0.10.35.29659, std::dead"),
        ]
        self.glog.write_bytes("".join(before + "\n" for before, _ in lines).encode())
        self.start(DSP_LOG_FILE=self.data / "logs" / "server.log")
        self.assertEqual(self.files_of(self.bundle()[3])["LogOutput.log"].split("\n")[:-1], [after for _, after in lines])

    def test_public_addresses(self):
        """Public addresses, the server's name on the internet and Steam IDs go; home addresses and versions stay."""
        self.fill()
        logs = self.data / "logs"
        (logs / "server.log").write_text("[10:00:00] WebUI: 203.0.113.77 login -> ok\n"
                                         "[10:00:01] WebUI: 192.168.1.20 login -> ok\n"
                                         "[10:00:02] WebUI: 2001:db8::5 login -> pin-wrong\n"
                                         "[10:00:03] WebUI: logs downloaded by 203.0.113.77 (1 MB)\n"
                                         "[10:00:04] WebUI: error answering ::ffff:203.0.113.78: OSError()\n"
                                         "[10:00:05] WebUI: 3 wrong PINs within 5 minutes\n")
        self.glog.write_text("[Message: BepInEx] BepInEx 5.4.17.0 - DSPGAME\n"
                             "[Info   : Nebula] A handshake request from [2001:db8::5]:42574:\n"
                             "       Host: myhome.duckdns.org:8469\r\n"
                             "       Host: (IPv4 Address):8469\n"
                             "       Host: 192.168.1.2:8469\n"
                             "       Host: [2001:db8::6]:8469\n"
                             "[Info   : Nebula] from [fe80::1%3]:1 and [::ffff:(IPv4 Address)]:2 at [10:00:00]\n"
                             "[Info   : Nebula] >> Ngrok address: 0.tcp.ngrok.io:12345\n"
                             "[Info   : SomeMod] player 76561190000000001, seed 176561190000000001\n")
        self.start(DSP_LOG_FILE=logs / "server.log")
        f = self.files_of(self.bundle()[3])
        self.assertEqual(f["LogOutput.log"], "[Message: BepInEx] BepInEx 5.4.17.0 - DSPGAME\n"
                         "[Info   : Nebula] A handshake request from [(public address 1)]:42574:\n"
                         "       Host: (server name 2)\r\n"
                         "       Host: (IPv4 Address):8469\n"
                         "       Host: 192.168.1.2:8469\n"
                         "       Host: (public address 3)\n"
                         "[Info   : Nebula] from [fe80::1%3]:1 and [::ffff:(IPv4 Address)]:2 at [10:00:00]\n"
                         "[Info   : Nebula] >> Ngrok address: (server name 4)\n"
                         "[Info   : SomeMod] player (Steam ID), seed 176561190000000001\n")
        # The same address has the same number in every log.
        self.assertEqual(f["server.log"].split("\n")[:6], [
            "[10:00:00] WebUI: (public address 5) login -> ok",
            "[10:00:01] WebUI: 192.168.1.20 login -> ok",
            "[10:00:02] WebUI: (public address 1) login -> pin-wrong",
            "[10:00:03] WebUI: logs downloaded by (public address 5) (1 MB)",
            "[10:00:04] WebUI: error answering (public address 6): OSError()",
            "[10:00:05] WebUI: 3 wrong PINs within 5 minutes"])

    def test_links_and_odd_files_are_left_out(self):
        """A symbolic link (or a FIFO) where a log or nebula.cfg should be is left out, never followed."""
        self.fill()
        steam = self.b / "config.vdf"
        steam.write_text('"ConnectCache" { "1" "SteamSecretToken123" }\n')
        logs = self.data / "logs"
        (logs / "server.log.1").unlink()
        os.symlink(steam, logs / "server.log.1")
        cfg = self.glog.parent / "config" / "nebula.cfg"
        cfg.unlink()
        os.symlink(steam, cfg)
        os.mkfifo(str(self.glog) + ".1")
        self.start(DSP_LOG_FILE=logs / "server.log")
        t0 = time.monotonic()
        st, _, raw, files = self.bundle()
        self.assertEqual(st, 200)
        self.assertLess(time.monotonic() - t0, 10)  # the FIFO is not waited on
        f = self.files_of(files)
        self.assertNotIn("SteamSecretToken123", raw.decode("latin-1") + "".join(f.values()))
        self.assertNotIn("server.log.1", f)
        self.assertNotIn("LogOutput.log.1", f)
        self.assertIn("server.log.1: cannot be read (a symbolic link, left out)", f["README.txt"])
        self.assertIn("LogOutput.log.1: cannot be read (not a regular file, left out)", f["README.txt"])
        self.assertIn("a symbolic link, left out", f["nebula.cfg"])

    def test_full_bundle_keeps_the_readme_and_newest_lines(self):
        self.fill()
        logs = self.data / "logs"
        # Short lines that grow when replaced: the cut still comes at the start, the newest line stays.
        (logs / "server.log").write_text("FIRST\n" + "[10:00:00] token=a\n" * 20000 + "[10:00:01] the last line\n")
        self.glog.write_text("[Info] g\n" * 2000)
        self.start(DSP_LOGS_FILE_MAX=64 << 10)
        _, _, _, files = self.bundle()
        f = self.files_of(files)
        sl = f["server.log"]
        self.assertLessEqual(len(sl.encode()), 64 << 10)
        self.assertTrue(sl.startswith("(the start of this log is left out"), sl[:80])
        self.assertTrue(sl.endswith("[10:00:01] the last line\n"))
        self.assertNotIn("token=a", sl)
        # The budget is used up: the logs are left out, and README.txt (outside the budget) still says so.
        self.stop()
        self.start(DSP_LOGS_TOTAL_MAX=500)
        _, _, _, files = self.bundle()
        f = self.files_of(files)
        for n in ("server.log", "server.log.1", "LogOutput.log"):
            self.assertIn(f"{n}: left out (the bundle is full)", f["README.txt"])
        self.assertIn("names of your saves stay in", f["README.txt"])
        self.assertLessEqual(sum(len(v.encode()) for n, v in f.items() if n != "README.txt"), 500)

    def test_stalled_client_loses_the_slot(self):
        """A client that stops reading is cut off at the deadline; the last chunk never comes, so it cannot take
        the cut file for a whole one."""
        self.fill()
        hexed = os.urandom(12 << 20).hex()  # about 12 MB compressed: more than the socket buffers hold
        self.glog.write_text("\n".join(hexed[i:i + 100] for i in range(0, len(hexed), 100)) + "\n")
        self.start(DSP_LOGS_FILE_MAX=24 << 20, DSP_LOGS_TOTAL_MAX=30 << 20, DSP_LOGS_DEADLINE_S=2)
        c = socket.socket()
        c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        c.settimeout(20)
        c.connect(("127.0.0.1", self.port))
        c.sendall(f"GET /api/logs.tar.gz HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        head = c.recv(1024)
        self.assertIn(b"200 OK", head)
        self.assertIn(b"Transfer-Encoding: chunked", head)
        t0 = time.monotonic()
        for _ in range(100):
            if "cut short" in self.log():
                break
            time.sleep(0.1)
        else:
            self.fail("not cut off")
        self.assertLess(time.monotonic() - t0, 9)
        data = b""
        while True:
            try:
                b = c.recv(1 << 20)
            except (ConnectionResetError, TimeoutError):
                break
            if not b:
                break
            data += b
        c.close()
        self.assertFalse(data.endswith(b"\r\n0\r\n\r\n"))  # no last chunk
        self.glog.write_text("[Info] small\n")
        self.assertEqual(self.bundle()[0], 200)  # the slot is free again


class Units(unittest.TestCase):
    """dsp-web's pieces that a test cannot reach over the loopback: client addresses and the PIN limiter."""

    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader("dsp_web", str(WEB))
        cls.web = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_web", loader))
        loader.exec_module(cls.web)

    def test_home_addresses(self):
        for ip in ("192.168.1.5", "10.1.1.1", "172.20.0.1", "100.100.1.1", "127.0.0.1", "::1", "::ffff:192.168.1.2",
                   "fe80::1", "fd00::1", "169.254.3.4"):
            self.assertTrue(self.web.client_is_home(ip), ip)
        for ip in ("8.8.8.8", "2001:4860::1", "::ffff:8.8.8.8", "100.128.0.1", "", "nonsense"):
            self.assertFalse(self.web.client_is_home(ip), ip)

    def test_move_never_replaces(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d) / "a", Path(d) / "b"
            src.write_text("upload")
            dest.write_text("copied in meanwhile")
            with self.assertRaises(FileExistsError):
                self.web.move_no_replace(src, dest)
            self.assertEqual((dest.read_text(), src.exists()), ("copied in meanwhile", True))
            dest.unlink()
            self.web.move_no_replace(src, dest)
            self.assertEqual((dest.read_text(), src.exists()), ("upload", False))

    def test_limiter_counts_before_the_check(self):
        lim = self.web.Limiter()
        tokens = [lim.begin("a") for _ in range(8)]
        self.assertEqual(sum(1 for w, _ in tokens if w == 0), 5)  # parallel: only 5 go on to the hash
        for w, t in tokens:
            if t is not None:
                lim.right("a", t)
        self.assertEqual(lim.begin("a")[0], 0)  # right PINs are given back

    def test_secret_names(self):
        for n in ("ServerPassword", "RemoteAccessPassword", "NgrokAuthtoken", "join_password", "commands_password",
                  "pin", "hash", "salt", "pwd", "Pwd", "pincode", "webpin", "webuipin", "WEBUIPIN", "WEB_PIN",
                  "webuiPin", "key", "Key", "AuthKey", "license_key", "auth", "otp", "GuardCode", "SteamLoginSecure",
                  "api_key", "token", "secret", "cookie", "passphrase", "pass"):
            self.assertTrue(self.web.secret_name(n), n)
        for n in ("Ping", "Shipping", "Passive", "Compass", "Bypass", "hashrate", "Salty", "Port", "EnableUPnp",
                  "backup_keep", "state", "Pinned", "players", "SaveName"):
            self.assertFalse(self.web.secret_name(n), n)

    def test_redact_json(self):
        r = self.web.redact_json({
            "pin": {"state": "set", "hash": "h1", "salt": "s1"},
            "password": {"state": "hunter2"},
            "values": {"pin": {"state": "x1"}, "args": ["--password", "pw1", "--port", "8469", "--token=t1"],
                       "url": "https://u:pw2@host/x?token=t2&n=1", "cmd": "run --pwd pw3 --name y", "Ping": 42,
                       "empty_password": ""}})
        self.assertEqual(r["pin"], {"state": "set", "hash": "(removed)", "salt": "(removed)"})
        self.assertEqual(r["password"], {"state": "(removed)"})
        v = r["values"]
        self.assertEqual(v["pin"], {"state": "(removed)"})
        self.assertEqual(v["args"], ["--password", "(removed)", "--port", "8469", "--token=(removed)"])
        self.assertEqual(v["url"], "https://u:(removed)@host/x?token=(removed)&n=1")
        self.assertEqual(v["cmd"], "run --pwd (removed) --name y")
        self.assertEqual((v["Ping"], v["empty_password"]), (42, ""))
        cfg = self.web.redact_cfg("[S]\nServerPassword = a\nUrl = http://h/?api_key=k1&p=2\nPort = 8469\n")
        self.assertEqual(cfg, "[S]\nServerPassword = (removed)\nUrl = http://h/?api_key=(removed)&p=2\nPort = 8469\n")

    def test_bundle_thread_keeps_its_cpu_class(self):
        """Not SCHED_IDLE: the thread would hold the GIL while it waits for cpu, and the whole WebUI with it."""
        got = []

        def run():
            self.web.lower_thread_priority()
            got.append(os.sched_getscheduler(0))
        t = threading.Thread(target=run)
        t.start()
        t.join()
        self.assertEqual(got, [os.sched_getscheduler(0)])
        self.assertNotIn("SCHED_IDLE", WEB.read_text().split("def lower_thread_priority", 1)[1].split("def ", 1)[0]
                         .split('"""', 2)[2])

    def test_tar_out_chunks_and_deadline(self):
        import io
        buf = io.BytesIO()
        out = self.web.TarOut(buf, time.monotonic() + 60)
        self.assertEqual((out.write(b"abc"), out.write(b""), out.write(b"x" * 20)), (3, 0, 20))
        out.end()
        self.assertEqual(buf.getvalue(), b"3\r\nabc\r\n14\r\n" + b"x" * 20 + b"\r\n0\r\n\r\n")
        self.assertEqual(out.sent, 23)
        late = self.web.TarOut(io.BytesIO(), time.monotonic() - 1)
        with self.assertRaises(TimeoutError):
            late.write(b"abc")

    def test_bundle_error_is_logged_and_never_whole(self):
        """Any error once the headers are out (not only OSError): a log line, no last chunk, the slot freed."""
        import io
        web, lines = self.web, []

        class FakeApp:
            bundle_lock = threading.Lock()
            deadlines = web.Deadlines()

            def bundle_name(self):
                return "dsp-nebula-logs-x"

            def support_bundle(self, out, name):
                out.write(b"part")
                raise RuntimeError("boom")

        class H:
            pass
        h = H()
        a, b = socket.socketpair()
        h.app, h.ip, h.connection, h.wfile, h.close_connection = FakeApp(), "10.0.0.9", a, io.BytesIO(), False
        h.send_response = lambda code: h.wfile.write(b"HTTP/1.1 %d\r\n" % code)
        h.send_header = lambda k, v: h.wfile.write(f"{k}: {v}\r\n".encode())
        h.end_headers = lambda: h.wfile.write(b"\r\n")
        old = web.log
        web.log = lines.append
        try:
            web.Handler.send_bundle(h)
        finally:
            web.log = old
            a.close()
            b.close()
        self.assertEqual(lines, ["logs download by 10.0.0.9 cut short (RuntimeError)"])
        self.assertTrue(h.close_connection)
        self.assertTrue(h.wfile.getvalue().endswith(b"4\r\npart\r\n"))
        self.assertFalse(FakeApp.bundle_lock.locked())


class PlayerLogUnits(unittest.TestCase):
    """PlayerLog: who plays, from Nebula's lines in the game's log (names, joining and playing, gone)."""
    P = "[Info   :NebulaMultiplayerMod] "

    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader("dsp_web", str(WEB))
        cls.web = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_web", loader))
        loader.exec_module(cls.web)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "LogOutput.log"
        self.path.write_bytes(b"[Message:   BepInEx] BepInEx 5.4.23\n")
        self.pl = self.web.PlayerLog(str(self.path))

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, *lines, raw=b""):
        with open(self.path, "ab") as f:
            f.write("".join(self.P + x + "\n" for x in lines).encode() + raw)

    def now(self):
        self.pl.poll(force=True)
        return [(r["name"], r["status"]) for r in self.pl.players()]

    def test_join_playing_leave(self):
        self.assertEqual(self.now(), [])
        self.add("Client connected ID: e6cab6ec5fb04e8b9d8760e704c79ce1", "Packet null: False")
        self.assertEqual(self.now(), [("", "joining")])
        t = int(time.time())
        self.add("Spawn player model 2 Matt", "Client2 - Matt joined")
        self.assertEqual(self.now(), [("Matt", "playing")])
        since = self.pl.players()[0]["since"]
        self.assertTrue(t - 1 <= since <= time.time() + 1, since)
        self.add("Client connected ID: aaaa", "Client3 - Sam joined", "Client connected ID: bbbb")
        self.assertEqual(self.now(), [("Matt", "playing"), ("Sam", "playing"), ("", "joining")])
        self.add("Client disconnected: e6cab6ec5fb04e8b9d8760e704c79ce1, reason: Player left the game",
                 "Cannot send packet to a Closed connection 1883339353", "Client2 - Matt left")
        self.assertEqual(self.now(), [("Sam", "playing"), ("", "joining")])
        # A client that disconnects while still joining (a mod mismatch): gone, no name ever.
        self.add("Client disconnected: bbbb, reason: Mod mismatch")
        self.assertEqual(self.now(), [("Sam", "playing")])

    def test_disconnect_then_left(self):
        # Nebula logs "disconnected" then "left" for a player that joined: the "left" removes it.
        self.add("Client connected ID: aaaa", "Client2 - Ann joined", "Client connected ID: bbbb", "Client3 - Bo joined")
        self.assertEqual(self.now(), [("Ann", "playing"), ("Bo", "playing")])
        self.add("Client disconnected: aaaa, reason: timeout")
        self.assertEqual(self.now(), [("Ann", "playing"), ("Bo", "playing")])
        self.add("Client2 - Ann left")
        self.assertEqual(self.now(), [("Bo", "playing")])
        # The error form removes a joining client too.
        self.add("Client connected ID: cccc")
        self.assertEqual(self.now(), [("Bo", "playing"), ("", "joining")])
        self.add("Client disconnected because of an error: cccc, reason: System.IO.IOException")
        self.assertEqual(self.now(), [("Bo", "playing")])

    def test_out_of_order_join_then_disconnect(self):
        # A new player waits in the lobby; a returning one who connected later syncs and joins first.
        self.add("Client connected ID: uuu", "Client connected ID: kkk", "Client3 - K joined", "Client2 - U joined")
        self.assertEqual(self.now(), [("K", "playing"), ("U", "playing")])
        self.add("Client disconnected: uuu, reason: Player left the game")
        self.assertEqual(self.now(), [("K", "playing"), ("U", "playing")])  # nobody removed by a guessed hash
        self.add("Client2 - U left")
        self.assertEqual(self.now(), [("K", "playing")])

    def test_connect_without_disconnect_line(self):
        # Turned away while another syncs (HostStillLoading): "connected" and no "disconnected" ever.
        self.add("Client connected ID: aaa", "Client connected ID: rej", "Client2 - A joined")
        self.now()
        rows = self.pl.players()
        self.assertEqual([(r["name"], r["status"]) for r in rows], [("A", "playing"), ("", "joining")])
        trim = self.web.PlayerLog.trim_joining
        self.assertEqual([(r["name"], r["status"]) for r in trim(rows, 1)], [("A", "playing")])
        self.assertEqual([(r["name"], r["status"]) for r in trim(rows, 0)], [("A", "playing")])
        self.assertEqual([(r["name"], r["status"]) for r in trim(rows, 2)], [("A", "playing"), ("", "joining")])
        j = [{"name": "", "status": "joining", "since": i} for i in range(3)]
        self.assertEqual([r["since"] for r in trim(j, 2)], [1, 2])  # the newest ones stay
        self.assertEqual(trim([], 3), [])

    def test_duplicate_names_and_reused_ids(self):
        self.add("Client connected ID: a", "Client2 - Matt joined", "Client connected ID: b", "Client3 - Matt joined")
        self.assertEqual(self.now(), [("Matt", "playing"), ("Matt", "playing")])
        self.add("Client3 - Matt left")
        self.assertEqual(self.now(), [("Matt", "playing")])
        self.add("Client connected ID: c", "Client2 - Again joined")  # the same id again: one row, the new name
        self.assertEqual(self.now(), [("Again", "playing")])

    def test_truncation_at_game_restart_and_rewrite(self):
        self.add("Client connected ID: a", "Client2 - Matt joined")
        self.assertEqual(self.now(), [("Matt", "playing")])
        self.path.write_bytes(b"")  # server.sh empties it in place at each game start
        self.assertEqual(self.now(), [])
        self.add("Client connected ID: b", "Client2 - Sam joined")
        self.assertEqual(self.now(), [("Sam", "playing")])
        self.assertIsNotNone(self.pl.players()[0]["since"])  # lines of a new log are new
        # Emptied and grown past the old end before the next read: the bytes there changed, so from the top again.
        with open(self.path, "r+b") as f:
            f.truncate(0)
        self.add(*["Client9 - Long joined"] * 20)
        self.assertEqual(self.now(), [("Long", "playing")])
        # Another file (a new inode): from the top.
        new = self.path.with_name("x")
        new.write_text(self.P + "Client4 - Zed joined\n")
        os.replace(new, self.path)
        self.assertEqual(self.now(), [("Zed", "playing")])
        self.path.unlink()
        self.assertEqual(self.now(), [])

    def test_replay_on_start_and_only_new_bytes(self):
        self.add("Client connected ID: a", "Client2 - Matt joined", "Client connected ID: b", "Client3 - Sam joined",
                 "Client3 - Sam left", "Client connected ID: c")
        self.assertEqual(self.now(), [("Matt", "playing"), ("", "joining")])
        self.assertEqual([r["since"] for r in self.pl.players()], [None, None])  # old lines: no time known
        size = self.path.stat().st_size
        self.assertEqual(self.pl.offset, size)
        self.add("Client4 - New joined")
        self.assertEqual(self.now(), [("Matt", "playing"), ("New", "playing")])
        self.assertIsNotNone(self.pl.players()[1]["since"])
        # Throttled: a second poll within MIN_GAP reads nothing.
        self.add("Client5 - Late joined")
        self.pl.poll()
        self.pl.poll()
        self.assertEqual(len(self.pl.players()), 2)
        self.assertEqual(len(self.now()), 3)

    def test_partial_lines_wait_for_their_end(self):
        with open(self.path, "ab") as f:
            f.write((self.P + "Client2 - Ma").encode())
        self.assertEqual(self.now(), [])
        with open(self.path, "ab") as f:
            f.write(b"tt joined\r\n")
        self.assertEqual(self.now(), [("Matt", "playing")])

    def test_cap(self):
        self.add(*[f"Client connected ID: h{i}" for i in range(200)])
        self.assertEqual(len(self.now()), self.web.PlayerLog.CAP)
        self.add(*[f"Client{i} - P{i} joined" for i in range(1, 201)])
        rows = self.now()
        self.assertEqual(len(rows), self.web.PlayerLog.CAP)
        self.assertEqual(rows[-1], ("P200", "playing"))
        self.assertTrue(len(self.pl.joining) <= 64 and len(self.pl.playing) <= 64)

    def test_garbage_names_and_bytes(self):
        long = "N" * 100
        self.add("Client connected ID: a", f"Client2 - {long} joined",
                 "Client3 - <img src=x onerror=alert(1)> joined", "Client4 - tab\there\x1b[31m\u202e joined",
                 "Client5 -  joined", "Client - x joined", "ClientX - y joined", "Client6 - joined",
                 "client7 - lower joined", "Client connected ID: ", "Client connected ID: a b c",
                 "Client disconnected: nope, reason:")
        self.add(raw=b"[Info   :NebulaMultiplayerMod] Client8 - \xff\xfeBad\xc3 joined\n"
                     b"[Info   :OtherMod] Client9 - Fake joined\n"
                     b"Client10 - NoPrefix joined\n" + b"\x00" * 10000 + b"\n"
                     b"[Info   :NebulaMultiplayerMod] Client11 - Ok joined\n")
        rows = self.now()
        self.assertEqual([n for n, _ in rows], ["N" * 32, "<img src=x onerror=alert(1)>", "tabhere[31m", "",
                                                "\ufffd\ufffdBad\ufffd", "Ok"])
        self.assertTrue(all(s == "playing" for _, s in rows))
        self.assertTrue(all(len(n) <= 32 for n, _ in rows))


STOP = ROOT / "bin" / "dsp-stop"

# The stand-ins of a whole server without the game: Steam, and a game that takes its time to save.
FAKE_WINE = r'''#!/bin/bash
case "$1" in
  DSPGAME.exe) shift; exec "$PYTHON" "$FAKE/game.py" "$@" ;;
  [Ss]team.exe)
    if [[ "${2:-}" == -shutdown ]]; then sleep "$(cat "$FAKE/steam-close" 2>/dev/null || echo 0)"; kill "$(cat "$FAKE/steam.pid")"; rm -f "$FAKE/steam.pid"; exit 0; fi
    echo $$ >"$FAKE/steam.pid"; echo "SetLoginState: Success" >>"$STEAM_LOG"; exec sleep 600 ;;
esac
'''
FAKE_GAME = r'''import json, os, signal, struct, sys, threading, time
from pathlib import Path
saves, log = Path(os.environ["DSP_SAVES"]), Path(os.environ["DSP_GAME_LOG"])
conf = json.loads(Path(os.environ["FAKE"], "game.json").read_text())   # seconds: load, before, save; die
asked = []
signal.signal(signal.SIGINT, lambda *_: asked.append(1))
signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
with open(os.environ["FAKE"] + "/loads", "a") as f:
    f.write(sys.argv[sys.argv.index("-load") + 1] + "\n" if "-load" in sys.argv else "(new)\n")
def until(end):
    while time.time() < end and not asked:
        time.sleep(0.02)
until(time.time() + conf["load"])
if asked:
    sys.exit(0)
with open(log, "a") as f:
    f.write("[Info] Listening server on port %d\n==== Game load completed ====\n" % conf["port"])
auto = conf.get("autosave")          # seconds it takes; "stuck": begun, never done; "errored": over in place, in 2 s
writing = []
def autosave():                      # in the background, as BulletTime does it
    name = "_autosave_errored" if auto == "errored" else "_autosave_tmp"
    writing.append(1)
    with open(saves / f"{name}.dsv", "wb", buffering=0) as f:
        f.write(b"VFSAVE" + struct.pack("<qi", 0, 7) + b"\0\0" + struct.pack("<4i", 0, 10, 35, 29659) + struct.pack("<qq", 8000, 638700000000000000))
        if auto == "stuck":
            return
        for i in range(20):
            time.sleep((2 if auto == "errored" else auto) / 20)
            f.write(b"y" * 1000)
        n = f.tell()
        f.seek(6)
        f.write(struct.pack("<q", n))
    if name == "_autosave_tmp":
        os.replace(saves / "_autosave_tmp.dsv", saves / "_autosave_0.dsv")
    writing.clear()
def later():                         # once the server was asked to stop, which this game cannot see: by server.sh's log
    while "Saves: saving" not in Path(os.environ["DSP_LOG_FILE"]).read_text():
        time.sleep(0.02)
    time.sleep(conf["late"])
    autosave()
if auto:
    threading.Thread(target=later if conf["late"] else autosave, daemon=True).start()
until(time.time() + 600)
if writing and auto != "stuck":
    Path(os.environ["FAKE"], "overlap").write_text("the exit save began beside an autosave")
time.sleep(conf["before"])
(saves / "_lastexit_.server").write_bytes(b"players")
size, steps = 60000, 40
with open(saves / "_lastexit_.dsv", "wb", buffering=0) as f:      # as the game: the length in the header comes last
    f.write(b"VFSAVE" + struct.pack("<qi", 0, 7) + b"\0\0" + struct.pack("<4i", 0, 10, 35, 29659) + struct.pack("<qq", 9000, 638700000000000000))
    for i in range(steps):
        time.sleep(conf["save"] / steps)
        if conf["die"] and i == steps // 2:
            os._exit(1)
        f.write(b"x" * ((size - f.tell()) // (steps - i)))
    f.truncate(size)
    f.seek(6)
    f.write(struct.pack("<q", size))
'''


class WholeServer(Web):
    """The real server.sh, dsp-backup and dsp-stop with every path in a folder of the test, next to dsp-web: Steam and
    the game are stand-ins (FAKE_WINE, FAKE_GAME). The server is a process group of its own: SIGTERM to server.sh is
    docker stop, SIGKILL to the group is what Docker does when the stop timeout runs out."""
    stub = False

    def setUp(self):
        super().setUp()
        b, fake = self.b, self.b / "fake"
        bin_ = b / "bin"
        self.saves = self.data / "docs" / "Dyson Sphere Program" / "Save"
        steam = b / "steam" / "prefix" / "drive_c" / "Program Files (x86)" / "Steam"
        for d in (fake, bin_, self.saves, steam / "config", steam / "logs", b / "game", b / "mods" / "BepInEx" / "core", b / "run"):
            d.mkdir(parents=True, exist_ok=True)
        self.fake = fake
        self.status = b / "run" / "dsp-login" / "status.json"
        (steam / "Steam.exe").write_text("")
        (steam / "config" / "loginusers.vdf").write_text('"users"\n{\n\t"1"\n\t{\n\t}\n}\n')
        (b / "steam" / "prefix" / ".dsp-prefix-ready").write_text("")
        (b / "game" / "DSPGAME.exe").write_text("")
        for name in ("server.sh", "lib.sh", "firstrun.sh", "update.sh"):
            s = (ROOT / "bin" / name).read_text().replace("/usr/local/", f"{b}/").replace("/tmp/dsp-", f"{b}/run/dsp-")
            s = re.sub(r"(?<![\w}).])/(data|game|mods|seed)\b", lambda m: f"{b}/{m.group(1)}", s)
            s = re.sub(r"^(\s*)sleep [25]\b", r"\1sleep 0.2", s, flags=re.M)
            s = s.replace("|| return 0; sleep 2; done", "|| return 0; sleep 0.2; done")
            (bin_ / name).write_text(s)
        (bin_ / "dsp-backup").write_text(BACKUP.read_text().replace("\nLOAD_POLL_S = 3\n", "\nLOAD_POLL_S = 0.3\n")
                                         .replace("\nPOLL_S = 15\n", "\nPOLL_S = 1\n"))
        shutil.copy(STOP, bin_ / "dsp-stop")
        (bin_ / "wine").write_text(FAKE_WINE)
        (bin_ / "pgrep").write_text('#!/bin/bash\n[[ -f "$FAKE/steam.pid" ]] && kill -0 "$(cat "$FAKE/steam.pid")" 2>/dev/null\n')
        for name in ("wineserver", "xdpyinfo", "dsp-notice"):
            (bin_ / name).write_text("#!/bin/bash\n")
        for p in bin_.iterdir():
            p.chmod(0o755)
        (bin_ / "python").symlink_to(sys.executable)
        (fake / "game.py").write_text(FAKE_GAME)
        self.glog = self.data / "game" / "BepInEx" / "LogOutput.log"
        self.env.update({
            "PATH": f"{bin_}:{self.env['PATH']}", "FAKE": str(fake), "PYTHON": sys.executable, "DSP_MODE": "server",
            "STEAM_LOG": str(steam / "logs" / "steamui_login.txt"), "WINEPREFIX": str(b / "steam" / "prefix"), "DISPLAY": ":99",
            "SETUP": "off", "BACKUP_KEEP": "0", "STOP_WAIT": "20", "UPDATE_IDLE_SECONDS": "1", "DSP_SAVES": str(self.saves),
            "DSP_GAME_LOG": str(self.glog), "DSP_STATUS_FILE": str(self.status), "DSP_LAST_LEFT_FILE": str(b / "last-left"), "DSP_LOG_FILE": str(b / "server.log"),
            "DSP_SERVER_PIDFILE": str(b / "run" / "dsp-server.pid"), "DSP_STOP_REQUEST": str(b / "run" / "dsp-save-stop"),
            "DSP_START_REQUEST": str(b / "run" / "dsp-start"), "DSP_BACKUP_LIB": str(BACKUP), "HOST_OS": "Unraid",
            "DSP_STOP_CMD": str(bin_ / "dsp-stop"), "DSP_BACKUP_CMD": str(bin_ / "dsp-backup")})
        for k in ("RESTORE", "NEW_GAME", "ENV_WINS"):
            self.env.pop(k, None)
        self.server, self.groups, self.game_port = None, [], free_port()
        self.game()
        # An autosave from 10 minutes ago, and the last exit save from an hour ago.
        full_dsv(self.saves / "_autosave_0.dsv", age=600)
        full_dsv(self.saves / "_lastexit_.dsv", age=3600)
        (self.saves / "_lastexit_.server").write_bytes(b"old")
        (self.worlds / "worlds" / "two").mkdir(parents=True)
        full_dsv(self.worlds / "worlds" / "two" / "two.dsv")

    def tearDown(self):
        for g in self.groups:
            try:
                os.killpg(g, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.server:
            self.server.wait(5)
            # A function called before server.sh has come to its definition, or a name that was never set: bash says so and goes on.
            self.assertEqual([x for x in self.output().splitlines() if "command not found" in x or "unbound variable" in x], [])
        super().tearDown()

    def game(self, load=0.2, before=0.0, save=0.4, die=False, steam=0, autosave=None, late=None):
        (self.fake / "game.json").write_text(json.dumps({"load": load, "before": before, "save": save, "die": die,
                                                         "port": self.game_port, "autosave": autosave, "late": late}))
        (self.fake / "steam-close").write_text(str(steam))

    def boot(self, wait="server-running", **env):
        """A start of the container: /tmp is kept, the status of the last start is not (entrypoint.sh)."""
        for name in ("dsp-login/status.json", "dsp-save-stop", "dsp-start"):
            (self.b / "run" / name).unlink(missing_ok=True)
        self.out = open(self.b / "out.log", "a")
        self.server = subprocess.Popen(["bash", str(self.b / "bin" / "server.sh")], env={**self.env, **env}, cwd=self.b,
                                       stdin=subprocess.DEVNULL, stdout=self.out, stderr=self.out, start_new_session=True)
        self.out.close()
        self.groups.append(self.server.pid)
        if wait:
            self.until(wait)

    def state_now(self):
        try:
            return json.loads(self.status.read_text())["state"]
        except (OSError, ValueError):
            return ""

    def until(self, want, seconds=30):
        fn = want if callable(want) else lambda: self.state_now() == want
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if fn():
                return
            if self.server.poll() is not None and not callable(want):
                break
            time.sleep(0.05)
        self.fail(f"waited for {want}; state {self.state_now()!r}, exit {self.server.poll()}\n{self.output()[-3000:]}")

    def output(self):
        return (self.b / "out.log").read_text()

    def term(self):
        os.kill(self.server.pid, signal.SIGTERM)

    def kill(self):
        os.killpg(self.server.pid, signal.SIGKILL)
        self.server.wait(5)
        time.sleep(0.1)

    def ends(self, seconds=20):
        t0 = time.monotonic()
        rc = self.server.wait(seconds)
        return rc, time.monotonic() - t0

    def last(self):
        p = self.data / ".last-stop.json"
        return json.loads(p.read_text()) if p.exists() else None

    def loads(self):
        return (self.fake / "loads").read_text().split()

    def info(self):
        return self.req("GET", "/api/state")[2]["stop"]

    def write_begun(self):
        p = self.saves / "_lastexit_.dsv"
        return p.exists() and 10000 < p.stat().st_size < 50000


class StopCutOff(WholeServer):
    """A stop with too little time, for real: SIGTERM, then SIGKILL to everything at different moments."""

    def test_good_stop_is_measured_and_says_nothing(self):
        self.start()
        self.game(save=1.5)
        self.boot()
        self.until(lambda: (self.data / ".last-load").exists())  # load_watch has seen that the save is loaded
        self.assertLess(json.loads((self.data / ".last-load").read_text())["seconds"], 30)
        self.term()
        self.assertEqual(self.ends()[0], 0)
        last = self.last()
        self.assertEqual((last["by"], last["docker"], last["stage"], last["size"]), ("container", True, "saved", 60000))
        self.boot()
        self.assertIsNone(self.last())
        self.assertIsNone(self.info()["note"])
        took = json.loads((self.data / ".stop-state.json").read_text())["last_save"]["took"]
        self.assertTrue(1.4 < took < 4, took)
        self.assertEqual(self.loads(), ["_autosave_0", "_lastexit_"])
        self.assertNotIn("WARNING: Stop", self.output())

    def test_steam_windows_setting_reaches_server_sh_and_a_stop_saves(self):
        # The stand-in Steam has no browser, so with the setting on the log says once that there is nothing to close.
        # DSP_PROC is an empty folder: a real Steam on the computer that runs this test is never looked at.
        line = "Steam: its windows are left alone for now: its browser does not run"
        (self.b / "no-proc").mkdir()
        self.start()
        self.game(save=1)
        self.boot(DSP_PROC=str(self.b / "no-proc"), STEAM_CLOSE_WINDOWS="on")
        self.until(lambda: line in self.output())
        self.term()
        rc, took = self.ends()
        self.assertEqual((rc, self.last()["stage"], self.output().count(line)), (0, "saved", 1))
        self.assertLess(took, 10)
        # Off again in the WebUI, which wins over the variable: nothing looks at Steam.
        self.assertEqual(self.post("/api/settings", {"set": {"steam_close_windows": False}})[0], 200)
        self.boot(DSP_PROC=str(self.b / "no-proc"), STEAM_CLOSE_WINDOWS="on")
        self.assertIn("DSP_CFG_STEAM_CLOSE_WINDOWS=off", subprocess.run(
            [sys.executable, str(self.b / "bin" / "dsp-backup"), "settings", "shell"], env={**self.env, "STEAM_CLOSE_WINDOWS": "on"},
            capture_output=True, text=True).stdout)
        self.assertEqual(self.output().count(line), 1)

    def test_killed_while_writing(self):
        self.start()
        self.game(save=6)
        self.boot()
        self.term()
        self.until(self.write_begun)
        self.kill()
        self.assertEqual(self.last()["stage"], "saving")
        self.game()
        self.boot(wait=None)
        self.until("server-running")
        note = self.info()["note"]
        self.assertEqual((note["why"], note["by"], note["save"], note["loaded"]["save"], note["loaded"]["chosen"]),
                         ("docker", "container", "_autosave_0", "_autosave_0", ""))
        # Lost: from this run's start, which is later than the autosave: seconds here, never the autosave's 10 minutes.
        self.assertTrue(0 <= note["lost"] < 60, note)
        self.assertEqual((self.info()["timeout"], self.info()["unraid"]), (150, True))
        lines = [x for x in self.output().splitlines() if "WARNING: Stop" in x]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("the last stop was cut off before the game had finished saving; loading _autosave_0 from ", lines[0])
        self.assertIn("Set Settings > Docker > Docker stop timeout to 150.", lines[0])
        self.assertEqual((self.b / "server.log").read_text().count("WARNING: Stop"), 1)
        # A crash (no stop request) keeps the banner; Dismiss closes it, and it stays away.
        self.kill()
        self.boot()
        self.assertEqual(self.info()["note"]["why"], "docker")
        self.assertEqual(self.output().count("WARNING: Stop"), 1)
        self.assertEqual(self.post("/api/stop/dismiss")[0], 200)
        self.assertIsNone(self.info()["note"])
        self.kill()
        self.boot()
        self.assertIsNone(self.info()["note"])

    def test_killed_before_the_game_began_to_write(self):
        self.start()
        (self.saves / "_autosave_0.dsv").unlink()
        self.game(before=8)
        self.boot()
        self.term()
        self.until(lambda: (self.saves / "_lastexit_prev.dsv").exists())
        time.sleep(0.3)
        self.kill()
        self.assertFalse((self.saves / "_lastexit_.dsv").exists())
        self.game()
        self.boot()
        note = self.info()["note"]
        self.assertEqual((note["why"], note["loaded"]["save"]), ("docker", "_lastexit_prev"))
        # A good stop of the container takes the banner away.
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.boot()
        self.assertIsNone(self.info()["note"])

    def test_killed_after_the_save_while_steam_closes(self):
        self.start()
        self.game(steam=8)
        self.boot()
        self.term()
        self.until(lambda: "Closing Steam" in self.output())
        self.kill()
        self.assertEqual(self.last()["stage"], "saved")
        self.game()
        self.boot()
        self.assertIsNone(self.info()["note"])
        self.assertEqual(self.loads()[-1], "_lastexit_")

    def test_stop_wait_ran_out(self):
        self.start()
        self.game(save=60)
        self.boot(STOP_WAIT="5")
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.assertEqual((self.last()["stage"], self.last()["wait"]), ("wait-over", 5))
        self.game()
        self.boot()
        note = self.info()["note"]
        self.assertEqual((note["why"], note["wait"], note["loaded"]["save"]), ("wait", 5, "_autosave_0"))
        line = next(x for x in self.output().splitlines() if "WARNING: Stop" in x)
        self.assertIn("Raise Stop wait", line)
        self.assertNotIn("Docker stop timeout", line)

    def test_crash_and_stop_before_the_load(self):
        self.start()
        self.boot()
        self.kill()  # no stop request: a power cut, or out of memory
        self.assertIsNone(self.last())
        self.game(load=60)
        self.boot("server-loading")
        time.sleep(0.5)
        self.assertIsNone(self.info()["note"])
        self.term()  # nothing is loaded, so there is nothing to save
        self.assertEqual(self.ends()[0], 0)
        self.assertIsNone(self.last())
        self.game()
        self.boot()
        self.assertIsNone(self.info()["note"])

    def test_next_start_loads_a_named_save(self):
        self.start()
        full_dsv(self.saves / "mine.dsv", age=9000)
        self.game(save=6)
        self.boot()
        self.term()
        self.until(self.write_begun)
        self.kill()
        self.game()
        self.boot(SAVE="mine")
        note = self.info()["note"]
        self.assertEqual((note["loaded"]["save"], note["loaded"]["chosen"], note["save"]), ("mine", "SAVE", "_autosave_0"))
        line = next(x for x in self.output().splitlines() if "WARNING: Stop" in x)
        self.assertIn("loading mine, as SAVE asks", line)
        self.assertNotIn("is lost", line)

    def test_own_restart_that_fails_to_save_gives_no_docker_advice(self):
        self.start()
        self.game(die=True)
        self.boot()
        self.game()  # read by the game at its start: the next one saves well
        self.assertEqual(self.post("/api/restart", {"when": "now"})[0], 200)
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        note = self.info()["note"]
        self.assertEqual((note["why"], note["by"], note["loaded"]["save"]), ("failed", "restart", "_autosave_0"))
        line = next(x for x in self.output().splitlines() if "WARNING: Stop" in x)
        self.assertNotIn("Docker", line)

    def test_docker_stop_during_an_own_restart(self):
        self.start()
        self.game(save=2)
        self.boot()
        self.assertEqual(self.post("/api/restart", {"when": "now"})[0], 200)
        self.until(self.write_begun)
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.assertEqual((self.last()["by"], self.last()["docker"], self.last()["stage"]), ("restart", True, "saved"))
        self.assertEqual(len(self.loads()), 1)  # not started again

    def test_docker_stop_at_the_last_moment_of_an_own_restart(self):
        """The save is done and the server is about to start itself again: a stop that comes then still ends it."""
        # restart_self removes the pid file last: this rm sends the stop at that moment, once.
        (self.b / "bin" / "rm").write_text(f'''#!/bin/bash
if [[ "$*" == *dsp-server.pid && -f "$FAKE/term" ]]; then {shutil.which("rm")} "$FAKE/term"; kill -TERM "$PPID"; fi
exec {shutil.which("rm")} "$@"
''')
        (self.b / "bin" / "rm").chmod(0o755)
        self.start()
        for n, (what, ask) in enumerate((
                ("new settings", lambda: self.post("/api/restart", {"when": "now"})),
                ("apply the update", lambda: os.kill(self.server.pid, signal.SIGUSR1)),
                ("switch saves", lambda: self.post("/api/worlds/load", {"id": "two", "when": "now"}))), 1):
            self.boot()
            (self.fake / "term").write_text("")
            ask()
            self.assertEqual(self.ends()[0], 0, what)
            self.assertFalse((self.fake / "term").exists())
            self.assertIn(what, self.output())
            self.assertEqual(len(self.loads()), n, what)  # not started again
        self.boot()
        self.assertEqual((self.loads()[-1], self.info()["note"]), ("two", None))  # the switch was not lost

    def test_new_game_on_purpose_after_a_cut_off_stop(self):
        self.start()
        self.game(save=6)
        self.boot()
        self.term()
        self.until(self.write_begun)
        self.kill()
        self.game()
        self.boot(NEW_GAME="1", NEW_GAME_FORCE="1")
        self.assertEqual(self.loads()[-1], "(new)")
        note = self.info()["note"]
        self.assertEqual((note["save"], note["loaded"]["save"], note["loaded"]["chosen"]), ("_autosave_0", "", "NEW"))
        line = next(x for x in self.output().splitlines() if "WARNING: Stop" in x)
        self.assertIn("starting a new game, as NEW_GAME asks", line)
        self.assertNotIn("no whole save", line)


class RollbackCutShort(WholeServer):
    def test_finished_with_the_setup_off(self):
        """Killed after the mods had gone back and before the game had, and then SETUP was turned off: the game goes back, too."""
        game, mods, pending = self.b / "game", self.b / "mods", self.data / ".update-pending"
        shutil.copy(ROOT / "bin" / "dsp-mods", self.b / "bin" / "dsp-mods")
        for d, build in ((game, "2.0.0.0"), (game / ".previous", "1.0.0.0")):
            (d / "Updates").mkdir(parents=True)
            (d / "DSPGAME_Data").mkdir()
            (d / "DSPGAME.exe").write_text("")
            (d / "Updates" / "Versions.txt").write_text(f"{build},False,2027-01-01\n")
        (mods / "managed.txt").write_text("nebula-NebulaMultiplayerMod\n")
        (mods / "profile.lock").write_text("nebula-NebulaMultiplayerMod-0.9.27\n")
        pending.write_text(json.dumps({"game_changed": True, "mods_changed": True, "game": "2.0.0.0", "nebula": "0.9.28", "from_game": "1.0.0.0",
                                       "from_nebula": "0.9.27", "undo": "crash", "mods": "nebula-NebulaMultiplayerMod"}))
        self.start()
        self.boot()
        self.assertEqual((game / "Updates" / "Versions.txt").read_text(), "1.0.0.0,False,2027-01-01\n")
        self.assertFalse((game / ".previous").exists())
        self.assertFalse(pending.exists())
        self.assertIn("went back to game 1.0.0.0 with Nebula 0.9.27", self.output())
        self.assertEqual(self.loads(), ["_autosave_0"])


class SaveAndStop(WholeServer):
    wait_job = Actions.wait_job

    def test_stop_start_and_a_container_stop(self):
        self.start()
        self.game(save=2)
        self.boot()
        self.assertEqual(self.post("/api/stop")[2], {"ok": True, "already": False})
        self.assertEqual(self.post("/api/stop")[2], {"ok": True, "already": True})  # a second click, another page
        self.until("stopping")
        self.assertEqual(json.loads(self.status.read_text())["detail"], "Saving before the stop")
        self.assertEqual(self.post("/api/start")[2]["error"], "busy")
        self.assertEqual(self.post("/api/worlds/load", {"id": "two", "when": "now"})[2]["error"], "busy")
        self.until("stopped")
        end = self.info()["ended"]
        self.assertEqual((end["ok"], end["save"], end["size"]), (True, "_lastexit_", 60000))
        self.assertLess(abs(end["at"] - time.time()), 30)
        self.assertFalse((self.fake / "steam.pid").exists())
        self.assertIn("Stop requested: asking the game to save\n", self.output())  # the container does not exit
        self.assertNotIn("save and exit", self.output())
        # Nothing starts it by surprise: the signals of the keeper and of a restart, and what is refused with a reason.
        for sig in (signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2):
            os.kill(self.server.pid, sig)
        self.assertEqual(self.post("/api/restart", {"when": "now"})[2]["error"], "refused")
        self.assertEqual(self.post("/api/stop")[2], {"ok": True, "already": True})
        self.assertEqual(self.post("/api/settings", {"set": {"stop_wait": 30}})[0], 200)
        time.sleep(1)
        self.assertEqual((self.state_now(), self.server.poll(), len(self.loads())), ("stopped", None, 1))
        # Start server, pressed twice.
        self.assertEqual([self.post("/api/start")[0] for _ in range(2)], [200, 200])
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        self.assertEqual(self.loads(), ["_autosave_0", "_lastexit_"])
        self.assertIsNone(self.info()["note"])
        self.assertIsNone(self.info()["ended"])
        # The keeper's signals still work in the run after Start server (an ignored one would stay ignored for good).
        os.kill(self.server.pid, signal.SIGUSR1)
        self.until(lambda: len(self.loads()) == 3)
        self.until("server-running")
        # Stopped again, then the container's stop: at once, exit code 0. The next start of the container starts it.
        self.post("/api/stop")
        self.until("stopped")
        self.term()
        rc, took = self.ends()
        self.assertEqual(rc, 0)
        self.assertLess(took, 2)
        self.boot()
        self.assertEqual(self.loads()[-1], "_lastexit_")
        self.assertEqual(len(self.loads()), 4)

    def begun(self, name="_autosave_tmp"):
        """The stand-in's autosave is under way."""
        self.until(lambda: (self.saves / f"{name}.dsv").exists())

    def test_every_stop_waits_for_an_autosave(self):
        """Two saves at the same time come out broken, without an error (BulletTime's background autosave)."""
        self.start()
        for how in ("container", "save-stop", "restart", "switch"):
            with self.subTest(how=how):
                self.game(autosave=3)
                self.boot()
                self.begun()
                if how == "container":
                    self.term()
                    self.assertEqual(self.ends()[0], 0)
                elif how == "save-stop":
                    self.post("/api/stop")
                    self.until("stopped")
                    self.term()
                    self.ends()
                else:
                    n = len(self.loads())
                    self.game()     # the next run has no autosave
                    if how == "restart":
                        self.assertEqual(self.post("/api/restart", {"when": "now"})[0], 200)
                    else:
                        self.assertEqual(self.post("/api/worlds/load", {"id": "two", "when": "now", "force": True})[0], 200)
                    self.until(lambda n=n: len(self.loads()) > n)
                    self.until("server-running")
                    self.term()
                    self.ends()
                self.assertFalse((self.fake / "overlap").exists(), how)
                self.assertIn("the exit save waits until it is done", self.output())
                self.assertIn("Saves: the autosave is done after", self.output())

    def test_an_autosave_over_in_place(self):
        """After an error in the game its autosaves have no temporary file."""
        self.start()
        self.game(autosave="errored")
        self.boot()
        self.until(lambda: (self.saves / "_autosave_errored.dsv").exists())
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.assertFalse((self.fake / "overlap").exists())
        self.assertIn("the exit save waits until it is done", self.output())

    def test_an_autosave_that_takes_too_long(self):
        """A container stop has little time: no exit save rather than a broken one."""
        self.start()
        self.game(autosave=60)
        before = (self.saves / "_lastexit_.dsv").read_bytes()
        self.boot(STOP_WAIT="21")
        self.begun()
        self.term()
        self.ends(45)
        self.assertFalse((self.fake / "overlap").exists())
        self.assertIn("closes without an exit save", self.output())
        self.assertFalse((self.saves / "_lastexit_.dsv").exists())       # set aside, as before every exit save
        self.assertEqual((self.saves / "_lastexit_prev.dsv").read_bytes(), before)
        self.game()
        self.boot()
        self.assertEqual(self.loads()[-1], "_autosave_0")

    def test_an_autosave_that_ends_too_late_for_an_exit_save(self):
        """It is let finish and is as good as an exit save: nothing is lost."""
        self.start()
        self.game(autosave=9)
        self.boot(STOP_WAIT="20")        # an exit save needs its time: given up after 5 s, waited for up to 20 s
        self.begun()
        self.term()
        self.ends(40)
        self.assertFalse((self.fake / "overlap").exists())
        self.assertIn("closes without an exit save", self.output())
        self.assertFalse((self.saves / "_autosave_tmp.dsv").exists())
        self.assertLess(time.time() - (self.saves / "_autosave_0.dsv").stat().st_mtime, 60)
        self.game()
        self.boot()
        self.assertEqual(self.loads()[-1], "_autosave_0")

    def test_nothing_slow_between_the_last_look_and_the_save(self):
        """keep-exit (a Python start) comes before the wait: an autosave that begins meanwhile is seen."""
        keep = self.b / "bin" / "dsp-backup"
        real = keep.with_name("dsp-backup.real")
        keep.rename(real)
        keep.write_text(f'#!/bin/bash\nif [[ "$1" == keep-exit ]]; then sleep 1.5; fi\nexec "{sys.executable}" "{real}" "$@"\n')
        keep.chmod(0o755)
        self.start()
        self.game(autosave=2, late=1)    # it begins 1 s after the stop request
        self.boot()
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.assertFalse((self.fake / "overlap").exists())
        self.assertIn("the exit save waits until it is done", self.output())

    def test_an_autosave_that_is_stuck(self):
        """It writes nothing anymore, so the exit save is safe, and the stop goes on after a while."""
        s = self.b / "bin" / "server.sh"
        s.write_text(s.read_text().replace("AUTOSAVE_QUIET_S=20", "AUTOSAVE_QUIET_S=3"))
        self.start()
        self.game(autosave="stuck")
        self.boot()
        self.begun()
        self.term()
        self.assertEqual(self.ends()[0], 0)
        self.assertEqual((self.last()["stage"], (self.saves / "_lastexit_.dsv").stat().st_size), ("saved", 60000))

    def test_signals_close_together_do_not_end_it(self):
        self.start()
        self.boot()
        self.post("/api/stop")
        self.until("stopped")
        time.sleep(0.3)
        for gap in (0.0005, 0.0005, 0.0005, 0.001, 0, 0.0003, 0.0007, 0.002):
            for sig in (signal.SIGHUP, signal.SIGHUP, signal.SIGUSR1):
                os.kill(self.server.pid, sig)
                time.sleep(gap)
            time.sleep(0.15)
            self.assertIsNone(self.server.poll(), (gap, self.server.returncode))
        self.assertEqual(self.state_now(), "stopped")
        # The container's stop together with Start server: both are there when it goes on.
        (self.b / "run" / "dsp-start").write_text("{}")
        for sig in (signal.SIGSTOP, signal.SIGHUP, signal.SIGTERM, signal.SIGCONT):
            os.kill(self.server.pid, sig)
        self.assertEqual(self.ends()[0], 0)
        self.assertEqual(len(self.loads()), 1)

    def test_nothing_turns_it_into_a_restart(self):
        """A restart or a switch signaled at the moment Save and stop begins, and a Start server left from before."""
        p = self.b / "bin" / "server.sh"
        s, at = p.read_text(), '\ncase "$next_step" in\n'
        self.assertEqual(s.count(at), 1)
        p.write_text(s.replace(at, "\nkill -HUP $$" + at))
        self.start()
        self.boot()
        (self.b / "run" / "dsp-start").write_text("{}")
        self.assertEqual(self.post("/api/stop")[0], 200)
        self.until(lambda: "Saved and stopped" in self.output() or len(self.loads()) > 1)
        time.sleep(1)
        self.assertEqual((self.state_now(), len(self.loads())), ("stopped", 1))
        self.assertEqual(self.post("/api/start")[2], {"ok": True, "already": False})
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")

    def test_no_record_of_the_stop(self):
        """The note about the stop cannot be written (a full disk), but the save was: neither "saved" nor "not saved"."""
        self.start()
        tmp = self.data / ".last-stop.json.tmp"
        for when in ("from the start", "after its first stage"):
            self.game(save=4)
            self.boot()
            if when == "from the start":
                tmp.mkdir()
            self.post("/api/stop")
            if when != "from the start":
                self.until(self.write_begun)
                tmp.mkdir()
            self.until("stopped")
            self.assertEqual(json.loads(self.status.read_text())["detail"], "Saved and stopped")
            self.assertEqual((self.last() or {}).get("stage"), None if when == "from the start" else "saving", when)
            self.assertIsNone(self.info()["ended"], when)
            self.term()
            self.assertEqual(self.ends()[0], 0)
            tmp.rmdir()

    def player(self):
        """Somebody on the server: an open connection on the game's port. Close what it gives to leave."""
        lsock = socket.socket()
        self.addCleanup(lsock.close)
        lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lsock.bind(("127.0.0.1", self.game_port))
        lsock.listen(1)
        here = socket.create_connection(("127.0.0.1", self.game_port))
        there, _ = lsock.accept()
        self.addCleanup(here.close)
        self.addCleanup(there.close)
        return here, there

    def test_a_load_when_nobody_is_on(self):
        """The real server.sh and keeper: with nobody on since the start it goes right ahead; with a player on it waits, and from
        the moment that player leaves."""
        self.env["UPDATE_IDLE_SECONDS"] = "10"
        self.start()
        self.boot()
        began = time.time()
        self.assertEqual(self.post("/api/worlds/load", {"id": "two", "when": "idle"})[0], 200)
        self.until(lambda: len(self.loads()) == 2)
        self.assertLess(time.time() - began, 9)
        self.until(lambda: self.req("GET", "/api/state")[2]["world"]["pending_load"] is None and self.state_now() == "server-running")
        player = self.player()
        self.assertEqual(self.post("/api/worlds/load", {"id": "main", "when": "idle"})[0], 200)
        time.sleep(4)
        st = self.req("GET", "/api/state")[2]
        self.assertEqual((st["players"]["count"], "left_at" in st["players"], len(self.loads())), (1, False, 2))
        for end in player:
            end.shutdown(socket.SHUT_RDWR)
            end.close()
        left = time.time()
        self.until(lambda: "left_at" in (self.req("GET", "/api/state")[2]["players"] or {}))
        self.assertAlmostEqual(self.req("GET", "/api/state")[2]["players"]["left_at"], left, delta=6)
        self.until(lambda: len(self.loads()) == 3)
        self.assertGreater(time.time() - left, 9)

    def test_pending_requests_wait_for_the_start(self):
        self.env["UPDATE_IDLE_SECONDS"] = "600"
        self.start()
        self.boot()
        self.player()
        self.assertEqual(self.post("/api/worlds/load", {"id": "two"})[0], 200)
        self.assertEqual(self.post("/api/restart", {"when": "idle"})[0], 200)
        self.post("/api/stop")
        self.until("stopped")
        time.sleep(1)
        self.assertEqual((self.state_now(), self.req("GET", "/api/state")[2]["world"]["request"]["to"]), ("stopped", "two"))
        self.post("/api/start")
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        time.sleep(1.5)  # neither of them again
        st = self.req("GET", "/api/state")[2]
        self.assertEqual((self.loads(), st["world"]["active"], st["world"]["request"]), (["_autosave_0", "two"], "two", None))
        self.assertFalse((self.data / ".restart-request.json").exists())

    def test_load_another_save_from_the_stopped_state(self):
        self.start()
        self.boot()
        self.post("/api/stop")
        self.until("stopped")
        self.assertEqual(self.post("/api/worlds/load", {"id": "two", "when": "now"})[0], 200)
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        self.assertEqual(self.loads()[-1], "two")

    def test_back_up_and_roll_back_from_the_stopped_state(self):
        self.start(BACKUP_KEEP="3", BACKUP_COMPRESSION="0")
        self.boot()
        self.post("/api/stop")
        self.until("stopped")
        job = self.wait_job(self.post("/api/backups/now")[2]["job"]["id"])
        ref = f"main/{job['result']['backup']}"
        out = self.post("/api/backups/restore", {"backup": ref, "mode": "over", "when": "now"})[2]
        self.assertTrue(self.wait_job(out["job"]["id"])["result"]["ok"])
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        self.assertTrue(self.loads()[-1].startswith("restored-"), self.loads())

    def test_a_save_that_fails_is_never_called_saved(self):
        self.start()
        self.game(die=True)
        self.boot()
        self.post("/api/stop")
        self.until("stopped")
        self.assertEqual(json.loads(self.status.read_text())["detail"], "Stopped, but the game was not saved")
        end = self.info()["ended"]
        self.assertEqual((end["ok"], end["why"], end["next"]["save"]), (False, "failed", "_autosave_0"))
        self.assertNotIn("Saved and stopped", self.output())
        self.game()
        self.post("/api/start")
        self.until("server-running")
        self.assertEqual((self.info()["note"]["why"], self.info()["note"]["by"]), ("failed", "webui"))

    def test_container_stop_in_the_middle(self):
        self.start()
        self.game(save=2.5)
        self.boot()
        self.post("/api/stop")
        self.until(self.write_begun)
        self.term()
        self.term()
        self.assertEqual(self.ends()[0], 0)
        last = self.last()
        self.assertEqual((last["by"], last["docker"], last["stage"]), ("webui", True, "saved"))
        # It ends, so nothing says that it stays up.
        self.assertIn("Stop requested: not starting again", self.output())
        self.assertNotIn("stay up", self.output())
        self.assertEqual(self.state_now(), "stopping")
        self.assertFalse((self.fake / "steam.pid").exists())
        self.boot()
        self.assertEqual((self.loads(), self.info()["note"]), (["_autosave_0", "_lastexit_"], None))
        # The same with a Docker that does not wait: the advice is Docker's then.
        self.game(save=8)
        self.kill()
        self.boot()
        self.post("/api/stop")
        self.until(self.write_begun)
        self.term()
        time.sleep(1.5)
        self.kill()
        self.game()
        self.boot()
        self.assertEqual((self.info()["note"]["why"], self.info()["note"]["by"]), ("docker", "webui"))

    def test_refused_while_there_is_nothing_to_save(self):
        self.start()
        self.game(load=60)
        self.boot("server-loading")
        st, _, out = self.post("/api/stop")
        self.assertEqual((st, out["error"]), (409, "refused"))
        self.assertIn("nothing to save", out["message"])
        self.assertFalse((self.b / "run" / "dsp-save-stop").exists())


# What Steam keeps of a sign-in, made up. Each account has files of its own, so a mixture of two shows.
STEAM_DIR = "drive_c/Program Files (x86)/Steam"
LOCAL_DIR = "drive_c/users/tester/AppData/Local/Steam"


def sign_in_files(prefix, login, shown, number):
    """Steam's files after LOGIN has signed in below PREFIX, and the lines in Wine's registry."""
    steam, local = prefix / STEAM_DIR, prefix / LOCAL_DIR
    for d in (steam / "config", steam / "userdata" / number / "config", local / "htmlcache"):
        d.mkdir(parents=True, exist_ok=True)
    (steam / "config" / "loginusers.vdf").write_text(
        '"users"\n{\n\t"7656%s"\n\t{\n\t\t"AccountName"\t\t"%s"\n\t\t"PersonaName"\t\t"%s"\n\t\t"RememberPassword"\t\t"1"\n'
        '\t\t"MostRecent"\t\t"1"\n\t}\n}\n' % (number, login, shown))
    (steam / "config" / "config.vdf").write_text(f"token of {login}")
    (steam / "userdata" / number / "config" / "localconfig.vdf").write_text(f"tickets of {login}")
    (local / "local.vdf").write_text(f"token of {login}")
    (local / "htmlcache" / "Cookies").write_text(f"cookies of {login}")
    (steam / f"ssfn{number}").write_text(f"guard of {login}")
    (prefix / "user.reg").write_bytes((
        'WINE REGISTRY Version 2\n;; All keys relative to REGISTRY\n\n[Software\\\\Valve\\\\Steam] 1798888462\n#time=1dd9aaa6b241186\n'
        f'"AutoLoginUser"="{login}"\n"Language"="english"\n"RememberPassword"=dword:00000001\n\n'
        '[Software\\\\Valve\\\\Steam\\\\ActiveProcess] 1798888462\n#time=1dd9aaa6b241186\n"ActiveUser"=dword:00000000\n').encode())


class SteamFiles(unittest.TestCase):
    """bin/dsp-steam on its own: what it moves, and a kill at every single step of it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.b = Path(self.tmp.name)
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_steam", SourceFileLoader("dsp_steam", str(STEAM))))
        self.mod.__spec__.loader.exec_module(self.mod)
        self.mod.REQUEST = self.b / "request"
        self.n = 0

    def account(self, prefix=None):
        if not prefix:
            self.n += 1
            prefix = self.b / f"prefix{self.n}"
            (prefix / STEAM_DIR / "steamapps").mkdir(parents=True)
            (prefix / STEAM_DIR / "steamapps" / "game").write_text("the game")
            sign_in_files(prefix, "oldlogin", "Old Name", "111")
        return self.mod.Account(SimpleNamespace(**{k: getattr(bk, k) for k in ("write_json", "fsync_dir", "Fail")}, log=lambda m: None), prefix)

    def whole(self, a):
        """Every file that holds a sign-in with its text, and the registry's lines."""
        files = {}
        for name in a.live():
            p = a.prefix / name
            for f in [p] if p.is_file() else [x for x in p.rglob("*") if x.is_file()]:
                files[str(f.relative_to(a.prefix))] = f.read_text()
        return files, a.reg_values()

    def sign_in(self, a, login="newlogin", shown="New Name", number="222"):
        sign_in_files(a.prefix, login, shown, number)
        a.signed()

    def test_switch_and_back(self):
        a = self.account()
        before, reg = self.whole(a), a.reg.read_bytes()
        self.assertEqual(len(before[0]), 6)
        self.assertEqual(len(before[1]), 2)
        a.apply("switch")
        self.assertEqual((a.phase(), self.whole(a), a.saved()), ("waiting", ({}, []), None))
        self.assertEqual(a.old.stat().st_mode & 0o777, 0o700)
        self.assertEqual(a.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((a.prefix / STEAM_DIR / "steamapps" / "game").read_text(), "the game")
        self.assertIn(b'"Language"="english"', a.reg.read_bytes())
        # Steam was open without a sign-in, which leaves files too; nobody has signed in, so nothing counts as the new account.
        (a.prefix / STEAM_DIR / "config").mkdir()
        (a.prefix / STEAM_DIR / "config" / "config.vdf").write_text("fresh")
        a.signed()
        self.assertEqual(a.phase(), "waiting")
        a.apply("keep-old")
        self.assertEqual((a.phase(), self.whole(a), a.old.exists()), ("", before, False))
        self.assertEqual(sorted(a.reg.read_bytes().split(b"\n")), sorted(reg.split(b"\n")))

    def test_a_folder_that_is_a_link_is_refused(self):
        """Only the link would be deleted in the end, and the old account's files would stay where it points to."""
        a = self.account()
        config, elsewhere = a.prefix / STEAM_DIR / "config", self.b / "elsewhere"
        config.rename(elsewhere)
        config.symlink_to(elsewhere)
        before = self.whole(a)
        for go in (lambda: a.apply("switch"), lambda: a.ask("switch", "web")):
            with self.assertRaises(bk.Fail) as e:
                go()
            self.assertEqual(e.exception.code, "refused")
            self.assertIn("config in Steam's folder is a link", e.exception.message)
        self.assertEqual((a.phase(), self.whole(a), a.old.exists(), config.is_symlink()), ("", before, False, True))

    def test_the_old_one_is_gone_once_the_game_has_loaded(self):
        a = self.account()
        a.apply("switch")
        self.assertFalse(a.loaded())
        self.sign_in(a)
        new = self.whole(a)
        # A button pressed while the game loads wins.
        self.mod.REQUEST.write_text("{}")
        self.assertFalse(a.loaded())
        self.mod.REQUEST.unlink()
        self.assertTrue(a.loaded())
        self.assertEqual((a.phase(), self.whole(a), a.old.exists()), ("", new, False))
        left = "".join(p.read_text(errors="replace") + str(p) for p in a.prefix.rglob("*") if p.is_file())
        self.assertNotIn("oldlogin", left)
        self.assertNotIn("111", left)

    def test_killed_at_every_step(self):
        """A kill before or after any single change on the disk, and once more while the next start makes it good: what is
        there afterwards is one whole sign-in, or none with the whole old one put aside."""
        class Cut(BaseException):
            pass
        real = {k: getattr(os, k) for k in ("replace", "rename", "unlink", "rmdir", "mkdir", "fsync")}
        count = [0, 0, ""]           # calls so far, the one to die at, before or after it

        def cut_at(fn, n, when):
            """Runs FN and dies at change number N; True when it got that far."""
            count[:] = [0, n, when]

            def patched(name):
                def call(*a, **kw):
                    count[0] += 1
                    if count[0] == count[1] and count[2] == "before":
                        raise Cut
                    r = real[name](*a, **kw)
                    if count[0] == count[1]:
                        raise Cut
                    return r
                return call
            try:
                for k in real:
                    setattr(os, k, patched(k))
                fn()
                return False
            except Cut:
                return True
            finally:
                for k, v in real.items():
                    setattr(os, k, v)

        def signed(a):
            a.apply("switch")
            self.sign_in(a)

        def waiting(a):
            a.apply("switch")
            (a.prefix / STEAM_DIR / "config").mkdir()
            (a.prefix / STEAM_DIR / "config" / "config.vdf").write_text("fresh")
        ref = self.account()
        old = self.whole(ref)
        signed(ref)
        new, none = self.whole(ref), ({}, [])
        fresh = ({f"{STEAM_DIR}/config/config.vdf": "fresh"}, [])
        cases = {  # what runs, and what may be there after it: (phase, the sign-in Steam finds)
            "switch": (lambda a: None, lambda a: a.apply("switch"), [("", old), ("waiting", none)]),
            "switch again": (signed, lambda a: a.apply("switch"), [("signed", new), ("waiting", none)]),
            "keep-old": (signed, lambda a: a.apply("keep-old"), [("signed", new), ("", old)]),
            "keep-old while waiting": (waiting, lambda a: a.apply("keep-old"), [("waiting", fresh), ("", old)]),
            "loaded": (signed, lambda a: a.loaded(), [("signed", new), ("", new)])}
        for name, (prepare, act, allowed) in cases.items():
            steps = 0
            for when in ("before", "after"):
                n = 0
                while True:
                    n += 1
                    a = self.account()
                    prepare(a)
                    if not cut_at(lambda: act(a), n, when):
                        break
                    steps += 1
                    with self.subTest(case=name, when=when, step=n):
                        a = self.account(a.prefix)     # the next start, killed as well, and the one after it
                        cut_at(a.apply, n // 2 + 1, when)
                        a = self.account(a.prefix)
                        a.apply()
                        self.assertIn((a.phase(), self.whole(a)), allowed)
                        self.assertEqual(a.old.exists(), bool(a.phase()))
                        if a.phase():
                            a.apply("keep-old")
                            self.assertEqual((a.phase(), self.whole(a)), ("", old))
                    shutil.rmtree(a.prefix)
            self.assertGreater(steps, 20, name)

    def test_a_button_waits_while_the_old_one_is_deleted(self):
        """Keep the old account, pressed while `dsp-steam loaded` deletes it: refused, not "ok" and a restart for nothing."""
        a = self.account()
        a.apply("switch")
        self.sign_in(a)
        env = {**os.environ, "WINEPREFIX": str(a.prefix), "DSP_STEAM_REQUEST": str(self.b / "asked"), "DSP_BACKUP_LIB": str(BACKUP),
               "DSP_DATA": str(self.b / "data"), "DSP_SERVER_PIDFILE": str(self.b / "no-pid")}
        with a.locked():                 # as `loaded` does
            p = subprocess.Popen([sys.executable, str(STEAM), "keep-old", "--json"], env=env, stdout=subprocess.PIPE, text=True)
            self.addCleanup(p.stdout.close)
            with self.assertRaises(subprocess.TimeoutExpired):
                p.wait(1.5)
            self.assertTrue(a.loaded())
        self.assertEqual(json.loads(p.communicate(timeout=20)[0])["error"], "refused")
        # Before the first start there is no prefix: the same answer, and no error about a file.
        env["WINEPREFIX"] = str(self.b / "none")
        r = subprocess.run([sys.executable, str(STEAM), "switch", "--json"], env=env, stdout=subprocess.PIPE, text=True, timeout=20)
        self.assertEqual(json.loads(r.stdout)["error"], "refused")

    def test_name(self):
        a = self.account()
        self.assertEqual(a.show(), {"signed_in": True, "name": "Old Name"})
        for login, shown, want in (("x", 'A \\"B\\" \\\\ C', 'A "B" \\ C'), ("Same", "same", ""), ("x", "a\u202eb\u0007c", "abc"),
                                   ("x", "", ""), ("x", "n" * 200, "n" * 64)):
            sign_in_files(a.prefix, login, shown, "111")
            self.assertEqual(a.show(), {"signed_in": True, "name": want})
        # Two accounts: the one used last. A file without an account, and none at all.
        a.users.write_text('"users"\n{\n"1"\n{\n"AccountName" "a"\n"PersonaName" "First"\n"MostRecent" "0"\n}\n'
                           '"2"\n{\n"accountname" "b"\n"personaname" "Second"\n"mostrecent" "1"\n}\n}\n')
        self.assertEqual(a.show()["name"], "Second")
        a.users.write_text('"users"\n{\n}\n')
        self.assertEqual(a.show(), {"signed_in": False, "name": ""})
        a.users.unlink()
        self.assertEqual(a.show(), {"signed_in": False, "name": ""})


# Steam for the account tests: signs in by itself with a whole sign-in, shows its window without one, and writes the sign-in
# of the account in $FAKE/sign-in as soon as somebody puts one there. As Wine does, the registry is written at its end.
FAKE_STEAM = r'''import json, os, signal, sys, time
from pathlib import Path
sys.path.insert(0, os.environ["TESTS"])
from test_web import sign_in_files, STEAM_DIR, LOCAL_DIR
fake, prefix = Path(os.environ["FAKE"]), Path(os.environ["WINEPREFIX"])
log, user, window = Path(os.environ["STEAM_LOG"]), fake / "active-user", fake / "window"
def say(state):
    with open(log, "a") as f:
        f.write(f"SetLoginState: {state}\n")
def end(*_):
    user.unlink(missing_ok=True)
    window.unlink(missing_ok=True)
    os._exit(0)
signal.signal(signal.SIGTERM, end)
parts = [prefix / STEAM_DIR / "config/loginusers.vdf", prefix / STEAM_DIR / "config/config.vdf", prefix / LOCAL_DIR / "local.vdf"]
texts = [p.read_text() for p in parts if p.exists()]
reg = (prefix / "user.reg").read_text() if (prefix / "user.reg").exists() else ""
who = [n for n in ("oldlogin", "newlogin", "thirdlogin") if any(n in t for t in texts + [reg])]
whole = len(who) == 1 and len(texts) == 3 and all(who[0] in t for t in texts + [reg])
with open(fake / "steam-starts", "a") as f:
    f.write(("+".join(who) if whole or not who else "MIXED " + "+".join(who)) + "\n")
if not whole:
    window.write_text("")
    say("WaitingForCredentials")
    while not (fake / "sign-in").exists():
        time.sleep(0.05)
    sign_in_files(prefix, *json.loads((fake / "sign-in").read_text()))
    (fake / "sign-in").unlink()
user.write_text("1")
say("Success")
time.sleep(600)
'''


class SteamAccount(WholeServer):
    """Another Steam account, through the whole server.sh: the page's buttons, the stop with its save, the sign-in page, and back."""

    def setUp(self):
        super().setUp()
        b, bin_ = self.b, self.b / "bin"
        self.prefix = b / "steam" / "prefix"
        shutil.rmtree(self.prefix / STEAM_DIR / "config")
        sign_in_files(self.prefix, "oldlogin", "Old Name", "111")
        shutil.copy(STEAM, bin_ / "dsp-steam")
        (self.fake / "steam.py").write_text(FAKE_STEAM)
        (bin_ / "wine").write_text(r'''#!/bin/bash
case "$1" in
  DSPGAME.exe) shift; rm -f "$DSP_DATA/logs/player.log"
    if [[ -f "$FAKE/not-owned" ]]; then echo "[Steamworks.NET] SteamAPI_Init() failed." >"$DSP_DATA/logs/player.log"; exit 0; fi
    if [[ -f "$FAKE/damaged" ]]; then     # what the game logs for a save it does not take; it stays up then
      echo "Starting dedicated server, loading save" >"$DSP_GAME_LOG"
      printf '%s\n' "Frame 1 Load Complete" "GameMain.Begin()" "Game loaded. Loading total time" "Frame 1 Load Complete" "Incomplete game save" \
        "Game loaded. Loading total time" >"$DSP_DATA/logs/player.log"
      exec sleep 600
    fi
    exec "$PYTHON" "$FAKE/game.py" "$@" ;;
  [Ss]team.exe)
    if [[ "${2:-}" == -shutdown ]]; then kill "$(cat "$FAKE/steam.pid")"; rm -f "$FAKE/steam.pid"; exit 0; fi
    echo $$ >"$FAKE/steam.pid"; exec "$PYTHON" "$FAKE/steam.py" ;;
  reg) if [[ "$2" == query && -f "$FAKE/active-user" ]]; then echo "    ActiveUser    REG_DWORD    0x6f"; fi ;;
esac
''')
        for name, text in (("websockify", "exec sleep 600"), ("xdotool", '[[ -f "$FAKE/window" ]]'), ("x11vnc", ""), ("pkill", ""), ("wineboot", "")):
            (bin_ / name).write_text(f"#!/bin/bash\n{text}\n")
            (bin_ / name).chmod(0o755)
        # The wait in which Steam saves its session is half a minute.
        f = bin_ / "firstrun.sh"
        f.write_text(f.read_text().replace("  sleep 30 &\n", "  sleep 1 &\n").replace("    sleep 3\n", "    sleep 0.2\n")
                     .replace("/steam/.sign-in-needed", f"{b}/steam/.sign-in-needed"))
        (b / "mods" / "managed.txt").write_text("nebula-NebulaMultiplayerMod\n")
        (self.data / "logs").mkdir(exist_ok=True)
        self.env.update({"SETUP": "auto", "AUTO_UPDATE": "off", "DSP_WEBUI": "on", "TESTS": str(ROOT / "tests"), "STEAM_OFFLINE": "0",
                         "DSP_STEAM_CMD": str(bin_ / "dsp-steam"), "DSP_STEAM_LIB": str(STEAM),
                         "DSP_STEAM_REQUEST": str(b / "run" / "dsp-steam-request")})

    def boot(self, *args, **kw):
        (self.b / "run" / "dsp-steam-request").unlink(missing_ok=True)      # entrypoint.sh
        super().boot(*args, **kw)

    def sign_in(self, login="newlogin", shown="New Name", number="222"):
        tmp = self.fake / "sign-in.tmp"
        tmp.write_text(json.dumps([login, shown, number]))
        tmp.rename(self.fake / "sign-in")

    def steam_starts(self):
        return (self.fake / "steam-starts").read_text().split("\n")[:-1]

    def page(self):
        return self.req("GET", "/api/state")[2]["steam"]

    def name(self):
        return self.req("GET", "/api/settings")[2]["steam"]

    def old_folder(self):
        return (self.prefix / ".dsp-old-sign-in").exists()

    def no_names(self):
        """Nobody's name, login or number is in what anybody may read, nor in what people send along with a question."""
        state = json.dumps(self.req("GET", "/api/state")[2])
        bundle = subprocess.run(["tar", "-xzO"], input=self.req("GET", "/api/logs.tar.gz")[2], capture_output=True, check=True).stdout.decode(errors="replace")
        for where, text in (("output", self.output()), ("state", state), ("status", self.status.read_text()), ("bundle", bundle), ("web log", self.log()),
                            ("server log", (self.b / "server.log").read_text())):
            for secret in ("oldlogin", "newlogin", "Old Name", "New Name", "7656", "token of"):
                self.assertNotIn(secret, text, where)

    def test_another_account(self):
        self.start()
        self.boot()
        self.assertEqual(self.name(), {"signed_in": True, "name": "Old Name"})
        self.assertEqual(self.page(), {"another": True, "old": False, "asked": False})
        self.assertEqual(self.post("/api/steam/keep-old", {})[2]["error"], "refused")
        self.assertEqual(self.post("/api/steam/switch", {})[2], {"ok": True, "already": False})
        self.until("waiting-for-sign-in")
        self.assertEqual(self.last(), None)                          # the save of that stop is whole
        self.assertIn("Saves: saving", self.output())
        self.assertEqual(self.page(), {"another": False, "old": True, "asked": False})
        self.assertEqual(self.name(), {"signed_in": False, "name": ""})
        self.assertEqual(self.post("/api/steam/switch", {})[2], {"ok": True, "already": True})
        # The container is restarted while nobody has signed in: the same page again, with the same way back.
        self.kill()
        for name in ("steam.pid", "window"):
            (self.fake / name).unlink(missing_ok=True)
        self.boot("waiting-for-sign-in")
        self.assertEqual(self.page(), {"another": False, "old": True, "asked": False})
        self.sign_in()
        self.until("server-running")
        self.until(lambda: not self.old_folder())
        self.assertEqual(self.name(), {"signed_in": True, "name": "New Name"})
        self.assertEqual(self.page(), {"another": True, "old": False, "asked": False})
        self.assertEqual(self.steam_starts(), ["oldlogin", "", "", "newlogin"])
        self.assertEqual(self.loads(), ["_autosave_0", "_lastexit_"])
        self.assertTrue((self.b / "game" / "DSPGAME.exe").exists())
        self.no_names()

    def test_keep_the_old_one(self):
        self.start()
        self.boot()
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        self.assertEqual(self.post("/api/steam/keep-old", {})[0], 200)
        self.until(lambda: len(self.loads()) == 2)
        self.until("server-running")
        self.assertEqual(self.name(), {"signed_in": True, "name": "Old Name"})
        self.assertFalse(self.old_folder())
        self.assertEqual(self.steam_starts(), ["oldlogin", "", "oldlogin"])
        self.no_names()

    def test_save_from_the_template_survives_the_change(self):
        """SAVE names a save in the Save folder, and the account is changed before it has loaded: it loads all the same, once."""
        self.start()
        self.boot()
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        self.kill()
        for name in ("steam.pid", "window"):
            (self.fake / name).unlink(missing_ok=True)
        self.boot("waiting-for-sign-in", SAVE="_autosave_0")
        self.assertEqual(self.post("/api/steam/keep-old", {})[0], 200)
        self.until("server-running")
        self.assertEqual(self.loads(), ["_autosave_0", "_autosave_0"])
        # It has loaded: another change goes on with the exit save.
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        self.post("/api/steam/keep-old", {})
        self.until("server-running")
        self.assertEqual(self.loads()[2:], ["_lastexit_"])

    def test_the_new_account_does_not_own_the_game(self):
        self.start()
        self.boot()
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        (self.fake / "not-owned").write_text("")
        self.sign_in()
        # Not the page's first guess, which is a lack of memory.
        self.until(lambda: "does not own Dyson Sphere Program" in self.status.read_text())
        self.assertEqual(self.state_now(), "failed")
        self.assertEqual(self.page(), {"another": True, "old": True, "asked": False})
        # A third account, which is the wrong one too, then back to the first. The saves were not touched by any of it.
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        self.sign_in("thirdlogin", "Third", "333")
        self.until(lambda: self.state_now() == "failed" and "does not own" in self.status.read_text())
        (self.fake / "not-owned").unlink()
        self.post("/api/steam/keep-old", {})
        self.until("server-running")
        self.assertEqual(self.name()["name"], "Old Name")
        self.assertEqual(self.steam_starts(), ["oldlogin", "", "newlogin", "", "thirdlogin", "oldlogin"])
        self.assertEqual(self.loads(), ["_autosave_0", "_lastexit_"])
        self.assertNotIn("WARNING: Saves", self.output())

    def test_the_way_back_when_the_save_does_not_load(self):
        """The new account is fine but the save is refused: the old sign-in is still there, and keep-old works from that wait too."""
        self.start()
        self.boot()
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        (self.fake / "damaged").write_text("")
        self.sign_in()
        self.until("needs-attention")
        self.assertEqual(self.page(), {"another": True, "old": True, "asked": False})
        self.assertEqual(self.post("/api/steam/keep-old", {})[0], 200)
        self.until(lambda: not self.old_folder())
        self.until("needs-attention")         # the save is no better for it
        self.assertEqual(self.name(), {"signed_in": True, "name": "Old Name"})
        (self.fake / "damaged").unlink()
        self.assertEqual(self.post("/api/worlds/retry", {})[0], 200)
        self.until("server-running")

    def test_during_the_download_and_after_a_stop(self):
        """The first start: signed in with an account that does not own the game, so the download never begins."""
        (self.b / "game" / "DSPGAME.exe").unlink()
        self.start()
        self.boot("game-download")
        self.until(lambda: (self.fake / "steam-starts").exists())
        self.assertEqual(self.page(), {"another": True, "old": False, "asked": False})
        self.post("/api/steam/switch", {})
        self.until("waiting-for-sign-in")
        self.sign_in()
        self.until(lambda: self.steam_starts()[-1] == "newlogin")
        # Steam says it in its download log (the words are a guess): told at once, and the way out still works.
        with open(self.prefix / STEAM_DIR / "logs" / "content_log.txt", "a") as f:
            f.write("[2027-01-01 10:00:00] AppID 1366540 update canceled : Failed to start (No License)\n")
        self.until("failed")
        self.assertIn("does not own Dyson Sphere Program", json.loads(self.status.read_text())["detail"])
        (self.b / "game" / "DSPGAME.exe").write_text("")
        self.post("/api/steam/keep-old", {})
        self.until("server-running")
        # Save and stop, and then another account: the sign-in page opens from there too.
        self.post("/api/stop")
        self.until("stopped")
        self.assertEqual(self.post("/api/steam/switch", {})[0], 200)
        self.until("waiting-for-sign-in")
        self.assertEqual(self.steam_starts(), ["oldlogin", "", "newlogin", "oldlogin", ""])

    def test_the_steam_login_mode(self):
        """Without the page: --another once per change, --keep-old, and the arguments nobody knows."""
        text = (ROOT / "bin" / "steam-login.sh").read_text().replace("/usr/local/", f"{self.b}/").replace("/data/", f"{self.data}/")
        (self.b / "bin" / "steam-login.sh").write_text(text)

        def login(*args):
            p = subprocess.run(["bash", str(self.b / "bin" / "steam-login.sh"), *args], env={**self.env, "DSP_MODE": "steam-login"}, cwd=self.b,
                               capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout + p.stderr
        phase = lambda: subprocess.run([sys.executable, str(STEAM), "phase"], env=self.env, capture_output=True, text=True).stdout.strip()  # noqa: E731
        self.start()
        self.sign_in()
        rc, out = login("--another")
        self.assertEqual((rc, phase(), self.name()["name"]), (0, "signed", "New Name"), out)
        self.assertNotIn("newlogin", out)
        # The container's restart policy starts it again with the same arguments: the new account stays.
        rc, out = login("--another")
        self.assertIn("signed in already", out)
        self.assertEqual((rc, self.name()["name"]), (0, "New Name"))
        self.assertEqual(login("--keep-old")[0], 0)
        self.assertEqual((phase(), self.name()["name"], self.old_folder()), ("", "Old Name", False))
        self.assertEqual(login("--other")[0], 1)
        self.assertEqual(self.name()["name"], "Old Name")
        self.assertEqual(self.steam_starts(), ["", "newlogin"])

    def test_what_is_refused(self):
        self.env["SETUP"] = "off"
        self.start()
        self.boot()
        self.assertEqual(self.page()["another"], False)
        r = self.post("/api/steam/switch", {})
        self.assertEqual((r[0], r[2]["error"]), (409, "refused"))
        self.assertEqual(self.post("/api/steam/switch", {"force": "yes"})[2]["error"], "bad-request")
        self.assertEqual(self.post("/api/steam/switch", {"name": "x"})[0], 400)
        self.assertFalse((self.b / "run" / "dsp-steam-request").exists())
        # The name has the settings' own rule: not for a page that reached the server under a name from the internet.
        r = self.req("GET", "/api/settings", host=f"evil.example:{self.port}")
        self.assertEqual(r[0], 403)
        self.assertNotIn("Old Name", str(r[2]))
        # The buttons need the PIN when there is one.
        self.assertEqual(self.post("/api/pin", {"new": "246810"})[0], 200)
        for path in ("/api/steam/switch", "/api/steam/keep-old"):
            r = self.post(path, {})
            self.assertEqual((r[0], r[2]["error"]), (401, "pin-required"), path)
        # And so does the name; the settings can be read without it.
        for host in (None, f"203.0.113.9:{self.port}"):
            r = self.req("GET", "/api/settings", host=host)
            self.assertEqual((r[0], r[2]["steam"]), (200, None), host)
        h = self.post("/api/login", {"pin": "246810"})[1]
        r = self.req("GET", "/api/settings", headers={"Cookie": h["set-cookie"].split(";")[0]})
        self.assertEqual(r[2]["steam"], {"signed_in": True, "name": "Old Name"})


class StopRequests(Web):
    """The buttons' requests: which program and arguments, the page's rules, and an import that could start the server."""

    def setUp(self):
        super().setUp()
        self.env["DSP_STOP_CMD"] = self.env["DSP_BACKUP_CMD"]
        self.env["DSP_STOP_REQUEST"] = str(self.b / "save-stop")

    def test_argv_rules_and_a_running_import(self):
        self.start()
        for path, argv in (("/api/stop", ["save", "--by", "web", "--json"]), ("/api/start", ["start", "--by", "web", "--json"]),
                           ("/api/stop/dismiss", ["dismiss", "--json"]), ("/api/stop/time-set", ["time-set", "--json"])):
            self.assertEqual(self.post(path)[0], 200, path)
            self.assertEqual(self.calls()[-1]["argv"], argv)
            self.assertEqual(self.post(path, headers={"X-DSP-Request": None})[2]["error"], "csrf")
            self.assertEqual(self.post(path, {"now": True})[0], 400)
            self.assertEqual(self.req("GET", path)[0], 404)
        full_dsv(self.worlds / "import" / "x.dsv")
        self.replies({"match": "world import", "sleep": 1.0, "out": {"ok": True, "id": "x"}})
        self.assertEqual(self.post("/api/import", {"name": "x", "load": "now"})[0], 202)
        self.assertEqual(self.post("/api/stop")[2]["error"], "job-running")

    def test_needs_the_pin(self):
        self.set_pin("4321")
        self.start()
        for path in ("/api/stop", "/api/start", "/api/stop/dismiss", "/api/stop/time-set"):
            self.assertEqual(self.post(path)[0], 401, path)
        self.assertEqual(self.calls(), [])


class StopFacts(Web):
    """bin/dsp-stop on its own: what it makes of what a stop left behind, and the hint."""
    stub = False

    def setUp(self):
        super().setUp()
        self.env.update(HOST_OS="Unraid", DSP_STOP_REQUEST=str(self.b / "save-stop"), DSP_START_REQUEST=str(self.b / "start"))
        self.t = time.time()

    def run_stop(self, *args, **env):
        p = subprocess.run([sys.executable, "-I", str(STOP), *args], env={**self.env, **env}, capture_output=True, text=True)
        return p

    def left(self, stage, by="container", docker=True, ago=100, **more):
        (self.data / ".last-stop.json").write_text(json.dumps({"v": 1, "by": by, "docker": docker, "requested": self.t - ago,
                                                               "started": self.t - 9000, "wait": None, "stage": stage, **more}))

    def judged(self, **env):
        p = self.run_stop("judge", **env)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertFalse((self.data / ".last-stop.json").exists())
        p = self.data / ".stop-state.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def test_judge(self):
        full_dsv(self.saves / "_autosave_0.dsv", age=700)
        # Cut off while the exit save was written.
        full_dsv(self.saves / "_lastexit_.dsv", age=95, complete=False)
        self.left("saving")
        note = self.judged()["note"]
        self.assertEqual((note["why"], note["save"]), ("docker", "_autosave_0"))
        self.assertAlmostEqual(note["lost"], 600, delta=3)
        # Killed between the save's last byte and server.sh's next look at it: nothing is lost, and it is measured.
        full_dsv(self.saves / "_lastexit_.dsv", age=90, size=7000)
        self.left("saving")
        st = self.judged()
        self.assertEqual((st["note"], round(st["last_save"]["took"]), st["last_save"]["size"]), (None, 10, 7000))
        # A restart of the server's own that saved well says nothing about Docker's time: the banner stays.
        self.left("saving", ago=50)
        self.assertEqual(self.judged()["note"]["why"], "docker")
        self.left("saved", by="update", docker=False, ago=40, saved=self.t - 35, size=5)
        st = self.judged()
        self.assertEqual((st["note"]["why"], st["last_save"]["took"]), ("docker", 5))
        # Killed during a restart of its own with no stop request: no claim about Docker.
        self.left("saving", by="restart", docker=False, ago=30)
        self.assertEqual(self.judged()["note"]["why"], "interrupted")
        self.left("saved", by="webui", docker=False, ago=20, saved=self.t - 15, size=5)
        self.assertIsNone(self.judged()["note"])

    def test_files_that_say_nothing(self):
        full_dsv(self.saves / "_autosave_0.dsv", age=700)
        for text in ("", "{", "[]", '{"v": 1}', '{"by": "container", "stage": "saving", "requested": "x"}',
                     '{"by": "container", "stage": "saving", "requested": true}'):
            (self.data / ".last-stop.json").write_text(text)
            self.assertFalse(self.judged().get("note"), text)
        (self.data / ".stop-state.json").write_text('{"note": 5, "last_save": [], "time_set": "yes"}')
        self.start()
        self.set_status("server-running")
        got = self.req("GET", "/api/state")[2]["stop"]
        self.assertEqual((got["note"], got["hint"]), (None, None))

    def hint(self, size, took=None, of=None, **env):
        full_dsv(self.saves / "_autosave_0.dsv", age=5)
        with open(self.saves / "_autosave_0.dsv", "r+b") as f:  # sparse: a big save that takes no room
            f.truncate(int(size))
            f.seek(6)
            f.write(int(size).to_bytes(8, "little"))
        last = {"took": took, "size": of or size, "at": 1} if took is not None else None
        (self.data / ".stop-state.json").write_text(json.dumps({"v": 1, "note": None, "last_save": last, **env.pop("state", {})}))
        self.start(**env)
        self.set_status("server-running")
        out = self.req("GET", "/api/state")[2]["stop"]["hint"]
        self.stop()
        return out

    def test_hint(self):
        self.assertEqual(self.hint(2e9, took=12.2), {"took": 12, "size": 2000000000})
        self.assertEqual(self.hint(1.0e9, took=8), {"took": 8, "size": 1000000000})
        self.assertIsNone(self.hint(1.3e9, took=7.9))      # measured, and it fits
        self.assertEqual(self.hint(1.3e9), {"took": None, "size": 1300000000})
        self.assertIsNone(self.hint(1.1e9))
        self.assertEqual(self.hint(3e9, took=5, of=8e8), {"took": None, "size": 3000000000})  # another size: not measured
        self.assertIsNone(self.hint(1e8, took=52, of=12.5e9))
        self.assertIsNone(self.hint(2e9, took=12, state={"time_set": True}))
        self.assertIsNone(self.hint(2e9, took=12, HOST_OS=""))
        self.assertIsNone(self.hint(2e9, took=12, HOST_OS="Debian"))

    def test_i_have_set_it_until_a_stop_is_cut_off(self):
        self.assertEqual(json.loads(self.run_stop("time-set", "--json").stdout), {"ok": True})
        full_dsv(self.saves / "_autosave_0.dsv", age=700)
        self.left("saved", saved=self.t - 80, size=5)
        self.assertTrue(self.judged()["time_set"])
        self.left("wait-over", ago=60, wait=90)
        self.assertTrue(self.judged()["time_set"])
        self.left("saving", ago=50)
        self.assertFalse(self.judged()["time_set"])

    def test_log_lines(self):
        full_dsv(self.saves / "_autosave_0.dsv", age=700)
        for host, stop_wait, want in (("Unraid", "", "Set Settings > Docker > Docker stop timeout to 150."),
                                      ("", "", "docker stop -t 150, or stop_grace_period: 150s in the compose file"),
                                      ("Unraid", "200", "Docker stop timeout to 260.")):
            (self.data / ".stop-state.json").unlink(missing_ok=True)
            self.left("saving")
            self.judged()
            p = self.run_stop("loaded", "_autosave_0", "", HOST_OS=host, STOP_WAIT=stop_wait)
            self.assertIn(want, p.stderr)
            self.assertIn("up to 10 min of play is lost", p.stderr)
            self.assertEqual(self.run_stop("loaded", "_autosave_0", "").stderr, "")  # said once

    def test_save_says_why_not(self):
        full_dsv(self.saves / "_autosave_0.dsv")
        for state, code in (("server-loading", "refused"), ("needs-attention", "refused"), ("game-download", "refused"),
                            ("switching", "busy"), ("server-running", "busy")):  # running, but no server.sh here
            self.set_status(state)
            out = json.loads(self.run_stop("save", "--json", DSP_STATUS_FILE=str(self.status)).stdout)
            self.assertEqual((out["ok"], out["error"]), (False, code), state)
        # A restart of its own is saving right now: "nothing to save" would be wrong.
        for detail, code, word in (("Saving before the update", "busy", "is restarting"), ("Closing Steam", "busy", "is restarting"),
                                   ("Starting Steam", "refused", "nothing to save"), ("Stopping the load", "refused", "nothing to save")):
            self.set_status("server-starting", detail=detail)
            out = json.loads(self.run_stop("save", "--json", DSP_STATUS_FILE=str(self.status)).stdout)
            self.assertEqual(out["error"], code, detail)
            self.assertIn(word, out["message"])
        self.assertFalse((self.b / "save-stop").exists())
        self.assertEqual(self.run_stop("nonsense").returncode, 2)


class StopHealth(unittest.TestCase):
    def test_health(self):
        """The health check's answer while Save and stop saves, and after it."""
        text = (ROOT / "bin" / "entrypoint.sh").read_text()
        case = text[text.index('  case "$state" in'):text.index("  esac\n") + 7]
        for state, ago, rc in (("stopped", 90000, 0), ("stopping", 30, 0), ("stopping", 90000, 1)):
            p = subprocess.run(["bash", "-c", f'state={state}; since=$(($(date +%s) - {ago}))\n{case}\nexit 1'], capture_output=True)
            self.assertEqual(p.returncode, rc, (state, ago))


if __name__ == "__main__":
    unittest.main()
