#!/usr/bin/env python3
"""Tries to make bin/dsp-backup lose a backup or a save: many random scenarios at once, each in a folder of its own,
with the real program in real processes and small made-up saves. No game, no container, no real backups.

  python3 tests/torture_backup.py                       one minute, new numbers every time
  python3 tests/torture_backup.py --count 5000 --jobs 8 that many scenarios
  python3 tests/torture_backup.py --seed 12345 --count 1  scenario 12345 again (a failure prints this line)
  --dsp-backup PATH   another dsp-backup (default: bin/dsp-backup of this checkout)
  --seconds S         start no new scenario after S seconds (with --count: whichever comes first)
  --only A,B          only these actions (--list names them), for one part of the program
  --dir DIR           where the folder of the scenarios goes (default: TMPDIR), and all else it writes; use a real disk
  --plain             without compression and small disks, as on a machine that has neither (GitHub's): a number from
                      such a machine is another scenario without it
  --reached           at the end, how often each command was killed, held and so on, and in which function

A scenario is a number: it decides the saves, the settings, 4 to 12 actions, and what goes wrong with each. What goes
wrong is set by the program's own steps, not by a clock, so a number replays: a small hook (HOOK) runs dsp-backup as
it is and counts its steps (every file it opens, renames, links or deletes in the scenario's folder). At step N it is
killed (as a container that dies; also in the middle of a write), asked to stop, finds the disk full from there on, or
is held while something else happens (the game saves, another backup, a second move) and then goes on. Only the action
keeper goes by the clock, and what runs next to a held command.

After every command, and again after the next start, the checks (class Scenario, "The checks"):
  - every backup under a final name is whole and holds one save the scenario made, never a mix of two
  - no backup is gone, except by "Backups to keep", counted per save, and only after a newer backup was written, or when
    there was no room for one
  - no file of a save is gone, and after the next start every save is whole, with the files that belong to it
  - every save that is not running, and the save the server would load, is the newest one it should be
  - a restored save equals its backup byte for byte; a damaged backup is refused and changes nothing
  - the next backup works
A failure keeps its folder: steps.txt says what was done, the rest is as the failure left it.

This file needs nothing else of the repository, only Python and a dsp-backup: inside the image, from a folder that is
mounted there, as root or as another user that may write to it:
  python3 torture_backup.py --dir FOLDER --dsp-backup /usr/local/bin/dsp-backup --seconds 600

tests/torture_prove.py checks this runner: it takes safety steps out of dsp-backup and each has to be caught."""
import argparse
import atexit
import concurrent.futures
import hashlib
import itertools
import json
import marshal
import os
import random
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

try:
    from compression import zstd
except ImportError:  # Python before 3.14: dsp-backup writes plain folders only, and so do the scenarios
    zstd = None

ACTIONS = ("play", "backup", "keep", "restart", "switch", "import", "copy", "over", "restore", "delete", "damage",
           "keeper", "small", "move", "oldest", "clock", "exitkill", "mixed", "halfprune", "badlist",
           "tight")
WEIGHT = {"play": 3, "backup": 6, "restart": 2, "switch": 3, "over": 4, "restore": 2, "copy": 2, "move": 3, "import": 2}
NEEDS = {"switch": "load", "import": "import", "copy": "restore", "over": "restore", "delete": "delete",
         "move": "move-backups"}

NAME = re.compile(r"^(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)_(start|hourly|activity|update|restore|manual)_(.+?)(\.tar\.zst)?$")
SAVE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
RECORDS = ("world.json", "RUNNING.txt", "README.txt")
# On a FUSE file system, such as an Unraid user share, a file that is deleted or replaced while somebody has it open stays in its
# folder under a name like this until it is closed (libfuse, hard_remove off). It is gone already for everybody who asks for it.
HIDDEN = ".fuse_hidden"
ACTIVITY_KEEP = 3
COMMAND_S = 90  # no command on these small saves takes that long: it hangs
MAX_FAILURES = 3

# Runs dsp-backup unchanged (argv: its code, compiled once for all scenarios, its path, its arguments), with an audit
# hook: Python calls it before every file operation. TORTURE_HOOK: "kind N folder" (see the top), or empty for no
# hook; N is a step, or cN: the Nth step that changes something (not a read), or NAME:N (NAME:cN): only the steps inside
# the function NAME are counted. kind count writes the number of both to N.
# When it strikes, it writes to folder/struck in which function that was; without that file nothing was done to the
# command. tear: from there on the kernel kills it when a file it writes passes a few kB, so that file is half written.
# TORTURE_CLOCK: seconds the clock is wrong by.
HOOK = r"""
import marshal, os, sys, signal
kind, at, root = (os.environ.pop("TORTURE_HOOK") or "  ").split(" ", 2)
with open(sys.argv[1], "rb") as f:
    code = marshal.load(f)
sys.argv = sys.argv[2:]
wrong = int(os.environ.pop("TORTURE_CLOCK", 0))
if wrong:
    import time
    real, local = time.time, time.localtime
    time.time = lambda: real() + wrong
    time.localtime = lambda t=None: local(time.time() if t is None else t)
WATCH = ("open", "os.rename", "os.remove", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate", "os.utime")
MAKES = ("os.mkdir", "os.link", "os.symlink")
CREATE, WRITE = os.O_CREAT, os.O_WRONLY | os.O_RDWR | os.O_CREAT
n, m, k, full = 0, 0, 0, False
name, _, num = at.rpartition(":") if kind not in ("", "count") else ("", "", "0")
only_changes, num = num.startswith("c"), int(num.lstrip("c"))
def changes(event, args, p):
    if event == "open":
        return isinstance(args[2], int) and args[2] & WRITE and not p.endswith(".lock")
    return event != "os.mkdir" or not os.path.isdir(p)
def functions():
    f, where = sys._getframe(2), []
    while f:
        if f.f_code.co_filename == sys.argv[0]:
            where.insert(0, f.f_code.co_name)
        f = f.f_back
    return where
def hook(event, args):
    global n, m, k, full
    if event not in WATCH:
        return
    p = args[0]
    if isinstance(p, int):
        return
    p = os.fsdecode(p)
    if p.startswith("/") and not p.startswith(root) or p.endswith("server.log"):
        return
    n += 1
    change = changes(event, args, p)
    m += bool(change)
    if full:
        if event in MAKES or event == "open" and isinstance(args[2], int) and args[2] & CREATE:
            raise OSError(28, "No space left on device", p)
        return
    if kind == "count" or only_changes and not change or name and name not in functions():
        return
    k += 1
    if k != num:
        return
    with open(root + "/struck", "w") as f:
        f.write(" > ".join(x for x in functions() if x not in ("<module>", "main", "world_main", "<genexpr>", "<lambda>")))
    if kind == "tear":
        import ctypes, resource
        ctypes.CDLL(None).prctl(4, 0)  # no core dump
        signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
        resource.setrlimit(resource.RLIMIT_FSIZE, (m * 997 % 9973, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
        return
    if kind == "full":
        import resource
        full = True
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
        return hook(event, args)
    os.kill(os.getpid(), {"kill": signal.SIGKILL, "term": signal.SIGTERM, "stop": signal.SIGSTOP}[kind])
if kind == "count":
    import atexit
    fd = os.open(at, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    atexit.register(lambda: os.write(fd, (f"{n} {m} " + " ".join(sys.argv[1:3]) + "\n").encode()))
if kind:
    sys.addaudithook(hook)
exec(code, {"__name__": "__main__", "__file__": sys.argv[0], "__builtins__": __builtins__})
"""

# Runs a command on a backups folder that is a disk of its own, or a second way to the same folder. As root of a new
# user namespace (unshare), so it needs no rights and is gone with the process. argv: kind, number, folder, mount
# point, command. size: a disk of N MB; files: a disk with room for N more files (a really full disk: ENOSPC from the
# kernel); free: a disk with N bytes of free room; all hold a copy of the folder, written back at the end. bind, overlay: the folder itself again (overlay:
# with another device number, as an Unraid share next to its pool).
DISK = r"""
import os, shutil, subprocess, sys
kind, n, folder, at, cmd = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5:]
def mount(*a):
    if subprocess.run(["mount", *a]).returncode:
        sys.exit(77)
if kind in ("size", "files", "free"):
    have = 1 + sum(len(d) + len(f) for _, d, f in os.walk(folder))
    mount("-t", "tmpfs", "-o", f"size={n}m" if kind == "size" else "size=9g" if kind == "free" else
          f"size=20g,nr_inodes={have + n}", "tmpfs", at)
    subprocess.run(["cp", "-a", folder + "/.", at], check=True)
    if kind == "free":
        st = os.statvfs(at)
        mount("--options-mode", "ignore", "-o", f"remount,size={(st.f_blocks - st.f_bfree) * st.f_frsize + n}", at)
    code = subprocess.run(cmd).returncode
    for e in os.scandir(folder):
        shutil.rmtree(e.path) if e.is_dir(follow_symlinks=False) else os.unlink(e.path)
    subprocess.run(["cp", "-a", at + "/.", folder], check=True)
elif kind == "bind":
    mount("--bind", folder, at)
    code = subprocess.run(cmd).returncode
else:
    low, work = at + ".low", at + ".work"
    os.mkdir(low); os.mkdir(work)
    mount("-t", "overlay", "-o", f"userxattr,lowerdir={low},upperdir={folder},workdir={work}", "overlay", at)
    code = subprocess.run(cmd).returncode
    subprocess.run(["umount", at])
    subprocess.run(["chmod", "-R", "u+rwx", work])
    shutil.rmtree(work); os.rmdir(low)
sys.exit(code if code >= 0 else 128 - code)
"""


class Lost(Exception):
    """A check that failed."""


class Result:
    def __init__(self, code, out, err, how):
        self.code, self.out, self.err, self.how = code, out, err, how
        self.clean = how is None  # nothing was done to it, or its end came first: it has to work
        self.at = ""       # where in dsp-backup it was held and so on
        self.other = None  # what ran while it was held
        self.during = False  # that one ended before this one went on
        try:
            self.json = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            self.json = {}
        if not isinstance(self.json, dict):
            self.json = {}


class Program:
    """The dsp-backup under test and what it can do."""

    def __init__(self, path, plain=False):
        self.path = str(Path(path).resolve())
        self.zstd = zstd is not None and not plain
        fd, self.code = tempfile.mkstemp(prefix="torture-code-")
        atexit.register(lambda: os.path.exists(self.code) and os.unlink(self.code))
        with os.fdopen(fd, "wb") as f:
            marshal.dump(compile(Path(path).read_bytes(), self.path, "exec"), f)
        with tempfile.TemporaryDirectory(prefix="torture-look-") as d:
            env = {"PATH": os.environ["PATH"], "DSP_DATA": f"{d}/data", "DSP_SAVES": f"{d}/Save", "DSP_WORLDS": f"{d}/w",
                   "DSP_BACKUPS": f"{d}/b", "DSP_BACKUP_AS_ROOT": "1"}

            def ask(*a):
                r = subprocess.run([sys.executable, "-I", self.path, *a], env=env, capture_output=True, text=True,
                                   timeout=60, stdin=subprocess.DEVNULL)
                return r.stdout + r.stderr
            top = ask()
            if "dsp-backup" not in top:
                raise SystemExit(f"{self.path} does not look like dsp-backup")
            usage = ask("world", "no-such-command") if "dsp-backup world" in top else ""
        self.saves = bool(usage)  # it knows several saves (1.1); 1.0 has only the Save folder
        self.commands = {c for c in ("load", "import", "restore", "delete", "move-backups")
                         if re.search(rf"^\s*(internal.*)?{c}\b", usage, re.M)}
        self.settings = "dsp-backup settings" in top
        self.manual = "`now manual" in top
        self.disk = not plain and shutil.which("unshare") is not None and subprocess.run(
            ["unshare", "-Urm", "mount", "-t", "tmpfs", "tmpfs", "/mnt"], capture_output=True).returncode == 0

    def missing(self, action):
        """Why ACTION cannot run with this program, or ""."""
        c = NEEDS.get(action)
        if c and c not in self.commands:
            return f"this dsp-backup has no `world {c}`"
        if action in ("small", "tight") and not self.disk:
            return "a small disk needs `unshare -Urm` and a mount in it, which is not allowed here"
        return ""


LIVE = set()  # process groups under way, ended when the runner is
LIVE_LOCK = threading.Lock()
ENDING = threading.Event()


class Ended(BaseException):
    """The runner was stopped (Ctrl+C)."""


def end_all():
    ENDING.set()
    with LIVE_LOCK:
        for pg in LIVE:
            try:
                os.killpg(pg, signal.SIGKILL)
            except OSError:
                pass


def ended(p, wait):
    """p.wait(WAIT) without its naps (up to 50 ms each)."""
    if p.poll() is not None:
        return
    fd = os.pidfd_open(p.pid)  # still our child, so the number cannot be another process by now
    try:
        if not select.select([fd], [], [], wait)[0]:
            raise subprocess.TimeoutExpired(p.args, wait)
    finally:
        os.close(fd)
    p.wait()


def group_ends(pg, wait):
    """Waits until no process of group PG is left (a worker lives on when its keeper is killed)."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < wait:
        try:
            os.waitpid(-pg, os.WNOHANG)  # as process 1 of a container: the worker is ours to clear away then
        except ChildProcessError:
            pass
        try:
            os.killpg(pg, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def sha(data):
    return hashlib.sha256(data).hexdigest()[:24]


def set_of(files):
    """The files of one save, comparable: {ending: sha}."""
    return frozenset(files.items())


def read_backup(path):
    """(the save in backup PATH as set_of, "") or (None, why it is not whole). Reads it without dsp-backup's code."""
    try:
        if path.is_dir():
            files = {p.name: p.read_bytes() for p in path.iterdir()}
        elif zstd is None:
            return None, "this Python cannot read .tar.zst"
        else:
            with zstd.open(path, "rb") as z, tarfile.open(fileobj=z, mode="r|") as tar:
                files = {m.name: tar.extractfile(m).read() for m in tar}
        meta = json.loads(files.pop("backup.json"))
        want = {n: (f["size"], f["sha256"]) for n, f in meta["files"].items()}
        got = {n: (len(d), hashlib.sha256(d).hexdigest()) for n, d in files.items()}
        if want != got:
            return None, "its files do not match its own list"
        return set_of({n[len(meta["stem"]):]: sha(d) for n, d in files.items()}), ""
    except KeyError as err:
        return None, f"{err} is missing"
    except Exception as err:  # noqa: BLE001 - a damaged archive fails in many ways
        return None, f"{type(err).__name__}: {err}"


def is_whole(head, size):
    return head[:6] == b"VFSAVE" and len(head) >= 14 and struct.unpack_from("<q", head, 6)[0] == size


class Backup:
    def __init__(self, folder, name, path, reason, when):
        self.folder, self.name, self.path, self.reason, self.when = folder, name, path, reason, when
        self.content = self.why = None
        self.mtime = path.stat().st_mtime_ns
        self.nth = 0  # the order they were written in: a name's time goes back with the clock

    @property
    def kind(self):
        return self.reason if self.reason in ("update", "activity") else "timed"


class Scenario:
    def __init__(self, program, number, base, only):
        self.p, self.number, self.only = program, number, only
        self.rng = random.Random(number)
        self.dir = Path(base) / f"scenario-{number}"
        self.done = Counter()
        self.log_lines = []
        self.minute, self.saved, self.last_ns, self.game_tick = 0, 0, 0, 60_000
        self.made = set()        # every save this scenario made (set_of): what a backup may hold
        self.current = {}        # save id -> what it has to be now (set_of); "" is the save when there are no ids
        self.maybe = {}          # save id -> what it may be too, after a command that was cut short
        self.active = ""
        self.legacy = ""         # the save the backups in the top folder belong to (from 1.0)
        self.bad = set()         # (folder, name) of backups the scenario damaged
        self.dropped = set()     # sha of the files the game itself wrote over or deleted (its autosaves rotate)
        self.forever = set()     # sha of the files nothing may ever delete: what the user brought in or named
        self.was = {}            # self.current before the last command
        self.closing = set()     # sha of the .dsv files the game wrote while closing: newer, but without the players
        self.imports = {}        # what lies in the import folder: name -> set_of
        self.seen = {}           # what was read already
        self.planted = set()     # (folder, name) of old backups whose name another one has in the new folder
        self.nth = {}            # (folder, name) of a backup -> the how many-th it is
        self.count = itertools.count(1)
        self.wrong = 0           # the clock is wrong by this many seconds (do_clock)

    # -- small things

    def note(self, text):
        self.log_lines.append(text)

    def lost(self, text):
        raise Lost(text)

    def tick(self):
        """Each action is a minute later than the one before (TZ), so backups get names of their own and no action
        has to wait for the clock. The zone only ever moves on; `clock` alone goes back."""
        self.minute += 1

    def tz(self, minute=None):
        m = 60 + (self.minute if minute is None else minute)
        return f"XXX{'-' if m >= 0 else ''}{abs(m) // 60:02d}:{abs(m) % 60:02d}"

    def setup(self):
        r = self.rng
        self.saves, self.data = self.dir / "data" / "Save", self.dir / "data"
        self.worlds, self.old = self.dir / "appdata" / "saves", self.dir / "appdata" / "backups"
        self.new, self.game_log = self.dir / "backups", self.dir / "game.log"
        for d in (self.saves, self.worlds / "import", self.old, self.new):
            d.mkdir(parents=True)
        self.game_log.write_text("")
        self.backups = self.old  # the default place; the action move points it at self.new
        self.keep = r.randint(1, 5)
        self.step = r.choice((0, 1, 2)) if self.p.zstd else 0
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "LANG": "C.UTF-8", "DSP_SAVES": str(self.saves),
                    "DSP_DATA": str(self.data), "DSP_WORLDS": str(self.worlds), "DSP_OLD_BACKUPS": str(self.old),
                    "DSP_GAME_DIR": str(self.dir / "game"), "DSP_MODS_DIR": str(self.dir / "mods"),
                    "DSP_SERVER_PIDFILE": str(self.dir / "server.pid"), "DSP_GAME_LOG": str(self.game_log),
                    "DSP_STATUS_FILE": str(self.dir / "status.json"), "DSP_LOG_FILE": str(self.dir / "server.log"),
                    "BACKUP_KEEP": str(self.keep), "BACKUP_COMPRESSION": str(self.step),
                    "BACKUP_THREADS": r.choice(("auto", "2")), "DSP_BACKUP_AS_ROOT": "1"}
        self.note(f"keeping {self.keep}, compression {self.step}")
        if r.random() < 0.4:  # 1.0 had one folder for everything: a save with a name of its own beside the newest
            files, s = self.files()
            self.put(self.saves, "my-factory", files)
            self.forever |= {h for _, h in s}
        self.play("autosave")
        for _ in range(r.randint(0, 3)):  # backups from 1.0, in the top folder
            self.tick()
            self.command("now", "start", writes=True)
            self.play("autosave")
        self.as_from_1_0()
        if self.p.saves:
            for _ in range(r.randint(0, 2)):
                self.pc_save(self.worlds / "import")
            self.start()
            self.legacy = self.active

    def as_from_1_0(self):
        """The backups in the top folder as 1.0 left them, hours ago: no small record next to an archive, no order."""
        have = sorted((p for p in self.old.iterdir() if NAME.match(p.name)), reverse=True)
        for p in self.old.glob(".*.meta.json"):
            p.unlink()
        for n, p in enumerate(have):
            t = time.time() - 3600 * (n + 1)
            if p.is_dir():
                meta = json.loads((p / "backup.json").read_text())
                meta.pop("order", None)
                meta["created"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
                (p / "backup.json").write_text(json.dumps(meta))
                for f in p.iterdir():
                    os.utime(f, (t, t))
            os.utime(p, (t, t))

    # -- the made-up game

    def content(self, whole=True, later=True):
        """A small save with the game's header, never the same twice; now and then one longer than a read of
        dsp-backup (4 MB). Its time in the game is 10 minutes after the last one's, or, without LATER, the same."""
        r = self.rng
        self.saved += 1
        text = lambda s: bytes([len(s)]) + s.encode()
        account = struct.pack("<iiQ", 0, 0, 7) + text("player")
        self.game_tick += 36_000 if later else 0  # never "of the same moment" (with_players), but for the one without
        tick = self.game_tick
        head = (b"\0\0" + struct.pack("<4iqqi", 0, 10, 35, 29659, tick, 638_000_000_000_000_000 + self.saved, 0)
                + account + struct.pack("<Qii", 0, 4, 0) + account + text(f"Cluster {self.number % 1000}-{self.saved}")
                + struct.pack("<iq4i", 10, 638_000_000_000_000_000, 0, 10, 35, 29659)
                + struct.pack("<iiiiifi", 0, 1000 + self.saved, 64, 0, 0, 1.0, 0) + b"\1\1\0")
        size = 9 << 20 if r.random() < 0.02 else r.randint(200, 60_000)
        block = r.randbytes(min(size, 40_000))
        body = b"".join(struct.pack("<q", i) + block for i in range(size // len(block) + 1))[:size]
        data = struct.pack("<i", 7) + head + body
        return b"VFSAVE" + struct.pack("<q", len(data) + 14 if whole else 0) + data

    def files(self, server=False):
        """The files of one save, as {ending: bytes}: the .dsv, nearly always (SERVER: always) .server, sometimes a
        mod's."""
        r, tag = self.rng, f"{self.number}-{self.saved + 1}-".encode()
        out = {".dsv": self.content()}
        if r.random() < 0.9 or server:
            out[".server"] = b"players " + tag + r.randbytes(r.randint(10, 3000))
        if r.random() < 0.3:
            out[".moddsv"] = b"mod " + tag + r.randbytes(r.randint(10, 3000))
        s = set_of({k: sha(v) for k, v in out.items()})
        self.made.add(s)
        return out, s

    def put(self, folder, stem, files, age=0):
        """Writes the files as the game does; each write is later than the last one, by the files' times too."""
        self.last_ns = max(time.time_ns(), self.last_ns + 1_000_000)
        for ext, data in files.items():
            p = folder / f"{stem}{ext}"
            with open(p, "r+b" if p.exists() else "wb") as f:  # in place, as the game and Nebula do
                f.truncate(0)
                f.write(data)
            t = self.last_ns - age * 10 ** 9
            os.utime(p, ns=(t, t))

    def drop(self, folder, stem):
        for p in folder.glob(f"{stem}.*"):
            p.unlink()

    def play(self, how=None):
        """The game saves the running save. HOW: autosave (written beside, then renamed), errored (written over in
        place), exit (at a stop), cut (an exit save cut short: the save before it stays the newest), closing (an exit
        save, then, after an error, one more without the players: the exit save stays the one to load)."""
        how = how or self.rng.choices(("autosave", "errored", "exit"), (6, 2, 1))[0]
        before = self.look_saves()[0]
        if how == "cut":
            if (self.saves / "_lastexit_.dsv").exists() or self.rng.random() < 0.5:
                self.put(self.saves, "_lastexit_", {".dsv": self.content(whole=False)})
            else:  # so early that only Nebula's file is there; the save before is some minutes old
                self.older()
                self.put(self.saves, "_lastexit_", {".server": b"players of no save " + self.rng.randbytes(100)})
        else:
            files, s = self.files(server=how == "closing")
            if how == "autosave":
                self.put(self.saves, "_autosave_tmp", files)
                for i in (2, 1, 0):
                    for p in list(self.saves.glob(f"_autosave_{i}.*")):
                        if i == 2:
                            p.unlink()
                        else:
                            p.rename(p.with_name(f"_autosave_{i + 1}{p.name[len('_autosave_0'):]}"))
                for p in list(self.saves.glob("_autosave_tmp.*")):
                    p.rename(p.with_name(f"_autosave_0{p.name[len('_autosave_tmp'):]}"))
            else:
                stem = "_autosave_errored" if how == "errored" else "_lastexit_"
                for p in self.saves.glob(f"{stem}.*"):
                    if p.name[len(stem):] not in files:
                        p.unlink()
                self.put(self.saves, stem, files)
            self.current[self.active] = s
        if how == "closing":
            data = self.content(later=False)
            self.closing.add(sha(data))
            if self.rng.random() < 0.5:  # else it keeps the .server of an older one, if there is any
                self.drop(self.saves, "_autosave_errored")
            self.put(self.saves, "_autosave_errored", {".dsv": data})
        self.dropped |= set(before) - set(self.look_saves()[0])
        self.note(f"  the game saves ({how})")

    def pc_save(self, folder):
        """A save copied in from a PC, two minutes ago. Its name without .dsv."""
        files, s = self.files()
        name = f"pc-{self.saved}"
        self.put(folder, name, files, age=120)
        self.imports[name] = s
        self.forever |= {h for _, h in s}
        return name

    # -- running dsp-backup

    def mishap(self, changes, steps=0, during=()):
        """What happens to the next command (None: nothing). A kill, a stop request and a full disk come at one of its
        first CHANGES changes: between two of them the files are the same. It is held (DURING: what runs then) at one of
        its first STEPS steps, reads too. The numbers are what the commands take on these small saves (--steps FILE
        writes them down); many take less, as they find less to do."""
        r = self.rng
        changes = r.choice((changes, changes // 3 + 1))
        kind = r.choices((None, "kill", "tear", "term", "full", "stop"), (45, 25, 8, 8, 10, 14 if during else 0))[0]
        if kind == "stop":
            return kind, r.randint(1, steps), r.choice(during)
        return kind and (kind, f"c{r.randint(1, changes)}", None)

    def held_late(self, steps, during):
        """Now and then: held at one of STEPS, where it has the lock of the saves, and the other one has to wait."""
        return ("stop", self.rng.choice(steps), during) if self.rng.random() < 0.3 else None

    def popen(self, args, how=None, env=None, prefix=()):
        e = dict(self.env, DSP_BACKUPS=str(self.backups), TZ=self.tz(), TORTURE_CLOCK=str(self.wrong), **(env or {}))
        if COUNT_TO and how is None:
            how = ("count", COUNT_TO, None)
        e["TORTURE_HOOK"] = f"{how[0]} {how[1]} {self.dir}" if how else ""
        if how and how[0] == "tear":
            e["DSP_LOG_FILE"] = os.devnull  # the log is longer than that already
        cmd = [sys.executable, "-I", "-c", HOOK, self.p.code, self.p.path, *args]
        out, err = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
        with LIVE_LOCK:
            if ENDING.is_set():
                raise Ended
            p = subprocess.Popen([*prefix, *cmd], env=e, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 cwd=self.dir, start_new_session=True)
            LIVE.add(p.pid)
        p.out, p.err, p.args_text, p.how = out, err, " ".join(args), how
        return p

    def reap(self, p):
        """Waits for a command and everything it started."""
        try:
            ended(p, COMMAND_S)
            hung = not group_ends(p.pid, 20)
        except subprocess.TimeoutExpired:
            hung = True
        if hung:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        with LIVE_LOCK:
            LIVE.discard(p.pid)
        text = []
        for f in (p.out, p.err):
            f.seek(0)
            text.append(f.read())
            f.close()
        how = p.how if p.how and p.how[0] != "count" else None
        self.done["commands"] += 1
        at = ""
        if how and how[1]:  # 0: the keeper, by the clock
            struck = self.dir / "struck"
            name = " ".join(p.args_text.split()[:2 if p.args_text.startswith("world") else 1])
            if struck.exists():
                at = f", in {struck.read_text()}"
                self.done[f"{how[0]:<5} {name}: {struck.read_text()}"] += 1
                struck.unlink()
            if not at or how[0] == "tear" and p.returncode != -signal.SIGXFSZ:
                self.note(f"  (it ended before step {how[1]}: {how[0]})")
                self.done["too late"] += 1
                how = None
        if how:
            self.done[how[0]] += 1
        self.note(f"  {p.args_text}" + (f"   [{how[0]} at step {how[1]}{at}]" if how else "") + f" -> {p.returncode}"
                  + "".join(f"\n      {x[:400]}" for t in text for x in t.strip().splitlines()[-12:]))
        if hung:
            self.lost(f"`{p.args_text}` did not end")
        r = Result(p.returncode, *text, how)
        r.at = at
        return r

    def run(self, *args, how=None, env=None, prefix=()):
        """One command to its end. HOW: see mishap; for stop, its third part runs while the command is held."""
        p = self.popen(args, how, env, prefix)
        other, during = None, False
        if how and how[0] == "stop":
            state, held = Path(f"/proc/{p.pid}/stat"), False
            while p.poll() is None:
                try:
                    if state.read_text().rsplit(")", 1)[1].split()[0] == "T":
                        self.note(f"  {p.args_text} is held at step {how[1]}:")
                        held = True
                        other = how[2]()
                        break
                except (OSError, IndexError):
                    pass
                time.sleep(0.002)
            what = "the game saves" if held else ""
            if other is not None:
                what = other.args_text
                try:
                    ended(other, 1.0)  # it may have to wait for a lock the held one has
                    during = True
                except subprocess.TimeoutExpired:
                    what += ", which waits"
            if held:
                what = re.sub(r"\S*\d\S*", "X", what)
                self.done[f"held  {' '.join(args[:2] if args[0] == 'world' else args[:1])} and: {what}"] += 1
            if p.poll() is None:
                os.kill(p.pid, signal.SIGCONT)
        r = self.reap(p)
        r.other, r.during = self.reap(other) if other is not None else None, during
        return r

    def command(self, *args, how=None, env=None, prefix=(), gone_from=(), **kw):
        """run, then the checks that hold after every single command."""
        before, files, self.was = self.look_backups(), self.look_saves()[0], dict(self.current)
        r = self.run(*args, how=how, env=env, prefix=prefix)
        self.check_backups(before, r, **kw)
        self.check_files(files, gone_from)
        if r.clean and "Traceback" in r.err:
            self.lost(f"`{args[0]} {args[-1]}` crashed: {r.err.strip().splitlines()[-1]}")
        return r

    # -- The checks

    def world_of(self, folder):
        return folder or self.legacy

    def look_backups(self):
        """{(root, folder, name): Backup}; root "new" is the folder in use, "old" the default one once it is not."""
        out = {}
        roots = {"new": self.backups} if self.backups == self.old else {"new": self.backups, "old": self.old}
        for root, top in roots.items():
            folders = [("", top)] + [(d.name, d) for d in sorted(top.iterdir())
                                     if d.is_dir() and not d.is_symlink() and SAVE_ID.fullmatch(d.name)]
            for folder, d in folders:
                for p in d.iterdir():
                    m = NAME.match(p.name)
                    if m and not p.is_symlink():
                        name = p.name[:-len(".tar.zst")] if m[4] else p.name
                        b = out[(root, folder, name)] = Backup(folder, name, p, m[2], m[1])
                        # Read once; again when a file of it changed.
                        key = tuple(self.stamp(x) for x in ([p, *sorted(p.iterdir())] if p.is_dir() else [p]))
                        if key not in self.seen:
                            self.seen[key] = read_backup(p)
                        b.content, b.why = self.seen[key]
        # Known as long as it is in one of the two folders, looked at or not, or set aside by a move that was killed.
        self.nth = {k: n for k, n in self.nth.items() if any(
            os.path.lexists(top / k[0] / x) for top in (self.new, self.old) for name in (k[1], f"{k[1]}.tar.zst")
            for x in (name, f".{name}.moved", f".{name}.deleting"))}
        n = next(self.count)  # two that were written at the same time have the same number: either may be the newer one
        for b in out.values():
            b.nth = self.nth.setdefault((b.folder, b.name), n)
        return out

    @staticmethod
    def stamp(p):
        st = os.stat(p)
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, os.path.basename(p)

    def sha_of(self, p):
        """(sha, whether it is a whole .dsv) of a save's file, read once."""
        key = self.stamp(p)
        if key not in self.seen:
            with open(p, "rb") as f:
                data = f.read()
            self.seen[key] = sha(data), is_whole(data[:14], len(data))
        return self.seen[key]

    def set_at(self, folder, stem):
        return set_of({p.name[len(stem):]: self.sha_of(p)[0] for p in folder.glob(f"{stem}.*")})

    def check_backups(self, before, r, writes=False, moving=False, only=None, no_room=False, extras=()):
        """Every backup is whole; what is gone was allowed to go. WRITES: the command writes a backup, so it may
        delete what is over the number to keep. NO_ROOM: there was none for that backup, so it deletes the same ones, all of
        them, and writes nothing. EXTRAS: the keys of extra backups that may make room for it (do_tight looks which ones did).
        MOVING: from old to new, never away."""
        after = self.look_backups()
        for key, b in after.items():
            if b.content is None and (b.folder, b.name) not in self.bad:
                self.lost(f"backup {b.folder}/{b.name} has its final name but is not whole: {b.why}")
            if b.content is not None and b.content not in self.made:
                self.lost(f"backup {b.folder}/{b.name} is a mix: no save ever looked like that")
        fresh = [b for k, b in after.items() if k not in before and k[0] == "new"
                 and ("old", *k[1:]) not in before and (not moving or self.both_write and b.reason == "manual"
                                                        and b.content == self.current[self.active])]
        for key, b in before.items():
            now = after.get(key)
            if now is not None and (now.content == b.content or b.content is None):
                continue
            if now is None and key in extras:
                continue
            if moving and key[0] == "old":
                there = after.get(("new", *key[1:]))
                if there is not None and (there.content == b.content or b.content is None):
                    if there.mtime != b.mtime and ("new", *key[1:]) not in before:
                        self.lost(f"backup {b.folder}/{b.name} was moved without its time")
                    continue
                if there is not None or not self.both_write:
                    self.lost(f"backup {b.folder}/{b.name} is gone from the old folder and not in the new one")
            if now is not None:
                # Deleted by a backup made during a move, which then brought another one of that name (whether it was its turn is
                # looked at below).
                came = before.get(("old", *key[1:])) if key[0] == "new" and moving and self.both_write else None
                if came is None or came.content != now.content:
                    self.lost(f"backup {b.folder}/{b.name} was written over with something else")
            world = self.world_of(b.folder)
            # A backup made during a move counts the ones moved so far, and may delete them again.
            both = moving and self.both_write
            newer = {k[1:] for k, x in {**before, **after}.items()
                     if k[1:] != key[1:] and (k[0] == "new" or both) and x.kind == b.kind and x.nth >= b.nth
                     and self.world_of(x.folder) == world}
            most = {"update": 1, "activity": ACTIVITY_KEEP}.get(b.kind, self.keep)
            if key[0] == "old" and not both or not writes and not self.both_write:
                self.lost(f"backup {b.folder}/{b.name} is gone, and nothing should have deleted it")
            if len(newer) < most:
                self.lost(f"backup {b.folder}/{b.name} was deleted with only {len(newer)} newer ones; {most} are kept")
            if not no_room and not any(self.world_of(x.folder) == world for x in fresh):
                self.lost(f"backup {b.folder}/{b.name} was deleted, but no new backup was written")
        for b in fresh:
            world = self.world_of(b.folder)
            if world not in (self.active, self.next_active):
                self.lost(f"the new backup {b.folder}/{b.name} is not in the running save's folder ({self.active})")
            # What that save is, or was before the game saved meanwhile. A restore makes its own of the save before it.
            its = (self.current[world], self.was.get(world), *self.maybe.get(world, ()))
            if b.content not in its and b.reason != "restore":
                self.lost(f"the new backup {b.folder}/{b.name} holds another save, not the one of that folder")
        if r.clean and fresh and writes or no_room:
            count = Counter(b.kind for k, b in after.items()
                            if k[0] == "new" and self.world_of(b.folder) == self.active)
            for k, b in after.items():  # the one restored stays on top of the number to keep, until the next backup
                if k[0] == "new" and self.world_of(b.folder) == self.active and b.name == self.restoring:
                    count[b.kind] -= 1
            for kind, most in (("timed", self.keep), ("update", 1), ("activity", ACTIVITY_KEEP)):
                if count[kind] > most:
                    self.lost(f"{count[kind]} {kind} backups of {self.active or 'the save'} are left; {most} are kept")
        left = {p for d in {self.backups, self.old} for x in (".*.partial", "*/.*.partial") for p in d.glob(x)}
        if r.clean or r.how[0] == "full":
            if left - self.partials:
                self.lost(f"a command that ended by itself left {min(left - self.partials).name} behind")
            self.partials = {p for p in self.partials if os.path.lexists(p)}
        else:
            self.partials = left
        self.fresh = fresh
        return after

    next_active = None  # the save a switch goes to, while a backup is under way
    restoring = ""      # the backup being restored into the running save: it is never deleted for that
    both_write = False  # another command that writes backups ran at the same time
    partials = frozenset()  # what killed backups left half written; the keeper of that save removes it

    def look_saves(self):
        """({sha: where} of every file of a save, {set_of: where} of every whole save)."""
        files, sets = {}, {}
        for top in (self.saves, self.worlds):
            for d, dirs, names in os.walk(top):
                # .import-*, .restore-*: copies being made; dsp-backup deletes such a folder when it is left over.
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                here = {}
                for n in names:
                    if n in RECORDS or n.endswith((".why.txt", ".tmp")) or n.startswith(HIDDEN):
                        continue
                    p = os.path.join(d, n)
                    h, whole = self.sha_of(p)
                    files[h] = p
                    stem, dot, ext = n.partition(".")
                    if stem:
                        here.setdefault(stem, {})[dot + ext] = h
                        if ext == "dsv" and not whole:
                            here[stem]["cut"] = h
                for stem, s in here.items():
                    if ".dsv" in s and "cut" not in s:
                        sets[set_of(s)] = os.path.join(d, stem)
        return files, sets

    @staticmethod
    def may_go(path, gone_from):
        return any(path.startswith(str(g)) for g in gone_from)

    def check_files(self, before, gone_from=()):
        now = self.look_saves()[0]
        for h, p in before.items():
            if h not in now and h not in self.dropped and (h in self.forever or not self.may_go(p, gone_from)):
                self.lost(f"a file of a save is gone: {os.path.relpath(p, self.dir)}")

    def newest(self):
        """The save the server would load, as (its name, set_of): the newest whole .dsv in the Save folder."""
        for p in sorted(self.saves.glob("*.dsv"), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            h, whole = self.sha_of(p)
            if whole and h not in self.closing:
                return p.name[:-4], self.set_at(self.saves, p.name[:-4])
        return "", None

    def check_saves(self, before, gone_from=()):
        """With no command under way and none cut short since the last start: every save is what it should be."""
        sets = self.look_saves()[1]
        for s, p in before.items():
            if s not in sets and not self.may_go(p, gone_from) and not {h for _, h in s} & self.dropped \
                    and not any(s < x and x in self.made for x in sets):  # finish_exit joins its files again
                now = self.look_saves()[0]
                self.lost(f"the files of a save no longer belong together: {os.path.relpath(p, self.dir)} (" + ", ".join(
                    f"{ext} in {os.path.relpath(now[h], self.dir) if h in now else 'no folder'}" for ext, h in sorted(s)) + ")")
        for wid, want in list(self.current.items()):
            if wid == self.active:
                got, where = self.newest()[1], "the running save"
            else:
                got, where = self.set_at(self.worlds / "worlds" / wid, wid), f"save {wid}"
            allowed = [want, *self.maybe.get(wid, ())]
            if got not in allowed:
                what = "gone" if not got else "an older or another one" if got in self.made else \
                    "missing some of its files" if got < want else "a mix of two saves"
                self.lost(f"{where} is not the newest one it should be: it is {what}")
            self.current[wid] = got
        self.maybe = {}

    # -- the server

    def state(self):
        try:
            return json.loads((self.data / ".world-state.json").read_text())
        except (OSError, ValueError):
            return {}

    def request(self):
        try:
            return json.loads((self.data / ".world-request.json").read_text())
        except (OSError, ValueError):
            return {}

    def stop(self):
        """A stop of the server: the exit save kept, then the game writes a new one (whole, cut short, or two)."""
        p = self.saves / "_lastexit_.dsv"  # only a whole one takes the place of the one before
        self.command("keep-exit", gone_from=[self.saves / "_lastexit_prev."] if p.exists() and self.sha_of(p)[1] else [])
        self.play(self.rng.choices(("exit", "cut", "closing"), (4, 2, 2))[0])

    def start(self, how=(None, None), gone_from=(), may_fail=True):
        """The start of server.sh: the folders and the import folder, a pending switch or restore, the save to load.
        HOW: what happens to the first two; a start cut short is followed by another one, which is now and then cut
        short too. MAY_FAIL: a save just switched to may not load. Then the checks of every save."""
        if not self.p.saves:
            r = self.command("pick")
            stem, s = self.newest()
            if r.code or r.out.strip() != stem:
                self.lost(f"the server would load {r.out.strip() or 'nothing'}; the newest whole save is {stem}")
            self.check_saves(self.look_saves()[1])
            self.game_log.write_text("==== Game load completed ====\n")
            return
        req, frm, sets = self.request(), self.active, self.look_saves()[1]
        ids = set(self.current)
        waiting = dict(self.imports)
        gone = list(gone_from) + ([self.worlds / "worlds" / frm / "previous"] if req.get("to") else [])
        restoring = req.get("action") == "restore"
        cut = [how] if how != (None, None) else []
        if cut and self.rng.random() < 0.3:
            cut.append((self.mishap(22), self.mishap(35)))
        for how_init, how_apply in (*cut, (None, None)):
            a = self.command("world", "init", how=how_init, gone_from=gone)
            if a.clean and a.code:
                self.lost(f"the server does not start: {a.err.strip()[-200:]}")
            if a.code != 0 and how_init[0] != "full":
                continue
            self.restoring = req["backup"].split("/")[-1] if restoring else ""
            b = self.command("world", "apply", "--final", "--json", how=how_apply, gone_from=gone, writes=restoring)
            self.restoring = ""
            if b.clean and b.code:
                self.lost(f"the server does not start: {b.json.get('error')}")
        if self.request():
            self.lost("a request is still there after a start")
        self.active = self.state().get("active", "")
        if not frm:
            self.current[self.active] = self.current.pop("", None)
            self.legacy = self.active
        elif self.active != (req.get("to") or frm):
            self.lost(f"{self.active} is running after the start, not {req.get('to') or frm}")
        # What came in through the import folder: each save once, also when an import or a start was cut short.
        new = []
        for wid in self.save_ids() - ids - {self.active}:
            got = self.set_at(self.worlds / "worlds" / wid, wid)
            if got not in waiting.values() and wid not in self.maybe:
                self.lost(f"the new save {wid} is not one that was brought in")
            new.append(got)
            self.current[wid] = got
        if any(new.count(s) > 1 for s in waiting.values()):
            self.lost("a save in the import folder became two saves")
        self.imports = {}
        for s in waiting.values():
            if s not in self.current.values():
                self.lost("a save in the import folder did not become a save of its own")
        self.check_saves(sets, gone)
        r = self.command("pick")
        stem = self.newest()[0]
        if r.code or r.out.strip() != stem:
            self.lost(f"the server would load {r.out.strip() or 'nothing'}; the newest whole save is {stem}")
        self.game_log.write_text("")
        if may_fail and self.state().get("pending_load") and self.rng.random() < 0.25:
            # The save does not load: the server goes back to the one before.
            self.note(f"  {self.active} does not load")
            if self.command("world", "failed", "it did not load").code != 0:
                self.lost("no way back to the save before")
            return self.start(may_fail=False)
        self.game_log.write_text("==== Game load completed ====\n")
        if self.state().get("pending_load"):
            self.command("world", "loaded")

    def save_ids(self):
        d = self.worlds / "worlds"
        return {p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")} if d.is_dir() else set()

    def after(self, r):
        """After a command that was cut short: the container starts again, and the next backup works."""
        if r.clean:
            return
        self.start(how=self.cut_again())
        self.next_backup()

    def cut_again(self):
        """The start that has to put things right after a command was cut short may be cut short itself."""
        return (self.mishap(12), None) if self.p.saves and self.rng.random() < 0.4 else (None, None)

    def next_backup(self):
        self.tick()
        r = self.command("now", *(("manual", "--json") if self.p.manual else ("start",)), writes=True)
        self.check_new(r, "manual" if self.p.manual else "start")

    def check_new(self, r, reason):
        """A backup nothing interfered with: it is there, and it is the newest save."""
        want = self.current[self.active]
        if r.code or not any(b.reason == reason and b.content == want for b in self.fresh):
            self.lost(f"the {reason} backup was not made: {(r.json.get('skipped') or r.json.get('message') or r.err)[-200:]}")

    # -- the actions

    def pick_backup(self, world=None, bad=False):
        """A backup in use, or None. WORLD: of that save only."""
        have = [b for k, b in sorted(self.look_backups().items()) if k[0] == "new"
                and ((b.folder, b.name) in self.bad) == bad and (world is None or self.world_of(b.folder) == world)]
        return self.rng.choice(have) if have else None

    def full_name(self, b):
        world = self.world_of(b.folder)
        return f"{world}/{b.name}" if world else b.name

    def goes_next(self, b):
        """The backup a restore makes first would push B out (over the number to keep)."""
        newer = [x for k, x in self.look_backups().items() if k[0] == "new" and x.kind == b.kind and x.name != b.name
                 and x.nth >= b.nth and self.world_of(x.folder) == self.active]
        return b.kind == "timed" and len(newer) >= self.keep - 1

    def do_play(self):
        self.play()

    def job(self, reason, stem=None, ident=None):
        """A backup as the keeper starts it: its worker with a job file."""
        stem = stem or self.newest()[0]
        head = (self.saves / f"{stem}.dsv").read_bytes()
        tick, utc = struct.unpack_from("<qq", head, 36)
        path = self.data / f".backup-job-{reason}-{self.minute}.json"
        path.write_text(json.dumps({"reason": reason, "stem": stem, "identity": ident or [utc, tick, len(head)]}))
        return ("worker", str(path))

    def do_backup(self):
        r = self.rng
        kinds = ["start", "update", "hourly", "activity"] + ["manual"] * 3
        if not self.p.manual:
            kinds = ["start", "update", "hourly"]
        reason = r.choice(kinds)

        def second():
            return self.popen(("now", "start" if reason != "start" else "update"))

        def over_it():  # the save that is read is written over in place
            self.play("errored")
        how = self.mishap(18, 60, (self.play, over_it, second) if self.p.saves else (self.play, over_it))
        if how and how[2] is over_it:
            self.play("errored")
        args = self.job(reason) if reason in ("hourly", "activity") else \
            ("now", "manual", "--json") if reason == "manual" else ("now", reason)
        self.both_write = bool(how) and how[2] is second
        res = self.command(*args, how=how, writes=True)
        self.both_write = False
        if res.clean:
            self.check_new(res, reason)
        elif how[0] == "stop":
            self.next_backup()
        else:  # the server goes on, or starts again; the keeper's start clears up
            r.choice((self.next_backup, self.do_keeper, lambda: self.after(res)))()

    def do_keep(self):
        r = self.rng
        self.keep = r.randint(1, 5)
        step = r.choice((0, 1, 2)) if self.p.zstd else 0
        self.note(f"  keeping {self.keep}, compression {step}")
        if not self.p.settings:
            self.env.update(BACKUP_KEEP=str(self.keep), BACKUP_COMPRESSION=str(step))
            return
        text = json.dumps({"set": {"backup_keep": self.keep, "backup_compression": step}})
        e = dict(self.env, DSP_BACKUPS=str(self.backups), TZ=self.tz())
        p = subprocess.run([sys.executable, "-I", self.p.path, "settings", "set", "--json"], env=e, input=text, text=True,
                           capture_output=True, timeout=COMMAND_S)
        if p.returncode:
            self.lost(f"the settings were refused: {p.stdout}")

    def do_restart(self):
        for _ in range(self.rng.randint(1, 3)):  # a stop with too little time is often followed by another one
            if self.rng.random() < 0.7:
                self.stop()
            self.start(how=(self.mishap(22), None) if self.p.saves else (None, None))

    def do_switch(self):
        others = sorted(set(self.current) - {self.active})
        if not others:
            return self.do_import()
        to = self.rng.choice(others)
        r = self.command("world", "load", to, "--now", "--json")
        if r.code:
            self.lost(f"cannot load {to}: {r.json.get('message')}")
        if self.rng.random() < 0.7:
            self.stop()

        how = self.mishap(35, 90, (self.backup_now,) if self.p.manual else ())
        if how is None and self.p.manual and self.rng.random() < 0.3:
            self.held_backup()
        self.both_write, self.next_active = bool(how) and how[0] == "stop", to
        self.start(how=(None, how))
        self.both_write, self.next_active = False, None
        if how:
            self.next_backup()

    def backup_now(self):
        """"Back up save now", while another command is held."""
        return self.popen(("now", "manual", "--json"))

    def held_backup(self):
        """"Back up save now" is held halfway while the switch begins, which has to wait for it."""
        n = self.rng.randint(1, self.rng.choice((8, 55)))  # it has the lock after about 8
        self.next_active = self.request()["to"]
        res = self.command("now", "manual", "--json", how=("stop", n, lambda: self.popen(("world", "apply", "--json"))),
                           writes=True, gone_from=[self.worlds / "worlds" / self.active / "previous"])
        if res.other is not None and res.other.code:
            self.lost(f"the switch failed: {res.other.json.get('error')}")
        self.active, self.next_active = self.state()["active"], None

    def do_import(self):
        r = self.rng
        name = self.pc_save(self.worlds / "import")
        if r.random() < 0.3:  # left for the next start
            return
        want, wid = self.imports[name], f"save-{self.saved}"
        ids, sets = set(self.current), self.look_saves()[1]
        # The server starts again while the WebUI imports: the start imports what lies in the folder too.
        how = self.mishap(13, 40, (lambda: self.popen(("world", "init")),))
        res = self.command("world", "import", name, "--id", wid, "--json", how=how)
        if not res.clean:
            return self.after(res)
        if res.code:
            self.lost(f"the import was refused: {res.json.get('message')}")
        del self.imports[name]
        self.current[wid] = want
        if self.save_ids() - ids != {wid}:
            self.lost("the import did not make exactly one save")
        self.check_saves(sets)

    def do_copy(self):
        """Restore as a new save."""
        b = self.pick_backup()
        if b is None:
            return self.do_backup()
        wid, sets = f"copy-{self.minute}", self.look_saves()[1]
        # A backup made meanwhile deletes older ones, but not the one that is read (check_read).
        how = self.while_read() or self.mishap(12, 36, (self.play, self.backup_now) if self.p.manual else (self.play,))
        self.both_write = bool(how) and how[2] == self.backup_now
        res = self.command("world", "restore", self.full_name(b), "--new", "--id", wid, "--json", how=how)
        self.both_write = False
        self.check_read(b, res, "unpack_it")
        if not res.clean:
            self.maybe[wid] = ()
            self.start(how=self.cut_again())
            if wid in self.current and self.current[wid] != b.content:
                self.lost(f"the restored save {wid} is not what the backup holds")
            return self.next_backup()
        if res.code:
            self.lost(f"the restore was refused: {res.json.get('message')}")
        self.current[wid] = b.content
        self.check_saves(sets)

    def do_over(self):
        """Restore over a save: one that is not running (done at once), or the running one (at the next start)."""
        others = {self.world_of(b.folder) for b in self.look_backups().values()} & set(self.current) - {self.active}
        if not others and self.rng.random() < 0.5:
            return self.do_switch()  # so a save that is not running has backups later
        b = self.pick_backup(self.rng.choice(sorted(others)) if others and self.rng.random() < 0.7 else None)
        world = self.world_of(b.folder) if b else ""
        if b is None or world not in self.current:
            return self.do_copy()
        if world == self.active:
            return self.over_running(b)
        # Rather one with a file (a mod's) that the save there does not have: cut short, it must not stay with that save.
        def adds(x):
            return {ext for ext, _ in x.content} - {ext for ext, _ in self.current[world]}
        more = [x for k, x in sorted(self.look_backups().items()) if k[0] == "new" and self.world_of(x.folder) == world
                and (x.folder, x.name) not in self.bad and adds(x)]
        if more and self.rng.random() < 0.7:
            b = self.rng.choice(more)
        (files, sets), gone = self.look_saves(), [self.worlds / "worlds" / world / "previous"]
        b2 = self.pick_backup(world)
        # Another restore over the same save: what is there goes to previous/ twice, which keeps one.
        def other():
            return self.popen(("world", "restore", self.full_name(b2), "--over", "--json"))
        # Often killed in the few steps where the files change places. Before those: a copy of each file, the ones there set
        # aside, and four more changes.
        first = len(b.content) + len(self.current[world]) + 5  # the first file of the backup takes its place
        if adds(b) and self.rng.random() < 0.7:
            how = "kill", f"c{self.rng.randint(first - 2, first + len(b.content) - 1)}", None
        elif self.rng.random() < 0.3:
            how = "kill", f"c{self.rng.randint(first - 3, first + len(b.content) + 6)}", None
        else:
            how = self.mishap(20, 45, (other,)) or self.held_late(
                [f"fsync_dir:{n}" for n in (1, 2, 3)] + [f"finish_restore:{n}" for n in (1, 2, 3, 4)], other)
        if how and how[0] == "stop":
            gone = [self.worlds / "worlds" / world]
        res = self.command("world", "restore", self.full_name(b), "--over", "--json", how=how, gone_from=gone)
        if not res.clean:
            self.maybe[world] = (b.content, b2.content) if res.other else (b.content,)
            for s in self.maybe[world]:  # cut short: what came out of the backup goes again
                self.dropped |= {h for _, h in s} - set(files)
            how = self.cut_again()
            if (self.worlds / "worlds" / world / "previous.restore").exists() and self.rng.random() < 0.6:
                how = (("kill", f"c{self.rng.randint(1, 10)}", None), None)  # while it puts the save back
            self.start(how=how, gone_from=gone)
            return self.next_backup()
        if res.code:
            self.lost(f"the restore was refused: {res.json.get('message')}")
        self.current[world] = b.content
        self.check_saves(sets, gone)

    def over_running(self, b):
        res = self.command("world", "restore", self.full_name(b), "--over", "--now", "--json")
        if res.code:
            self.lost(f"the restore was refused: {res.json.get('message')}")
        if self.rng.random() < 0.3:  # it waits until nobody is connected; the backups go on
            self.restoring = b.name
            for _ in range(self.rng.randint(1, 3)):
                self.play()
                self.next_backup()
            self.restoring = ""
        if self.rng.random() < 0.7:
            self.stop()
        was, how = self.current[self.active], self.mishap(20)
        self.maybe[self.active] = (b.content,)
        if how is None:
            self.maybe[self.active], self.current[self.active] = (), b.content
        self.start(how=(None, how))
        if how is None:
            self.check_kept_first(was)
        else:
            self.next_backup()

    def check_kept_first(self, was):
        """A restore over the running save backs that save up first (there may be another backup of it already)."""
        if not any(b.reason == "restore" and b.content == was for b in self.look_backups().values()):
            self.lost("the running save was not backed up before the restore")

    def while_read(self):
        """Now and then: another backup is made while a restore reads this one."""
        if self.p.manual and self.rng.random() < 0.15:
            return "stop", f"unpack_it:{self.rng.randint(1, 4)}", self.backup_now
        return None

    def check_read(self, b, res, where):
        """The backup B a restore reads is still there: neither its own backup deleted it, nor one that was made while
        it was held in the function WHERE or later. (Before that, and once it has ended, another one may.)"""
        if (b.folder, b.name) not in self.nth and (res.other is None or res.during and where in res.at):
            self.lost(f"the backup {b.name} was deleted while it was restored")

    def do_restore(self, b=None):
        """The console's `restore NAME`: into the running save."""
        if b is None:
            b = self.pick_backup(self.active)
            if b is None:
                return self.do_backup()
        was, sets = self.current[self.active], self.look_saves()[1]
        how = self.while_read() or self.mishap(24, 90, (self.play, self.backup_now) if self.p.manual else (self.play,))
        self.both_write = bool(how) and how[2] == self.backup_now
        self.maybe[self.active] = (b.content,)  # a backup made meanwhile may be of either
        self.restoring = b.name
        res = self.command("restore", self.full_name(b), how=how, writes=True)
        self.restoring, self.both_write = "", False
        self.check_read(b, res, "restore_it")
        if res.clean:
            if res.code:
                self.lost(f"the restore failed: {res.err.strip().splitlines()[-1]}")
            self.check_kept_first(was)
            self.current[self.active] = b.content
            return self.check_saves(sets)
        self.after(res)

    def do_delete(self):
        others = sorted(set(self.current) - {self.active})
        if not others:
            return self.do_import()
        wid, sets = self.rng.choice(others), self.look_saves()[1]
        want = self.current.pop(wid)

        def other():
            return self.popen(("world", "load", wid, "--now", "--json"))
        how = self.mishap(2, 14, (other,)) or self.held_late(range(9, 15), other)
        res = self.command("world", "delete", wid, "--confirm", wid, "--json", how=how)
        if res.clean and res.code:
            self.lost(f"the save was not deleted: {res.json.get('message')}")
        if wid in self.save_ids():
            if res.clean:
                self.lost(f"{wid} is still there")
            self.current[wid] = want
        self.check_saves(sets)
        self.after(res)

    def do_damage(self):
        """A backup is damaged or deleted by hand: it is noticed, refused, and nothing else changes."""
        r, b = self.rng, self.pick_backup()
        if b is None:
            return self.do_backup()
        what = r.choice(("flip", "cut", "list", "delete"))
        p = b.path
        if p.is_dir() and what != "delete":
            p = p / ("backup.json" if what == "list" else r.choice(sorted(x.name for x in p.iterdir() if x.name != "backup.json")))
        self.note(f"  by hand: {what} {b.folder}/{b.name}")
        if what == "delete" or what == "list" and b.path.is_dir():
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        else:
            data, ns = bytearray(p.read_bytes()), p.stat().st_mtime_ns
            if what == "cut":
                del data[r.randrange(len(data)):]
            else:
                data[r.randrange(len(data))] ^= 1 << r.randrange(8)
            p.write_bytes(data)
            os.utime(p, ns=(ns + 1000, ns + 1000))  # a bad disk does not change the time (1000: read it again)
        if what == "delete" or read_backup(b.path)[0] == b.content:
            return
        self.bad.add((b.folder, b.name))
        name, sets = self.full_name(b), self.look_saves()[1]
        if self.command("verify", b.name if not self.p.saves else name).code == 0:
            self.lost(f"verify says the damaged backup {b.name} is OK")
        if not self.p.saves:
            return
        ids = self.save_ids()
        if self.command("world", "restore", name, "--new", "--json").code == 0 or self.save_ids() != ids:
            self.lost(f"the damaged backup {b.name} was restored as a new save")
        world = self.world_of(b.folder)
        if world in self.current and world != self.active \
                and self.command("world", "restore", name, "--over", "--json").code == 0:
            self.lost(f"the damaged backup {b.name} was restored over {world}")
        self.check_saves(sets)

    def do_keeper(self):
        """The real keeper with its worker, by the clock: it backs up the save that was loaded; then a stop, or it is
        killed, alone or with its worker."""
        self.tick()  # two backups of one kind in the same second have the same name
        self.play()  # it backs up a save once
        self.note("  the keeper runs")
        want, before, files = self.current[self.active], self.look_backups(), self.look_saves()[0]
        self.was = dict(self.current)
        server = subprocess.Popen(["sleep", "300"], start_new_session=True)
        env = {"DSP_SERVER_PID": str(server.pid), "DSP_LOADED_SAVE": self.newest()[0], "DSP_UPDATES_OFF": "1",
               "UPDATE_IDLE_SECONDS": "1", "DSP_BACKUP_CMD": self.p.path, "AUTO_UPDATE": "off"}
        if self.p.saves:
            env["DSP_WORLD"] = self.active
        end = self.rng.choice(("done", "term", "kill", "all"))
        after = self.rng.uniform(0.1, 0.9)
        try:
            p = self.popen(("keeper",), env=env)
            p.how = None if end == "done" else (end, 0, None)
            t0 = time.monotonic()
            while time.monotonic() - t0 < (30 if end == "done" else after) and p.poll() is None:
                try:
                    have = self.look_backups().values() if end == "done" else ()
                    if any(b.content == want and b.reason == "start" for b in have):
                        # The worker still deletes what is over the number to keep, on a slow disk for some seconds.
                        while time.monotonic() - t0 < 60 and any(
                                x.read_text().strip() for x in Path(f"/proc/{p.pid}/task").glob("*/children")):
                            time.sleep(0.05)
                        time.sleep(0.3)  # the record
                        break
                except (FileNotFoundError, ProcessLookupError):  # deleted, or gone, while it was looked at
                    pass
                time.sleep(0.05)
            if end == "all":
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.send_signal(signal.SIGKILL if end == "kill" else signal.SIGTERM)
            r = self.reap(p)
        finally:
            server.kill()
            server.wait()
        self.check_backups(before, r, writes=True)
        self.check_files(files)
        if end == "done":
            if any(p.parent == self.backups / self.active for p in self.partials):
                self.lost(f"the keeper left {min(self.partials).name} there, half a backup")
            self.check_new(r, "start")
        else:
            self.next_backup()

    def on_disk(self, kind, n, folder=None):
        """The start of a command line that gives the command another disk (see DISK), and the backups folder there."""
        at = self.dir / "mnt"
        at.mkdir(exist_ok=True)
        return ["unshare", "-Urm", sys.executable, "-I", "-c", DISK, kind, str(n), str(folder or self.backups), str(at)], \
            {"DSP_BACKUPS": str(at)}

    def do_small(self):
        """The backups folder on a small disk: with too little room (nothing is written, and only what is over the number to
        keep is deleted), and really full halfway (no more files)."""
        r = self.rng
        if r.random() < 0.4:  # lowered just before, what is over it is all still there
            self.do_keep()
        kind, n = r.choice((("size", r.randint(300, 900)), ("files", r.randint(0, 8))))
        prefix, env = self.on_disk(kind, n)
        self.note(f"  a small disk: {kind} {n}")
        before, files = self.look_backups(), self.look_saves()[0]
        res = self.run_at(("now", "start"), prefix, env)
        res.clean, res.how = False, ("full", 0, None)
        self.check_backups(before, res, writes=True, no_room=kind == "size")
        self.check_files(files)
        if kind == "size" and self.fresh:
            self.lost(f"a backup was written to a disk of {n} MB; the room to keep free is more than that")
        self.next_backup()

    def do_tight(self):
        """A disk with too little room for one more backup, by less or more than the extra backups after big changes take. They
        make room for a backup that is due: the oldest first, no more than it takes, never the newest backup of all, and none
        when all of them would not be enough or when the new one is an extra one, too."""
        r = self.rng
        self.next_backup()  # from here on nothing is over the number to keep
        for reason in r.choices(("activity", "manual"), (3, 1), k=r.randint(1, 4)):
            self.play()
            self.tick()
            self.command(*(self.job(reason) if reason == "activity" else ("now", "start")), writes=True)
        self.play()
        self.tick()
        before, files = self.look_backups(), self.look_saves()[0]
        mine = sorted((b for k, b in before.items() if k[0] == "new" and self.world_of(b.folder) == self.active),
                      key=lambda b: (b.nth, b.name), reverse=True)
        sizes = {b.name: [p.stat().st_size for p in (b.path.iterdir() if b.path.is_dir() else [b.path])] for b in mine}
        size = {n: sum(x) for n, x in sizes.items()}
        pages = {n: sum((x + 4095) // 4096 * 4096 for x in xs) for n, xs in sizes.items()}  # what this disk gives back
        extras = [b for b in mine[1:] if b.kind == "activity"][::-1]  # the oldest first
        # The server keeps 1 GB free on a disk this small, and takes the newest backup's size for the next one's.
        need = 10 ** 9 + size[mine[0].name]
        most, back = sum(size[b.name] for b in extras), sum(pages[b.name] for b in extras)
        short = r.randint(1, most + 1) if r.random() < 0.6 else r.randint(back + 1, back + 20_000)
        free = (need - short) // 4096 * 4096
        short = need - free
        reason = "activity" if r.random() < 0.2 else "start"
        how = ("kill", f"drop_extras:c{r.randint(1, 5)}", None) if r.random() < 0.3 else None
        prefix, env = self.on_disk("free", free)
        self.note(f"  a disk with {short} bytes too little, and {len(extras)} extra backups: {[size[b.name] for b in extras]}")
        res = self.run_at(self.job(reason) if reason == "activity" else ("now", reason), prefix, env, how)
        killed = not res.clean
        res.clean, res.how = False, res.how or ("full", 0, None)
        after = self.look_backups()
        gone = [b for b in extras if ("new", b.folder, b.name) not in after]
        self.check_backups(before, res, writes=True, no_room=True,
                           extras={("new", b.folder, b.name) for b in gone})
        self.check_files(files)
        if gone != extras[:len(gone)]:
            self.lost(f"the extra backup {gone[-1].name} made room, and an older extra one is still there")
        if gone and reason == "activity":
            self.lost("an extra backup made room for another extra one")
        if gone and back < short:
            self.lost(f"{len(gone)} extra backups are gone, and all of them together could not make room")
        if gone and sum(size[b.name] for b in gone[:-1]) >= short:
            self.lost(f"{len(gone)} extra backups are gone; fewer of them made enough room")
        enough = reason != "activity" and most >= short
        if self.fresh and not gone:
            self.lost("a backup was made without the room to keep free")
        if not killed and enough and not self.fresh:
            self.lost("no backup was made, and extra ones were there to make room for it")
        self.next_backup()

    def run_at(self, args, prefix, env, how=None):
        keep, self.backups = self.backups, Path(env["DSP_BACKUPS"])
        try:
            res = self.run(*args, prefix=prefix, how=how)
        finally:
            self.backups = keep
        if res.code == 77:
            raise RuntimeError(f"the disk could not be mounted: {res.err}")
        return res

    # The move of old backups to the new folder (`world move-backups --json`: {"moved", "bytes", "left": [{"name",
    # "why"}]}). Its spec: a copy is checked and in place before the old one goes, an equal one that is there counts as
    # moved, a different one stays on both sides, anything else in the old folder stays.

    def do_move(self):
        r = self.rng
        if self.backups == self.old:
            if not self.look_backups():
                self.do_backup()
            for name in ("notes.txt", "keep-me/readme.txt"):
                (self.old / name).parent.mkdir(exist_ok=True)
                (self.old / name).write_text("mine")
            (self.old / "2020-01-01_00-00-00_manual_link").symlink_to(self.saves)
            self.backups = self.new
            self.note("  the backups folder is another one from now on")
            if r.random() < 0.3:
                self.same_place()
            if r.random() < 0.5:
                self.next_backup()
        elif r.random() < 0.7:
            self.note("  the backups folder is the old one again for a while")
            self.backups = self.old
            (self.old / "2020-01-01_00-00-00_manual_link").unlink()  # prune cannot delete a link
            for _ in range(r.randint(1, 3)):
                self.play()
                self.next_backup()
            (self.old / "2020-01-01_00-00-00_manual_link").symlink_to(self.saves)
            self.backups = self.new
        self.plant()
        self.tick()  # a backup made while it is held gets a name of its own

        def twice():
            return self.popen(("world", "move-backups", "--json"))

        def backup():
            return self.popen(("now", "manual", "--json"))
        how = self.mishap(70, 150, (twice, backup, self.play))
        self.both_write = bool(how) and how[2] is backup
        if how is None and self.p.disk and r.random() < 0.3:
            self.move_to_small()
        old = self.to_move()
        res = self.command("world", "move-backups", "--json", how=how, moving=True)
        self.both_write = False
        if not res.clean:
            if r.random() < 0.5:
                self.next_backup()
            old = self.to_move()
            res = self.command("world", "move-backups", "--json", moving=True)
        self.check_moved(res)
        now = self.look_backups()
        moved = {k for k in old if ("old", *k) not in now and ("new", *k) in now}
        self.next_backup()
        gone = sum(k not in self.nth for k in moved)
        if gone != res.json.get("over") and len(moved) == res.json.get("moved"):  # not with one that was half deleted
            self.lost(f"the move said that the next backup deletes {res.json.get('over')} of the moved ones; it deleted {gone}")

    def to_move(self):
        """The backups (folder, name) in the old folder, also those a move that was killed set aside."""
        aside = [(p.parent, p.name[1:-len(p.suffix)].removesuffix(".tar.zst")) for x in (".*.moved", ".*.deleting")
                 for y in (x, f"*/{x}") for p in self.old.glob(y)]
        return {k[1:] for k in self.look_backups() if k[0] == "old"} \
            | {("" if d == self.old else d.name, name) for d, name in aside}

    def plant(self):
        """Something with a backup's name is in the new folder already: the same one, another, or only a record."""
        old = [b for k, b in sorted(self.look_backups().items()) if k[0] == "old"]
        for b in old:
            if self.rng.random() < 0.15 and not (self.new / b.path.relative_to(self.old)).exists():
                record = self.new / b.folder / f".{b.name}.meta.json"  # left from a backup that is gone: another order
                record.parent.mkdir(exist_ok=True)
                record.write_text(json.dumps({"order": self.rng.choice((1000.5, time.time() + 1e7))}))
                self.note(f"  by hand: a record of {b.folder}/{b.name} is in the new folder, without the backup")
            elif self.rng.random() < 0.15:
                src = b if self.rng.random() < 0.5 else self.rng.choice(old)
                if src is not b and src.content == b.content or src.path.is_dir() != b.path.is_dir():
                    continue
                dst = self.new / b.path.relative_to(self.old)
                if dst.exists():
                    continue
                dst.parent.mkdir(exist_ok=True)
                shutil.copytree(src.path, dst) if src.path.is_dir() else shutil.copy2(src.path, dst)
                self.as_old_as(dst, b)
                if (src.folder, src.name) in self.bad:
                    self.bad.add((b.folder, b.name))
                if src is not b:
                    self.planted.add((b.folder, b.name))
                self.note(f"  by hand: {'the same' if src is b else 'another'} {b.folder}/{b.name} is in the new folder")

    @staticmethod
    def as_old_as(dst, b):
        """DST, put there by hand under the name of backup B, was written when B was: by its record or its times."""
        record = b.path.with_name(f".{b.name}.meta.json")
        if record.exists():
            shutil.copy2(record, dst.with_name(record.name))
        for p in [dst, *(dst.iterdir() if dst.is_dir() else ())]:
            if p.name == "backup.json" and (b.path / p.name).exists():
                try:
                    meta, old = (json.loads((d / p.name).read_text()) for d in (dst, b.path))
                    if meta != old:
                        p.write_text(json.dumps({**meta, "created": old["created"], "order": old.get("order")}))
                except (ValueError, KeyError):
                    pass
            os.utime(p, ns=(b.mtime, b.mtime))

    def check_moved(self, res):
        if res.code:
            self.lost(f"the move failed: {res.json.get('message') or res.err[-200:]}")
        have = self.look_backups()
        for (root, folder, name), b in have.items():
            if root != "old" or (folder, name) in self.bad:
                continue
            there = have.get(("new", folder, name))
            if there is None or there.content == b.content or (folder, name) not in self.planted:
                self.lost(f"backup {folder}/{name} was left in the old folder")
        for name in ("notes.txt", "keep-me/readme.txt", "2020-01-01_00-00-00_manual_link"):
            if not os.path.lexists(self.old / name):
                self.lost(f"{name} is gone from the old folder; only backups move")

    def same_place(self):
        """The new folder is the old one by another way, or in it: refused, and nothing is deleted."""
        kind = self.rng.choice(("link", "inside", "around", "bind", "overlay") if self.p.disk else ("link", "inside", "around"))
        self.note(f"  the same folder by another way ({kind})")
        prefix, old, new = (), self.old, self.dir / "again"
        if kind == "link":
            new.symlink_to(self.old)
        elif kind == "inside":
            new = self.old / "inside"
            new.mkdir()
        elif kind == "around":
            new = self.old.parent
        else:
            prefix, env = self.on_disk(kind, 0, self.old)
            new = Path(env["DSP_BACKUPS"])
        before = {k: v for k, v in self.look_backups().items()}
        res = self.run_at(("world", "move-backups", "--json"), prefix, {"DSP_BACKUPS": str(new)})
        after = self.look_backups()
        for k, b in before.items():
            if k not in after or after[k].content != b.content:
                self.lost(f"moving to the same folder ({kind}) lost backup {b.folder}/{b.name}")
        if kind == "link":
            new.unlink()
        elif kind == "inside":
            shutil.rmtree(new)
        if res.json.get("moved"):
            self.lost(f"a move to the same folder ({kind}) says it moved {res.json['moved']}")

    def move_to_small(self):
        kind, n = self.rng.choice((("size", self.rng.randint(300, 900)), ("files", self.rng.randint(0, 12))))
        prefix, env = self.on_disk(kind, n)
        self.note(f"  the new folder is on a small disk: {kind} {n}")
        before = self.look_backups()
        res = self.run_at(("world", "move-backups", "--json"), prefix, env)
        res.clean, res.how = False, ("full", 0, None)
        self.check_backups(before, res, moving=True)

    # -- what were bugs once, each on purpose

    def do_oldest(self):
        have = [b for k, b in sorted(self.look_backups().items()) if k[0] == "new" and b.content and self.goes_next(b)
                and self.world_of(b.folder) == self.active]
        return self.do_restore(have[0]) if have else self.do_backup()

    def do_clock(self):
        """Another time zone, the end of summer time, or a clock that is wrong for a while (at boot: behind or ahead)."""
        r, minute = self.rng, self.minute
        if r.random() < 0.6:
            back = r.randint(60, 1200)
            self.note(f"  the time zone is {back} minutes back")
            self.minute -= back
        else:
            self.wrong = r.choice((-1, 1)) * r.choice((3600, 90_000, 40 * 86400, 5 * 365 * 86400))
            self.note(f"  the clock is wrong by {self.wrong} s")
        for _ in range(r.randint(1, 4)):
            res = self.command("now", "start", writes=True)
            self.check_new(res, "start")
            self.play()
        self.minute, self.wrong = minute, 0
        if r.random() < 0.7:
            self.next_backup()
        if r.random() < 0.5:
            self.older_version()
        self.next_backup()

    def older_version(self):
        """1.1.0 ran again for a while: its backups have no order, only "created" in whole seconds."""
        self.note("  1.1.0 runs for a while")
        for _ in range(self.rng.randint(1, 3)):
            self.play()
            time.sleep(2.1)  # real ones are never that close; "created" has no parts of a second
            self.next_backup()
            for b in self.fresh:
                record = b.path.with_name(f".{b.name}.meta.json")
                for p in [record] + ([b.path / "backup.json"] if b.path.is_dir() else []):
                    meta = {k: v for k, v in json.loads(p.read_text()).items() if k not in ("order", "clock", "seen")}
                    p.write_text(json.dumps(meta))

    def do_exitkill(self):
        self.play("exit")
        r = self.command("keep-exit", how=("kill", self.rng.randint(1, 12), None), gone_from=[self.saves / "_lastexit_prev."])
        self.after(r)

    def do_mixed(self):
        """The game renames its autosaves between the opening of one file of a save and the next; or it is halfway when
        "Back up save now" comes: the .server has its final name, the .dsv is still to be written."""
        if ".server" not in dict(self.current[self.active]) or self.newest()[0] != "_autosave_0":
            self.play("autosave")
        if self.p.manual and self.rng.random() < 0.4:
            return self.halfway()
        at = f"open_set:{self.rng.randint(1, 3)}" if self.rng.random() < 0.7 else f"backup_set:{self.rng.randint(1, 40)}"
        self.command("now", "start", how=("stop", at, lambda: self.play("autosave")), writes=True)
        self.next_backup()

    def halfway(self):
        self.older()
        before, files, self.was = self.look_backups(), self.look_saves()[0], dict(self.current)
        self.note("  the game is halfway through an autosave")
        new, s = self.files()
        while ".server" not in new:
            new, s = self.files()
        self.put(self.saves, "_autosave_tmp", {".server": new.pop(".server")})
        self.dropped |= {self.sha_of(p)[0] for p in self.saves.glob("_autosave_3.*")}
        self.rotate([".server"])
        p = self.popen(("now", "manual", "--json"))
        try:
            ended(p, self.rng.uniform(0.2, 1.5))
        except subprocess.TimeoutExpired:
            pass
        self.put(self.saves, "_autosave_tmp", new)
        self.rotate(x for x in (".dsv", ".moddsv"))
        self.current[self.active] = s
        r = self.reap(p)
        self.dropped |= set(files) - set(self.look_saves()[0])
        self.check_backups(before, r, writes=True)
        self.check_files(files)
        self.next_backup()

    def older(self):
        """What is in the Save folder is some minutes old."""
        for p in list(self.saves.iterdir()):
            t = p.stat().st_mtime_ns - 300 * 10 ** 9
            os.utime(p, ns=(t, t))

    def rotate(self, endings):
        """_autosave_tmp becomes _autosave_0, 0 becomes 1, ... for the files of these endings."""
        for x in endings:
            for a, b in (("2", "3"), ("1", "2"), ("0", "1"), ("tmp", "0")):
                p = self.saves / f"_autosave_{a}{x}"
                if p.exists():
                    os.replace(p, self.saves / f"_autosave_{b}{x}")
                elif b != "0":
                    (self.saves / f"_autosave_{b}{x}").unlink(missing_ok=True)

    def do_halfprune(self):
        have = [b for k, b in self.look_backups().items() if k[0] == "new" and b.path.is_dir() and self.goes_next(b)]
        how = ("kill", f"prune:c{self.rng.randint(1, 8)}", None) if have else None
        self.after(self.command("now", "start", how=how, writes=True))

    def do_badlist(self):
        b = self.pick_backup()
        if b is None or not b.path.is_dir():
            return self.do_backup()
        (b.path / "backup.json").write_text("{")
        self.bad.add((b.folder, b.name))
        if self.command("verify", b.name if not self.p.saves else self.full_name(b)).code == 0:
            self.lost(f"verify says the damaged backup {b.name} is OK")

    # -- the whole scenario

    def go(self):
        self.dir.mkdir(parents=True)
        self.setup()
        names = [a for a in self.only if not self.p.missing(a)]
        for _ in range(self.rng.randint(4, 12)):
            a = self.rng.choices(names, [WEIGHT.get(x, 1) for x in names])[0]
            self.tick()
            self.note(f"{a}:")
            self.done[a] += 1
            getattr(self, f"do_{a}")()
        self.note("the end: a stop, a start, a backup, a restore")
        self.stop()
        self.start()
        self.next_backup()
        b = self.pick_backup()
        if "restore" in self.p.commands:
            res = self.command("world", "restore", self.full_name(b), "--new", "--id", "last", "--json")
            self.current["last"] = b.content
            if res.code:
                self.lost(f"the restore was refused: {res.json.get('message')}")
        else:
            out = self.dir / "last"
            self.command("extract", b.name, str(out))
            if set_of({p.name[p.name.index("."):]: sha(p.read_bytes()) for p in out.iterdir()}) != b.content:
                self.lost("the unpacked backup is not what the backup holds")
        self.check_saves(self.look_saves()[1])


COUNT_TO = ""  # a file: every command writes how many steps it took there (to choose the numbers for mishap)


def run_one(program, number, base, only):
    """One scenario: (number, "" or what was lost, its folder, what was done)."""
    s = Scenario(program, number, base, only)
    try:
        s.go()
        why = ""
    except Lost as err:
        why = str(err)
    except Ended:
        why = "ended"
    except Exception as err:  # noqa: BLE001 - a mistake in this runner must not pass as a good scenario
        import traceback
        why = f"the runner itself failed: {type(err).__name__}: {err}"
        s.note(traceback.format_exc())
    if ENDING.is_set():  # its commands were ended with the runner: that says nothing
        shutil.rmtree(s.dir, ignore_errors=True)
        raise Ended
    if why:
        (s.dir / "steps.txt").write_text(f"scenario {number}\n" + "\n".join(s.log_lines) + f"\nLOST: {why}\n")
    else:
        shutil.rmtree(s.dir)
    return number, why, s.dir, s.done


def run_many(program, base, seed, count=None, seconds=None, jobs=4, only=ACTIONS, max_failures=MAX_FAILURES,
             tell=lambda *_: None):
    """Scenarios SEED, SEED+1, ... on JOBS threads (each waits for its processes most of the time). Returns
    (how many ran, [failures as run_one gives them], what was done)."""
    t0, ran, failed, done, n = time.monotonic(), 0, [], Counter(), seed
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        todo = set()
        try:
            while True:
                while (len(todo) < jobs and (count is None or n < seed + count) and len(failed) < max_failures
                       and (seconds is None or time.monotonic() - t0 < seconds)):
                    todo.add(pool.submit(run_one, program, n, base, only))
                    n += 1
                if not todo:
                    return ran, failed, done
                ready, todo = concurrent.futures.wait(todo, return_when=concurrent.futures.FIRST_COMPLETED)
                for f in ready:
                    r = f.result()
                    ran += 1
                    done.update(r[3])
                    if r[1]:
                        failed.append(r)
                        tell(r)
        except BaseException:
            end_all()
            raise


def main(argv):
    global COUNT_TO
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="More: the top of this file.")
    here = Path(__file__).resolve().parent.parent
    ap.add_argument("--dsp-backup", default=str(here / "bin" / "dsp-backup"), metavar="PATH")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="scenarios at once (default: up to 4)")
    ap.add_argument("--count", type=int, help="how many scenarios")
    ap.add_argument("--seconds", type=float, help="start no new one after this time (default: 60, without --count)")
    ap.add_argument("--seed", type=int, help="the first scenario's number (default: a new one every time)")
    ap.add_argument("--only", default="", metavar="ACTIONS", help="only these actions, with commas between")
    ap.add_argument("--dir", help="where the scenario folders go")
    ap.add_argument("--list", action="store_true", help="the actions")
    ap.add_argument("--plain", action="store_true", help="without compression and small disks, as on GitHub's machines")
    ap.add_argument("--reached", action="store_true", help="at the end, what was killed or held where, and how often")
    ap.add_argument("--steps", metavar="FILE", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.dir:
        Path(a.dir).mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = os.path.abspath(a.dir)
    if not os.path.isfile(a.dsp_backup):
        ap.error(f"there is no {a.dsp_backup}; name another one with --dsp-backup")
    program = Program(a.dsp_backup, a.plain)
    if a.list:
        for x in ACTIONS:
            print(f"{x:<9} {program.missing(x)}".rstrip())
        return 0
    only = tuple(x for x in re.split(r"[\s,]+", a.only) if x) or ACTIONS
    unknown = [x for x in only if x not in ACTIONS]
    if unknown:
        ap.error(f"no action {unknown[0]}; there are: {', '.join(ACTIONS)}")
    for x in only:
        if program.missing(x):
            print(f"Skipped: {x} ({program.missing(x)})")
    if all(program.missing(x) for x in only):
        ap.error("nothing is left to run")
    if not program.zstd:
        print("Skipped: compressed backups" + ("" if a.plain else " (this Python has no compression.zstd; 3.14 has)"))
    COUNT_TO = os.path.abspath(a.steps) if a.steps else ""
    seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 10 ** 9)
    seconds = a.seconds if a.seconds is not None else None if a.count else 60
    base = Path(tempfile.mkdtemp(prefix="dsp-torture-")).resolve()
    print(f"Scenarios from number {seed}, {a.jobs} at once, in {base}", flush=True)
    t0 = time.monotonic()

    def tell(r):
        again = f"python3 {sys.argv[0]} --seed {r[0]} --count 1" + (f" --only {','.join(only)}" if a.only else "") \
            + (" --plain" if not program.zstd and not program.disk else "") \
            + (f" --dir {a.dir}" if a.dir else "") + (f" --dsp-backup {a.dsp_backup}" if program.path != str(here / "bin" / "dsp-backup") else "")
        print(f"FAIL scenario {r[0]}: {r[1]}\n  again:  {again}\n  folder: {r[2]} (steps.txt says what was done)",
              flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        ran, failed, done = run_many(program, base, seed, a.count, seconds, max(1, a.jobs), only, tell=tell)
    except KeyboardInterrupt:
        print("Stopped.")
        return 130
    finally:
        if not any(base.iterdir()):
            base.rmdir()
    acts = ", ".join(f"{done[x]} {x}" for x in ACTIONS if done[x])
    print(f"{ran} scenarios in {time.monotonic() - t0:.0f} s: {done['commands']} commands ({acts}); of these "
          f"{done['kill'] + done['tear'] + done['all']} killed, {done['term']} asked to stop, "
          f"{done['full']} with a full disk, {done['stop']} with something else in between")
    if a.reached:
        for x in sorted(x for x in done if ": " in x):
            print(f"{done[x]:>6}  {x}")
        print(f"{done['too late']:>6}  commands ended before the step where something was to happen")
    if failed:
        print(f"{len(failed)} of them lost something (the numbers are above).")
        return 1
    if not ran:
        print("No scenario was run.")
        return 1
    print("Nothing was lost.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
