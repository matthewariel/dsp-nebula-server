#!/usr/bin/env python3
"""Offline checks that the demo site (demo/, scripts/build-demo.sh) keeps up with the real WebUI:
the fake server knows every route of bin/dsp-web with the same fields; its answers have the keys and types of the real
one's (both are asked the same things: the real dsp-web with the real dsp-backup, as in tests/test_web.py), the same
errors with the same words, the same fixed words (a backup's reason, a player's status), and the same settings, limits
and checks; and the built site holds only relative paths and no
outside address but the listed links. Nothing of demo/ goes into the image.
What the page makes of the answers: tests/test-demo.mjs. Needs node.
Usage: python3 tests/test_demo.py"""
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_web as T  # noqa: E402  (as a module: its tests do not run again here)
from test_backup import dsv, full_dsv  # noqa: E402

ROOT = T.ROOT
GAME, NEBULA = "0.10.35.29659", "0.9.27"
# The variables of the demo's template (TEMPLATE in demo/settings.js).
TEMPLATE = {"BACKUP_KEEP": "12", "BACKUP_EVERY": "60", "AUTO_UPDATE": "on", "WORKERS": "auto", "STEAM_OFFLINE": "1"}


def fake(*runs, checks=()):
    """The fake server's answers to RUNS, and its tables (tests/demo-load.mjs)."""
    p = subprocess.run(["node", str(ROOT / "tests" / "demo-load.mjs")], input=json.dumps(runs), capture_output=True,
                       text=True, env={**os.environ, "DEMO_CHECKS": json.dumps(list(checks))})
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


def load(name, path):
    loader = SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


class Shape:
    """The keys and types of one or more JSON values."""

    def __init__(self, *values):
        self.types, self.keys, self.count, self.objects, self.items = set(), {}, {}, 0, None
        for v in values:
            self.add(v)

    def add(self, v):
        kind = "null" if v is None else {bool: "bool", int: "number", float: "number", str: "text", list: "list", dict: "object"}[type(v)]
        self.types.add(kind)
        if kind == "object":
            self.objects += 1
            for k, x in v.items():
                self.keys.setdefault(k, Shape()).add(x)
                self.count[k] = self.count.get(k, 0) + 1
        elif kind == "list":
            self.items = self.items or Shape()
            for x in v:
                self.items.add(x)

    def differs(self, real, path, optional=()):
        """What this shape (the demo's) has that REAL never has, and what it lacks."""
        out = []
        for t in sorted(self.types - real.types):
            if real.types:
                out.append(f"{path} is {t} in the demo, the real one gives {' or '.join(sorted(real.types))}")
        if self.objects and real.objects:
            for k in sorted(self.keys.keys() | real.keys.keys()):
                at = f"{path}.{k}"
                if at in optional:
                    continue
                if k not in real.keys:
                    out.append(f"{at} is not in the real answer")
                elif k not in self.keys:
                    out.append(f"{at} is missing in the demo")
                elif real.count[k] == real.objects and self.count[k] < self.objects:
                    out.append(f"{at} is sometimes missing in the demo")
                else:
                    out += self.keys[k].differs(real.keys[k], at, optional)
        if self.items and real.items:
            out += self.items.differs(real.items, f"{path}[]", optional)
        return out


def values(v, path=""):
    """Every text in the JSON value V with its place: (".backups[].reason", "hourly")."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from values(x, f"{path}.{k}")
    elif isinstance(v, list):
        for x in v:
            yield from values(x, f"{path}[]")
    elif isinstance(v, str):
        yield path, v


class Routes(unittest.TestCase):
    def test_every_route(self):
        """A new route in bin/dsp-web: add it to demo/server.js (GETS or POSTS) with what it answers."""
        web = load("dsp_web_routes", T.WEB)
        text = T.WEB.read_text()
        got = fake()
        self.assertEqual({k: sorted(v) for k, v in got["posts"].items()}, {k: sorted(v[1]) for k, v in web.Handler.POSTS.items()})
        reading = text[text.index("    def get(self):"):text.index("    def send_bundle(self):")]
        self.assertEqual(sorted(got["gets"]), sorted(set(re.findall(r'path == "(/api/[^"]+)"', reading))))
        # And the same looked for in all of the program: a route compared somewhere else.
        known = {*got["gets"], *got["posts"], got["upload"]}
        self.assertEqual(sorted(set(re.findall(r'"(/api/[a-z./-]+[a-z])"', text)) - known), [])
        # What the page itself asks for.
        page = (ROOT / "web" / "app.js").read_text()
        asked = set(re.findall(r"['`](/api/[a-z./-]+[a-z])", page))
        self.assertGreater(len(asked), 15)
        self.assertEqual(sorted(asked - known), [])

    def test_settings_tables_and_checks(self):
        bk = load("dsp_backup_demo", T.BACKUP)
        cases = [(k, v) for k in [*bk.SETTINGS_DEFAULTS, "ups"] for v in (
            True, False, None, 0, 1, 4, 5, 12, 64, 65, 0.5, 721, 65535, 65536, 100001, -1, "", "auto", "game", " Auto ", "7", "007", "999", "1000",
            "latest", "0.9.27", "0.9", "a b", "a\tb", "x" * 1000, "x" * 1001, " ", "Author-Mod", "Author-Mod-1.2.3, Other-Mod\nAuthor-Mod-1.2.3",
            "no mod", ["A-B", "C-D"], ["A-B", 5], [], ["A-B"] * 31, {}, "-batchmode  -x",
            "cpus:0-3,16-19", "cpus:19,3,0-2,1", " CPUS: 8 , 1-2 ", "cpus:0", "cpus:0-9999", "cpus:", "cpus:3-1", "cpus:0-3,", "cpus:0,,1", "cpus:-1",
            "cpus:0 1", "cpus:0 1,5", "cpus:1 000", "cpus:0 - 3", "cpus:3, 1", "cpus:3,\t1", "cpus:x", "cpus:12345", "cpus:0-3;8", "cpu:0", "0-3", ["cpus:0-3"])]
        got = fake(checks=cases)
        table = got["settings"]
        self.assertEqual(table["DEFAULTS"], bk.SETTINGS_DEFAULTS)
        self.assertEqual(table["ENV"], bk.SETTINGS_ENV)
        self.assertEqual({k: tuple(v) for k, v in table["RANGE"].items()}, bk.SETTINGS_RANGE)
        self.assertEqual((table["RESTART"], table["MP_KEYS"]), (list(bk.SETTINGS_RESTART), list(bk.MP_KEYS)))
        for (key, value), mine in zip(cases, got["checks"], strict=True):
            self.assertEqual(mine, json.loads(json.dumps(bk.setting_check(key, value))), (key, value))


class Words(unittest.TestCase):
    # Where an answer has one of a few fixed words -> where bin/ writes them: the pattern of its line (the words are the
    # quoted ones in the group), or the words' own table.
    TABLES = {
        "reason": r'NAME = re\.compile\(r"\^\(.*?\)_\(([a-z|]+)\)',
        "player": r'\{"name": [^}]*"status": ("[a-z]+")',
        "import": r'\be\["status"\] = (.+)',
        "code": r'(?:"code":|warn\() ?("[a-z-]+")',
        "action": r'"action": ("[a-z]+")',
        "when": r'want_choice\(body, "when", (\([^)]*\))',
        "kind": r'self\.run_job\(("[a-z]+")',
    }
    PLACES = {
        "/api/backups.backups[].reason": "reason", "/api/state.players.list[].status": "player", "/api/import.sets[].status": "import",
        "/api/import.sets[].warnings[].code": "code", "/api/state.world.request.action": "action", "/api/state.world.request.when": "when",
        "/api/state.job.kind": "kind", "/api/settings.restart.when": "when",
    }

    def test_fixed_words(self):
        """A renamed word leaves keys and types as they are: every word the demo uses must be one bin/ writes."""
        source = T.WEB.read_text() + T.BACKUP.read_text()
        known = {}
        for name, line in self.TABLES.items():
            found = re.findall(line, source)
            known[name] = set(re.findall(r"[a-z-]+", " ".join(found))) if name == "reason" else set(re.findall(r'"([a-z-]+)"', " ".join(found)))
            self.assertTrue(known[name], f"{name}: bin/ has no such line anymore; see TABLES")
        post = lambda path, **body: {"method": "POST", "path": f"/api/{path}", "body": body}
        look = [{"path": p, "wait": 1} for p in Answers.LISTS]
        with tempfile.TemporaryDirectory() as d:
            alone, late, pair = (full_dsv(Path(d) / f"{n}.dsv") for n in ("alone", "late", "pair"))
            up = lambda n, src, at: {"method": "POST", "path": f"/api/upload?name={n}&mtime={at}", "file": str(src)}
            old = 1_700_000_000_000
            files = [up("alone.dsv", alone, old), up("late.dsv", late, old), up("late.server", late, old + 86_400_000), up("pair.dsv", pair, old),
                     up("pair.server", pair, old), up("pair.moddsv", pair, old), up("new.dsv", pair, 1_800_000_000_000)]
            newest = fake({"moment": "evening", "steps": [{"path": "/api/backups"}]})["runs"][0][0]["json"]["backups"][0]["name"]
            bk = f"ancient-halo/{newest}"
            steps = [*files, *look, post("backups/now"), *look, post("backups/verify", backup=bk), *look, post("import", name="alone", load="no"), *look,
                     post("backups/restore", backup=bk, mode="over"), *look, post("worlds/cancel"), post("settings", set={"workers": "3"}), post("restart", when="idle"), *look,
                     post("worlds/load", id="quarantine-zone", when="now", force=True), *look * 18]
            runs = [{"moment": "evening", "steps": steps}, {"moment": "empty", "steps": [post("backups/move"), *look, post("restart", when="now"), *look]},
                    {"moment": "trouble", "steps": look}]
            used = {}
            for run, answers in zip(runs, fake(*runs)["runs"], strict=True):
                for step, a in zip(run["steps"], answers, strict=True):
                    self.assertIn(a["status"], (200, 202), (step, a["json"]))
                    for at, word in values(a["json"], step["path"].split("?")[0]):
                        used.setdefault(at, set()).add(word)
        for at, name in self.PLACES.items():
            with self.subTest(at=at):
                self.assertTrue(used.get(at), "never in the demo's answers")
                self.assertEqual(used[at] - known[name], set(), f"bin/ writes {sorted(known[name])}")
        # The page's own names for them.
        page = (ROOT / "web" / "views.js").read_text()
        for name in ("REASON", "STATUS_TEXT"):
            keys = re.search(rf"(?s)const {name} = \{{(.*?)\}};", page).group(1)
            at = "/api/backups.backups[].reason" if name == "REASON" else "/api/import.sets[].status"
            self.assertEqual({w for w in used[at] if not re.search(rf"(?:^|[\s,'\"]){w}['\"]?:", keys)}, set(), f"{name} in web/views.js")


class CpuCores(unittest.TestCase):
    def test_log_lines(self):
        """What a start says about the CPU cores: the part of bin/server.sh itself, with the demo's CPUs, against the demo's log."""
        text = (ROOT / "bin" / "server.sh").read_text()
        part = text[text.index('workers="${DSP_CFG_WORKERS'):text.index("# From here on Steam may run")]
        post = lambda path, body: {"method": "POST", "path": f"/api/{path}", "body": body}
        for value in ("auto", "game", "0", "1", "6", "999", "cpus:0-3,12-15", "cpus:0", "cpus:1,13", "cpus:4-9,16", "cpus:8-11,20-23"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
                got = fake({"moment": "empty", "steps": [post("settings", {"set": {"workers": value}}), post("restart", {"when": "now"}), {"path": "/api/log", "wait": 20}]})["runs"][0]
                self.assertEqual([a["status"] for a in got], [200, 200, 200], got)
                lines = [x.split("] ", 1)[-1] for x in got[2]["json"]["server"]]
                mine = [x for x in lines if re.match(r"(?:WARNING: )?(?:CPU cores|Workers):", x)]
                cpus = fake({"moment": "empty", "steps": [{"path": "/api/settings"}]})["runs"][0][0]["json"]["cpus"]
                cg, online = Path(d) / "cg", Path(d) / "online"
                cg.mkdir()
                (cg / "cpuset.cpus.effective").write_text(",".join(str(n) for n in sorted(sum(cpus["cores"], []))) + "\n")
                (cg / "cpu.max").write_text("max 100000\n")
                online.write_text(f"0-{cpus['host'] - 1}\n")
                code = (f'source "{ROOT}/bin/lib.sh"; log() {{ echo "$*"; }}; die() {{ echo "DIED $*"; exit 1; }}; options_set_workers() {{ :; }}; '
                        f'taskset() {{ :; }}; docs=/nowhere; WORKERS_DEFAULT=auto\n{part}')
                real = subprocess.run(["bash", "-c", code], capture_output=True, text=True,
                                      env={**os.environ, "DSP_CFG_WORKERS": value, "DSP_CGROUP_ROOT": str(cg), "DSP_CPU_ONLINE": str(online), "DSP_CPU_SYS": d})
                want = real.stdout.splitlines()
                self.assertTrue(want and want[-1].startswith("Workers: "), (want, real.stderr))
                self.assertEqual(mine[-len(want):], want)
                self.assertEqual([x for x in mine if x.count("Workers:") > 1], [])

    def test_a_stopped_check(self):
        """Stop while a backup is checked: the demo says what bin/dsp-backup says."""
        listing = fake({"moment": "evening", "steps": [{"path": "/api/backups"}]})["runs"][0][0]["json"]["backups"][0]
        post = lambda path, **body: {"method": "POST", "path": f"/api/{path}", "body": body}
        got = fake({"moment": "evening", "steps": [post("backups/verify", backup=f"{listing['world']}/{listing['name']}"), post("job/cancel", id=1),
                                                   {"path": "/api/state", "wait": 2}]})["runs"][0]
        job = got[2]["json"]["job"]
        self.assertEqual((job["kind"], job["running"], job["result"]["ok"]), ("verify", False, False))
        self.assertIn(f'Fail("{job["result"]["error"]}", "{job["result"]["message"]}")', T.BACKUP.read_text())


class Download(unittest.TestCase):
    def test_text_of_the_download(self):
        """First start: "34% of 1.9 GB · 240 Mbps · about 40 s left", worded as game_speed and game_progress (bin/lib.sh) word it."""
        steps = [{"path": "/api/state", "wait": 0.5}] * 160
        texts = {a["json"]["status"]["detail"] for a in fake({"moment": "first-start", "steps": steps})["runs"][0] if a["json"]["status"]["state"] == "game-download"}
        # The first reading, one in the middle and one near the end of the real thing, 5 GB on disk from a download of 1.9 GB.
        code = (f'source "{ROOT}/bin/lib.sh"; game_totals() {{ echo "1900000000 5000000000"; }}; game_speed 0 0; '
                'for x in "0 0" "1500000 15000" "4700000 47000"; do set -- $x; game_speed "$1" "$2"; echo "$(game_progress "$1")$SPEED_TEXT"; done')
        real = subprocess.run(["bash", "-c", code], capture_output=True, text=True, check=True).stdout.splitlines()
        plain = lambda t: re.sub(r"\d+(\.\d+)?", "N", t)
        self.assertEqual({plain(t) for t in texts - {"Starting Steam"}}, {plain(t) for t in real}, (texts, real))


class Answers(T.RealBackend):
    """The real server and the fake one are brought to the same moments and asked the same things."""
    test_switch_request_players_cancel_rename_delete_settings = None  # RealBackend's own
    maxDiff = None
    env_extra = {**TEMPLATE, "DSP_UPLOAD_MARGIN": str(1 << 20)}

    def setUp(self):
        super().setUp()
        b, self.found = self.b, {}
        (b / "game" / "Updates").mkdir(parents=True)
        (b / "game" / "Updates" / "Versions.txt").write_text(f"{GAME},False,2026-12-07\n")
        (b / "mods").mkdir()
        (b / "mods" / "profile.lock").write_text(f"nebula-NebulaMultiplayerMod-{NEBULA}\n")
        (b / "mods" / "managed.txt").write_text("nebula-NebulaMultiplayerMod\n")
        self.cli("settings", "seed")
        self.cli("settings", "shell", "--started")
        self.cli("multiplayer", "apply")
        cfg = self.data / "game" / "BepInEx" / "config" / "nebula.cfg"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("[Nebula - Settings]\nAutoPauseEnabled = true\n")
        # A server.sh that takes the signals, and players: open connections to the game's port.
        ready, script = b / "ready", b / "server.sh"
        script.write_text(f"#!/bin/bash\ntrap : HUP\n: >{ready}\nwhile :; do sleep 0.1; done\n")
        script.chmod(0o755)
        self.server = subprocess.Popen([str(script)])
        self.addCleanup(lambda: (self.server.kill(), self.server.wait()))
        while not ready.exists():
            time.sleep(0.02)
        (b / "server.pid").write_text(f"{self.server.pid}\n")
        self.env.update(HOST_OS="Unraid", DSP_STOP_REQUEST=str(b / "save-stop"), DSP_START_REQUEST=str(b / "start"))
        self.lsock = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.lsock.close)
        self.conns = []
        self.addCleanup(self.leave)

    def cli(self, *args):
        """dsp-backup, as server.sh and the keeper run it. Its exit code."""
        return subprocess.run([sys.executable, "-I", str(T.BACKUP), *args], env=self.env, capture_output=True, text=True).returncode

    def say(self, state, detail="", since=0, **env):
        """status.json from login_status itself (bin/lib.sh)."""
        code = f'log() {{ :; }}; source "{ROOT}/bin/lib.sh"; LOGIN_STATUS_FILE="$1"; login_status "$2" "$3"'
        self.status.unlink(missing_ok=True)
        subprocess.run(["bash", "-c", code, "_", str(self.status), state, detail], check=True, capture_output=True,
                       env={**self.env, "DSP_WORLD": "main", **env})
        if since:
            self.status.write_text(json.dumps({**json.loads(self.status.read_text()), "step_since": int(time.time()) - since}))

    def play(self):
        """Two players on, one joining; two autosaves of this run."""
        port = self.lsock.getsockname()[1]
        for _ in range(3):
            self.conns.append(socket.create_connection(("127.0.0.1", port)))
            self.conns.append(self.lsock.accept()[0])
        p = "[Info   :NebulaMultiplayerMod] "
        self.glog.write_text(f"{p}Listening server on port {port}\n{p}Client connected ID: aa\n{p}Client2 - One joined\n"
                             f"{p}Client connected ID: bb\n{p}Client3 - Two joined\n")
        with open(self.glog, "a") as f:
            f.write(f"{p}Client connected ID: cc\n")
        now = time.time()
        for f in self.saves.glob("_lastexit_.*"):       # the save this run began with
            os.utime(f, (now - 5000, now - 5000))
        for name, tick, when in (("_autosave_1", 1_100_000, now - 900), ("_autosave_0", 1_100_000 + 300 * 60, now - 600)):
            full_dsv(self.saves / f"{name}.dsv", tick=tick)
            (self.saves / f"{name}.server").write_bytes(b"x")
            for ext in ("dsv", "server"):
                os.utime(self.saves / f"{name}.{ext}", (when, when))
        (self.data / ".backup-state.json").write_text(json.dumps({"last_at": now - 60, "last_timed_at": now - 60}))
        self.say("server-running", since=1200)

    def leave(self):
        while self.conns:
            self.conns.pop().close()

    LISTS = ("/api/state", "/api/worlds", "/api/backups", "/api/import", "/api/log", "/api/settings")

    def look(self):
        """Every GET, kept for the comparison."""
        self.post("/api/worlds/rename", {"id": "nope", "name": "x"})   # refused; the lists are then read anew
        for path in self.LISTS:
            st, _, out = self.req("GET", path)
            self.assertEqual(st, 200, path)
            self.found.setdefault(path, []).append(out)

    def job(self, begun):
        """BEGUN: the job as its 202 answer tells it, which is how the state shows it while it runs."""
        job = T.Actions.wait_job(self, begun["id"])
        state = self.req("GET", "/api/state")[2]
        self.found["/api/state"] += [state, {**state, "job": begun}]
        return job

    # -- the same requests to both

    def test_same_answers(self):
        """[path, body, what to do before it on the real side], in order. {b}: a backup of the running save."""
        self.play()
        full_dsv(self.b / "old.dsv", name="Sample", seed=5, version=(0, 10, 35, 29000))
        full_dsv(self.b / "good.dsv", name="Other", seed=6)
        (self.b / "good.server").write_bytes(b"x")
        # As on Unraid: /appdata on a pool, /backups on a share of the array (BackupsPlace in test_web.py has more of these).
        mounts = self.b / "mountinfo"
        mounts.write_text(f"700 600 0:40 /appdata/dsp-nebula {self.data} rw - btrfs /dev/nvme0n1p1 rw\n"
                          f"701 600 0:52 /backups/dsp-nebula {self.backups} rw - fuse.shfs shfs rw\n")
        self.start(DSP_LOG_FILE=self.b / "server.log", DSP_MOUNTINFO=mounts)
        self.look()
        with open(self.glog, "a") as f:                 # from now on dsp-web knows since when somebody plays
            f.write("[Info   :NebulaMultiplayerMod] Client4 - Three joined\n")
        fake_file = {}
        for name, src in (("Sample.dsv", "old.dsv"), ("Other.dsv", "good.dsv"), ("Other.server", "good.server")):
            st, body = T.Upload.up(self, name, (self.b / src).read_bytes(), mtime=1_700_000_000_000)
            self.assertEqual((st, body["ok"]), (200, True))
            fake_file[name] = (self.b / src, body)
        self.look()
        st, _, out = self.post("/api/backups/now")
        backup = self.job(out["job"])["result"]["backup"]
        self.look()
        # In the demo the running save is ancient-halo, here main; quarantine-zone stands in for a second one.
        other = "quarantine-zone"
        self.assertEqual(self.post("/api/worlds/new", {"id": other})[0], 200)
        full_dsv(self.worlds / "worlds" / other / f"{other}.dsv", name="Fog")
        self.assertEqual(self.post("/api/worlds/new", {"id": "silent-cartographer"})[0], 200)
        run, bk = "{run}", "{run}/{b}"
        steps = [
            ("worlds/new", {"id": "import"}), ("worlds/new", {"id": "Bad Id"}), ("worlds/new", {"id": "third", "name": "Third"}),
            ("worlds/new", {"id": "third"}), ("worlds/new", {}), ("worlds/new", {"id": "x", "name": "-x"}), ("worlds/new", {"id": "x", "path": "y"}),
            ("worlds/rename", {"id": "third", "name": "Dritte"}), ("worlds/rename", {"id": "nope", "name": "x"}), ("worlds/rename", {"id": "third", "name": " "}),
            ("worlds/delete", {"id": "third", "confirm": "x"}), ("worlds/delete", {"id": run, "confirm": run}), ("worlds/delete", {"id": "third", "confirm": "third"}),
            ("worlds/dismiss", {}), ("worlds/retry", {}), ("worlds/cancel", {}),
            ("worlds/load", {"id": run}), ("worlds/load", {"id": "nope"}), ("worlds/load", {"id": other, "when": "soon"}), ("worlds/load", {"id": other, "force": 1}),
            ("worlds/load", {"id": other, "when": "now"}), ("worlds/load", {"id": other}), ("worlds/delete", {"id": other, "confirm": other}), ("worlds/cancel", {}),
            ("backups/restore", {"backup": "x", "mode": "new"}), ("backups/restore", {"backup": bk, "mode": "aside"}), ("backups/verify", {"backup": "../x"}),
            ("backups/verify", {"backup": bk}), ("backups/restore", {"backup": bk, "mode": "new", "id": "a-copy"}), ("backups/restore", {"backup": bk, "mode": "new", "id": "a-copy"}),
            ("backups/restore", {"backup": bk, "mode": "over", "when": "now"}), ("backups/restore", {"backup": bk, "mode": "over"}), ("worlds/cancel", {}),
            ("backups/verify", {"backup": "{run}/2020-01-01_00-00-00_hourly_x"}), ("backups/now", {}), ("backups/move", {}),
            ("import", {"name": "nope"}), ("import", {"name": "Sample", "id": "import"}), ("import", {"name": "Other", "id": other}),
            ("import", {"name": "Sample", "id": "sampled", "load": "no"}), ("import", {"name": "Other", "load": "idle"}), ("worlds/cancel", {}),
            ("settings", {"set": {"backup_keep": 0}}), ("settings", {"set": {"nope": 1}}), ("settings", {"reset": ["nope"]}), ("settings", {"set": []}),
            ("settings", {"set": {"workers": "8", "backup_keep": 20, "mods": ["Author-Mod"], "stop_wait": 100}}), ("settings", {"reset": ["backup_keep"]}),
            ("settings", {"set": {"workers": "cpus:3-1"}}), ("settings", {"set": {"workers": "cpus:"}}), ("settings", {"set": {"workers": "cpus:13,0-1,12"}}),
            ("multiplayer", {"set": {}}), ("multiplayer", {"set": {"commands_on": True}}), ("multiplayer", {"set": {"join_password": " x"}}),
            ("multiplayer", {"set": {"invincible": "yes"}}), ("multiplayer", {"set": {"join_password": "example", "invincible": True}}),
            ("restart", {"when": "never"}), ("restart", {"when": "cancel"}), ("restart", {"when": "now"}), ("restart", {"when": "idle"}), ("restart", {"when": "cancel"}),
            ("stop", {"now": True}), ("start", {}), ("stop/dismiss", {}), ("stop/time-set", {}),
            ("job/dismiss", {"id": 999}), ("job/cancel", {"id": 999}), ("nothing", {}),
            ("login", {"pin": "x"}), ("pin", {}), ("pin", {"new": "12"}), ("pin", {"new": "13579"}),
        ]
        put = lambda body, **names: json.loads(re.sub(r"\{(run|b)\}", lambda m: names[m[1]], json.dumps(body)))
        self.stops()
        real = []
        for path, body in steps:
            st, h, out = self.post(f"/api/{path}", put(body, run="main", b=backup))
            if st == 202:
                out = [out, {k: v for k, v in self.job(out["job"]).items() if k != "id"}]
            if path == "pin" and st == 200:
                cookie = {"Cookie": h["set-cookie"].split(";")[0]}
            elif path in ("settings", "multiplayer", "restart", "worlds/load", "import") and st < 300:
                self.look()
            real.append((st, out))
        wrong = [self.post("/api/login", {"pin": "x"}), self.post("/api/worlds/new", {}), self.req("GET", "/api/log"), self.post("/api/pin", {"new": "99999"}, headers=cookie),
                 self.post("/api/logout"), self.post("/api/login", {"pin": "13579"}), self.req("GET", "/api/nothing")]

        # The demo: the first run tells the name of a backup, the second does the steps.
        listing = {"path": "/api/backups"}
        uploads = [{"method": "POST", "path": f"/api/upload?name={n}&mtime=1700000000000", "file": str(src)} for n, (src, _) in fake_file.items()]
        before = {"moment": "evening", "steps": [*uploads, listing]}
        run_id = "ancient-halo"
        got = fake(before)["runs"][0]
        name = next(b["name"] for b in got[-1]["json"]["backups"] if b["world"] == run_id)
        asked, where = [], []
        for path, body in steps:
            where.append(len(asked))
            asked.append({"method": "POST", "path": f"/api/{path}", "body": put(body, run=run_id, b=name)})
            asked.append({"path": "/api/state", "wait": 0 if path in ("worlds/load", "restart") else 7})
        rest = [{"method": "POST", "path": "/api/login", "body": {"pin": "x"}}, {"method": "POST", "path": "/api/logout", "body": {}},
                {"method": "POST", "path": "/api/worlds/new", "body": {}}, {"path": "/api/log"}, {"method": "POST", "path": "/api/login", "body": {"pin": "13579"}},
                {"method": "POST", "path": "/api/pin", "body": {"new": "99999"}}, {"path": "/api/nothing"}]
        mine = fake({"moment": "evening", "steps": [*uploads, *asked, *rest]})["runs"][0]
        for up, (_, body) in zip(mine, fake_file.values()):
            self.assertEqual(up, {"status": 200, "json": body})
        mine, tail = mine[len(uploads):-len(rest)], mine[-len(rest):]

        plain = lambda out: re.sub(r"\b(main|ancient-halo)\b", "RUN", json.dumps(out)).replace(backup, "BACKUP").replace(name, "BACKUP") \
            .replace(str(self.backups), "/backups").replace("no backup named \\\"", "no backup named '")
        players = re.compile(r"\b\d player|\"players\": \d")
        for i, (path, body) in enumerate(steps):
            st, want = real[i]
            answer, state = mine[where[i]], mine[where[i] + 1]["json"]
            out = answer["json"]
            with self.subTest(path=path, body=body):
                self.assertEqual(answer["status"], st, (out, want))
                if st == 202:
                    self.assertFalse(state["job"]["running"], state["job"])
                    want, done, out = want[0], want[1], out
                    ended = {k: v for k, v in state["job"].items() if k != "id"}
                    self.assertEqual((ended["exit"], ended["result"]["ok"], ended["result"].get("error")), (done["exit"], done["result"]["ok"], done["result"].get("error")))
                    self.assertEqual(Shape(ended).differs(Shape(done), "job"), [])
                    if not ended["result"]["ok"]:
                        self.assertEqual(players.sub("N player", plain(ended["result"]["message"])), players.sub("N player", plain(done["result"]["message"])))
                elif st != 200:
                    self.assertEqual(players.sub("N player", plain(out)), players.sub("N player", plain(want)))
                    continue
                self.assertEqual(Shape(out).differs(Shape(want), path), [])
        # The PIN: wrong, needed, needed for the log, changed without the old one, no such page.
        self.assertEqual([(w[0], w[2]) for w in (wrong[0], wrong[1], wrong[2], wrong[5], wrong[3], wrong[6])],
                         [(t["status"], t["json"]) for t in (tail[0], tail[2], tail[3], tail[4], tail[5], tail[6])])
        self.compare_stops()
        self.compare_lists(uploads)

    # Save and stop, and what is refused around it: [what the server does, path, body]. {other}: a save that does not run.
    STOPS = [("server-running", "stop", {}), ("server-running", "stop", {}), ("stopping", "stop", {}), ("stopping", "start", {}),
             ("stopping", "worlds/load", {"id": "{other}"}), ("stopping", "restart", {"when": "now"}), ("stopping", "import", {"name": "x", "load": "now"}),
             ("stopped", "stop", {}), ("stopped", "restart", {"when": "idle"}), ("stopped", "restart", {"when": "cancel"}),
             ("stopped", "worlds/load", {"id": "{run}"}), ("stopped", "worlds/load", {"id": "{other}"}), ("stopped", "worlds/cancel", {}),
             ("stopped", "start", {}), ("server-starting", "start", {}), ("server-starting", "stop", {}), ("server-loading", "stop", {}),
             ("needs-attention", "stop", {})]

    def stops(self):
        """The real answers around Save and stop, and its states, from the real dsp-stop; server.sh's part is played here."""
        self.stop_answers = []
        asked, start = Path(self.env["DSP_STOP_REQUEST"]), Path(self.env["DSP_START_REQUEST"])
        tool = lambda *a: subprocess.run([sys.executable, "-I", str(T.STOP), *a], env=self.env, check=True, capture_output=True)
        last = lambda **more: (self.data / ".last-stop.json").write_text(json.dumps(
            {"v": 1, "by": "webui", "docker": False, "requested": time.time() - 8, "started": time.time() - 900, "wait": 90, **more}))
        before = ""
        for state, path, body in self.STOPS:
            if state != before:
                self.look()                        # asked for: server.sh has not begun yet
                asked.unlink(missing_ok=True)
                start.unlink(missing_ok=True)
                self.say(state, {"stopping": "Saving before the stop", "stopped": "Saved and stopped"}.get(state, ""))
                if state == "stopped":
                    last(stage="saved", saved=time.time() - 2, size=6000)
                self.look()
                before = state
            st, _, out = self.post(f"/api/{path}", json.loads(json.dumps(body).replace("{run}", "main").replace("{other}", "quarantine-zone")))
            self.stop_answers.append((st, out))
        # A stop that was cut off, and the start after it.
        last(stage="saving", by="container", docker=True, wait=None)
        tool("judge")
        tool("loaded", "_autosave_0")
        self.say("server-running", since=1200)
        self.look()
        self.assertTrue(self.found["/api/state"][-1]["stop"]["note"]["loaded"])
        tool("dismiss")

    def compare_stops(self):
        steps = []
        for i, (state, path, body) in enumerate(self.STOPS[:-1]):
            wait = 3 if i and state != self.STOPS[i - 1][0] else 0
            if state == "stopped" and wait:
                wait = 12
            steps.append({"method": "POST", "path": f"/api/{path}", "body": json.loads(json.dumps(body).replace("{run}", "ancient-halo").replace("{other}", "quarantine-zone")),
                          "wait": 0.2 if state == "server-starting" and wait else 8 if state == "server-loading" else wait})
        looks = [x for s in steps for x in (s, {"path": "/api/state"})]
        got = fake({"moment": "evening", "steps": looks}, {"moment": "trouble", "steps": [{"method": "POST", "path": "/api/stop", "body": {}}]})["runs"]
        mine, states = [*got[0][::2], *got[1]], [a["json"]["status"]["state"] for a in got[0][1::2]]
        plain = lambda out: json.dumps(out).replace("ancient-halo", "main")
        for (state, path, body), (st, want), answer, after in zip(self.STOPS, self.stop_answers, mine, [*states, "needs-attention"], strict=True):
            with self.subTest(state=state, path=path, body=body):
                self.assertEqual("server-starting" if (state, path) == ("stopped", "start") else state, after)
                self.assertEqual(answer["status"], st, (answer["json"], want))
                if st == 200 and path not in ("stop", "start"):
                    self.assertEqual(Shape(answer["json"]).differs(Shape(want), path), [])
                else:
                    self.assertEqual(plain(answer["json"]), plain(want))

    def compare_lists(self, uploads):
        """The GET answers: the real ones collected above (and in test_switches), the demo's of every moment over some minutes."""
        for path, values in self.found.items():
            values[:] = [v for v in values if v.get("ok") is not False]
        # More real states: a start, a switch that works, one that does not, and one that needs somebody.
        w = SwitchStates.collect(self)
        steps = [{"path": p, "wait": 3} for _ in range(12) for p in self.LISTS]
        load_now = {"method": "POST", "path": "/api/worlds/load", "body": {"id": "quarantine-zone", "when": "now", "force": True}}
        idle = {"method": "POST", "path": "/api/worlds/load", "body": {"id": "silent-cartographer"}}
        change = {"method": "POST", "path": "/api/settings", "body": {"set": {"mods": ["Author-Mod"], "stop_wait": 100, "workers": "8"}}}
        runs = [{"moment": m, "steps": steps} for m in ("evening", "first-start", "empty", "cut-off", "trouble")]
        press = lambda path: {"method": "POST", "path": f"/api/{path}", "body": {}}
        runs += [{"moment": "evening", "steps": [press("stop"), *steps[:30], press("start"), *steps[:30]]},
                 {"moment": "evening", "steps": [change, idle, *steps[:6], load_now, *steps]},
                 {"moment": "trouble", "steps": [{**load_now, "body": {"id": "ancient-halo"}}, *steps[:30], load_now, *steps]}]
        # Every second of a switch that goes back, and of a roll back.
        watch = [{"path": "/api/state", "wait": 1}] * 40
        listing = {"moment": "trouble", "steps": [{"path": "/api/backups"}]}
        name = next(b["name"] for b in fake(listing)["runs"][0][0]["json"]["backups"] if b["world"] == "ancient-halo")
        roll = {"method": "POST", "path": "/api/backups/restore", "body": {"backup": f"ancient-halo/{name}", "mode": "over", "when": "now", "force": True}}
        take = {"method": "POST", "path": "/api/import", "body": {"name": "Sample", "load": "idle"}}
        runs += [{"moment": "trouble", "steps": [{**load_now, "body": {"id": "ancient-halo"}}, *watch, load_now, *watch, *watch, roll, *watch]},
                 {"moment": "evening", "steps": [*uploads, take, *watch[:10]]}]
        found = {p: Shape() for p in self.LISTS}
        for run, answers in zip(runs, fake(*runs)["runs"], strict=True):
            for step, a in zip(run["steps"], answers, strict=True):
                if step["path"] in found and step.get("method") != "POST":
                    self.assertEqual(a["status"], 200)
                    found[step["path"]].add(a["json"])
        self.assertTrue(w)
        optional = {
            "/api/state.job.result",              # its keys go by the kind of job: compared action by action above
            "/api/state.job.progress",            # a move of old backups; tests/test-demo.mjs looks at it
            "/api/state.disk.backups.old",        # the same: here there are none
            "/api/state.status.step_since",
            "/api/import.sets[].mod_files",       # no mod files among the uploads
        }
        for path in self.LISTS:
            with self.subTest(path=path):
                self.assertEqual(found[path].differs(Shape(*self.found[path]), path, optional), [])


class SwitchStates:
    """The states around a switch, made with dsp-backup as server.sh runs it."""

    @staticmethod
    def collect(t):
        t.leave()
        (t.data / "settings.json").unlink()   # no PIN anymore
        t.cli("settings", "seed")
        t.say("server-loading", "Loading the save main (6 kB)")
        t.look()
        t.cli("world", "load", "quarantine-zone", "--now")
        t.look()
        # A switch under way: its journal, as `world apply` writes it first.
        code = ("import importlib.machinery as m, importlib.util as u, sys; l = m.SourceFileLoader('bk', sys.argv[1]); bk = u.module_from_spec(u.spec_from_loader('bk', l)); "
                "l.exec_module(bk); w = bk.Worlds(bk.Config()); w.layout(); w.lock(); w.switch_begin(w.request())")
        subprocess.run([sys.executable, "-I", "-c", code, str(T.BACKUP)], env=t.env, check=True, capture_output=True)
        t.say("switching", "Switching saves to quarantine-zone", DSP_SWITCHING="quarantine-zone")
        t.look()
        assert t.found["/api/state"][-1]["world"]["request"]["journal"]
        t.cli("world", "apply")
        t.look()
        # It does not load: back to the one before, which does not load either.
        t.glog.write_text("")
        assert t.cli("world", "failed", "the game ended before it had loaded (exit 1)") == 0
        t.look()
        t.cli("world", "apply")
        t.look()
        assert t.cli("world", "failed", "the game ended before it had loaded (exit 1)") == 3
        t.say("needs-attention", "The save main did not load (exit 1). Pick another save.", DSP_NEEDS_ATTENTION="x")
        t.look()
        st, _, out = t.post("/api/worlds/retry")
        assert (st, out["ok"]) == (200, True), out
        # Nobody online, and no backup yet.
        (t.data / ".backup-state.json").unlink()
        t.say("server-running", since=9000)
        for _ in range(200):                  # dsp-web reads the game's log again after some seconds (PlayerLog.MIN_GAP)
            if "list" not in t.req("GET", "/api/state")[2]["players"]:
                break
            time.sleep(0.1)
        t.look()
        return True


class OldBackups(T.MoveBackups):
    """Move old backups: the offer, how far the move is and how it ended."""
    test_offer_move_and_result = test_progress_stop_and_the_end_of_dsp_web = None  # test_web.py's own

    def test_same_shape(self):
        for h in range(3):
            self.old_backup(h, 40 << 20)
        self.init()
        self.start()
        states = [self.req("GET", "/api/state")[2]]
        jid = self.post("/api/backups/move")[2]["job"]["id"]
        for _ in range(2000):
            states.append(self.req("GET", "/api/state")[2])
            if not states[-1]["job"]["running"]:
                break
            time.sleep(0.02)
        self.assertEqual(states[-1]["job"]["id"], jid)
        progress = [s["job"]["progress"] for s in states if s["job"] and "progress" in s["job"]]
        self.assertTrue(progress)
        ask = {"path": "/api/state"}
        mine = [a["json"] for a in fake({"moment": "empty", "steps": [ask, {"method": "POST", "path": "/api/backups/move", "body": {}}, {**ask, "wait": 3},
                                                                      {**ask, "wait": 9}]})["runs"][0]]
        self.assertEqual(Shape(mine[2]["job"]["progress"]).differs(Shape(*progress), "progress"), [])
        self.assertEqual(Shape(mine[3]["job"]["result"]).differs(Shape(states[-1]["job"]["result"]), "result"), [])
        old = states[0]["disk"]["backups"]["old"]
        self.assertEqual(Shape({**mine[0]["disk"]["backups"]["old"], "place": None}).differs(Shape({**old, "place": None}), "old"), [])


class Site(unittest.TestCase):
    """The built site: only its own files, by relative paths."""
    LINKS = {"https://github.com/matthewariel/dsp-nebula-server", "https://github.com/matthewariel/dsp-nebula-server/releases",
             "https://github.com/matthewariel/dsp-nebula-server#readme", "https://thunderstore.io/c/dyson-sphere-program/",
             # Feedback (views.js, feedbackView)
             "https://github.com/matthewariel/dsp-nebula-server/issues/new",
             "https://forums.unraid.net/topic/201684-support-dsp-nebula-server-dyson-sphere-program-dedicated-multiplayer-server/"}
    URL = "https://example.test/some/folder/demo/"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name) / "site"     # what GitHub Pages publishes
        self.out = self.top / "demo"

    def build(self, out=None, **env):
        return subprocess.run([str(ROOT / "scripts" / "build-demo.sh"), str(out or self.top)], capture_output=True, text=True, env={**os.environ, **env})

    def test_site(self):
        p = self.build(DEMO_URL=self.URL, DEMO_VERSION="9.9.9")
        self.assertEqual(p.returncode, 0, p.stderr)
        for f in ("app.js", "views.js", "tracker.js", *(f"fonts/{x.name}" for x in (ROOT / "web" / "fonts").iterdir())):
            self.assertEqual((self.out / f).read_bytes(), (ROOT / "web" / f).read_bytes(), f"{f} is the real page's")
        page = (self.out / "index.html").read_text()
        # index.html is the real one with the demo's parts put in, and another title.
        rest = page
        for part in ("bar.html", "foot.html"):
            text = (ROOT / "demo" / part).read_text()
            self.assertIn(text, rest)
            rest = rest.replace(text, "")
        head = rest[rest.index("<!-- The demo site"):rest.index('<link id="tab-icon" rel="icon"')]
        rest = rest.replace(head, "<title>DSP Nebula server</title>\n").replace('<script type="module" src="parts/page.js"></script>\n', "")
        self.assertEqual(rest, (ROOT / "web" / "index.html").read_text())
        self.assertLess(page.index('src="parts/page.js"'), page.index('src="app.js"'))

        found = set()
        for f in self.out.rglob("*"):
            if f.suffix not in (".html", ".js", ".css"):
                continue
            text = f.read_text()
            for a in re.findall(r"(?:https?:)?//[A-Za-z0-9.-]+\.[a-z]{2,}[^\s\"'`<>)]*", re.sub(r"(?m)^\s*//.*|(?<=[;,{)\s])// .*", "", text)):
                found.add(a.rstrip(".,"))
            # Paths that start at the root of the domain: only the API's, which page.js answers.
            if f.suffix == ".js":
                for a in re.findall(r"""(?:\bfrom|\bimport\(?|\bsrc[:=]|\bhref[:=]|new URL\(|fetch\()\s*['"`](/[^'"`]*)""", text):
                    self.assertTrue(a.startswith("/api/"), f"{f.name}: {a}")
            else:
                self.assertEqual(re.findall(r"""(?:src|href)\s*=\s*["']?/[^"'\s>]*|url\(\s*["']?/[^)]*""", text), [], f.name)
        mine = {self.URL, f"{self.URL}parts/preview.png"}
        self.assertTrue(mine <= found, found)
        # The rest: text on the page (an address to type) and names of XML, never loaded.
        texts = {a for a in found if re.match(r"http://(192\.168\.1\.10:8479|www\.w3\.org/2000/svg)", a)}
        self.assertEqual(found - mine - texts - self.LINKS, set())
        # Every file index.html and the scripts load is there.
        for a in re.findall(r'(?:src|href)="([^":#?]+)"', page) + [f"parts/{x}" for f in (self.out / "parts").glob("*.js") for x in re.findall(r"from '\./([^']+)'", f.read_text())]:
            self.assertTrue((self.out / a).is_file(), a)
        csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
        rules = dict(x.strip().split(" ", 1) for x in csp.split(";"))
        self.assertEqual((rules["default-src"], rules["connect-src"], rules["script-src"]), ("'none'", "'none'", "'self'"))
        self.assertLess(page.index("Content-Security-Policy"), page.index("<style>"))
        self.assertIn(f'<meta name="demo-versions" content="9.9.9 {GAME} {NEBULA}">', page)
        png = (self.out / "parts" / "preview.png").read_bytes()
        self.assertEqual((png[:8], int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")), (b"\x89PNG\r\n\x1a\n", 1200, 630))
        # Without DEMO_URL the link's picture has the public address.
        self.assertEqual(self.build().returncode, 0)
        self.assertIn('property="og:image" content="https://matthewariel.github.io/dsp-nebula-server/demo/parts/preview.png"', (self.out / "index.html").read_text())
        # Again into the same folder; never over somebody's files.
        self.assertEqual(self.build().returncode, 0)
        (Path(self.tmp.name) / "mine").mkdir()
        (Path(self.tmp.name) / "mine" / "x").write_text("x")
        self.assertEqual(self.build(Path(self.tmp.name) / "mine").returncode, 1)

    def test_the_folder_above(self):
        """OUTDIR/index.html only sends people on to demo/: without a script, by a relative address, and not in a circle."""
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(sorted(x.name for x in self.top.iterdir()), ["demo", "index.html"])
        page = (self.top / "index.html").read_text()
        self.assertEqual(re.findall(r'http-equiv="refresh" content="([^"]+)"', page), ["0; url=demo/"])
        self.assertEqual(re.findall(r'href="([^"]+)"', page), ["demo/"])     # for a browser that does not follow it
        self.assertNotIn("<script", page)
        self.assertIn('<meta name="robots" content="noindex">', page)
        self.assertRegex(page, r"<title>[^<]*demo[^<]*</title>")
        demo = (self.out / "index.html").read_text()
        self.assertNotIn('http-equiv="refresh"', demo)
        self.assertNotIn("noindex", demo)

    def test_places_of_the_page(self):
        """page.js finds the page's elements by demo/places.js only, and a renamed one stops the build."""
        script = (ROOT / "demo" / "page.js").read_text()
        asked = re.findall(r"(?:getElementById|querySelector(?:All)?|closest)\(([^)]*)\)", script)
        self.assertEqual([a for a in asked if not re.match(r"'#?demo-|PLACES[.\[]|'meta\[name=\"demo-|'input\[type=password\]'|'summary'", a)], [])
        copy = Path(self.tmp.name) / "copy"
        for name in ("web", "demo", "scripts"):
            shutil.copytree(ROOT / name, copy / name)
        for name in ("Dockerfile", "notices.json"):
            shutil.copy(ROOT / name, copy)
        build = lambda: subprocess.run([str(copy / "scripts" / "build-demo.sh"), str(self.top)], capture_output=True, text=True)
        self.assertEqual(build().returncode, 0)
        for old, new, gone in (("screen", "steam-screen", "#screen"), ("upload-input", "upload-pick-input", "#upload-input"), ("pin-fields", "pins", ".pin-fields"),
                               ("steps", "how-to", ".steps"), ("drop", "dropzone", ".drop")):
            with self.subTest(gone=gone):
                for f in ("index.html", "app.js"):
                    text = (ROOT / "web" / f).read_text()
                    (copy / "web" / f).write_text(re.sub(rf"(?<![\w-]){old}(?![\w-])", new, text))
                p = build()
                self.assertEqual(p.returncode, 1)
                self.assertIn(gone, p.stderr)

    def test_nothing_of_it_in_the_image(self):
        self.assertNotRegex((ROOT / "Dockerfile").read_text(), r"(?m)^(COPY|ADD).*\bdemo\b")
        self.assertNotIn("!demo", (ROOT / ".dockerignore").read_text())
        self.assertTrue((ROOT / ".dockerignore").read_text().split("#")[1].splitlines()[1] == "*")

    def test_no_place_for_a_steam_sign_in(self):
        """The demo adds no field of any kind, and never says there is a Steam window to connect to."""
        for f in (ROOT / "demo").iterdir():
            if f.suffix in (".js", ".html"):
                self.assertNotRegex(f.read_text(), r"<input|<iframe|<form|createElement\('input|el\('input|vnc: true", f.name)


for name in ("RealBackend", "MoveBackups"):   # imported classes with their own tests: run in tests/test_web.py
    globals().pop(name, None)

if __name__ == "__main__":
    unittest.main()
