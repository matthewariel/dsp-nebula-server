#!/usr/bin/env python3
"""Offline checks for bin/dsp-backup: save headers, when an autosave counts as finished, the save set, writing,
reading and restoring backups, keeping the newest N, the disk checks, the worker's stop, and the keeper's backup
and update steps (with stand-ins for the clock, the players and dsp-mods). Worlds: the full header parser, world ids,
migration from 1.0, the import folder, world apply (happy path, a failure injected at each step, a stop after each
journal step, then resume), switch back and needs attention, SAVE once per value, per-world backups and prune,
trash, restore, the JSON commands, and the request plus SIGHUP against a stand-in server.sh. Moving old backups: killed
at every file operation, two paths to one folder, no room, and a scheduled backup that waits. The mecha in an imported
save, with made-up .dsv and .server files, and one import at a time.
Compression needs Python 3.14 (compression.zstd, as in the image); with an older Python those checks are skipped.
Usage: python3 tests/test_backup.py"""
import hashlib
import importlib.machinery
import importlib.util
import io
import itertools
import json
import random
import re
import os
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PATH = str(Path(__file__).resolve().parent.parent / "bin" / "dsp-backup")
_loader = importlib.machinery.SourceFileLoader("dsp_backup", PATH)
bk = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_backup", _loader))
_loader.exec_module(bk)
HAVE_ZSTD = bk.zstd is not None
needs_zstd = unittest.skipUnless(HAVE_ZSTD, "no compression.zstd in this Python (3.14 has it; the image does)")


def dsv(path, size=4096, tick=1000, utc=638000000000000000, hv=7, complete=True, version=(0, 10, 35, 29659)):
    """A save file with the game's header (GameSave.SaveCurrentGame): VFSAVE, length, header version, flags,
    game version, tick, save time; then filler that compresses well."""
    flags = b"\0" * (2 if hv >= 7 else 0) + b"\0" * (1 if hv >= 8 else 0)
    head = b"VFSAVE" + struct.pack("<qi", size if complete else 0, hv) + flags + struct.pack("<4i", *version) \
        + struct.pack("<qq", tick, utc)
    body = (b"factory" * (size // 7 + 1))[: size - len(head)]
    Path(path).write_bytes(head + body)
    old = time.time() - 60
    os.utime(path, (old, old))
    return Path(path)


def quiet(fn, *a, **k):
    err = io.StringIO()
    with redirect_stderr(err):
        r = fn(*a, **k)
    return r, err.getvalue()


def wait_for(ready, seconds=30):
    """Until READY() is true; a test that waits for longer fails."""
    end = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > end:
            raise AssertionError("waited in vain")
        time.sleep(0.02)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.saves, self.backups = base / "Save", base / "backups"
        self.saves.mkdir()
        self.backups.mkdir()
        self.env = {"DSP_SAVES": str(self.saves), "DSP_BACKUPS": str(self.backups),
                    "DSP_BACKUP_STATE": str(base / "state.json"), "BACKUP_COMPRESSION": "2", "BACKUP_KEEP": "12",
                    "DSP_DATA": str(base / "data"), "DSP_WORLDS": str(base / "saves"),
                    "DSP_GAME_DIR": str(base / "game"), "DSP_SERVER_PIDFILE": str(base / "server.pid"),
                    "DSP_OLD_BACKUPS": str(base / "old"), "DSP_LAST_LEFT_FILE": str(base / "last-left"),
                    # CI also runs these as root in the image: no switch to PUID for the CLI runs (drop_root)
                    "DSP_BACKUP_AS_ROOT": "1"}
        self.old_env = dict(os.environ)
        os.environ.update(self.env)
        # Not in this process: it cannot be undone, and the rest of the tests would run at idle priority.
        self.priority = []
        p = mock.patch.object(bk, "lower_priority", lambda: self.priority.append(1))
        p.start()
        self.addCleanup(p.stop)
        # Plenty of room unless a test says otherwise.
        self.real_free, self.real_disk = bk.free_bytes, bk.disk_bytes
        bk.free_bytes = lambda path: 500 * bk.GB
        bk.disk_bytes = lambda path: 1000 * bk.GB

    def tearDown(self):
        bk.free_bytes, bk.disk_bytes = self.real_free, self.real_disk
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def cfg(self, **env):
        os.environ.update({k: str(v) for k, v in env.items()})
        return bk.Config()

    def save(self, stem="_autosave_0", sidecars=(".server", ".moddsv"), **kw):
        dsv(self.saves / f"{stem}.dsv", **kw)
        for ext in sidecars:
            (self.saves / f"{stem}{ext}").write_bytes(b"side" + ext.encode())
            old = time.time() - 60
            os.utime(self.saves / f"{stem}{ext}", (old, old))
        return stem


class Header(Base):
    def test_fields(self):
        h = bk.read_header(dsv(self.saves / "a.dsv", size=5000, tick=42, utc=99))
        self.assertEqual(h, {"complete": True, "version": "0.10.35.29659", "tick": 42, "utc": 99, "size": 5000})

    def test_header_version_8_has_one_more_flag(self):
        h = bk.read_header(dsv(self.saves / "a.dsv", hv=8, tick=7, utc=8))
        self.assertEqual((h["version"], h["tick"], h["utc"]), ("0.10.35.29659", 7, 8))

    def test_incomplete_and_not_a_save(self):
        self.assertFalse(bk.read_header(dsv(self.saves / "a.dsv", complete=False))["complete"])
        p = dsv(self.saves / "b.dsv")
        with open(p, "ab") as f:
            f.write(b"more")  # longer than its header says: still being written over
        self.assertFalse(bk.read_header(p)["complete"])
        (self.saves / "c.dsv").write_bytes(b"PK\x03\x04 not a save at all, but long enough to read")
        self.assertIsNone(bk.read_header(self.saves / "c.dsv"))
        self.assertIsNone(bk.read_header(self.saves / "missing.dsv"))

    def test_real_save_layout(self):
        """The header of a real save: VFSAVE, length = size, header version 7 (checked on weaver16, 2026-12-19)."""
        p = dsv(self.saves / "w.dsv", size=10000, tick=90748945, utc=638889537520000000, version=(0, 10, 32, 25783))
        h = bk.read_header(p)
        self.assertEqual((h["version"], h["tick"]), ("0.10.32.25783", 90748945))


class GameSpeed(Base):
    """The Server tab's game speed: ticks between the two newest autosaves of this run, over their times."""

    def at(self, name, tick, t, **kw):
        p = dsv(self.saves / f"{name}.dsv", tick=tick, **kw)
        os.utime(p, (t, t))
        return p

    def test_from_the_two_newest_autosaves(self):
        t = time.time() - 3600
        self.assertEqual(bk.game_speed(self.saves)["ups"], None)  # nothing yet
        self.at("_autosave_1", 60_000, t)
        r = bk.game_speed(self.saves)
        self.assertEqual((r["ups"], r["paused"], r["at"]), (None, False, int(t)))  # one autosave: not known yet
        self.at("_autosave_0", 60_000 + 480 * 60, t + 480)  # 8 minutes at full speed
        self.at("_autosave_2", 1_000, t - 480)  # older: not used
        r = bk.game_speed(self.saves)
        self.assertEqual((r["ups"], r["paused"], r["from"]), (60.0, False, ["_autosave_0", "_autosave_1"]))
        self.at("_autosave_0", 60_000 + 480 * 30, t + 480)  # half speed
        self.assertEqual(bk.game_speed(self.saves)["ups"], 30.0)

    def test_paused_and_this_run_only(self):
        t = time.time() - 3600
        self.at("_autosave_1", 5_000, t)
        self.at("_autosave_0", 5_000, t + 480)  # the ticks did not move: paused
        r = bk.game_speed(self.saves)
        self.assertEqual((r["ups"], r["paused"]), (0.0, True))
        # Saves from before the game had loaded (SINCE) do not count; then _lastexit_ of this run does.
        self.at("_lastexit_", 5_000 + 600 * 60, t + 1080)
        self.assertEqual(bk.game_speed(self.saves, since=t + 500)["ups"], None)  # only _lastexit_ is of this run
        r = bk.game_speed(self.saves, since=t + 400)
        self.assertEqual((r["ups"], r["from"]), (60.0, ["_lastexit_", "_autosave_0"]))
        self.assertEqual(bk.game_speed(self.saves)["from"], ["_autosave_0", "_autosave_1"])  # no SINCE: no _lastexit_

    def test_incomplete_close_or_older_saves_say_nothing(self):
        t = time.time() - 3600
        self.at("_autosave_1", 5_000, t)
        self.at("_autosave_0", 9_000, t + 480, complete=False)  # being written
        self.assertEqual(bk.game_speed(self.saves)["ups"], None)
        self.at("_autosave_0", 9_000, t + 5)  # too close to tell
        self.assertEqual(bk.game_speed(self.saves)["ups"], None)
        self.at("_autosave_0", 1_000, t + 480)  # an older save was loaded in between
        self.assertEqual(bk.game_speed(self.saves)["ups"], None)

    def test_headers_only(self):
        t = time.time() - 3600
        self.at("_autosave_1", 0, t, size=3 << 20)
        self.at("_autosave_0", 480 * 60, t + 480, size=3 << 20)
        real_open, sizes = open, []

        class Spy:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()

            def read(self, n=-1):
                b = self.f.read(n)
                sizes.append(len(b))
                return b

            def fileno(self):
                return self.f.fileno()
        bk.open = lambda path, mode="r", *a, **k: Spy(real_open(path, mode, *a, **k))
        try:
            self.assertEqual(bk.game_speed(self.saves)["ups"], 60.0)
        finally:
            del bk.open
        self.assertTrue(sizes and max(sizes) <= 64, sizes)


class ServerLog(unittest.TestCase):
    def test_log_lines_go_to_the_file_when_set(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "server.log"
            old = os.environ.pop("DSP_LOG_FILE", None)
            try:
                quiet(bk.log, "no file set")
                self.assertFalse(f.exists())
                os.environ["DSP_LOG_FILE"] = str(f)
                quiet(bk.log, "Backups: one line")
                self.assertRegex(f.read_text(), r"^\[\d\d:\d\d:\d\d\] Backups: one line\n$")
                f.write_bytes(b"x" * (bk.LOG_MAX + 1))  # past the limit: moved to .1, a new file begins
                quiet(bk.log, "after")
                self.assertEqual((f.with_name("server.log.1").stat().st_size, f.read_text()[-6:]), (bk.LOG_MAX + 1, "after\n"))
                os.environ["DSP_LOG_FILE"] = str(Path(d) / "missing" / "server.log")
                quiet(bk.log, "never fails")
            finally:
                os.environ.pop("DSP_LOG_FILE", None)
                if old is not None:
                    os.environ["DSP_LOG_FILE"] = old


class SaveSet(Base):
    def test_set_and_links(self):
        self.save("x", sidecars=(".server", ".moddsv", ".dsv.frugalframefactory"))
        self.save("x.y", sidecars=(".server",))  # a longer save name is another save
        (self.saves / "x.txt").mkdir()
        os.symlink(self.saves / "x.dsv", self.saves / "seed.dsv")
        names = [p.name for p in bk.save_set(self.saves, "x")]
        self.assertEqual(names, ["x.dsv", "x.dsv.frugalframefactory", "x.moddsv", "x.server"])
        self.assertEqual(bk.save_set(self.saves, "seed"), [])  # a link: the lab's seed saves
        self.assertEqual([p.name for p in bk.save_set(self.saves, "x.y")], ["x.y.dsv", "x.y.server"])

    def test_newest(self):
        self.save("old")
        dsv(self.saves / "new.dsv")
        os.utime(self.saves / "new.dsv")
        os.symlink(self.saves / "old.dsv", self.saves / "linked.dsv")
        dsv(self.saves / "_autosave_tmp.dsv")
        os.utime(self.saves / "_autosave_tmp.dsv", (time.time() + 9, time.time() + 9))
        self.assertEqual(bk.newest_save(self.saves), "new")
        self.assertEqual(bk.newest_save(self.saves / "none"), "")
        dsv(self.saves / "cut.dsv", complete=False)
        os.utime(self.saves / "cut.dsv")
        self.assertEqual(bk.newest_save(self.saves), "new")  # an incomplete one is passed over


def truncated(path, size=4096, written=1500):
    """An exit save cut short: FileMode.Create emptied the file, the game wrote part of it, and the header's length
    (written last) is still 0."""
    p = dsv(path, size=size, complete=False)
    with open(p, "r+b") as f:
        f.truncate(written)
    return p


class ExitSave(Base):
    """A stop cut short (Unraid's 10 s default) leaves _lastexit_ truncated: the next start must not load it, and the
    earlier exit save must still be there."""

    def age(self, stem, seconds_ago):
        t = time.time() - seconds_ago
        for p in self.saves.glob(f"{stem}.*"):
            os.utime(p, (t, t))

    def pick(self, *args):
        out = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(out):
            rc, err = quiet(bk.main, ["pick", *args])
        return rc, out.getvalue().strip(), err

    def test_truncated_exit_save_is_skipped(self):
        self.save("_autosave_0", tick=500)
        self.age("_autosave_0", 300)
        truncated(self.saves / "_lastexit_.dsv")
        (self.saves / "_lastexit_.server").write_bytes(b"REV new players")  # Nebula writes it first
        rc, stem, err = self.pick()
        self.assertEqual((rc, stem), (0, "_autosave_0"))
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("Saves: skipped _lastexit_.dsv, incomplete: the game had not finished writing it", err)
        self.assertIn("Loading _autosave_0 instead, the newest complete save. _lastexit_.dsv is left as it is.", err)
        self.assertEqual((self.saves / "_lastexit_.dsv").stat().st_size, 1500)  # nothing renamed or deleted
        self.assertTrue((self.saves / "_lastexit_.server").exists())

    def test_the_exit_save_with_the_players_wins(self):
        """After an error the game saves once more while closing, without Nebula's .server file: that newer save must
        never take the place of the exit save of the same moment, which has the players."""
        now = time.time()

        def put(stem, tick, at, server=None):
            p = dsv(self.saves / f"{stem}.dsv", tick=tick)
            os.utime(p, (now + at, now + at))
            s = self.saves / f"{stem}.server"
            s.unlink(missing_ok=True)
            if server is not None:
                s.write_bytes(stem.encode())
                os.utime(s, (now + server, now + server))

        def picks():
            return bk.pick_save(self.saves)[0], bk.newest_save(self.saves), bk.newest_complete(self.saves)
        put("_autosave_0", 40000, -400, -400)
        put("_lastexit_", 50000, -20, -20)
        put("_autosave_errored", 50060, -10)                  # no .server at all
        self.assertEqual(picks(), ("_lastexit_",) * 3)
        self.assertIn("without the players", bk.pick_save(self.saves)[1][0][1])
        put("_autosave_errored", 50060, -10, -300)            # the .server of its autosave 5 minutes before
        self.assertEqual(picks(), ("_lastexit_",) * 3)
        put("_autosave_errored", 50060, -10, -10)             # written with its own players: the newest wins
        self.assertEqual(picks(), ("_autosave_errored",) * 3)
        put("_autosave_errored", 50000 + 60 * 60 * 20, -10)   # 20 minutes further on: progress counts more
        self.assertEqual(picks(), ("_autosave_errored",) * 3)
        put("_autosave_errored", 50060, -10)
        put("named", 50060, -5)                               # any other newest save is taken as it is
        self.assertEqual(picks(), ("named",) * 3)
        (self.saves / "named.dsv").unlink()
        put("_lastexit_", 50000, -20 - 3600, -20 - 3600)      # not of this stop
        self.assertEqual(picks(), ("_autosave_errored",) * 3)
        put("_lastexit_", 50000, -20, -20)                    # an exit save cut short never wins
        dsv(self.saves / "_lastexit_.dsv", tick=50000, complete=False)
        self.assertEqual(picks(), ("_autosave_errored",) * 3)

    def test_newest_complete_wins_and_links_count(self):
        self.save("_autosave_0")
        self.age("_autosave_0", 300)
        target = dsv(self.saves.parent / "seed-src.dsv")  # the lab links its seed saves in from elsewhere
        os.symlink(target, self.saves / "seed.dsv")
        old = time.time() - 900
        os.utime(target, (old, old))
        self.assertEqual(self.pick(), (0, "_autosave_0", ""))  # a link counts with its file's time
        os.utime(target)
        self.assertEqual(self.pick(), (0, "seed", ""))
        # A crash between an autosave and its rename: the game's -load-latest would load it, so does pick.
        dsv(self.saves / "_autosave_tmp.dsv")
        os.utime(self.saves / "_autosave_tmp.dsv", (time.time() + 5, time.time() + 5))
        self.assertEqual(self.pick()[1], "_autosave_tmp")

    def test_nothing_complete_stops_the_start(self):
        truncated(self.saves / "_lastexit_.dsv")
        (self.saves / "x.dsv").write_bytes(b"not a save")
        rc, stem, err = self.pick()
        self.assertEqual((rc, stem), (2, ""))
        self.assertIn("Saves: skipped x.dsv, not a DSP save", err)
        self.assertIn("ERROR: no save in the Save folder is complete", err)
        shutil.rmtree(self.saves)
        self.saves.mkdir()
        self.assertEqual(self.pick()[:2], (1, ""))  # no save at all: a new game

    def test_named_save(self):
        self.save("mine")
        self.assertEqual(self.pick("mine"), (0, "mine", ""))
        self.assertEqual(self.pick("mine.dsv"), (0, "mine", ""))
        self.assertEqual(self.pick("absent"), (0, "absent", ""))  # the game says it cannot find it, as before
        self.age("mine", 300)
        truncated(self.saves / "_lastexit_.dsv")
        rc, stem, err = self.pick("_lastexit_")
        self.assertEqual((rc, stem), (2, ""))
        self.assertIn("ERROR: SAVE names _lastexit_, and _lastexit_.dsv is incomplete", err)
        self.assertIn("The newest complete save is mine: set SAVE to it, or clear SAVE to load it.", err)

    def test_keep_exit_renames_the_set(self):
        self.save("_lastexit_", tick=900, sidecars=(".server", ".moddsv"))
        self.save("_lastexit_prev", tick=100, sidecars=(".server", ".old-mod"))
        self.assertEqual(quiet(bk.main, ["keep-exit"]), (0, ""))
        names = sorted(p.name for p in self.saves.iterdir())
        self.assertEqual(names, ["_lastexit_prev.dsv", "_lastexit_prev.moddsv", "_lastexit_prev.server"])
        self.assertEqual(bk.read_header(self.saves / "_lastexit_prev.dsv")["tick"], 900)
        self.assertEqual((self.saves / "_lastexit_prev.server").read_bytes(), b"side.server")
        self.assertEqual(quiet(bk.main, ["keep-exit"]), (0, ""))  # nothing to keep: nothing happens

    def test_keep_exit_killed_halfway_is_finished_at_the_next_start(self):
        """Killed before any of its steps: the start still loads the newest exit save, with its own players' file."""
        class Killed(BaseException):
            pass
        for at in range(1, 7):
            for p in self.saves.iterdir():
                p.unlink()
            self.save("_lastexit_prev", tick=100, sidecars=())
            for ext in (".server", ".old-mod"):
                (self.saves / f"_lastexit_prev{ext}").write_bytes(b"of the older save")
            self.age("_lastexit_prev", 3600)
            self.save("_lastexit_", tick=900, sidecars=(".server", ".moddsv"))
            steps = []

            def step(real):
                def run(*a, **k):
                    steps.append(1)
                    if len(steps) == at:
                        raise Killed
                    return real(*a, **k)
                return run
            with mock.patch.object(bk.os, "replace", step(os.replace)), \
                    mock.patch.object(bk.Path, "unlink", step(Path.unlink)):
                try:
                    bk.keep_exit(self.saves)
                except Killed:
                    pass
            stem = self.pick()[1]
            self.assertEqual(bk.read_header(self.saves / f"{stem}.dsv")["tick"], 900, at)
            self.assertEqual({p.name[len(stem):]: p.read_bytes() for p in bk.save_set(self.saves, stem) if p.suffix != ".dsv"},
                             {".server": b"side.server", ".moddsv": b"side.moddsv"}, at)
        self.assertEqual(len(steps), 5)  # the last round was not killed

    def test_an_exit_save_cut_short_before_its_dsv_keeps_its_file(self):
        """Nebula had written the new _lastexit_.server and the game no .dsv yet: that file is not _lastexit_prev's."""
        self.save("_lastexit_prev", tick=900)
        (self.saves / "_lastexit_.server").write_bytes(b"new")
        self.assertEqual(self.pick()[1], "_lastexit_prev")
        self.assertEqual((self.saves / "_lastexit_prev.server").read_bytes(), b"side.server")
        self.assertEqual((self.saves / "_lastexit_.server").read_bytes(), b"new")

    def test_a_later_exit_save_without_its_dsv_gives_nothing_to_the_one_before(self):
        """The same, and _lastexit_prev has no file of that kind: still not its players, nor its mod's file."""
        for have, late in (((), ".server"), ((".server",), ".moddsv")):
            for p in self.saves.iterdir():
                p.unlink()
            self.save("_lastexit_prev", tick=900, sidecars=have)
            self.age("_lastexit_prev", 60)
            (self.saves / f"_lastexit_{late}").write_bytes(b"of a later save")
            self.assertEqual(self.pick()[1], "_lastexit_prev")
            quiet(bk.main, ["keep-exit"])
            self.assertEqual({p.name for p in bk.save_set(self.saves, "_lastexit_prev")},
                             {f"_lastexit_prev{x}" for x in (".dsv", *have)})
            self.assertEqual((self.saves / f"_lastexit_{late}").read_bytes(), b"of a later save")

    def test_keep_exit_leaves_a_good_prev_for_a_broken_exit_save(self):
        self.save("_lastexit_prev", tick=100)
        truncated(self.saves / "_lastexit_.dsv")
        rc, err = quiet(bk.main, ["keep-exit"])
        self.assertEqual(rc, 0)
        self.assertIn("Saves: _lastexit_ is incomplete; the earlier exit save stays as _lastexit_prev", err)
        self.assertEqual(bk.read_header(self.saves / "_lastexit_prev.dsv")["tick"], 100)
        self.assertTrue((self.saves / "_lastexit_.dsv").exists())

    def test_cut_short_stop_end_to_end(self):
        """The case from Unraid: an idle server (no autosave since its start) stopped with a 10 s time-out."""
        self.save("_autosave_0", tick=500)
        self.age("_autosave_0", 3600)
        self.save("_lastexit_", tick=800)  # the good exit save of the stop before
        self.age("_lastexit_", 1800)
        quiet(bk.main, ["keep-exit"])  # save_and_stop, before it asks the game to save
        truncated(self.saves / "_lastexit_.dsv")  # the game, killed partway through its exit save
        (self.saves / "_lastexit_.server").write_bytes(b"REV")
        rc, stem, err = self.pick()
        self.assertEqual((rc, stem), (0, "_lastexit_prev"))  # the last good exit save, not the older autosave
        self.assertIn("Loading _lastexit_prev instead", err)
        self.assertEqual(bk.read_header(self.saves / "_lastexit_prev.dsv")["tick"], 800)
        self.assertEqual((self.saves / "_lastexit_prev.server").read_bytes(), b"side.server")  # its own players
        # The next stop, cut short again: the broken _lastexit_ is not kept over the good _lastexit_prev.
        quiet(bk.main, ["keep-exit"])
        truncated(self.saves / "_lastexit_.dsv", written=10)
        self.assertEqual(self.pick()[1], "_lastexit_prev")
        # A stop that finishes: its exit save is complete and the newest, and is loaded.
        quiet(bk.main, ["keep-exit"])
        self.save("_lastexit_", tick=1200)
        os.utime(self.saves / "_lastexit_.dsv")
        self.assertEqual(self.pick(), (0, "_lastexit_", ""))
        # Backups and RESTORE use the same rule for the newest save.
        self.assertEqual(bk.newest_save(self.saves), "_lastexit_")


class Settled(Base):
    def test_rules(self):
        s = bk.Settle(self.saves)
        now = time.time()
        self.assertIsNone(s.poll(now))  # nothing there
        self.save()
        self.assertIsNone(s.poll(now))  # first look: not yet known to be unchanged
        got = s.poll(now)
        self.assertIsNotNone(got)
        self.assertEqual([p.name for p in got[0]], ["_autosave_0.dsv", "_autosave_0.moddsv", "_autosave_0.server"])
        # 1. an autosave under way (its temporary files exist)
        (self.saves / "_autosave_tmp.server").write_bytes(b"x")
        self.assertIsNone(s.poll(now))
        self.assertIsNone(s.poll(now))
        # One a kill or a crash left there an hour ago is no autosave under way: a backup would wait for it for ever.
        self.assertTrue(bk.saving_now(self.saves))
        os.utime(self.saves / "_autosave_tmp.server", (now - 3600, now - 3600))
        self.assertFalse(bk.saving_now(self.saves))
        (self.saves / "_autosave_tmp.server").unlink()
        s.poll(now)
        self.assertIsNotNone(s.poll(now))
        # 3. a file changed between two looks, or changed less than 10 s ago
        os.utime(self.saves / "_autosave_0.moddsv")
        self.assertIsNone(s.poll(now))
        self.assertIsNone(s.poll(now))
        self.assertIsNotNone(s.poll(now + 11))
        # 2. the header says it is not complete
        self.save(complete=False)
        s.poll(now)
        self.assertIsNone(s.poll(now))

    def test_errored_autosave(self):
        """After an error the game writes every autosave over _autosave_errored in place (no _autosave_tmp, no
        rename): the newer of _autosave_0 and _autosave_errored is the one backed up."""
        s = bk.Settle(self.saves)
        now = time.time()
        self.save()
        self.save("_autosave_errored", tick=5)
        os.utime(self.saves / "_autosave_errored.dsv", (now - 30, now - 30))
        s.poll(now)
        got = s.poll(now)
        self.assertEqual(s.stem, "_autosave_errored")
        self.assertEqual([p.name for p in got[0]],
                         ["_autosave_errored.dsv", "_autosave_errored.moddsv", "_autosave_errored.server"])
        # Written over again: its header is incomplete while the game writes, which counts as a save under way.
        dsv(self.saves / "_autosave_errored.dsv", complete=False)
        os.utime(self.saves / "_autosave_errored.dsv", (now - 2, now - 2))
        self.assertTrue(bk.saving_now(self.saves, now))
        self.assertIsNone(s.poll(now))
        self.assertIsNone(s.poll(now))
        # An incomplete one older than a minute (a crash mid-write) does not hold backups back forever.
        self.assertFalse(bk.saving_now(self.saves, now + 120))
        # A newer _autosave_0 (the game restarted without the error) is chosen again.
        self.save("_autosave_errored", tick=6)
        os.utime(self.saves / "_autosave_errored.dsv", (now - 30, now - 30))
        self.save(tick=9)
        os.utime(self.saves / "_autosave_0.dsv", (now - 15, now - 15))
        s.poll(now)
        self.assertEqual(s.stem, "_autosave_0")
        self.assertIsNotNone(s.poll(now))


class Retention(Base):
    def make(self, name, kind="file"):
        p = self.backups / (name + (".tar.zst" if kind == "file" else ""))
        p.write_bytes(b"x") if kind == "file" else p.mkdir()
        return p

    def test_keep_newest_and_one_update(self):
        names = [f"2026-12-{d:02d}_10-00-00_hourly__autosave_0" for d in range(1, 9)]
        for n in names:
            self.make(n)
        self.make("2026-12-01_09-00-00_update__lastexit_")
        self.make("2026-12-02_09-00-00_update__lastexit_")
        self.make("2026-12-03_09-00-00_start_mysave", kind="dir")
        self.make("2026-12-09_09-00-00_restore_x")
        foreign = [self.backups / "my-own-copy.tar.zst", self.backups / "notes.txt", self.backups / "2026-12-01_old"]
        for f in foreign:
            f.write_text("mine")
        gone = bk.prune(self.cfg(BACKUP_KEEP=3))
        left = sorted(e[0] for e in bk.entries(self.backups))
        self.assertEqual(left, ["2026-12-02_09-00-00_update__lastexit_", "2026-12-07_10-00-00_hourly__autosave_0",
                                "2026-12-08_10-00-00_hourly__autosave_0", "2026-12-09_09-00-00_restore_x"])
        self.assertEqual(len(gone), 8)
        self.assertTrue(all(f.exists() for f in foreign))

    def test_activity_has_its_own_slots(self):
        """Hours of building (an activity backup every 15 minutes) never push out the timed or start backups."""
        self.make("2026-12-01_08-00-00_start_mysave")
        for h in range(9, 12):
            self.make(f"2026-12-01_{h:02d}-00-00_hourly__autosave_0")
        acts = [f"2026-12-01_{h:02d}-{m:02d}-00_activity__autosave_0" for h in range(8, 12) for m in (15, 30, 45)]
        for n in acts:
            self.make(n)
        gone = bk.prune(self.cfg(BACKUP_KEEP=4))
        left = sorted(e[0] for e in bk.entries(self.backups))
        self.assertIn("2026-12-01_08-00-00_start_mysave", left)
        self.assertEqual([n for n in left if "_hourly_" in n], [f"2026-12-01_{h:02d}-00-00_hourly__autosave_0"
                                                                for h in range(9, 12)])
        self.assertEqual([n for n in left if "_activity_" in n], acts[-bk.ACTIVITY_KEEP:])
        self.assertEqual(sorted(gone), acts[:-bk.ACTIVITY_KEEP])

    def test_a_delete_cut_short_leaves_no_half_backup(self):
        """A plain backup is renamed before its files go; what is left of it is no backup, and the keeper removes it."""
        for d in (1, 2):
            p = self.make(f"2026-12-0{d}_10-00-00_hourly_x", kind="dir")
            (p / "x.dsv").write_bytes(b"x")

        def cut(path, *a, **k):
            if Path(path).exists():
                raise KeyboardInterrupt
        with mock.patch.object(bk.shutil, "rmtree", cut), self.assertRaises(KeyboardInterrupt):
            bk.prune(self.cfg(BACKUP_KEEP=1))
        self.assertEqual([e[0] for e in bk.entries(self.backups)], ["2026-12-02_10-00-00_hourly_x"])
        c = self.cfg(DSP_WORLD="main")  # in the root: a backup from 1.0
        left = list(self.backups.glob(".*.partial"))
        self.assertEqual(len(left), 1)
        os.utime(left[0], (time.time() - 90000,) * 2)
        bk.Keeper(c).clear_partials()
        self.assertEqual([p.name for p in self.backups.iterdir()], ["2026-12-02_10-00-00_hourly_x"])

    def test_the_backup_another_server_is_writing_stays(self):
        """Another server with the same Backups folder: what it writes now stays, what was left a day ago goes."""
        c = self.cfg(DSP_WORLD="main")
        name = "2026-12-23_10-00-00_hourly_x.tar.zst"
        for d in (self.backups / "main", self.backups / "other", self.backups):
            d.mkdir(exist_ok=True)
            for n, age in ((name, 0), (name.replace("23", "20"), 90000)):
                (d / f".{n}.partial").write_bytes(b"half")
                os.utime(d / f".{n}.partial", (time.time() - age,) * 2)
                bk.write_json(bk.meta_path(d / n), {"order": 1})
        bk.Keeper(c).clear_partials()
        self.assertEqual(sorted(str(p.relative_to(self.backups)) for p in self.backups.rglob(".*.partial")),
                         [f".{name}.partial", f"other/.{name}.partial"])
        self.assertEqual({d.name: bk.meta_path(d / name).exists() for d in (self.backups / "main", self.backups / "other")},
                         {"main": False, "other": True})

    def test_the_record_of_a_backup_that_is_not_there(self):
        """A kill between a backup's record and its first byte, or between a delete and its record's, leaves one. It goes at a
        start, once it is a day old and nothing there has that name."""
        c = self.cfg(DSP_WORLD="main")
        name = lambda n: f"2026-12-{n:02d}_10-00-00_hourly_x"
        beside = {2: name(2), 3: f"{name(3)}.tar.zst", 4: f".{name(4)}.partial", 5: f".{name(5)}.tar.zst.12ab.moving",
                  6: f".{name(6)}.deleting"}
        for folder in ("main", "other", ""):
            d = self.backups / folder
            d.mkdir(exist_ok=True)
            for n in range(1, 8):
                bk.write_json(bk.meta_path(d / name(n)), {"order": n})
                if n != 7:  # a backup that is just beginning
                    os.utime(bk.meta_path(d / name(n)), (time.time() - 90000,) * 2)
            for x in beside.values():
                (d / x).write_bytes(b"x")
            (d / ".my.meta.json").write_text("mine")
            os.utime(d / ".my.meta.json", (1, 1))
        with mock.patch.object(bk.shutil, "rmtree"), mock.patch.object(bk.time, "sleep"):
            bk.Keeper(c).clear_records()
        for folder in ("main", "other", ""):
            left = sorted(p.name for p in (self.backups / folder).glob(".*.meta.json"))
            self.assertEqual(left, [*(f".{name(n)}.meta.json" for n in range(2, 8)), ".my.meta.json"], folder)
            self.assertTrue(all((self.backups / folder / x).exists() for x in beside.values()))
        bk.meta_path(self.backups / "main" / name(2)).unlink()  # the keeper does it at its start
        (self.backups / "main" / name(2)).unlink()
        bk.write_json(bk.meta_path(self.backups / "main" / name(2)), {})
        os.utime(bk.meta_path(self.backups / "main" / name(2)), (1, 1))
        bk.Keeper(c).clear_partials()
        self.assertFalse(bk.meta_path(self.backups / "main" / name(2)).exists())

    def test_entries_match_kind(self):
        self.make("2026-12-01_10-00-00_hourly_x", kind="dir")
        (self.backups / "2026-12-01_10-00-01_hourly_y.tar.zst").mkdir()  # a folder named like an archive
        self.assertEqual([e[0] for e in bk.entries(self.backups)], ["2026-12-01_10-00-00_hourly_x"])


class Clock(Base):
    """A clock or a time zone that goes back: the new backup is still the newest, and none is written over."""

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)  # after tearDown: with the old TZ again

    def zone(self, tz):
        os.environ["TZ"] = tz
        time.tzset()

    def backup(self, tick, at=None, **env):
        self.save(tick=tick)
        c = self.cfg(**{"BACKUP_COMPRESSION": "0", "BACKUP_KEEP": "2", **env})
        with mock.patch.object(bk.time, "time", (lambda: at) if at else time.time):
            return quiet(bk.backup_set, c, "hourly", "_autosave_0")[0]

    def ticks(self):
        return sorted(json.loads((e[1] / "backup.json").read_text())["game_tick"] for e in bk.entries(self.backups))

    def forget(self, *keys):
        """The records as an older version wrote them; without KEYS there are none."""
        for p in [*self.backups.glob(".*.meta.json"), *self.backups.glob("*/backup.json")]:
            if p.name != "backup.json" and not keys:
                p.unlink()
                continue
            d = json.loads(p.read_text())
            for k in keys or ("order",):
                d.pop(k, None)
            p.write_text(json.dumps(d))

    def test_time_zone_goes_back(self):
        self.zone("XXX-10")
        t = time.time()
        self.backup(1, t - 7200)
        self.backup(2, t - 3600)
        self.zone("XXX+5")
        for tick in (3, 4, 5):
            self.assertTrue(self.backup(tick, t + tick))
            self.assertEqual(self.ticks(), [tick - 1, tick])

    def test_end_of_summer_time(self):
        self.zone("EST5EDT,M3.2.0,M11.1.0")
        first = 1793510999  # 2026-11-01 01:29:59, the first of the two
        self.backup(1, first)
        self.backup(2, first + 1200)
        self.backup(3, first + 3600 - 600)  # 01:19:59 again
        self.assertEqual(self.ticks(), [2, 3])

    def test_clock_wrong_at_boot(self):
        t = time.time()
        self.backup(1, t - 7200)
        self.backup(2, t - 3600)
        self.backup(3, 1000.0)  # 1970, until the time is set
        self.assertEqual(self.ticks(), [2, 3])
        self.backup(4, t)
        self.assertEqual(self.ticks(), [3, 4])
        self.backup(5, t + 5 * 365 * 86400)  # years ahead, then right again
        self.backup(6, t + 60)
        self.backup(7, t + 120)
        self.assertEqual(self.ticks(), [6, 7])
        before = max(bk.entry_order(e) for e in bk.entries(self.backups))
        self.backups = self.backups.with_name("another-folder")  # the ones there may be moved here later
        self.backup(8, t + 180, DSP_BACKUPS=str(self.backups))
        self.assertGreater(bk.entry_order(bk.entries(self.backups)[0]), before)

    def test_backups_from_before_there_was_an_order(self):
        """1.1.0: "created" (UTC) is in the record. The one written last is the newest, whatever the names say."""
        self.zone("XXX-10")
        self.backup(1)
        self.zone("XXX+5")
        self.backup(2, BACKUP_KEEP="3")
        for p in self.backups.glob(".*.meta.json"):  # an hour apart, as the timed ones are
            d = json.loads(p.read_text())
            if d["game_tick"] == 1:
                d["created"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
            p.write_text(json.dumps(d))
        self.forget("order")
        self.backup(3)
        self.assertEqual(self.ticks(), [2, 3])

    def test_archives_from_1_0_have_only_their_own_time(self):
        now = time.time()
        self.zone("XXX+5")

        def make(name, written):
            p = self.backups / f"{name}.tar.zst"
            p.write_bytes(b"x")
            os.utime(p, (written, written))
        named = lambda t, h: time.strftime("%Y-%m-%d_%H-%M-%S", time.gmtime(t + h * 3600)) + "_hourly_x"
        a, b = named(now - 7200, 10), named(now - 3600, -5)
        make(a, now - 7200)  # written in another time zone: its name is the later one
        make(b, now - 3600)
        self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=1)), [a])
        # A folder whose record is damaged: its oldest file's time, not the name's and not the folder's.
        d = self.backups / named(now - 3700, 3)
        d.mkdir()
        for f, t in (("x.dsv", now - 3700), ("backup.json", now)):
            (d / f).write_bytes(b"{")
            os.utime(d / f, (t, t))
        self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=1)), [d.name])
        # Copied without its time within a day: the name says more. A backup that took an hour to write has its own time.
        for hours, name in ((5, 5), (1, 0)):
            p = self.backups / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now - hours * 3600)) + "_hourly_y.tar.zst")
            p.write_bytes(b"x")
            os.utime(p, (now, now))
            self.assertAlmostEqual(bk.entry_time([e for e in bk.entries(self.backups) if e[1] == p][0]), now - name * 3600, delta=1)
            p.unlink()
        # Copied without their times: the names say more.
        make("2026-01-02_10-00-00_hourly_x", now - 20)
        make("2026-01-01_10-00-00_hourly_x", now - 10)
        self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=2)), ["2026-01-01_10-00-00_hourly_x"])

    def test_two_delete_at_once(self):
        """One that the other process deleted after it was listed, before its time was read, takes no other one's place."""
        now = time.time()
        for h in (4, 3, 2, 1):  # 1.0, in another time zone: only the file's own time is right
            p = self.backups / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now + (9 - h) * 60 + (4 == h) * 3600)) + "_hourly_x.tar.zst")
            p.write_bytes(b"x")
            os.utime(p, (now - h * 3600,) * 2)
        left = sorted(self.backups.iterdir(), key=lambda p: p.stat().st_mtime)
        real = bk.entry_order

        def order(*a):
            left[0].unlink(missing_ok=True)
            return real(*a)
        with mock.patch.object(bk, "entry_order", order):
            self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=3)), [])
        self.assertEqual(sorted(self.backups.iterdir()), sorted(left[1:]))

    def test_the_other_one_deletes_it_just_before(self):
        """Between the open and the lock: the rest is still pruned, and what called it (a restore) goes on."""
        for kind in ("dir", "file"):
            for d in (1, 2, 3, 4):
                p = self.backups / (f"2026-12-0{d}_10-00-00_hourly_x" + (".tar.zst" if kind == "file" else ""))
                p.mkdir() if kind == "dir" else p.write_bytes(b"x")
                bk.write_json(bk.meta_path(p), {"order": d})
            real, gone = bk.fcntl.flock, []

            def flock(fd, how):
                if not gone:
                    p = Path(os.readlink(f"/proc/self/fd/{fd}"))
                    gone.append(p)
                    shutil.rmtree(p) if kind == "dir" else p.unlink()
                return real(fd, how)
            with mock.patch.object(bk.fcntl, "flock", flock):
                bk.prune(self.cfg(BACKUP_KEEP=2))
            self.assertEqual(len(gone), 1)
            self.assertEqual([e[0][:10] for e in bk.entries(self.backups)], ["2026-12-04", "2026-12-03"])
            self.assertEqual(len(list(self.backups.iterdir())), 4)  # with their small records, and nothing else
            for e in bk.entries(self.backups):
                shutil.rmtree(e[1]) if kind == "dir" else e[1].unlink()
                bk.meta_path(e[1]).unlink()

    def as_1_1_0(self, name, at):
        """The backup NAME as 1.1.0 writes it at the time AT."""
        for p in (bk.meta_path(self.backups / name), self.backups / name / "backup.json"):
            d = json.loads(p.read_text())
            for k in ("order", "clock", "seen"):
                d.pop(k, None)
            d["created"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
            p.write_text(json.dumps(d))

    def newest(self):
        """The ticks of the backups, newest first."""
        return [bk.entry_meta(e)["game_tick"] for e in bk.own_entries(self.cfg())]

    def test_1_1_0_again_after_a_clock_that_was_ahead(self):
        """The orders stay ahead of the time from then on; the backups 1.1.0 makes later are newer all the same."""
        t = time.time() - 86400
        self.backup(1, t + 400 * 86400, BACKUP_KEEP="9")
        self.backup(2, t + 60, BACKUP_KEEP="9")
        self.backup(3, t + 120, BACKUP_KEEP="9")
        for tick in (4, 5, 6):
            self.as_1_1_0(self.backup(tick, t + 60 * tick, BACKUP_KEEP="9"), t + 60 * tick)
        self.assertEqual(self.newest(), [6, 5, 4, 3, 2, 1])
        self.backup(7, t + 1000, BACKUP_KEEP="3")
        self.assertEqual(self.newest(), [7, 6, 5])
        self.backup(8, t + 1100, BACKUP_KEEP="3")
        self.assertEqual(self.newest(), [8, 7, 6])

    def test_1_1_0_left_only_the_one_that_was_ahead(self):
        """1.1.0 keeps by the names: of the backups before it only the one of the clock that was ahead is left."""
        t = time.time() - 86400
        self.backup(1, t + 400 * 86400, BACKUP_KEEP="9")
        for tick in (2, 3, 4):
            self.as_1_1_0(self.backup(tick, t + 60 * tick, BACKUP_KEEP="9"), t + 60 * tick)
        self.backup(5, t + 600, BACKUP_KEEP="3")
        self.assertEqual(self.newest(), [5, 4, 3])

    def test_a_clock_that_is_behind_after_a_file_time_changed_a_little(self):
        """An archive of 1.0 moved to a disk that keeps times less exactly is still older than what was made after it."""
        t = time.time() - 7200
        p = self.backups / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(t)) + "_hourly_x.tar.zst")
        p.write_bytes(b"x")
        os.utime(p, (t, t))
        self.backup(2, t + 3600, BACKUP_KEEP="9")
        os.utime(p, (t + 0.3, t + 0.3))
        self.backup(3, 1000.0)
        self.assertEqual(self.newest(), [3, 2])

    def test_an_old_one_that_was_brought_in_without_its_record(self):
        """By hand, after newer ones were made: its own time counts, also when the orders are ahead of the time."""
        t = time.time() - 86400
        for ahead in (0, 400 * 86400):
            for e in bk.entries(self.backups):
                shutil.rmtree(e[1])
            self.backup(1, t + ahead, BACKUP_KEEP="9")
            self.backup(2, t + 300, BACKUP_KEEP="9")
            self.backup(3, t + 600, BACKUP_KEEP="9")
            self.as_1_1_0(self.backup(4, t + 900, BACKUP_KEEP="9"), t + 400)
            self.assertEqual(self.newest(), [3, 4, 2, 1])

    def test_1_1_0_before_a_clock_that_is_behind(self):
        """The first backups after the update are made with a clock that is behind: still newer than those of 1.1.0."""
        t = time.time() - 86400
        self.as_1_1_0(self.backup(1, t, BACKUP_KEEP="9"), t)
        (Path(self.tmp.name) / "state.json").unlink()
        for tick, at in ((2, 1000.0), (3, t - 3600), (4, t + 60)):
            self.backup(tick, at, BACKUP_KEEP="9")
        self.assertEqual(self.newest(), [4, 3, 2, 1])
        self.backup(5, t + 120)
        self.assertEqual(self.newest(), [5, 4])

    def test_without_its_record_and_a_name_that_is_taken(self):
        t = time.time()
        first = self.backup(1, t, BACKUP_COMPRESSION="1" if HAVE_ZSTD else "0")
        self.backup(2, t)  # the same second again: a name of its own, also next to an archive
        self.assertEqual(len(bk.entries(self.backups)), 2)
        real, calls = bk.write_json, []

        def full(*a, **k):  # the disk is full at the end of the backup
            calls.append(1)
            if len(calls) > 1:
                raise OSError(28, "No space left on device")
            return real(*a, **k)
        with mock.patch.object(bk, "write_json", full):
            last = self.backup(3, t - 5 * 365 * 86400)
        self.assertNotIn(first, [p.name for p in self.backups.iterdir()])
        self.backup(4, t - 36000)
        self.assertIn(last, [p.name for p in self.backups.iterdir()])
        self.assertEqual(self.ticks(), [3, 4])

    def test_timed_backups_go_on_when_the_clock_was_ahead(self):
        c = self.cfg(BACKUP_EVERY=60)
        now = time.time()
        bk.state_write(c, last_at=now + 10 ** 8, last_timed_at=now + 10 ** 8)
        k = bk.Keeper(c, clock=lambda: now)
        k.loaded, seen = True, []
        k.spawn = lambda reason, *_: seen.append(reason)
        k.settle.poll = lambda: ([], bk.read_header(self.saves / f"{self.save()}.dsv"))
        k.step_backup()
        self.assertEqual(seen, [])
        now += 3601
        k.step_backup()
        self.assertEqual(seen, ["hourly"])


class Disk(Base):
    def filled(self, room, *reasons, size=1000):
        """Backups of SIZE bytes each, oldest first, on a backups disk of its own with ROOM bytes more than it always keeps
        free; what is deleted comes back. Returns their names."""
        names = []
        for n, reason in enumerate(reasons):
            names.append(f"2026-12-01_10-{n:02d}-00_{reason}_x")
            (self.backups / f"{names[-1]}.tar.zst").write_bytes(b"x" * size)
        used = lambda: sum(p.stat().st_size for p in self.backups.glob("*.tar.zst"))
        all_of_it = used() + bk.GB + room
        bk.disk_bytes = lambda path: 10 * bk.GB
        bk.free_bytes = lambda path: all_of_it - used() if Path(path) == self.backups else 500 * bk.GB
        p = mock.patch.object(bk, "same_disk", lambda a, b: False)
        p.start()
        self.addCleanup(p.stop)
        return names

    def names(self):
        return sorted(e[0] for e in bk.entries(self.backups))

    def test_extra_backups_make_room_for_one_that_is_due(self):
        """The oldest ones, and no more than it takes."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(500, "activity", "hourly", "activity", "activity", "hourly")
        made, err = quiet(bk.backup_set, cfg, "hourly", stem)
        self.assertTrue(made)
        self.assertEqual(self.names(), sorted([*names[1:], made]))
        self.assertIn("removed 1 extra (after big changes) to make room, as the backups disk has only", err)

    def test_extra_backups_stay_when_they_cannot_make_room(self):
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(-500, "hourly", "activity", "activity")  # with the newest backup of all it would be enough
        made, err = quiet(bk.backup_set, cfg, "hourly", stem)
        self.assertEqual((made, self.names()), ("", names))
        self.assertIn("skipped a backup", err)

    def test_extra_backups_do_not_push_each_other_out(self):
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(500, "activity", "activity", "hourly")
        self.assertEqual((quiet(bk.backup_set, cfg, "activity", stem)[0], self.names()), ("", names))

    def test_an_extra_backup_in_use_does_not_make_room(self):
        """One that is being read, the one a restore is about to read, and the one a waiting restore was asked of."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(500, "activity", "activity", "activity", "hourly")
        path = [self.backups / f"{n}.tar.zst" for n in names]
        with mock.patch.object(bk, "asked_for", lambda cfg: names[0]), bk.being_read(path[1]):
            self.assertEqual(quiet(bk.backup_set, cfg, "hourly", stem, spare=path[2])[0], "")
            self.assertEqual(self.names(), names)
            made = quiet(bk.backup_set, cfg, "hourly", stem)[0]
        self.assertEqual(self.names(), sorted([names[0], names[1], names[3], made]))

    def test_extra_backups_whose_room_does_not_come_back(self):
        """A snapshot of the disk still holds them: only one goes for nothing, not all of them."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(-1500, "activity", "activity", "activity", "hourly")
        free = bk.free_bytes(self.backups)
        bk.free_bytes = lambda path: free
        with mock.patch.object(bk, "ROOM_BACK_S", 0):
            self.assertEqual(quiet(bk.backup_set, cfg, "hourly", stem)[0], "")
        self.assertEqual(self.names(), names[1:])

    def test_extra_backups_on_another_disk_with_the_same_number(self):
        """Two shares of Unraid that look like one disk: extra backups go for the backups disk, never for the game's."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        names = self.filled(-500, "activity", "activity", "hourly")
        real, game = bk.free_bytes, [4 * bk.GB]
        bk.free_bytes = lambda path: real(path) if Path(path) == self.backups else game[0]
        with mock.patch.object(bk, "same_disk", lambda a, b: True):
            bk.free_bytes, full = (lambda path: 50 * bk.GB if Path(path) == self.backups else game[0]), bk.free_bytes
            self.assertEqual(quiet(bk.backup_set, cfg, "hourly", stem)[0], "")  # the game's disk is full
            self.assertEqual(self.names(), names)
            bk.free_bytes, game[0] = full, 50 * bk.GB
            made = quiet(bk.backup_set, cfg, "hourly", stem)[0]  # the backups disk is
        self.assertEqual(self.names(), sorted([names[2], made]))

    def test_two_disks_with_one_device_number(self):
        """Two shares of Unraid below /mnt/user look like one disk. Each one's room is its own, and the reason names the right one."""
        cfg = self.cfg()
        room = {self.backups: 4 * bk.GB, self.saves: 200 * bk.GB}
        size = {self.backups: 20 * bk.GB, self.saves: 1000 * bk.GB}
        bk.free_bytes, bk.disk_bytes = (lambda p: room[Path(p)]), (lambda p: size[Path(p)])
        self.assertEqual(bk.room_for(cfg, 1000, 1), "")
        self.assertEqual(bk.backup_reserve(cfg, 20 * bk.GB), 2 * bk.GB)
        room[self.saves] = 4 * bk.GB
        self.assertIn("on the disk the game saves to", bk.room_for(cfg, 1000, 1))
        room[self.saves], room[self.backups] = 200 * bk.GB, 1.5 * bk.GB
        self.assertEqual(bk.room_for(cfg, 1000, 1), "the backups disk has only 1.5 GB free")

    @needs_zstd
    def test_warning_when_backups_would_be_skipped(self):
        """The warning never stays silent while a backup does not fit: the room the server keeps free, plus one backup."""
        for together in (True, False):
            with mock.patch.object(bk, "same_disk", lambda a, b: together):
                for total in (20 * bk.GB, 200 * bk.GB):
                    bk.disk_bytes = lambda path: total
                    for free in range(0, 20):
                        bk.free_bytes = lambda path: free * bk.GB
                        cfg = self.cfg(BACKUP_KEEP=1, BACKUP_ACTIVITY="off")
                        one = bk.estimate_one(cfg, 860_000_000)
                        if bk.room_for(cfg, one, 860_000_000):
                            self.assertIn("always leaves", bk.space_warning(cfg, 860_000_000), (together, total, free))

    @needs_zstd
    def test_warning(self):
        cfg = self.cfg(BACKUP_KEEP=12, BACKUP_ACTIVITY="off")
        self.assertEqual(bk.space_warning(cfg, 860_000_000, free=50 * bk.GB), "")
        # With extra backups after big changes on, their own few slots count too.
        on = self.cfg(BACKUP_KEEP=12, BACKUP_ACTIVITY="on")
        self.assertEqual(bk.space_warning(on, 860_000_000, free=12 * bk.GB),
                         "Backups: 12 backups (and 3 after big changes, 1 before an update) of about 559 MB need about 8.9 GB; "
                         "the backups disk has 12.0 GB free, and the server always leaves 10.0 GB of it free. Keep fewer, or "
                         "point Backups at a bigger disk.")
        w = bk.space_warning(cfg, 860_000_000, free=12 * bk.GB)
        self.assertEqual(w, "Backups: 12 backups (and 1 before an update) of about 559 MB need about 7.3 GB; the backups disk has "
                            "12.0 GB free, and the server always leaves 10.0 GB of it free. Keep fewer, or point Backups at a "
                            "bigger disk.")
        # A 12.5 GB save with 12 kept: about 106 GB before the first backup tells better.
        self.assertIn("need about 106.1 GB", bk.space_warning(cfg, 12_553_308_761, free=60 * bk.GB))
        # Plain copies (0) count the whole save.
        self.assertIn("about 860 MB", bk.space_warning(self.cfg(BACKUP_COMPRESSION=0), 860_000_000, free=1 * bk.GB))
        self.assertEqual(bk.space_warning(self.cfg(BACKUP_KEEP=0), 860_000_000, free=0), "")
        # A small disk with small saves: no warning just because the disk has less than 10 GB.
        bk.disk_bytes = lambda path: 20 * bk.GB
        self.assertEqual(bk.space_warning(cfg, 200_000, free=6.9 * bk.GB), "")
        # Once a backup exists, its size is the estimate, and what our backups use counts as free.
        (self.backups / "2026-12-01_10-00-00_hourly_x.tar.zst").write_bytes(b"x" * 1000)
        self.assertEqual(bk.space_warning(self.cfg(BACKUP_KEEP=12, BACKUP_ACTIVITY="off"), 860_000_000,
                                          free=10 * bk.GB + 13000), "")

    def test_hard_stop(self):
        cfg = self.cfg()
        self.assertEqual(bk.room_for(cfg, 500_000_000, 860_000_000, free_saves=20 * bk.GB, free_backups=20 * bk.GB), "")
        self.assertEqual(bk.room_for(cfg, 500_000_000, 860_000_000, free_saves=5.2 * bk.GB, free_backups=100 * bk.GB),
                         "it would leave less than 5.0 GB free on the disk the game saves to")
        # A big save needs twice its size free on its disk.
        self.assertIn("less than 25.1 GB", bk.room_for(cfg, 1, 12_553_308_761, free_saves=20 * bk.GB, free_backups=1e12))
        self.assertEqual(bk.room_for(cfg, 500_000_000, 1, free_saves=1e12, free_backups=1.2 * bk.GB),
                         "the backups disk has only 1.2 GB free")
        # The backups disk keeps a tenth of its size free, at most 10 GB (a pool other containers use too).
        self.assertEqual(bk.room_for(cfg, 1 * bk.GB, 1, free_saves=1e12, free_backups=10.5 * bk.GB,
                                     disk_backups=1000 * bk.GB), "the backups disk has only 10.5 GB free")
        self.assertEqual(bk.room_for(cfg, 1 * bk.GB, 1, free_saves=1e12, free_backups=4 * bk.GB,
                                     disk_backups=20 * bk.GB), "")
        self.assertEqual(bk.room_for(cfg, 1 * bk.GB, 1, free_saves=1e12, free_backups=2.5 * bk.GB,
                                     disk_backups=20 * bk.GB), "the backups disk has only 2.5 GB free")

    def test_reserve_for_the_page(self):
        """What the page's estimate counts with is what room_for keeps free."""
        cfg = self.cfg()
        self.save(size=3_000_000)
        with mock.patch.object(bk, "same_disk", lambda a, b: False):
            self.assertEqual([bk.backup_reserve(cfg, n * bk.GB) for n in (2, 50, 1000)], [1e9, 5e9, 10e9])
        # On the game's own disk: 5 GB or twice the save at least.
        self.assertEqual([bk.backup_reserve(cfg, n * bk.GB) for n in (2, 1000)], [5e9, 10e9])
        with mock.patch.object(bk, "read_header", lambda p: {"size": 12 * bk.GB, "complete": True}):
            self.assertEqual(bk.backup_reserve(cfg, 1000 * bk.GB), 24e9)
        bk.disk_bytes = lambda path: 200 * bk.GB
        reserve = bk.backup_reserve(cfg, 200 * bk.GB)
        bk.free_bytes = lambda path: reserve + 1000
        self.assertEqual((bk.room_for(cfg, 1000, 1), bk.room_for(cfg, 1001, 1) != ""), ("", True))

    def test_backups_folder_made_or_named(self):
        stem = self.save()
        shutil.rmtree(self.backups)
        name, err = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "update", stem)
        self.assertTrue(name and (self.backups / name).is_dir(), err)
        # A folder that cannot be written: one line, no traceback, nothing left.
        blocked = self.backups.parent / "blocked"
        blocked.write_text("a file where the folder should be")
        os.environ["DSP_BACKUPS"] = str(blocked / "sub")
        name, err = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "update", stem)
        self.assertEqual(name, "")
        self.assertIn("Backups: cannot use the backups folder", err)

    def test_skipped_backup_writes_nothing(self):
        stem = self.save()
        bk.free_bytes = lambda path: 2 * bk.GB
        bk.disk_bytes = lambda path: 10 * bk.GB
        name, err = quiet(bk.backup_set, self.cfg(), "hourly", stem)
        self.assertEqual(name, "")
        self.assertIn("Backups: skipped a backup of _autosave_0: it would leave less than 5.0 GB free", err)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_a_skip_is_noted_for_the_page(self):
        """"skipped" in the state: the first skip since the last backup that worked, the latest one, its reason."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        noted = lambda: bk.state_read(cfg).get("skipped")
        no_room = mock.patch.object(bk, "room_for", lambda *a, **kw: "no room")
        with no_room:
            quiet(bk.backup_set, cfg, "activity", stem)
            self.assertIsNone(noted())  # it was not due
            t0 = time.time()
            quiet(bk.backup_set, cfg, "hourly", stem)
            first = noted()
            self.assertEqual((first["why"], first["since"]), ("no room", first["at"]))
            self.assertTrue(t0 <= first["at"] <= time.time())
        with mock.patch.object(bk, "write_backup", side_effect=OSError(28, "No space left on device")):
            quiet(bk.backup_set, cfg, "manual", stem)
        self.assertEqual((noted()["since"], noted()["why"]), (first["since"], "No space left on device"))
        self.assertGreater(noted()["at"], first["at"])
        with mock.patch.object(bk, "room_for", side_effect=OSError(5, "Input/output error")):
            quiet(bk.backup_set, cfg, "start", stem)
        self.assertEqual(noted()["why"], "cannot use the backups folder (Input/output error)")
        # One that was stopped, or whose save changed meanwhile, is no skip and clears nothing.
        before = noted()
        with mock.patch.object(bk, "write_backup", side_effect=bk.Stop("the save changed")):
            with self.assertRaises(bk.Stop):
                quiet(bk.backup_set, cfg, "hourly", stem)
        self.assertEqual(noted(), before)
        self.assertTrue(quiet(bk.backup_set, cfg, "hourly", stem)[0])
        self.assertIsNone(noted())

    def test_keeping_fewer_makes_room(self):
        """No room, and more backups than Backups to keep (it was lowered): those go, by the rules of every prune, and
        the backup is made when that is enough."""
        stem = self.save()
        cfg = self.cfg(BACKUP_COMPRESSION=0, BACKUP_KEEP=6)
        have = []
        for n in range(6):
            with mock.patch.object(bk.time, "time", lambda n=n: 1_800_000_000 + 60 * n):
                have.append(quiet(bk.backup_set, cfg, "hourly", stem)[0])
        there = lambda: sorted(p.name for p in self.backups.iterdir() if not p.name.startswith("."))
        self.assertEqual(there(), have)
        bk.disk_bytes = lambda path: 10 * bk.GB
        bk.free_bytes = lambda path: 5 * bk.GB + 100_000 * (3 - len(there()))  # room for one more with two left
        # Nothing is over the number: nothing goes.
        name, err = quiet(bk.backup_set, cfg, "hourly", stem)
        self.assertEqual((name, there()), ("", have))
        # Not enough yet: the ones over it go, the ones to keep stay, and so does the one a restore is about to read.
        with mock.patch.object(bk, "ROOM_BACK_S", 0):
            name, err = quiet(bk.backup_set, self.cfg(BACKUP_KEEP=4), "restore", stem, spare=self.backups / have[0])
        self.assertEqual((name, there()), ("", have[:1] + have[2:]))
        self.assertIn("Backups: removed 1 older (keeping 4), as it would leave less than 5.0 GB free", err)
        self.assertIn("Backups: skipped a backup of _autosave_0", err)
        name, err = quiet(bk.backup_set, self.cfg(BACKUP_KEEP=2), "hourly", stem)
        self.assertEqual(there(), sorted([have[5], name]))
        self.assertIn("removed 3 older (keeping 2)", err)


class UserShare(Base):
    """What an Unraid user share (FUSE) does otherwise. tests/torture_backup.py runs on such a file system in GitHub's checks
    (scripts/test-user-share.sh); these are the cases that need more luck."""

    def test_a_file_that_is_just_being_replaced(self):
        """It can look gone for a moment. Missing settings mean the defaults, and those would delete backups."""
        path = Path(self.tmp.name) / "settings.json"
        path.write_text('{"backup_keep": 100}')
        real, gone = Path.read_text, []

        def read_text(p, *a, **kw):
            if p == path and len(gone) < 2:
                gone.append(1)
                raise OSError((bk.errno.ENOENT, bk.errno.ESTALE)[len(gone) - 1], "gone", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "read_text", read_text):
            self.assertEqual(bk.read_json_checked(path), ({"backup_keep": 100}, ""))
        self.assertEqual(len(gone), 2)
        # In the moment itself only the old file is there, under the name the library gives it.
        path.rename(path.with_name(".fuse_hidden0000000300000001"))
        with mock.patch.object(bk.time, "sleep", lambda s: path.write_text('{"backup_keep": 7}')):
            self.assertEqual(bk.read_json_checked(path), ({"backup_keep": 7}, ""))
        # Really missing, with and without its folder, or with an old one that was left behind: at once.
        path.unlink()
        left = path.with_name(".fuse_hidden0000000300000001")
        with mock.patch.object(bk.time, "time", lambda: left.stat().st_ctime + 60), \
                mock.patch.object(bk.time, "sleep", side_effect=AssertionError("waited")):
            self.assertEqual(bk.read_json_checked(path), ({}, ""))
        left.unlink()
        with mock.patch.object(bk.time, "sleep", side_effect=AssertionError("waited")):
            self.assertEqual(bk.read_json_checked(path), ({}, ""))
            self.assertEqual(bk.read_json_checked(path.parent / "no" / "x.json"), ({}, ""))
            self.assertIn("cannot be read", bk.read_json_checked(path.parent)[1])

    def test_room_that_comes_back_a_moment_later(self):
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0, BACKUP_KEEP=3)
        for n in range(3):
            with mock.patch.object(bk.time, "time", lambda n=n: 1_800_000_000 + 60 * n):
                quiet(bk.backup_set, cfg, "hourly", stem)
        says = iter(["no room", "no room", "no room", ""])
        with mock.patch.object(bk, "room_for", lambda *a, **kw: next(says)), mock.patch.object(bk.time, "sleep", lambda s: None):
            name, err = quiet(bk.backup_set, self.cfg(BACKUP_KEEP=2), "hourly", stem)
        self.assertTrue(name)
        self.assertNotIn("skipped", err)

    def test_an_old_backup_that_somebody_reads(self):
        """A plain folder with an open file cannot be removed yet: the new backup is made all the same."""
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0, BACKUP_KEEP=1)
        with mock.patch.object(bk.time, "time", lambda: 1_800_000_000):
            old = quiet(bk.backup_set, cfg, "hourly", stem)[0]
        real, why = shutil.rmtree, [bk.errno.ENOTEMPTY]

        def rmtree(p, *a, **kw):
            if Path(p).name == f".{old}.partial" and Path(p).exists():
                raise OSError(why[0], "Directory not empty", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(bk.shutil, "rmtree", rmtree):
            name, err = quiet(bk.backup_set, cfg, "hourly", stem)
            self.assertTrue(name)
            self.assertIn("removed 1 older", err)
            self.assertEqual([x[0] for x in bk.own_entries(cfg)], [name])
            why[0] = bk.errno.EACCES  # anything else is still an error
            with self.assertRaises(PermissionError):
                bk.rmtree_open(self.backups / f".{old}.partial")

    def test_restore_without_hard_links(self):
        stem, cfg = self.save(), self.cfg(BACKUP_COMPRESSION=0)
        name = quiet(bk.backup_set, cfg, "manual", stem)[0]
        with mock.patch.object(bk.os, "link", side_effect=OSError(bk.errno.EOPNOTSUPP, "Operation not supported")):
            new = quiet(bk.restore, cfg, name)[0]
        for ext in (".dsv", ".server", ".moddsv"):
            self.assertEqual((self.saves / f"{new}{ext}").read_bytes(), (self.saves / f"{stem}{ext}").read_bytes())
        self.assertEqual([p.name for p in self.saves.iterdir() if p.name.startswith(".")], [])

    def test_a_save_replaced_just_after_its_backup(self):
        """Only the log line wants its size again: the backup is made, and that is no error."""
        stem, real = self.save(), bk.write_backup

        def write_backup(*a, **kw):
            r = real(*a, **kw)
            (self.saves / f"{stem}.server").unlink()
            return r
        with mock.patch.object(bk, "write_backup", write_backup):
            name, err = quiet(bk.backup_set, self.cfg(), "hourly", stem)
        self.assertTrue(name)
        self.assertRegex(err, rf"Backups: {name} \(\d+ kB, \d+ s\)")


@needs_zstd
class RoundTrip(Base):
    def test_archive(self):
        stem = self.save("mysave", size=300_000)
        name, err = quiet(bk.backup_set, self.cfg(), "start", stem)
        self.assertRegex(name, r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_start_mysave\.tar\.zst$")
        self.assertRegex(err, r"Backups: .*_start_mysave\.tar\.zst \(\d+ kB, \d+% smaller, \d+ s\)")
        path = self.backups / name
        self.assertLess(path.stat().st_size, 30_000)
        with bk.zstd.ZstdFile(path) as z, tarfile.open(fileobj=z, mode="r|") as tar:
            names = [m.name for m in tar]
        self.assertEqual(names, ["mysave.dsv", "mysave.moddsv", "mysave.server", "backup.json"])
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        meta = bk.unpack(bk.Config(), path, out)
        self.assertEqual((meta["stem"], meta["reason"], meta["game_version"], meta["zstd_level"]),
                         ("mysave", "start", "0.10.35.29659", 3))
        for n in ("mysave.dsv", "mysave.server", "mysave.moddsv"):
            self.assertEqual((out / n).read_bytes(), (self.saves / n).read_bytes())
        self.assertEqual(json.loads(Path(self.tmp.name, "state.json").read_text())["last_name"], name)

    def test_names_in_any_language(self):
        """A save's name may hold what a file name can: its backups are restorable too, packed or plain."""
        for step in (2, 0):
            for stem in ("M\u00fcll", "\u6211\u7684\u5b58\u6863", "My Save [v2]"):
                with self.subTest(step=step, stem=stem):
                    self.save(stem)
                    name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=step), "manual", stem)
                    out = Path(tempfile.mkdtemp(dir=self.tmp.name))
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(bk.main(["verify", name]), 0)
                        self.assertEqual(bk.main(["extract", name, str(out)]), 0)
                    self.assertEqual((out / f"{stem}.dsv").read_bytes(), (self.saves / f"{stem}.dsv").read_bytes())
                    new, _ = quiet(bk.restore, bk.Config(), name)
                    self.assertEqual((self.saves / f"{new}.server").read_bytes(), b"side.server")

    def test_plain_folder_at_0(self):
        stem = self.save("mysave")
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "hourly", stem)
        folder = self.backups / name
        self.assertTrue(folder.is_dir())
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["backup.json", "mysave.dsv", "mysave.moddsv", "mysave.server"])
        self.assertEqual((folder / "mysave.dsv").read_bytes(), (self.saves / "mysave.dsv").read_bytes())
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        bk.unpack(bk.Config(), folder, out)

    def test_each_step(self):
        for step, level in bk.LEVELS.items():
            self.assertEqual(self.cfg(BACKUP_COMPRESSION=step).level, level)
        cfg, err = quiet(self.cfg, BACKUP_COMPRESSION=19)
        self.assertEqual(cfg.step, 2)
        self.assertIn("BACKUP_COMPRESSION is 0 to 4, not 19", err)
        self.assertEqual(quiet(self.cfg, BACKUP_COMPRESSION="max")[0].step, 2)

    def test_restore_once_under_a_new_name(self):
        stem = self.save("mysave")
        name, _ = quiet(bk.backup_set, self.cfg(), "hourly", stem)
        original = (self.saves / "mysave.dsv").read_bytes()
        dsv(self.saves / "_lastexit_.dsv", tick=5000)
        os.utime(self.saves / "_lastexit_.dsv")
        self.priority.clear()
        real, order = bk.backup_set, []
        with mock.patch.object(bk, "backup_set", lambda *a, **k: order.append(len(self.priority)) or real(*a, **k)):
            new, err = quiet(bk.restore, bk.Config(), name[: -len(".tar.zst")])
        self.assertEqual(order, [1])  # the backup before the restore runs at the lowest priority
        self.assertRegex(new, r"^restored-\d{4}-\d\d-\d\d_\d{4}$")
        self.assertEqual((self.saves / f"{new}.dsv").read_bytes(), original)
        self.assertEqual((self.saves / f"{new}.server").read_bytes(), b"side.server")
        self.assertTrue((self.saves / f"{new}.moddsv").exists())
        # The newest save was backed up first, and nothing else in the Save folder changed.
        self.assertTrue([e for e in bk.entries(self.backups) if e[2] == "restore" and e[0].endswith("__lastexit_")])
        self.assertEqual((self.saves / "mysave.dsv").read_bytes(), original)
        self.assertFalse([p for p in self.saves.iterdir() if p.name.startswith(".restore")])
        # The same backup again, the same minute: another new name, never over the first one.
        again, _ = quiet(bk.restore, bk.Config(), name)
        # -2, or the next minute when the clock moved on in between.
        self.assertTrue(again == f"{new}-2" or again[:len(new)] != new, again)
        with self.assertRaises(SystemExit) as ctx:
            quiet(bk.restore, bk.Config(), "2026-01-01_00-00-00_hourly_nothing")
        self.assertIn("no backup named", str(ctx.exception))
        # At a start (server.sh with RESTORE) the server waits for it: not at idle priority.
        self.priority.clear()
        with mock.patch.dict(os.environ, {"DSP_AT_START": "1"}):
            quiet(bk.restore, bk.Config(), name)
        self.assertEqual(self.priority, [])

    def test_restore_of_the_oldest_kept(self):
        """The backup made before a restore may be one too many: the one to restore is not what goes for it."""
        c = self.cfg(BACKUP_KEEP=2, BACKUP_COMPRESSION=0)
        names = []
        for tick in (1, 2):
            self.save(tick=tick)
            names.append(quiet(bk.backup_set, c, "hourly", "_autosave_0")[0])
        self.save(tick=3)
        new, _ = quiet(bk.restore, c, names[0])
        self.assertEqual(bk.read_header(self.saves / f"{new}.dsv")["tick"], 1)
        have = [e[0] for e in bk.entries(self.backups)]
        self.assertIn(names[0], have)
        self.assertEqual(len(have), 3)  # one more than Backups to keep, until the next backup
        self.save(tick=4)
        quiet(bk.backup_set, c, "hourly", "_autosave_0")
        self.assertEqual(len(bk.entries(self.backups)), 2)
        self.assertNotIn(names[0], [e[0] for e in bk.entries(self.backups)])

    def test_a_backup_waiting_to_be_restored_stays(self):
        """Asked for "when nobody is on": the backups that go on until then do not delete it."""
        c = self.cfg(BACKUP_KEEP=1, BACKUP_COMPRESSION=0)
        self.save(tick=1)
        first, _ = quiet(bk.backup_set, c, "hourly", "_autosave_0")
        bk.write_json(self.path_of_data() / ".world-request.json", {"action": "restore", "backup": f"main/{first}", "when": "idle"})
        for tick in (2, 3):
            self.save(tick=tick)
            quiet(bk.backup_set, c, "hourly", "_autosave_0")
        self.assertEqual(len(bk.entries(self.backups)), 2)
        self.assertIn(first, [e[0] for e in bk.entries(self.backups)])

    def path_of_data(self):
        p = Path(self.env["DSP_DATA"])
        p.mkdir(exist_ok=True)
        return p

    def test_rotation_between_two_opens(self):
        """The game renames its autosaves after the first file was opened: never the .dsv of one and the .server of
        the other."""
        stem = self.save(tick=1)
        before = os.stat(self.saves / f"{stem}.server").st_mtime
        real, opened = open, []

        def opens(p, *a, **k):
            if opened == [".dsv"]:
                for ext in (".dsv", ".server", ".moddsv"):
                    os.replace(self.saves / f"_autosave_0{ext}", self.saves / f"_autosave_1{ext}")
                self.save(tick=2)
                for q in self.saves.glob("_autosave_0.*"):
                    os.utime(q, (before + 30, before + 30))
            if str(p).startswith(str(self.saves)):
                opened.append(Path(p).suffix)
            return real(p, *a, **k)
        header = bk.read_header(self.saves / f"{stem}.dsv")
        with mock.patch.object(bk, "read_header", lambda p: header), mock.patch.object(bk, "open", opens, create=True), \
                self.assertRaises(bk.Stop):
            quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "hourly", stem)
        self.assertEqual(bk.entries(self.backups), [])

    def test_rotation_between_the_list_and_the_opens(self):
        """The new autosave has a file the old one had not: a backup without it would be half a save."""
        stem = self.save(tick=1, sidecars=(".server",))
        files = bk.save_set(self.saves, stem)
        self.save(tick=2)
        with self.assertRaises(bk.Stop):
            bk.write_backup(self.cfg(), "manual", stem, files)
        self.assertEqual(bk.entries(self.backups), [])

    def test_a_disk_that_gives_a_file_two_times(self):
        """A network disk may give the time of an open file and of its name differently: it is still the same file. Another
        one of the same size is not."""
        stem = self.save(tick=1)
        real = Path.stat

        def rounded(p, **k):
            st = real(p, **k)
            if p.parent != self.saves:
                return st
            ns = st.st_mtime_ns - 7_000_000
            return mock.Mock(wraps=st, st_mtime_ns=ns, st_mtime=ns / 1e9, st_size=st.st_size, st_mode=st.st_mode,
                             st_ino=st.st_ino + other, st_dev=st.st_dev)
        for other in (0, 1):
            with mock.patch.object(bk.Path, "stat", rounded):
                files = bk.save_set(self.saves, stem)
                if other:
                    with self.assertRaises(bk.Stop):
                        bk.open_set(files)
                else:
                    self.assertEqual(len(bk.write_backup(self.cfg(BACKUP_COMPRESSION=0), "manual", stem, files)), 2)
        self.assertEqual(len(bk.entries(self.backups)), 1)

    def test_an_autosave_that_is_halfway(self):
        """Nebula's .server has its final name before the game begins with the .dsv: that pair is of two saves."""
        stem, now = self.save(tick=1), time.time()
        sig = lambda: bk.signature(bk.save_set(self.saves, stem))
        self.assertFalse(bk.half_saved(self.saves, sig()))
        os.utime(self.saves / f"{stem}.server")
        self.assertTrue(bk.half_saved(self.saves, sig()))
        self.assertFalse(bk.half_saved(self.saves, sig(), now + 61))  # a crash left it so: it is what there is
        with self.assertRaises(bk.Stop):
            bk.write_backup(self.cfg(), "manual", stem, bk.save_set(self.saves, stem), pause=lambda: False)
        self.assertEqual(bk.entries(self.backups), [])

        def done(_):  # while the backup waits, the game writes the .dsv
            self.save(tick=2)
        with mock.patch.object(bk.time, "sleep", done):
            name, err = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", stem, pause=lambda: False)
        self.assertEqual(json.loads((self.backups / name / "backup.json").read_text())["game_tick"], 2, err)
        # The .dsv is through, a mod's file is not.
        (self.saves / "_autosave_tmp.moddsv").write_bytes(b"new")
        self.assertTrue(bk.half_saved(self.saves, sig()))
        # The game is not running (no pause): what is there is backed up, never refused.
        os.utime(self.saves / f"{stem}.server")
        self.assertTrue(quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "update", stem)[0])

    def test_changed_while_read_leaves_nothing(self):
        stem = self.save("_lastexit_", size=200_000)
        real = bk.Source.read
        calls = []

        def touch(self_, n=-1):
            if not calls:
                with open(self_.f.name, "r+b") as f:  # the game writes the file over, in place
                    f.seek(100)
                    f.write(b"zz")
            calls.append(1)
            return real(self_, n)
        bk.Source.read = touch
        try:
            with self.assertRaises(bk.Stop):
                quiet(bk.backup_set, self.cfg(), "start", stem)
        finally:
            bk.Source.read = real
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_rotation_while_read_is_harmless(self):
        """The game renames _autosave_0 to _autosave_1 and writes a new _autosave_0: the open files are read."""
        stem = self.save(size=100_000, tick=1)
        before = (self.saves / "_autosave_0.dsv").read_bytes()
        real = bk.Source.read
        done = []

        def rotate(self_, n=-1):
            if not done:
                for ext in (".dsv", ".server", ".moddsv"):
                    os.replace(self.saves / f"_autosave_0{ext}", self.saves / f"_autosave_1{ext}")
                self.save(size=100_000, tick=2)
                done.append(1)
            return real(self_, n)
        bk.Source.read = rotate
        try:
            name, _ = quiet(bk.backup_set, self.cfg(), "hourly", stem)
        finally:
            bk.Source.read = real
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        bk.unpack(bk.Config(), self.backups / name, out)
        self.assertEqual((out / "_autosave_0.dsv").read_bytes(), before)

    @needs_zstd
    def test_in_place_save_is_copied_first(self):
        """_autosave_errored is written over in place by the next autosave: the worker copies it into the backups
        folder first, so a rewrite after that copy does not spoil the backup; the copy is removed after."""
        stem = self.save("_autosave_errored", size=300_000, tick=3)
        before = (self.saves / f"{stem}.dsv").read_bytes()
        real = bk.write_backup
        seen = []

        def rewrite_then_write(cfg, reason, stem_, files, *a, **k):
            seen.append([str(p.parent) for p in files])
            self.save("_autosave_errored", size=310_000, tick=4)  # the game's next autosave, in place
            return real(cfg, reason, stem_, files, *a, **k)
        bk.write_backup = rewrite_then_write
        try:
            name, err = quiet(bk.backup_set, self.cfg(), "hourly", stem, stage=True)
        finally:
            bk.write_backup = real
        self.assertTrue(name, err)
        self.assertEqual(seen[0], [str(self.backups / ".stage-_autosave_errored.partial")] * 3)
        # The backup and its small record (.<name>.meta.json); no staged copy is left.
        self.assertEqual(sorted(p.name for p in self.backups.iterdir()), sorted([name, f".{name[:-8]}.meta.json"]))
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        meta = bk.unpack(bk.Config(), self.backups / name, out)
        self.assertEqual((out / f"{stem}.dsv").read_bytes(), before)
        self.assertEqual(meta["game_tick"], 3)

    @needs_zstd
    def test_in_place_save_needs_room_for_the_copy(self):
        stem = self.save("_autosave_errored", size=300_000)
        bk.disk_bytes = lambda path: 10 * bk.GB
        files = sum(p.stat().st_size for p in bk.save_set(self.saves, stem))
        est = bk.estimate_one(self.cfg(), 300_000)
        bk.free_bytes = lambda path: int(bk.SAVE_DISK_MIN + est + files // 2)  # room for the backup, not the copy
        name, err = quiet(bk.backup_set, self.cfg(), "hourly", stem, stage=True)
        self.assertEqual(name, "")
        self.assertIn("skipped a backup of _autosave_errored", err)
        name, err = quiet(bk.backup_set, self.cfg(), "hourly", stem)
        self.assertTrue(name, err)

    def test_change_stops_at_the_next_chunk(self):
        """A file written over while it is read stops the read at the next chunk, not after the whole file."""
        p = dsv(self.saves / "_autosave_errored.dsv", size=3 * bk.CHUNK)
        with open(p, "rb") as f:
            src = bk.Source(f, 3 * bk.CHUNK, st=os.fstat(f.fileno()))
            src.read(bk.CHUNK)
            os.utime(p)
            with self.assertRaises(bk.Stop):
                src.read(bk.CHUNK)
            self.assertEqual(src.done, bk.CHUNK)

    def test_expected_identity(self):
        stem = self.save()
        with self.assertRaises(bk.Stop):
            quiet(bk.backup_set, self.cfg(), "hourly", stem, expect=[1, 2, 3])
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_link_and_incomplete_are_not_backed_up(self):
        self.save("real")
        os.symlink(self.saves / "real.dsv", self.saves / "seed.dsv")
        name, err = quiet(bk.backup_set, self.cfg(), "start", "seed")
        self.assertEqual((name, err.strip()[11:]), ("", "Backups: seed is a link (a seed save); not backed up"))
        dsv(self.saves / "half.dsv", complete=False)
        self.assertEqual(quiet(bk.backup_set, self.cfg(), "start", "half")[0], "")

    def test_prune_after_each(self):
        cfg = self.cfg(BACKUP_KEEP=2)
        for i in range(4):
            (self.backups / f"2026-01-0{i + 1}_00-00-00_hourly_x.tar.zst").write_bytes(b"x")
        stem = self.save()
        quiet(bk.backup_set, cfg, "hourly", stem)
        self.assertEqual(len(bk.entries(self.backups)), 2)


class BeingRead(Base):
    """A backup that is read (a restore, a check) is not deleted by another one that is written meanwhile."""

    def oldest(self, step):
        """The path of a new backup, and a newer save to back up."""
        self.save(tick=1)
        c = self.cfg(BACKUP_COMPRESSION=step)
        path = bk.find(c, quiet(bk.backup_set, c, "hourly", "_autosave_0")[0])
        self.save(tick=9)
        return path

    def test_stays_until_it_was_read(self):
        for step in (0, 2) if HAVE_ZSTD else (0,):
            path = self.oldest(step)
            with bk.being_read(path):
                # By another process, as the keeper's worker is.
                p = subprocess.run([sys.executable, "-I", PATH, "now", "start"], env=dict(os.environ, BACKUP_KEEP="1"),
                                   capture_output=True, text=True)
                self.assertEqual((p.returncode, path.exists()), (0, True), p.stderr)
                self.assertTrue(quiet(bk.unpack, self.cfg(), path, None)[0])
                self.assertEqual(quiet(bk.prune, self.cfg(BACKUP_KEEP=1))[0], [])
            self.assertEqual(quiet(bk.prune, self.cfg(BACKUP_KEEP=1))[0], [path.name.removesuffix(".tar.zst")])

    def test_a_backup_during_a_restore(self):
        real = bk.Throttled.read

        def read(f, n=-1):
            with mock.patch.object(bk.Throttled, "read", real):
                quiet(bk.backup_set, self.cfg(BACKUP_KEEP=1), "hourly", "_autosave_0")
            return real(f, n)
        for step in (0, 2) if HAVE_ZSTD else (0,):
            path = self.oldest(step)
            with mock.patch.object(bk.Throttled, "read", read):
                quiet(bk.restore, self.cfg(BACKUP_KEEP=1), path.name)
            self.assertTrue(path.exists())

    def test_deleted_just_before(self):
        path = self.oldest(0)
        real = bk.fcntl.flock

        def flock(fd, how):  # the other one had the lock until now
            if how == bk.fcntl.LOCK_SH:
                shutil.rmtree(path)
            return real(fd, how)
        with mock.patch.object(bk.fcntl, "flock", flock), self.assertRaisesRegex(SystemExit, "was deleted meanwhile"):
            bk.unpack(self.cfg(), path, None)
        with self.assertRaisesRegex(SystemExit, "was deleted meanwhile"):
            bk.unpack(self.cfg(), path, None)

    def test_without_locks(self):
        """A file system that has none, or a file only root may read: deleted as ever."""
        path = self.oldest(0)
        for where, name, err in ((bk.fcntl, "flock", OSError(bk.errno.ENOLCK, "no")), (bk.os, "open", PermissionError(13, "no"))):
            with mock.patch.object(where, name, mock.Mock(side_effect=err)):
                lock = bk.delete_lock(path)
            self.assertIsNotNone(lock)
            if lock >= 0:
                os.close(lock)
        self.assertIsNone(bk.delete_lock(self.backups / "gone"))


@needs_zstd
class Damaged(Base):
    def archive(self, members, meta=None):
        path = self.backups / "2026-12-01_10-00-00_hourly_x.tar.zst"
        with bk.zstd.ZstdFile(path, "w") as z, tarfile.open(fileobj=z, mode="w|") as tar:
            for info, data in members:
                tar.addfile(info, io.BytesIO(data) if data is not None else None)
            if meta is not None:
                raw = json.dumps(meta).encode()
                info = tarfile.TarInfo("backup.json")
                info.size = len(raw)
                tar.addfile(info, io.BytesIO(raw))
        return path

    def file(self, name, data=b"abc"):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        return info, data

    def refused(self, path, words):
        out = Path(tempfile.mkdtemp(dir=self.tmp.name))
        with self.assertRaises(SystemExit) as ctx:
            bk.unpack(bk.Config(), path, out)
        self.assertIn(words, str(ctx.exception))
        self.assertFalse((Path(self.tmp.name) / "x.dsv").exists())

    def test_unsafe_members(self):
        good = {"stem": "x", "files": {"x.dsv": {"size": 3, "sha256": __import__("hashlib").sha256(b"abc").hexdigest()}}}
        self.refused(self.archive([self.file("../x.dsv")], good), "not a plain file")
        self.refused(self.archive([self.file("/etc/x.dsv")], good), "not a plain file")
        for bad in ("", ".", "..", ".x.dsv", "a/x.dsv", "a\\x.dsv", "x\n.dsv", "x\x1b[31m.dsv", "x\x7f.dsv", "x\udcff.dsv",
                    "x" * 201):
            self.assertFalse(bk.safe_name(bad), bad)
        link = tarfile.TarInfo("x.dsv")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        self.refused(self.archive([(link, None)], good), "not a plain file")
        self.refused(self.archive([self.file("x.dsv", b"abd")], good), "does not match")
        # In it twice, the wrong one first: the last one alone would match the list.
        path = self.archive([self.file("x.dsv", b"zzz"), self.file("x.dsv")], good)
        self.refused(path, "holds x.dsv twice")
        with self.assertRaisesRegex(bk.Damaged, "holds x.dsv twice"):  # a check writes nothing
            bk.unpack(bk.Config(), path, None)
        # More in it than its list says: nobody can have put that into a packed one.
        self.refused(self.archive([self.file("x.dsv"), self.file("Thumbs.db")], good), "does not match")
        self.refused(self.archive([self.file("x.dsv"), self.file("y.server")], dict(good, files=dict(
            good["files"], **{"y.server": {"size": 3, "sha256": good["files"]["x.dsv"]["sha256"]}}))), "not one save set")
        self.refused(self.archive([self.file("x.dsv")]), "no readable backup.json")
        path = self.archive([self.file("x.dsv")], good)
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        path.write_bytes(bytes(data))
        self.refused(path, "damaged")

    def test_plain_backup_with_a_damaged_list(self):
        path = self.backups / "2026-12-01_10-00-00_hourly_x"
        path.mkdir()
        for bad in (b"{", b"", b"\xff\xfe"):
            (path / "backup.json").write_bytes(bad)
            self.refused(path, "damaged")


class Worker(Base):
    @needs_zstd
    def test_stop_removes_the_partial_file(self):
        """A stop while the worker waits for the game's save to end: it exits at once and leaves nothing."""
        stem = self.save(size=3_000_000)
        (self.saves / "_autosave_tmp.dsv").write_bytes(b"the game is saving")
        job = Path(self.tmp.name) / "job.json"
        job.write_text(json.dumps({"reason": "hourly", "stem": stem}))
        env = dict(os.environ, **self.env)
        p = subprocess.Popen([sys.executable, "-I", PATH, "worker", str(job)], env=env,
                             stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 120  # the worker runs at idle priority: slow to start on a busy runner
        while time.time() < deadline and not list(self.backups.glob(".*.partial")):
            time.sleep(0.1)
        self.assertTrue(list(self.backups.glob(".*.partial")), "the worker did not start writing")
        self.assertFalse(job.exists())
        # It is paused: nothing more arrives while the game saves.
        size = list(self.backups.glob(".*.partial"))[0].stat().st_size
        time.sleep(1.5)
        self.assertEqual(list(self.backups.glob(".*.partial"))[0].stat().st_size, size)
        # The game's save never ends here, so exiting at all shows it did not wait for it. No time limit of its own:
        # the worker runs at idle priority, so on a busy runner it may take a while to get the CPU.
        p.send_signal(signal.SIGTERM)
        rc = p.wait(120)
        self.assertEqual(rc, 1)
        self.assertEqual(list(self.backups.iterdir()), [])
        p.stderr.close()

    @needs_zstd
    def test_runs_at_idle_priority(self):
        stem = self.save()
        job = Path(self.tmp.name) / "job.json"
        job.write_text(json.dumps({"reason": "hourly", "stem": stem}))
        seen = {}
        real = bk.backup_set

        def probe(*a, **k):
            seen["nice"] = os.nice(0)
            seen["policy"] = os.sched_getscheduler(0)
            return "x"
        code = ("import importlib.machinery as m, importlib.util as u, os, json, sys\n"
                f"l = m.SourceFileLoader('b', {PATH!r}); b = u.module_from_spec(u.spec_from_loader('b', l)); l.exec_module(b)\n"
                "b.backup_set = lambda *a, **k: print(json.dumps([os.nice(0), os.sched_getscheduler(0) == os.SCHED_IDLE]))\n"
                f"b.worker(b.Config(), {str(job)!r})\n")
        out = subprocess.run([sys.executable, "-I", "-c", code], env=dict(os.environ, **self.env), capture_output=True,
                             text=True, timeout=120)
        self.assertEqual(json.loads(out.stdout), [19, True], out.stderr)
        del real, probe, seen

    def test_source_pauses_and_throttles(self):
        """On a controlled clock (no wall time), so a slow machine cannot change what is checked: each pause step
        sleeps 1 s and does not count against the rate; reads ahead of the rate sleep the difference; reads behind it
        (hashing slower than the rate) do not sleep."""
        data = b"x" * (4 * bk.CHUNK)
        clock, sleeps = [1000.0], []
        real_sleep, real_monotonic = bk.time.sleep, bk.time.monotonic

        def fake_sleep(s):
            sleeps.append(s)
            clock[0] += s
        bk.time.sleep, bk.time.monotonic = fake_sleep, lambda: clock[0]
        try:
            # No rate: only the pause sleeps, 1 s per step while it is true.
            states = iter([True, True, False] + [False] * 10)
            src = bk.Source(io.BytesIO(data), len(data), rate=0, pause=lambda: next(states))
            src.f.fileno = lambda: -1
            got = b"".join(iter(lambda: src.read(bk.CHUNK), b""))
            self.assertEqual(got, data)
            self.assertEqual(sleeps, [1, 1])
            # Two chunks a second: after a 2 s pause each chunk waits 0.5 s (the pause is not owed back).
            sleeps.clear()
            states = iter([True, True, False] + [False] * 10)
            src = bk.Source(io.BytesIO(data), len(data), rate=2 * bk.CHUNK, pause=lambda: next(states))
            src.f.fileno = lambda: -1
            self.assertEqual(len(src.read(bk.CHUNK)), bk.CHUNK)
            self.assertEqual(len(src.read(bk.CHUNK)), bk.CHUNK)
            self.assertEqual(sleeps, [1, 1, 0.5, 0.5])
            # Behind the rate (3 s went by in reading for 1 s of data): no sleep until it is ahead again.
            sleeps.clear()
            clock[0] += 3
            src.read(bk.CHUNK)
            self.assertEqual(sleeps, [])
            src.read(bk.CHUNK)
            self.assertEqual(sleeps, [])
            # Fast reads, far ahead of a slow rate: the sleep is what the rate is owed.
            sleeps.clear()
            src = bk.Source(io.BytesIO(data), len(data), rate=bk.CHUNK / 4)
            src.f.fileno = lambda: -1
            clock[0] += 1
            src.read(bk.CHUNK)
            self.assertEqual(sleeps, [3])
        finally:
            bk.time.sleep, bk.time.monotonic = real_sleep, real_monotonic


class Threads(Base):
    """Compression on several threads (backup_threads): how many, their priority, and that a pause, a file that
    changes and a stop work as with one thread."""
    BIG = 24 << 20
    # dsp-backup in a process of its own, with room on the disk whatever the machine that runs the tests has.
    LOAD = ("import importlib.machinery as m, importlib.util as u, os, json, subprocess\n"
            f"l = m.SourceFileLoader('b', {PATH!r}); b = u.module_from_spec(u.spec_from_loader('b', l)); l.exec_module(b)\n"
            "b.free_bytes = lambda path: 500 * b.GB\n")

    def setUp(self):
        super().setUp()
        cg = Path(self.tmp.name) / "cgroup"
        cg.mkdir()
        (cg / "cpuset.cpus.effective").write_text("0-31\n")
        os.environ["DSP_CGROUP_ROOT"] = str(cg)

    def big(self, stem="_autosave_0", size=BIG):
        """A save that does not compress to nothing, so the compressing takes some time."""
        self.save(stem)
        path = self.saves / f"{stem}.dsv"
        head = bytearray(path.read_bytes()[:64])
        head[6:14] = struct.pack("<q", size)
        path.write_bytes(bytes(head) + os.urandom((size - len(head)) // 2).hex().encode())
        os.utime(path, (time.time() - 60, time.time() - 60))
        return stem

    def test_cpu_rules_as_in_lib_sh(self):
        """cpus_allowed, cpus_host and workers_auto give what bin/lib.sh gives."""
        lib = str(Path(PATH).with_name("lib.sh"))
        root = Path(self.tmp.name) / "rules"
        online = Path(self.tmp.name) / "online"
        for files, host in (({"cpuset.cpus.effective": "0-3"}, "0-31"),
                            ({"cpuset.cpus.effective": "0-3,8,10-11\n", "cpu.max": "max 100000\n"}, "0-15"),
                            ({"cpuset.cpus.effective": "0-7", "cpu.max": "250000 100000\n"}, "0-7"),
                            ({"cpuset.cpus.effective": "5", "cpu.max": "800000 100000"}, "0-1"),
                            ({"cpuset.cpus.effective": "0-1"}, "0-1"), ({"cpuset.cpus.effective": "0"}, "0"),
                            ({"cpuset/cpuset.effective_cpus": "0-5", "cpu/cpu.cfs_quota_us": "-1",
                              "cpu/cpu.cfs_period_us": "100000"}, "0-11"),
                            ({"cpuset/cpuset.effective_cpus": "0-5", "cpu/cpu.cfs_quota_us": "300000",
                              "cpu/cpu.cfs_period_us": "100000"}, "0-11"),
                            ({"cpuset.cpus.effective": ""}, "0-63"), ({}, "0-63")):
            with self.subTest(files=files):
                shutil.rmtree(root, ignore_errors=True)
                for n, text in files.items():
                    (root / n).parent.mkdir(parents=True, exist_ok=True)
                    (root / n).write_text(text)
                online.write_text(host + "\n")
                env = dict(os.environ, DSP_CGROUP_ROOT=str(root), DSP_CPU_ONLINE=str(online), WINEPREFIX="/nowhere")
                out = subprocess.run(["bash", "-c", 'source "$1"; a="$(cpus_allowed)"; h="$(cpus_host)"; '
                                      'echo "$a $h $(workers_pick auto "$a" "$h")"', "_", lib], env=env,
                                     capture_output=True, text=True, check=True).stdout.split()
                a, h = bk.cpus_allowed(env), bk.cpus_host(env)
                self.assertEqual([str(a), str(h), str(bk.workers_auto(a, h))], out)
                # A quota counts as the limit only when it is smaller than the cpu set.
                self.assertEqual(bk.cpu_quota_limits(env), "250000 100000\n" in files.values() or "300000" in files.values())

    def cpu_files(self, files):
        """A pretend cgroup folder (DSP_CGROUP_ROOT) with these files, and the environment that names it."""
        root = Path(self.tmp.name) / "rules"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir()
        for n, text in files.items():
            (root / n).parent.mkdir(parents=True, exist_ok=True)
            (root / n).write_text(text)
        return dict(os.environ, DSP_CGROUP_ROOT=str(root), WINEPREFIX="/nowhere")

    def test_cpu_lists(self):
        for text, cpus, short in (("0-3", [0, 1, 2, 3], "0-3"), ("5", [5], "5"), ("8-9,0-1", [0, 1, 8, 9], "0-1,8-9"),
                                  (" 3 , 1-2\n", [1, 2, 3], "1-3"), ("1,1,0-2,2", [0, 1, 2], "0-2"), ("08,010", [8, 10], "8,10"),
                                  ("0,2,4", [0, 2, 4], "0,2,4"), ("7-7", [7], "7"), ("0-9999", list(range(10000)), "0-9999")):
            with self.subTest(text=text):
                self.assertEqual(bk.cpu_list(text), cpus)
                self.assertEqual(bk.cpu_list_text(cpus), short)
                self.assertEqual(bk.cpu_list(short), cpus)
        self.assertEqual(bk.cpu_list_text([]), "")
        self.assertEqual(bk.cpu_list_text({17, 16, 0}), "0,16-17")
        for text in ("", " ", ",", "1,", ",1", "1,,2", "3-1", "0-3,2-1", "-1", "1-", "a", "0x1", "1.5", "1;2", "0-10000", "10000",
                     "0-99999999999999999999", "\u0661", "1-2-3", "0 1", "1 2-3"):
            with self.subTest(text=text):
                self.assertIsNone(bk.cpu_list(text))

    def test_cpu_set(self):
        own = sorted(os.sched_getaffinity(0))
        for files, want in (({"cpuset.cpus.effective": "0-3,8\n"}, [0, 1, 2, 3, 8]),
                            ({"cpuset/cpuset.effective_cpus": "4-5\n"}, [4, 5]),
                            ({"cpuset.cpus.effective": "1\n", "cpuset/cpuset.effective_cpus": "4-5\n"}, [1]),
                            ({"cpuset.cpus.effective": "\n"}, own), ({}, own)):
            with self.subTest(files=files):
                self.assertEqual(bk.cpu_set(self.cpu_files(files)), want)

    def test_cpu_cores(self):
        """[[CPU, hyperthread], ...] for the WebUI, of the CPU threads this container may use."""
        sysfs = Path(self.tmp.name) / "cpu"

        def cores(mine, siblings, v1=False):
            shutil.rmtree(sysfs, ignore_errors=True)
            for n in {n for pair in siblings for n in bk.cpu_list(pair)}:
                (sysfs / f"cpu{n}" / "topology").mkdir(parents=True)
                (sysfs / f"cpu{n}" / "topology" / "thread_siblings_list").write_text(
                    next(p for p in siblings if n in bk.cpu_list(p)) + "\n")
            env = self.cpu_files({"cpuset/cpuset.effective_cpus" if v1 else "cpuset.cpus.effective": mine})
            return bk.cpu_cores(dict(env, DSP_CPU_SYS=str(sysfs)))

        far = ["0,4", "1,5", "2,6", "3,7"]       # CPU 0 and its hyperthread 4
        self.assertEqual(cores("0-7", far), [[0, 4], [1, 5], [2, 6], [3, 7]])
        self.assertEqual(cores("0-7", ["0-1", "2-3", "4-5", "6-7"]), [[0, 1], [2, 3], [4, 5], [6, 7]])
        self.assertEqual(cores("1-2,5-6", far, v1=True), [[1, 5], [2, 6]])
        # A core of which the container may use one thread only, whichever.
        self.assertEqual(cores("0-1,5-6", far), [[0], [1, 5], [6]])
        # No hyperthreads, only on some cores, or nothing known about them.
        self.assertEqual(cores("0-3", ["0", "1", "2", "3"]), [[0], [1], [2], [3]])
        self.assertEqual(cores("0-3", ["0-1", "2", "3"]), [[0, 1], [2], [3]])
        self.assertEqual(cores("0-2", []), [[0], [1], [2]])
        self.assertEqual(cores("0-2", ["0,2"]), [[0, 2], [1]])
        # Files that contradict each other or hold nothing: every CPU thread is there, and once.
        (sysfs / "cpu1" / "topology").mkdir(parents=True)
        for text in ("", "junk", "0,2", "5"):
            (sysfs / "cpu1" / "topology" / "thread_siblings_list").write_text(text)
            env = dict(self.cpu_files({"cpuset.cpus.effective": "0-2"}), DSP_CPU_SYS=str(sysfs))
            self.assertEqual(bk.cpu_cores(env), [[0, 2], [1]], text)
        # An empty cpu set file: this process's own CPUs.
        env = dict(self.cpu_files({"cpuset.cpus.effective": ""}), DSP_CPU_SYS=str(sysfs / "none"))
        self.assertEqual(bk.cpu_cores(env), [[n] for n in sorted(os.sched_getaffinity(0))])
        # CPUs the host keeps isolated are not offered: told apart, and only those of this container.
        for isolated, want, left_out in (("4-7", [[0], [1], [2], [3]], [4, 5, 6, 7]), ("2-3,6-7,30", [[0, 4], [1, 5]], [2, 3, 6, 7]), ("5", [[0, 4], [1], [2, 6], [3, 7]], [5]),
                                         ("0-31", [], list(range(8))), ("8-9", [[0, 4], [1, 5], [2, 6], [3, 7]], []), ("", [[0, 4], [1, 5], [2, 6], [3, 7]], []),
                                         ("(null)", [[0, 4], [1, 5], [2, 6], [3, 7]], [])):
            with self.subTest(isolated=isolated):
                cores("0-7", far)
                (sysfs / "isolated").write_text(isolated + "\n")
                env = dict(self.cpu_files({"cpuset.cpus.effective": "0-7"}), DSP_CPU_SYS=str(sysfs))
                self.assertEqual((bk.cpu_cores(env), bk.cpu_isolated(env)), (want, left_out))
                self.assertEqual(bk.cpus_allowed(env), 8)  # Auto counts them, as it did

    def test_chosen_cores_as_in_lib_sh(self):
        """cpus_pick in bin/lib.sh takes the lists that setting_check takes, and gives the same CPUs of them."""
        lib = str(Path(PATH).with_name("lib.sh"))
        lists = ["0-3", "0-1,16-17", "17,0-1,1", " 2 - 3 , 9", "08-011", "0-9999", "40-50", "", ",", "3-1", "0-2,3-1", "0-10000",
                 "a", "1,", "-1", "1-2-3", "0", "0 1", "1 2-3"]
        sets = ({"cpuset.cpus.effective": "0-31\n"}, {"cpuset.cpus.effective": "1-3,17"}, {"cpuset/cpuset.effective_cpus": "2-9\n"},
                {"cpuset.cpus.effective": ""}, {})
        sysfs = Path(self.tmp.name) / "cpu"
        sysfs.mkdir()
        for files, isolated in itertools.product(sets, ("", "2-3,16", "0-31", "junk")):
            (sysfs / "isolated").write_text(isolated + "\n")
            env = dict(self.cpu_files(files), DSP_CPU_SYS=str(sysfs))
            out = subprocess.run(["bash", "-euc", 'source "$1"; shift; for x; do echo "[$(cpus_pick "cpus:$x")]"; done', "_", lib,
                                  *lists], env=env, capture_output=True, text=True, check=True).stdout.splitlines()
            mine = set(bk.cpu_set(env)) - set(bk.cpu_isolated(env))
            for text, got in zip(lists, out, strict=True):
                with self.subTest(files=files, isolated=isolated, list=text):
                    ok, value = bk.setting_check("workers", f"cpus:{text}")
                    want = [n for n in bk.cpu_list(value[5:]) if n in mine] if ok else []
                    self.assertEqual(got, "[" + ",".join(map(str, want)) + "]")

    def test_how_many(self):
        auto = {1: 1, 2: 1, 4: 1, 7: 1, 8: 2, 12: 3, 16: 4, 24: 6, 32: 8, 128: 8}
        self.assertEqual({n: bk.threads_for("auto", n) for n in auto}, auto)
        self.assertEqual([bk.threads_for(s, 16) for s in ("1", "6", "64")], [1, 6, 16])
        # The memory limits: 4 threads at the strongest level, 16 at the one below, none under that.
        self.assertEqual([bk.threads_for(s, 32, 4) for s in ("auto", "2", "32")], [4, 2, 4])
        self.assertEqual([bk.threads_for(s, 64, 3) for s in ("auto", "12", "64")], [8, 12, 16])
        self.assertEqual(bk.threads_for("64", 64, 2), 64)

    def test_one_thread_under_a_cpu_quota(self):
        """Threads at idle priority still spend the container's quota, so auto uses one; a number stays as it is."""
        self.assertEqual([bk.threads_for("auto", n, quota=True) for n in (1, 8, 32)], [1, 1, 1])
        self.assertEqual(bk.threads_for("6", 8, quota=True), 6)
        quota = Path(os.environ["DSP_CGROUP_ROOT"]) / "cpu.max"
        for text, auto in (("1600000 100000\n", 1), ("max 100000\n", 8), ("3200000 100000\n", 8)):
            quota.write_text(text)
            with self.subTest(quota=text):
                self.assertEqual(self.cfg(BACKUP_THREADS="auto").threads, auto)
                cpus = bk.Settings(Path(self.tmp.name) / "data").show()["cpus"]
                self.assertEqual((cpus["quota"], cpus["backup_threads_auto"]), (auto == 1, auto))

    @needs_zstd
    def test_read_limit_and_log_lines(self):
        for setting, step, threads, rate in (("auto", 2, 8, 400), ("1", 2, 1, 100), ("3", 2, 3, 300), ("8", 0, 8, 100)):
            cfg = self.cfg(BACKUP_THREADS=setting, BACKUP_COMPRESSION=step)
            self.assertEqual((cfg.threads, cfg.rate), (threads, rate * 1e6))
        self.assertNotIn("thread", bk.status_line(cfg))  # plain copies
        self.assertIn("compression 2 (zstd 3), 1 thread", bk.status_line(self.cfg(BACKUP_THREADS=1, BACKUP_COMPRESSION=2)))
        self.assertIn("compression 2 (zstd 3), 8 threads", bk.status_line(self.cfg(BACKUP_THREADS="auto")))
        # The worker and "Back up save now" use that limit.
        seen = []
        with mock.patch.object(bk, "backup_set", lambda *a, **k: seen.append(k["rate"]) or "x"), \
                mock.patch.object(bk, "lower_priority", lambda: None), mock.patch.object(bk.signal, "signal"):
            self.save()
            job = Path(self.tmp.name) / "job.json"
            job.write_text(json.dumps({"reason": "hourly", "stem": "_autosave_0"}))
            quiet(bk.worker, self.cfg(BACKUP_THREADS="2"), str(job))
        with mock.patch.object(bk, "backup_set", lambda *a, **k: seen.append(k["rate"]) or "x"), \
                mock.patch.object(bk, "lower_priority", lambda: None), mock.patch.object(bk.signal, "signal"), \
                mock.patch.object(bk, "backup_lock", lambda cfg: -1):
            quiet(bk.cmd_now, self.cfg(BACKUP_THREADS="3"), "manual")
        self.assertEqual(seen, [200e6, 300e6])

    @needs_zstd
    def test_round_trip(self):
        self.big()
        for step in (1, 2, 3):
            name, err = quiet(bk.backup_set, self.cfg(BACKUP_THREADS=3, BACKUP_COMPRESSION=step), "manual", "_autosave_0")
            self.assertTrue(name, err)
            out = Path(self.tmp.name) / f"out{step}"
            out.mkdir()
            bk.unpack(bk.Config(), self.backups / name, out)
            self.assertEqual((out / "_autosave_0.dsv").read_bytes(), (self.saves / "_autosave_0.dsv").read_bytes())
            (self.backups / name).unlink()

    @needs_zstd
    def test_every_thread_runs_at_idle_priority(self):
        """A real worker process; while it reads the last piece, each of its threads is looked up in /proc: nice 19,
        SCHED_IDLE, and the idle disk class."""
        self.big()
        job = Path(self.tmp.name) / "job.json"
        job.write_text(json.dumps({"reason": "hourly", "stem": "_autosave_0"}))
        code = (self.LOAD + "real, seen = b.Source.read, []\n"
                "def read(self, n=-1):\n"
                "    data = real(self, n)\n"
                "    if self.done == self.size and not seen:\n"
                "        for t in os.listdir('/proc/self/task'):\n"
                "            f = open(f'/proc/self/task/{t}/stat').read().rsplit(')', 1)[1].split()\n"
                "            io = subprocess.run(['ionice', '-p', t], capture_output=True, text=True).stdout.strip()\n"
                "            seen.append([int(f[16]), int(f[38]), os.sched_getscheduler(int(t)), io])\n"
                "    return data\n"
                "b.Source.read = read\n"
                f"rc = b.worker(b.Config(), {str(job)!r})\n"
                "print(json.dumps([rc, seen]))\n")
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=300,
                             env=dict(os.environ, BACKUP_THREADS="3"))
        rc, seen = json.loads(out.stdout)
        self.assertEqual(rc, 0, out.stderr)
        self.assertGreaterEqual(len(seen), 5, seen)  # reading, the one that calls zstd, zstd's three
        io = "idle" if shutil.which("ionice") else ""
        self.assertEqual([x for x in seen if x != [19, os.SCHED_IDLE, os.SCHED_IDLE, io]], [], seen)

    @needs_zstd
    def test_changed_while_read_leaves_nothing(self):
        stem = self.big()
        real, calls = bk.Source.read, []

        def touch(self_, n=-1):
            calls.append(1)
            if len(calls) == 4:
                os.utime(self_.f.name)
            return real(self_, n)
        with mock.patch.object(bk.Source, "read", touch), self.assertRaises(bk.Stop):
            quiet(bk.backup_set, self.cfg(BACKUP_THREADS=3), "start", stem)
        self.assertEqual(len(calls), 4)
        self.assertEqual(list(self.backups.iterdir()), [])
        self.assertTrue(bk.LEFT)
        bk.LEFT.clear()

    def run_worker(self, **env):
        job = Path(self.tmp.name) / "job.json"
        job.write_text(json.dumps({"reason": "hourly", "stem": "_autosave_0"}))
        code = self.LOAD + f"b.finish(b.main(['worker', {str(job)!r}]))\n"
        return subprocess.Popen([sys.executable, "-I", "-c", code], stderr=subprocess.PIPE, text=True,
                                env=dict(os.environ, **env))

    def wait_partial(self):
        deadline = time.time() + 120
        while time.time() < deadline and not list(self.backups.glob(".*.partial")):
            time.sleep(0.05)
        got = list(self.backups.glob(".*.partial"))
        self.assertTrue(got, "the worker did not start writing")
        return got[0]

    @needs_zstd
    def test_pauses_while_the_game_saves(self):
        self.big()
        tmp = self.saves / "_autosave_tmp.dsv"
        tmp.write_bytes(b"the game is saving")
        p = self.run_worker(BACKUP_THREADS="3")
        partial = self.wait_partial()
        size = partial.stat().st_size
        time.sleep(1.5)
        self.assertEqual(partial.stat().st_size, size)
        self.assertIsNone(p.poll())
        tmp.unlink()  # the game's save is done: the backup goes on
        _, err = p.communicate(timeout=300)
        self.assertEqual(p.returncode, 0, err)
        name = [e[1] for e in bk.entries(self.backups)]
        self.assertEqual(len(name), 1)
        bk.unpack(bk.Config(), name[0], None)

    @needs_zstd
    def test_stop_at_the_strongest_level(self):
        """Pieces of 32 MB at zstd 19 take a thread many seconds each; a stop does not wait for them, neither while
        the save is still read (160 MB: more than the threads take in at once) nor at the end (48 MB: all of it is
        read, the last pieces are compressed)."""
        for size in (160 << 20, 48 << 20):
            with self.subTest(size=size):
                self.stop_at_19(size)

    def stop_at_19(self, size):
        self.big(size=size)
        p = self.run_worker(BACKUP_THREADS="2", BACKUP_COMPRESSION="4")
        self.wait_partial()
        # Until the threads have work and the reading waits for them.
        deadline = time.time() + 60
        while time.time() < deadline and len(os.listdir(f"/proc/{p.pid}/task")) < 4:
            time.sleep(0.05)
        self.assertGreaterEqual(len(os.listdir(f"/proc/{p.pid}/task")), 4)
        time.sleep(2)
        self.assertIsNone(p.poll())
        t0 = time.monotonic()
        p.send_signal(signal.SIGTERM)
        _, err = p.communicate(timeout=120)
        self.assertEqual((p.returncode, list(self.backups.iterdir())), (1, []), err)
        self.assertLess(time.monotonic() - t0, 20)  # 0.02 s here; about 40 s when it waits for the pieces

    def test_a_killed_worker_leaves_nothing(self):
        """The keeper kills a worker that does not end in time, and removes what it left."""
        k = KeeperSteps.keeper(self)
        (self.backups / ".x.tar.zst.partial").write_bytes(b"half")
        calls = []

        class Stuck:
            def poll(self):
                return None

            def wait(self, timeout=None):
                calls.append("wait")
                if timeout is None:
                    raise AssertionError("waits without a limit")
                else:
                    raise subprocess.TimeoutExpired("x", timeout)

            terminate = lambda self: calls.append("terminate")
            kill = lambda self: calls.append("kill")
        k.worker = Stuck()
        k.stop_worker()  # it does not end after the kill either (a disk that hangs): not waited for
        self.assertEqual((calls, list(self.backups.iterdir())), (["terminate", "wait", "kill", "wait"], []))
        self.assertIsNone(k.worker)


class FakeProc:
    def __init__(self):
        self.done = False

    def poll(self):
        return 0 if self.done else None


class KeeperSteps(Base):
    def keeper(self, **env):
        self.now = [1_000_000.0]
        log = Path(self.tmp.name) / "LogOutput.log"
        log.write_text("[Info   :NebulaMultiplayerMod] Listening server on port 8470\n")
        e = dict(os.environ, DSP_GAME_LOG=str(log), DSP_SERVER_PID="0", DSP_UPDATE_SPEC="nebula-NebulaMultiplayerMod",
                 DSP_GAME_DIR=str(Path(self.tmp.name) / "game"), **{k: str(v) for k, v in env.items()})
        k = bk.Keeper(bk.Config(), env=e, clock=lambda: self.now[0])
        self.spawned = []

        def spawn(reason, stem, ident):
            self.spawned.append((reason, stem))
            k.worker = FakeProc()
            k.started_backup(reason)
        k.spawn = spawn
        self.log = log
        return k

    def test_start_then_hourly(self):
        self.save("mysave")
        k = self.keeper(DSP_LOADED_SAVE="mysave", BACKUP_EVERY=60)
        k.step_backup()
        self.assertEqual(self.spawned, [])  # not loaded yet
        with open(self.log, "a") as f:
            f.write("[Info   :NebulaMultiplayerMod] ==== Game load completed ====\n")
        k.step_backup()
        self.assertEqual(self.spawned, [("start", "mysave")])
        self.save()  # an autosave
        k.worker.done = True
        for _ in range(3):
            k.step_backup()
        self.assertEqual(len(self.spawned), 1)  # less than 60 minutes since the last
        self.now[0] += 3600
        k.step_backup()
        k.step_backup()
        self.assertEqual(self.spawned[-1], ("hourly", "_autosave_0"))
        # One at a time: a new autosave while the worker writes waits.
        self.now[0] += 7200
        self.save(tick=9)
        k.step_backup(), k.step_backup()
        self.assertEqual(len(self.spawned), 2)

    def test_a_backup_that_does_not_end_is_told(self):
        """No other one is made meanwhile, so the log says why: every two hours, by a clock that only goes on."""
        k = self.keeper()
        k.worker, t0 = FakeProc(), k.worker_began
        told = []
        for h in (1.9, 2.01, 3.9, 4.02, 5):
            with mock.patch.object(bk.time, "monotonic", lambda: t0 + h * 3600):
                busy, err = quiet(k.busy)
            self.assertTrue(busy)
            told.append(err.count("still not done"))
            # For the page: since when.
            slow = bk.state_read(k.cfg).get("slow")
            self.assertTrue(slow is None if h < 2 else abs(time.time() - h // 2 * 2 * 3600 - slow["since"]) < 200, (h, slow))
        self.assertEqual(told, [0, 1, 0, 1, 0])
        bk.state_write(k.cfg, last_at=5)
        k.worker.done = True  # it ended after all
        self.assertFalse(k.busy())
        self.assertEqual((bk.state_read(k.cfg)["slow"], bk.state_read(k.cfg)["last_at"]), (None, 5))

    def test_hourly_errored_autosave(self):
        self.save("mysave")
        k = self.keeper(DSP_LOADED_SAVE="mysave")
        self.log.write_text("==== Game load completed ====\n")
        k.step_backup()
        k.worker.done = True
        self.save()
        self.save("_autosave_errored", tick=7)
        os.utime(self.saves / "_autosave_errored.dsv", (time.time() - 20, time.time() - 20))
        self.now[0] += 3601
        k.step_backup(), k.step_backup()
        self.assertEqual(self.spawned[-1], ("hourly", "_autosave_errored"))

    def test_says_when_the_save_is_loaded(self):
        """One line once the game has loaded, also with backups off and for a new game."""
        for env, world, name in (({"DSP_LOADED_SAVE": "_lastexit_"}, "golden-lantern", "golden-lantern"),
                                 ({"BACKUP_KEEP": 0}, "cygnus-drift", "cygnus-drift"),  # a new game: no save yet
                                 ({"DSP_LOADED_SAVE": "mysave", "BACKUP_KEEP": 0}, "", "mysave"),
                                 ({"BACKUP_KEEP": 0}, "", "the new game")):
            with self.subTest(name=name):
                k = self.keeper(DSP_LOAD_STARTED=1_000_000 - 2, **env)
                k.cfg.world = world
                self.assertEqual(quiet(k.step_loaded)[1], "")
                self.log.write_text("==== Game load completed ====\n")
                self.now[0] += 44
                self.assertIn(f"Saves: {name} is loaded (46 s); players can join", quiet(k.step_loaded)[1])
                self.assertEqual(quiet(k.step_loaded)[1], "")

    def test_same_save_not_twice(self):
        self.save("mysave")
        bk.state_write(bk.Config(), last_identity=bk.identity(bk.read_header(self.saves / "mysave.dsv")))
        k = self.keeper(DSP_LOADED_SAVE="mysave")
        self.log.write_text("==== Game load completed ====\n")
        k.step_backup()
        self.assertEqual(self.spawned, [])

    def test_off(self):
        self.save("mysave")
        k = self.keeper(DSP_LOADED_SAVE="mysave")
        k.cfg = self.cfg(BACKUP_KEEP=0)
        self.log.write_text("==== Game load completed ====\n")
        k.step_backup()
        self.assertEqual(self.spawned, [])

    def test_update_waits_for_nobody(self):
        k = self.keeper(UPDATE_CHECK_HOURS=6)
        calls, kills, count = [], [], [1]
        plan = {"action": "mods", "text": "Updating Nebula 0.9.27 → 0.9.28 (made for game 0.10.35.29659)"}

        class Done:
            stdout = json.dumps(plan)
        real_run, real_players, real_kill = bk.subprocess.run, bk.players, bk.os.kill
        bk.subprocess.run = lambda cmd, **kw: calls.append(cmd) or Done()
        bk.players = lambda port: (calls.append(("port", port)), count[0])[1]
        bk.os.kill = lambda pid, sig: kills.append(sig)
        k.server_pid = 4242
        try:
            _, err = quiet(k.step_update)
            self.assertEqual(calls, [])  # the first check is an hour after the start
            self.now[0] += 3600
            done, err = quiet(k.step_update)
            self.assertFalse(done)
            self.assertEqual(calls[0][:2], ["dsp-mods", "check"])
            self.assertEqual(calls[1][:4], ["nice", "-n", "19", "dsp-mods"])  # the new mods downloaded ahead
            self.assertIn(("port", 8470), calls)
            self.assertIn("Update ready: Updating Nebula 0.9.27 → 0.9.28 (made for game 0.10.35.29659). The "
                          "server saves and restarts to apply it once nobody has been connected for 5 minutes.", err)
            for _ in range(30):  # a player stays on: nothing happens, however long
                self.now[0] += 60
                self.assertFalse(quiet(k.step_update)[0])
            count[0] = 0
            self.assertFalse(quiet(k.step_update)[0])
            self.now[0] += 299
            self.assertFalse(quiet(k.step_update)[0])
            count[0] = 1  # somebody joins: the 5 minutes start again
            self.assertFalse(quiet(k.step_update)[0])
            count[0] = 0
            self.now[0] += 1
            self.assertFalse(quiet(k.step_update)[0])
            self.now[0] += 300
            done, err = quiet(k.step_update)
            self.assertTrue(done)
            self.assertEqual(kills, [signal.SIGUSR1])
            self.assertIn("Nobody has been connected for 5 minutes: saving and restarting to apply the update.", err)
        finally:
            bk.subprocess.run, bk.players, bk.os.kill = real_run, real_players, real_kill

    def test_no_update_means_no_restart(self):
        k = self.keeper(UPDATE_CHECK_HOURS=6)

        class Done:
            stdout = json.dumps({"action": "keep", "text": "held"})
        real_run = bk.subprocess.run
        bk.subprocess.run = lambda cmd, **kw: Done()
        try:
            self.now[0] += 3600
            self.assertFalse(quiet(k.step_update)[0])
            self.assertIsNone(k.ready)
            self.assertEqual(k.next_check, self.now[0] + 6 * 3600)
        finally:
            bk.subprocess.run = real_run
        self.assertFalse(quiet(self.keeper(AUTO_UPDATE="off").step_update)[0])
        self.assertIsNone(self.keeper(UPDATE_CHECK_HOURS=0).next_check)

    def test_players_and_port(self):
        self.assertEqual(bk.count_players(""), 0)
        self.assertEqual(bk.count_players("0 0 172.17.0.2:8469 10.0.1.243:51234\n0 0 172.17.0.2:8469 10.0.1.5:4000\n"), 2)
        self.assertEqual(bk.listen_port(Path(self.tmp.name) / "none.log"), 8469)

    def test_game_version(self):
        g = Path(self.tmp.name) / "game" / "Updates"
        g.mkdir(parents=True)
        (g / "Versions.txt").write_bytes(b"\xef\xbb\xbf0.4.11.4516,True,2018\r\n0.10.35.29659,False,2026\r\n0.10.35.29642,True,x\r\n")
        self.assertEqual(bk.game_version(g.parent), "0.10.35.29659")


class KeeperActivity(KeeperSteps):
    """The extra backup after big changes (reason activity): only from the settled autosave's header and file sizes,
    at most one per 15 minutes, off with backup_activity or with timed backups off."""
    MB = 1 << 20

    def started(self, size=4 * (1 << 20), tick=1000, **env):
        self.save("mysave", size=size, tick=tick)
        os.environ.update(env)
        k = self.keeper(DSP_LOADED_SAVE="mysave", **env)
        self.log.write_text("==== Game load completed ====\n")
        k.step_backup()
        self.assertEqual(self.spawned, [("start", "mysave")])
        # What the worker's backup_set records.
        bk.state_write(bk.Config(), last_identity=bk.identity(bk.read_header(self.saves / "mysave.dsv")))
        k.worker.done = True
        return k

    def autosave(self, k, minutes, size, tick_minutes=None, base_tick=1000):
        """The clock MINUTES after the start backup; an autosave TICK_MINUTES (default MINUTES) of play later."""
        self.now[0] = 1_000_000.0 + minutes * 60
        played = minutes if tick_minutes is None else tick_minutes
        self.save(size=size, tick=base_tick + int(played * 3600))
        out = []
        for _ in range(2):  # settled: the same files over two polls
            out.append(quiet(k.step_backup)[1])
        return "".join(out)

    def test_big_change_rules(self):
        base = [638000000000000000, 1000, 100 * self.MB]
        h = lambda minutes, size: {"tick": 1000 + minutes * 3600, "size": size}
        self.assertIn("16 min played, the save grew 10%", bk.big_change(base, h(16, 110 * self.MB)))
        self.assertIn("shrank 6%", bk.big_change(base, h(30, 94 * self.MB)))  # a lot torn down counts too
        self.assertEqual(bk.big_change(base, h(14, 150 * self.MB)), "")  # not enough play
        self.assertEqual(bk.big_change(base, h(60, 100 * self.MB + 1_040_000)), "")  # not changed enough: under 1 MB
        # A grown save: 1 % (5 % of 130 MB was 8,000 to 14,000 buildings and belt pieces in an hour, so it never came).
        grown = [638000000000000000, 1000, 130 * self.MB]
        self.assertEqual(bk.big_change(grown, h(60, 131 * self.MB)), "")
        self.assertIn("the save grew 2%", bk.big_change(grown, h(60, 132 * self.MB)))
        # A large factory where nobody builds: its size moved by 0.13 of 580 MB in two minutes, then stayed.
        self.assertEqual(bk.big_change([1, 1000, 580 * self.MB], h(60, 581 * self.MB)), "")
        self.assertEqual(bk.big_change([1, 1000, 4 * self.MB], h(60, 4 * self.MB + 900_000)), "")  # under 1 MB
        self.assertEqual(bk.big_change(base, {"tick": 10, "size": 200 * self.MB}), "")  # an older save loaded
        for bad in (None, [], [1, 2], ["a", 1, 2], [1, 1000, 0]):
            self.assertEqual(bk.big_change(bad, h(60, 200 * self.MB)), "")

    def test_trigger(self):
        k = self.started()
        err = self.autosave(k, 20, 5 * self.MB)
        self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))
        self.assertIn("Backups: an extra backup after big changes (20 min played, the save grew 25% since the last "
                      "backup)", err)

    def test_no_trigger_small_change_or_little_play(self):
        k = self.started()
        self.autosave(k, 20, 4 * self.MB + 100_000)  # 2 % bigger
        self.autosave(k, 25, 6 * self.MB, tick_minutes=10)  # much bigger, but only 10 minutes played (paused)
        self.assertEqual(self.spawned, [("start", "mysave")])
        # The hourly backup comes as before.
        self.autosave(k, 61, 4 * self.MB + 200_000)
        self.assertEqual(self.spawned[-1], ("hourly", "_autosave_0"))

    def test_rate_limit(self):
        k = self.started()
        self.autosave(k, 14, 8 * self.MB, tick_minutes=30)  # under 15 minutes since the start backup
        self.assertEqual(len(self.spawned), 1)
        self.autosave(k, 16, 8 * self.MB, tick_minutes=32)
        self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))
        k.worker.done = True
        bk.state_write(bk.Config(), last_identity=bk.identity(bk.read_header(self.saves / "_autosave_0.dsv")))
        self.autosave(k, 25, 16 * self.MB, tick_minutes=60)  # big again, but 9 minutes after the extra one
        self.assertEqual(len(self.spawned), 2)
        self.autosave(k, 32, 8 * self.MB + 1, tick_minutes=70)  # 16 minutes after it, compared with it: a small change
        self.assertEqual(len(self.spawned), 2)
        self.autosave(k, 33, 24 * self.MB, tick_minutes=71)
        self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))
        self.assertEqual(len(self.spawned), 3)

    def test_one_at_a_time_and_weighed_once(self):
        k = self.started()
        k.worker.done = False  # the start backup is still being written
        self.autosave(k, 20, 6 * self.MB)
        self.assertEqual(len(self.spawned), 1)
        k.worker.done = True
        calls = []
        real = bk.big_change
        bk.big_change = lambda base, header: calls.append(1) or ""
        try:
            self.autosave(k, 21, 4 * self.MB)
            for _ in range(5):
                k.step_backup()
        finally:
            bk.big_change = real
        self.assertEqual(len(calls), 1)  # the same autosave is weighed once, not at every poll

    def test_off(self):
        for env in ({"BACKUP_ACTIVITY": "off"}, {"BACKUP_EVERY": "0"}):
            with self.subTest(env=env):
                os.environ.pop("BACKUP_ACTIVITY", None)
                self.spawned = []
                bk.state_write(bk.Config(), last_identity=None)
                k = self.started(**env)
                self.autosave(k, 30, 8 * self.MB)
                self.assertEqual(self.spawned, [("start", "mysave")])

    def test_activity_does_not_push_back_the_timed_backup(self):
        """A long building session: an extra backup every 15-20 minutes, and the hourly one still comes on time."""
        k = self.started()
        size = 4 * self.MB
        for minutes in (20, 40):
            size *= 2
            self.autosave(k, minutes, size)
            self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))
            k.worker.done = True
            bk.state_write(bk.Config(), last_identity=bk.identity(bk.read_header(self.saves / "_autosave_0.dsv")))
        self.autosave(k, 61, size + 1)  # 61 minutes after the start backup, 21 after the last extra one
        self.assertEqual(self.spawned[-1], ("hourly", "_autosave_0"))
        self.assertEqual(len(self.spawned), 4)

    def test_held_after_a_skip(self):
        """A backup skipped for lack of room: no extra backups (and no retry every 15 minutes) until one works."""
        k = self.started()
        bk.state_write(bk.Config(), activity_held=True)
        self.autosave(k, 20, 8 * self.MB)
        self.autosave(k, 40, 16 * self.MB, tick_minutes=40)
        self.assertEqual(self.spawned, [("start", "mysave")])
        self.autosave(k, 61, 16 * self.MB + 1, tick_minutes=61)
        self.assertEqual(self.spawned[-1], ("hourly", "_autosave_0"))  # the timed one still tries
        k.worker.done = True
        bk.state_write(bk.Config(), activity_held=False,
                       last_identity=bk.identity(bk.read_header(self.saves / "_autosave_0.dsv")))
        self.autosave(k, 80, 32 * self.MB, tick_minutes=80)
        self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))

    def test_backup_set_holds_and_clears(self):
        self.save("mysave", size=4 * self.MB)
        cfg = bk.Config()
        real = bk.room_for
        bk.room_for = lambda *a, **kw: "no room"
        try:
            self.assertEqual(quiet(bk.backup_set, cfg, "activity", "mysave")[0], "")
        finally:
            bk.room_for = real
        self.assertTrue(bk.state_read(cfg).get("activity_held"))
        before = bk.state_read(cfg).get("last_timed_at")
        name = quiet(bk.backup_set, cfg, "activity", "mysave")[0]
        self.assertIn("_activity_mysave", name)
        st = bk.state_read(cfg)
        self.assertFalse(st.get("activity_held"))
        self.assertEqual(st.get("last_timed_at"), before)  # an activity backup is not a timed one
        self.assertIn("_hourly_mysave", quiet(bk.backup_set, cfg, "hourly", "mysave")[0])
        self.assertTrue(bk.state_read(cfg).get("last_timed_at"))

    def test_keeper_reads_timers_from_state(self):
        bk.state_write(bk.Config(), last_at=1_000_000.0 - 60, last_timed_at=1_000_000.0 - 1800)
        k = self.keeper()
        self.assertEqual((k.last_at, k.last_timed_at), (1_000_000.0 - 60, 1_000_000.0 - 1800))
        bk.state_write(bk.Config(), last_timed_at=None)
        self.assertEqual(self.keeper().last_timed_at, 1_000_000.0 - 60)  # a state from before: last_at

    def test_setting_applies_live(self):
        k = self.started()
        settings = bk.Settings(bk.Config().data)
        quiet(settings.change, {"set": {"backup_activity": False}})
        _, err = quiet(k.reload_settings)
        self.assertIn("extra after big changes off", err)
        self.autosave(k, 30, 8 * self.MB)
        self.assertEqual(len(self.spawned), 1)

    def test_cost_headers_only(self):
        """The check reads headers and file sizes only: with a 2 GB autosave (sparse), a round reads a few KB."""
        k = self.started(size=1 << 30)
        self.now[0] = 1_000_000.0 + 20 * 60
        big = 2 << 30
        head = self.saves / "head.dsv"
        dsv(head, size=4096, tick=1000 + 20 * 3600)
        data = bytearray(head.read_bytes()[:64])
        head.unlink()
        struct.pack_into("<q", data, 6, big)
        p = self.saves / "_autosave_0.dsv"
        with open(p, "wb") as f:
            f.write(data)
            f.truncate(big)
        old = time.time() - 60
        os.utime(p, (old, old))

        def rchar():
            return int(next(line for line in Path("/proc/self/io").read_text().splitlines()
                            if line.startswith("rchar")).split()[1])
        t0, r0 = time.perf_counter(), rchar()
        for _ in range(3):
            quiet(k.step_backup)
        t, read = time.perf_counter() - t0, rchar() - r0
        self.assertEqual(self.spawned[-1], ("activity", "_autosave_0"))
        self.assertLess(read, 64 * 1024, f"{read} bytes read for a 2 GB save")
        self.assertLess(t, 1.0)


class Commands(Base):
    @needs_zstd
    def test_status_and_list(self):
        r, err = quiet(bk.main, ["status"])
        self.assertEqual(r, 0)
        self.assertIn(f"Backups: none yet in {self.backups}; keeping 12, every 60 min while the server runs, "
                      "compression 2 (zstd 3)", err)
        self.save("big", size=8000)
        bk.free_bytes = lambda path: 1000
        r, err = quiet(bk.main, ["status"])
        self.assertEqual(r, 3)
        self.assertIn("Keep fewer, or point Backups at a bigger disk.", err)
        out = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(out):
            bk.main(["list"])
        self.assertEqual(out.getvalue(), f"No backups in {self.backups}.\n")
        os.environ["BACKUP_KEEP"] = "0"
        self.assertIn("Backups: off (BACKUP_KEEP=0)", quiet(bk.main, ["status"])[1])
        self.assertEqual(quiet(bk.main, ["now", "update"])[0], 0)
        self.assertEqual(list(self.backups.iterdir()), [])


def text7(s):
    b = s.encode()
    out, n = b"", len(b)
    while True:
        c = n & 0x7F
        n >>= 7
        out += bytes([c | (0x80 if n else 0)])
        if not n:
            return out + b


def full_dsv(path, name="My Cluster", seed=12345, stars=64, tick=3600 * 60 * 5, peace=False, hv=7, dv=7,
             version=(0, 10, 35, 29659), size=6000, complete=True, age=120, gd=(4, 0), body=b""):
    """A save with every header field save_details reads (GameSave.SaveCurrentGame, GameData.ImportGameDesc,
    GameDesc.Import), then BODY (see made_player) and filler. GD: version and patch of the game's data."""
    flags = (b"\0" + (b"\1" if peace else b"\0")) if hv >= 7 else b""
    flags += b"\0" if hv >= 8 else b""
    account = struct.pack("<iiQ", 0, 1, 76561198000000000) + text7("someone")
    head = flags + struct.pack(f"<{4 if hv >= 6 else 3}i", *version[:4 if hv >= 6 else 3]) \
        + struct.pack("<qq", tick, 638700000000000000) + struct.pack("<i", 3) + b"img"
    if hv >= 5:
        head += account + struct.pack("<Q", 1000)
    head += struct.pack("<ii", *gd) + account + text7(name)
    head += struct.pack("<i", dv) + struct.pack("<q", 638600000000000000)
    if dv >= 6:
        head += struct.pack("<4i", 0, 10, 35, 29659)
    head += struct.pack("<iii", 0, seed, stars) + struct.pack("<i", 1) + struct.pack("<f", 1.5)
    head += struct.pack("<i", 2) + struct.pack("<2i", 1, 2) + b"\1"
    if dv >= 7:
        head += (b"\1" if peace else b"\0") + b"\0"
    head += body
    pre = b"VFSAVE"
    total = len(pre) + 12 + len(head)
    size = max(size, total)
    data = pre + struct.pack("<qi", size if complete else 0, hv) + head
    data += (b"factory" * (size // 7 + 1))[: size - len(data)]
    Path(path).write_bytes(data)
    old = time.time() - age
    os.utime(path, (old, old))
    return Path(path)


class SaveDetails(Base):
    def test_every_field(self):
        d = bk.save_details(full_dsv(self.saves / "a.dsv", name="Café", seed=777, stars=32, peace=True))
        self.assertNotIn("error", d)
        self.assertEqual((d["game_name"], d["galaxy_seed"], d["star_count"], d["saved_with"], d["dark_fog"],
                          d["resource_multiplier"], d["play_time_h"], d["length_ok"], d["created_with"]),
                         ("Café", 777, 32, "0.10.35.29659", False, 1.5, 5.0, True, "0.10.35.29659"))
        d = bk.save_details(full_dsv(self.saves / "b.dsv", hv=8))
        self.assertEqual((d["dark_fog"], d["header_version"]), (True, 8))
        old = bk.save_details(full_dsv(self.saves / "c.dsv", hv=5, dv=5, version=(0, 9, 27)))
        self.assertEqual((old["saved_with"], old["created_with"], old["dark_fog"]), ("0.9.27", "build 0", False))

    def test_numbers_json_cannot_hold(self):
        """A resource multiplier that is no number would make the whole answer of /api/import and /api/worlds unreadable."""
        good = full_dsv(self.saves / "a.dsv").read_bytes()
        self.assertEqual(good.count(struct.pack("<f", 1.5)), 1)
        for bad in ("nan", "inf", "-inf"):
            (self.saves / "a.dsv").write_bytes(good.replace(struct.pack("<f", 1.5), struct.pack("<f", float(bad))))
            d = bk.save_details(self.saves / "a.dsv")
            self.assertEqual((d["resource_multiplier"], d["dark_fog"], "error" in d), (None, True, False))
            json.dumps(d, allow_nan=False)

    def test_bad_files(self):
        (self.saves / "x.dsv").write_bytes(b"PK\3\4 nothing like a save")
        self.assertFalse(bk.save_details(self.saves / "x.dsv")["magic_ok"])
        p = full_dsv(self.saves / "y.dsv")
        p.write_bytes(p.read_bytes()[:60])
        self.assertIn("ends inside", bk.save_details(p)["error"])
        os.symlink(p, self.saves / "z.dsv")
        self.assertIn("error", bk.save_details(self.saves / "z.dsv"))  # never follows a link
        self.assertFalse(bk.save_details(full_dsv(self.saves / "w.dsv", complete=False))["length_ok"])


class Ids(unittest.TestCase):
    def test_galaxy_names(self):
        import random
        r = random.Random(7)
        for _ in range(500):
            n = bk.galaxy_name(r)
            self.assertRegex(n, r"^[a-z]+(-[a-z]+){1,2}$")
            self.assertEqual(bk.id_problem(n), "", n)
            self.assertLessEqual(len(n), 40)
        for words in (bk.NAME_ADJ, bk.NAME_STAR, bk.NAME_NOUN):
            self.assertEqual(len(words), len(set(words)))
            self.assertTrue(all(re.fullmatch(r"[a-z]+", x) for x in words))
        self.assertFalse(set(bk.NAME_ADJ) & set(bk.NAME_NOUN))  # no deep-deep
        # Unique: a taken name is never given; when (nearly) all are taken a number goes on the end.
        taken = set()
        for _ in range(300):
            n = bk.new_save_id(taken.__contains__, random.Random(len(taken)))
            self.assertNotIn(n, taken)
            taken.add(n)
        n = bk.new_save_id(lambda x: not x.endswith("-2"), random.Random(1), tries=5)
        self.assertTrue(n.endswith("-2") and bk.id_problem(n) == "", n)

    def test_rules(self):
        for good in ("main", "jasons-run", "a", "w_2", "x" * 40, "9lives"):
            self.assertEqual(bk.id_problem(good), "", good)
        for bad in ("", "Main", "a.b", "a b", "_x", "-x", "x" * 41, "import", "previous", "restored-1", "../x",
                    "a/b", None, "é"):
            self.assertTrue(bk.id_problem(bad), bad)
        self.assertEqual(bk.slug("  Jason's Run!! 2 "), "jason-s-run-2")
        self.assertEqual(bk.slug("_lastexit_"), "lastexit")
        self.assertEqual(bk.clean_text("a\nb\x00c" + "d" * 100, 10), "abcddddddd")


class WBase(Base):
    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.data, self.root = base / "data", base / "saves"
        self.data.mkdir()
        g = base / "game" / "Updates"
        g.mkdir(parents=True)
        (g / "Versions.txt").write_text("0.10.35.29659,False,2026-12-07\n")
        self.pidfile = base / "server.pid"

    def w(self):
        return bk.Worlds(bk.Config())

    def set_of(self, folder, stem, sidecars=(".server",), **kw):
        full_dsv(Path(folder) / f"{stem}.dsv", **kw)
        for ext in sidecars:
            p = Path(folder) / f"{stem}{ext}"
            p.write_bytes(b"side" + stem.encode() + ext.encode())
            os.utime(p, (time.time() - 120, time.time() - 120))

    def layout(self):
        """{relative path: bytes} of the Save folder and saves/worlds (world.json left out)."""
        out = {}
        for top in (self.saves, self.root / "worlds"):
            for p in sorted(top.rglob("*")):
                if p.is_file() and p.name not in ("world.json",):
                    out[str(p.relative_to(top.parent))] = p.read_bytes()
        return out


class Migration(WBase):
    def test_saves_become_main_in_place(self):
        self.set_of(self.saves, "_lastexit_", name="Old Cluster")
        self.set_of(self.saves, "_autosave_0", age=500)
        before = sorted(p.name for p in self.saves.iterdir())
        legacy = self.backups / "2026-12-01_10-00-00_start__lastexit_.tar.zst"
        legacy.write_bytes(b"x" * 10)
        w = self.w()
        quiet(w.init)
        self.assertEqual(sorted(p.name for p in self.saves.iterdir()), before)  # nothing moved
        st = w.state()
        self.assertEqual((st["active"], st["legacy_world"]), ("main", "main"))
        self.assertEqual(w.info("main")["name"], "Old Cluster")
        self.assertTrue((self.root / "worlds" / "main" / "RUNNING.txt").exists())
        self.assertIn("Running now: main (Old Cluster)", (self.root / "README.txt").read_text())
        for d in ("import", "import/done", "import/rejected", "trash"):
            self.assertTrue((self.root / d).is_dir(), d)
        b = w.backups()["backups"]
        self.assertEqual([(x["world"], x["legacy"]) for x in b], [("main", True)])
        cfg = bk.Config()
        self.assertEqual((cfg.world, cfg.backups), ("main", self.backups / "main"))
        quiet(w.init)  # a second start changes nothing
        self.assertEqual(w.state()["active"], "main")

    def test_no_saves_new_galaxy_name(self):
        # A fresh install: the new game's save gets a galaxy name (not main), used as its name too.
        w = self.w()
        _, err = quiet(w.init)
        wid = w.active()
        self.assertNotEqual(wid, "main")
        self.assertRegex(wid, r"^[a-z]+(-[a-z]+){1,2}$")
        self.assertEqual(bk.id_problem(wid), "")
        self.assertIn(f"the new game is the save {wid}", err)
        self.assertIsNone(w.request())
        e = w.list()["worlds"][0]
        self.assertEqual((e["id"], e["name"], e["has_save"]), (wid, wid, False))
        quiet(w.init)  # a second start keeps it
        self.assertEqual(w.active(), wid)
        # Two fresh installs do not share a name (the lab and tests tell them apart).
        names = {bk.galaxy_name() for _ in range(40)}
        self.assertGreater(len(names), 30)

    def test_new_game_seed_from_the_log(self):
        # Nebula's -newgame-cfg picks a random seed (galaxySeed -1); the log line says which, and world.json keeps
        # it with the stars for the WebUI until the first autosave.
        glog = Path(self.tmp.name) / "LogOutput.log"
        glog.write_text("[Info   :NebulaMultiplayerMod] >> Creating new game (48213907, 64, 1.0)\n"
                        "==== Game load completed ====\n")
        w = bk.Worlds(bk.Config(), dict(os.environ, DSP_GAME_LOG=str(glog)))
        quiet(w.init)
        wid = w.active()
        self.assertTrue(w.loaded())
        info = w.info(wid)
        self.assertEqual((info["galaxy_seed"], info["star_count"], info["resource_multiplier"]), (48213907, 64, 1.0))
        e = w.list()["worlds"][0]
        self.assertEqual((e["galaxy_seed"], e["star_count"], e["save"]), (48213907, 64, None))
        # A loaded save: its header wins, and a log without the line changes nothing.
        glog.write_text("==== Game load completed ====\n")
        self.assertTrue(w.loaded())
        self.assertEqual(w.info(wid)["galaxy_seed"], 48213907)
        self.assertEqual(bk.new_game_desc(Path(self.tmp.name) / "missing.log"), {})

    def test_first_import_runs_when_nothing_else(self):
        self.set_of(self.root / "import" if (self.root / "import").mkdir(parents=True) is None else None, "pcsave",
                    name="From PC")
        w = self.w()
        _, err = quiet(w.init)
        self.assertIn("imported pcsave.dsv as save from-pc", err)
        self.assertEqual(w.request()["to"], "from-pc")
        r, _ = quiet(w.apply)
        self.assertEqual((r["applied"], r["to"], r["from"]), (True, "from-pc", ""))
        self.assertTrue((self.saves / "from-pc.dsv").exists())
        self.assertEqual(w.active(), "from-pc")


class Import(WBase):
    def setUp(self):
        super().setUp()
        self.w_ = self.w()
        self.w_.layout()
        quiet(self.w_.init)
        self.imp = self.root / "import"

    def test_good_set(self):
        self.set_of(self.imp, "_lastexit_", sidecars=(".server", ".moddsv"), name="Jason's Run")
        got = self.w_.scan()
        e = got["sets"][0]
        self.assertEqual((e["status"], e["suggested_id"], e["save"]["galaxy_seed"]), ("warn", "jason-s-run", 12345))
        self.assertEqual([x["code"] for x in e["warnings"]], ["mods"])
        r, err = quiet(self.w_.import_set, "_lastexit_")
        self.assertEqual(r["id"], "jason-s-run")
        world = self.root / "worlds" / "jason-s-run"
        self.assertEqual(sorted(p.name for p in world.iterdir()),
                         ["jason-s-run.dsv", "jason-s-run.moddsv", "jason-s-run.server", "world.json"])
        self.assertEqual(sorted(p.name for p in (self.imp / "done").iterdir()),
                         ["_lastexit_.dsv", "_lastexit_.moddsv", "_lastexit_.server"])
        self.assertEqual(self.w_.info("jason-s-run")["name"], "Jason's Run")
        self.assertEqual([p.name for p in self.root.joinpath("worlds").iterdir() if p.name.startswith(".")], [])
        with self.assertRaises(bk.Fail) as f:
            self.set_of(self.imp, "again")
            self.w_.import_set("again", wid="jason-s-run")
        self.assertEqual(f.exception.code, "exists")

    def test_name_follows_an_id_the_user_chose(self):
        """A save imported under an id of the user's own is shown under it; the suggested id keeps the in-game name,
        and a display name that was given wins. The in-game name stays in the save's facts."""
        for wid, display, name in (("personal-game-test1", None, "personal-game-test1"), ("multiplayer1", None,
                                   "Multiplayer1"), (None, None, "Multiplayer1"), ("mine", "My game", "My game")):
            with self.subTest(wid=wid, display=display):
                self.set_of(self.imp, "_lastexit_", name="Multiplayer1")
                r, _ = quiet(self.w_.import_set, "_lastexit_", wid=wid, display=display)
                self.assertEqual((r["id"], r["name"], self.w_.info(r["id"])["name"]), (wid or "multiplayer1", name, name))
                e = next(x for x in self.w_.list()["worlds"] if x["id"] == r["id"])
                self.assertEqual((e["name"], e["save"]["game_name"]), (name, "Multiplayer1"))
                shutil.rmtree(self.root / "worlds" / r["id"])

    def test_refused_sets_go_to_rejected(self):
        (self.imp / "junk.dsv").write_bytes(b"not a save, but long enough to look at" * 4)
        os.utime(self.imp / "junk.dsv", (time.time() - 300, time.time() - 300))
        self.set_of(self.imp, "future", version=(0, 10, 99, 1))
        self.set_of(self.imp, "cut", complete=False)
        _, err = quiet(self.w_.import_all)
        rej = sorted(p.name for p in (self.imp / "rejected").iterdir())
        self.assertEqual(rej, ["cut.dsv", "cut.server", "cut.why.txt", "future.dsv", "future.server", "future.why.txt",
                               "junk.dsv", "junk.why.txt"])
        self.assertIn("newer than the 0.10.35.29659", (self.imp / "rejected" / "future.why.txt").read_text())
        self.assertIn("incomplete", (self.imp / "rejected" / "cut.why.txt").read_text())
        self.assertEqual(self.w_.ids(), [self.w_.active()])

    def test_copying_mismatch_and_links_stay(self):
        self.set_of(self.imp, "young", age=5)
        self.set_of(self.imp, "odd")
        os.utime(self.imp / "odd.server", (time.time() - 5000, time.time() - 5000))
        os.symlink("/etc/passwd", self.imp / "link.dsv")
        _, err = quiet(self.w_.import_all)
        self.assertIn("still being copied", err)
        self.assertIn("--allow-server-mismatch", err)
        self.assertIn("link.dsv is a link", err)
        self.assertEqual(sorted(p.name for p in self.imp.iterdir() if p.is_file() or p.is_symlink()),
                         ["link.dsv", "odd.dsv", "odd.server", "young.dsv", "young.server"])
        with self.assertRaises(bk.Fail) as f:
            self.w_.import_set("link")
        self.assertEqual(f.exception.code, "not-found")
        r, _ = quiet(self.w_.import_set, "odd", wid="odd", allow_mismatch=True)
        self.assertEqual(r["id"], "odd")
        for bad in ("../x", ".hidden", "a/b", ""):
            with self.assertRaises(bk.Fail):
                self.w_.import_set(bad)

    def test_a_time_ahead_of_the_clock(self):
        """A save from a PC whose clock is ahead is not "still being copied" until the server's clock gets there."""
        self.set_of(self.imp, "ahead", age=-3 * 3600)
        os.utime(self.imp / "ahead.server", (time.time() + 3 * 3600,) * 2)
        status = lambda: self.w_.scan()["sets"][0]["status"]
        self.assertEqual(status(), "ok")
        os.utime(self.imp / "ahead.server")  # one of its files is being written
        self.assertEqual(status(), "copying")

    def test_load_refused_after_the_import(self):
        """import --load: the import is done, so its answer stays, and says why the save was not loaded."""
        for flags in (["--json"], []):
            self.set_of(self.imp, "mine", name="Mine")
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(bk.Worlds, "players_now", lambda w: 2):
                rc, _ = quiet(bk.main, ["world", "import", "mine", f"--id=mine-{len(flags)}", "--load", "--now", *flags])
            self.assertEqual(rc, 0)
            self.assertIn(f"mine-{len(flags)}", self.w_.ids())
            why = "2 player(s) are connected; they are disconnected by a switch now"
            if flags:
                r = json.loads(out.getvalue())
                self.assertEqual((r["ok"], r["id"], r["load_error"]),
                                 (True, "mine-1", {"error": "players-connected", "message": why}))
                self.assertNotIn("load", r)
            else:
                self.assertEqual(out.getvalue().partition(". The mecha ")[0], f"Imported as save mine-0. It was not loaded: {why}")
        self.assertIsNone(self.w_.request())

    def test_old_named_save_in_save_folder(self):
        self.set_of(self.saves, "_lastexit_")
        self.set_of(self.saves, "my-pc-save", name="PC")
        got = [e for e in self.w_.scan()["sets"] if e["source"] == "save-folder"]
        self.assertEqual([e["name"] for e in got], ["my-pc-save"])
        r, _ = quiet(self.w_.import_set, "my-pc-save", source="save-folder")
        self.assertTrue((self.saves / "my-pc-save.dsv").exists())  # copied, the 1.0 files stay
        self.assertEqual(r["id"], "pc")

    def test_room(self):
        self.set_of(self.imp, "big")
        bk.free_bytes = lambda path: bk.SAVE_DISK_MIN
        with self.assertRaises(bk.Fail) as f:
            self.w_.import_set("big")
        self.assertEqual(f.exception.code, "no-room")


# Made-up players, mechas and .server files for the import of a mecha. Written from the layouts in the game and in
# Nebula, apart from the code that reads them; every value is invented.

def made_storage(slots, items=()):
    out = struct.pack("<10i", 2, 0, 0, 0, 0, 0, 0, 0, slots, 0)
    for k in range(slots):
        item, count = items[k] if k < len(items) else (0, 0)
        out += struct.pack("<5i", item, 0, count, 100 if item else 0, 0)
    return out


def made_delivery(items=(), columns=2):
    out = struct.pack("<3i", 0, 100, 1)
    for k in range(100):
        out += struct.pack("<7i", *items[k], 0, 0, 0, 100, 10, 20) if k < len(items) else b"\0\0\0\0"
    return out + struct.pack("<2B2i", 1, 1, 4, columns)


def made_drones(on=1):
    return struct.pack("<4i3B3iiiB5f", 1, 0, 0, 0, on, 1, 1, 12, 12, 0, 1, 0, 1, 0, 0, 0, 0, 0) \
        + struct.pack("<i2ii", 1, 5, 6, 1) + struct.pack("<2i", 0, 0)


def made_fleets(n):
    out = struct.pack("<4i4Bfii", 3, 0, 0, 0, 1, 1, 1, 1, 0.5, 0, n) + b"\1" + struct.pack("<i", 1)
    out += struct.pack("<4iBBi", 1, 0, 5101, 0, 1, 0, 2) + b"\7" * (2 * 56)
    return out + struct.pack("<i", 1) + b"\0" * 28


def made_appearance(armor=False):
    """Colors without armor, or with one piece of it that has a shape of each kind."""
    out = struct.pack("<i", 1) + text7("") + text7("Made up") + struct.pack("<i", 3) + b"png" + struct.pack("<i", 2)
    out += b"\0" * (4 * 2 + 64 * 4 * 2 + 16) + struct.pack("<2i", 1, 256)
    for k in range(1, 256):
        if not (armor and k == 9):
            out += b"\0\0\0\0"
            continue
        out += struct.pack("<iB5B10f", k, 1, 2, 2, 2, 1, 0, *[1.0] * 10) + struct.pack("<i", 128) + b"v" * 128
        out += struct.pack("<i", 3) + struct.pack("<i3B", 1, 1, 0, 1) + b"c" * 24
        out += struct.pack("<i2BB5B", 2, 1, 0, 1, 0, 0, 0, 0, 0) + struct.pack("<i4B", 3, 1, 0, 1, 1) + b"e" * 24
        out += struct.pack("<8i", *range(8)) + struct.pack("<i", 1048231936 + k)
    return out + struct.pack("<i", 1) + struct.pack("<3i2i", 0, 1, 2, 7, 8)


def made_player(planet=103, pos=(10.5, 200.25, -3.0), upos=(1e5, -2e5, 3e5), alive=1, drones_on=1, version=8,
                mecha=11, bag=((1101, 77), (1210, 5)), slots=60, sand=4321, armor=False, factories=2, tail=b"",
                hp=1234, hand=(0, 0, 0)):
    """What stands in a .dsv around its player: some bytes, the planet, the player with the mecha and the bag, the number
    of planets with a factory and the stations between planets."""
    out = b"galaxy, history and statistics" * 9 + struct.pack("<i", planet)
    out += struct.pack("<3iB2i", version, planet, 10, alive, 3, 0) + struct.pack("<3f3d4f", *pos, *upos, 0, 0, 0, 1)
    out += struct.pack("<ifB3d3i", 0, 0.0, 0, 0, 0, 0, *hand)
    out += struct.pack("<i5d2iB", mecha, 2e8, 1.5e8, 1e6, 2e6, 3e6, 0, 0, 1) + (b"\1" if mecha >= 11 else b"")
    out += made_storage(4, [(1801, 30)]) + made_storage(1, [(1210, 20)]) + struct.pack("<d", 0)
    out += struct.pack("<10d", *range(101, 111)) + struct.pack("<d", 111) + struct.pack("<2i7f", 3, 4, *range(1, 8))
    out += struct.pack("<2i", 0, 1) + struct.pack("<5i2i", 0, 1, 2, 3, 4, 1, 1) + struct.pack("<7i", *range(7))  # a task
    out += struct.pack("<2i2i", 0, 1, 1101, 5)  # the lab
    out += made_drones(drones_on) + struct.pack("<3fi3fi3fi", *[0] * 12)
    out += struct.pack("<3i2B2f2q3iq", 0, 500, 0, 1, 1, 0.0, 9.5, 7000, 0, hp, 0, 0, 6500) + struct.pack("<Bq", 0, 0)
    out += struct.pack("<8iBiB2qiBiB", 1601, 2, 50, 0, 0, 1, 2, 3, 1, 0, 0, 900, 1000, 4, 0, 5, 1)
    out += made_storage(3, [(1601, 100)]) + made_storage(1) + struct.pack("<B3i", 3, 0, 0, 0) * 2
    out += struct.pack("<2fif4i", *[0] * 8) * 4 + struct.pack("<2f4i2iB", 50, 60, 1, 2, 3, 4, 0, 0, 1)
    out += made_storage(5, [(5101, 8)]) + made_fleets(3) + made_fleets(2) + struct.pack("<i2i", 1, 1101, 9)
    out += made_appearance(armor) + made_appearance() + struct.pack("<i2i", 1, 1202, 3) + struct.pack("<i", 2119973658)
    out += made_storage(slots, bag) + made_delivery([(1101,), (1104,)])
    out += struct.pack("<iBi3d3i3Bi4d", 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    if version >= 7:
        out += struct.pack("<2i2i", 0, 1, 1030, 2) + struct.pack("<iqi2i", 1, 5, 1, 1031, 4)
    out += struct.pack("<q", sand) + tail
    if version >= 8:
        out += struct.pack("<4i", 0, 1, 0, 4) + text7("List") + struct.pack("<i3i", 0, 2, 5, 10) + struct.pack("<i2i", 1, 1101, 50)
        out += struct.pack("<i", 0)
    return out + struct.pack("<3i", factories, 1, 0)


def net_text(s):
    return struct.pack("<H", len(s.encode()) + 1) + s.encode() if s else b"\0\0"


def made_entry(key, name, planet=103, pos=(10.5, 200.25, -3.0), upos=(1e5, -2e5, 3e5), bag=None, slots=60, looks=False):
    """A player in a .server; BAG None: without a mecha, as Nebula writes the host's."""
    out = net_text(key) + net_text(name) + struct.pack("<Hi3f3d6f", 1, planet, *pos, *upos, *[0.0] * 6) + b"\0" * 222
    out += struct.pack("<q2d", 11, 0 if bag is None or not bag else 5e6, 0)
    if bag is None:
        out += b"\0"
    else:
        fight, pack = b"fight", made_storage(slots, bag) + made_delivery() + made_storage(4) + made_storage(1) \
            + struct.pack("<2i", 0, 0) + made_drones()
        out += b"\1" + b"\0" * 61 + struct.pack("<i", len(fight)) + fight + struct.pack("<i", len(pack)) + pack
    look = b"\1" + struct.pack("<i", 4) + b"look"
    return out + (look if looks else b"\0") * 2 + struct.pack("<i", 0)


def made_server(*entries, revision=8, tail=b"\0" * 40):
    return net_text("REV") + struct.pack("<Hi", revision, len(entries)) + b"".join(entries) + tail


HOST, GUEST, OTHER = ("host0000000000000000000000k=", "guest000000000000000000000k=", "other000000000000000000000k=")


class ImportMecha(WBase):
    """The mecha in an imported .dsv goes into the import's copy of the .server (carry_mecha)."""

    def setUp(self):
        super().setUp()
        self.w_ = self.w()
        self.w_.layout()
        quiet(self.w_.init)
        self.imp = self.root / "import"

    def put(self, server, stem="mine", gd=(13, 23), game=(0, 10, 35, 29659), **player):
        """A set in import/; SERVER: its bytes, or None for none."""
        size = player.pop("size", 6000)
        full_dsv(self.imp / f"{stem}.dsv", name="Made Up", gd=gd, version=game, body=made_player(**player), size=size)
        if server is not None:
            (self.imp / f"{stem}.server").write_bytes(server)
            os.utime(self.imp / f"{stem}.server", (time.time() - 121,) * 2)

    def bring(self, wid="mine", stem="mine"):
        """Imports the set: (what the result says of the mecha, the players of the save's .server, the log)."""
        before = {p.name: p.read_bytes() for p in self.imp.iterdir() if p.is_file() and p.name.startswith(stem + ".")}
        r, err = quiet(self.w_.import_set, stem, wid=wid)
        for name, data in before.items():  # the originals, and the .dsv, stay as they came
            self.assertEqual((self.imp / "done" / name).read_bytes(), data, name)
            (self.imp / "done" / name).unlink()
        folder = self.root / "worlds" / wid
        self.assertEqual((folder / f"{wid}.dsv").read_bytes(), before[f"{stem}.dsv"])
        self.assertEqual([p.name for p in folder.iterdir() if p.name.startswith(".")], [])
        s = folder / f"{wid}.server"
        self.now = s.read_bytes() if s.exists() else None
        players = []
        if self.now is not None and r["mecha"]["way"] in ("joins", "command"):
            players = bk.read_server(self.now)
        return r["mecha"], players, err

    def check_entry(self, raw, key, name):
        """An entry with the mecha of made_player, field by field as Nebula reads it (PlayerData.Deserialize)."""
        at = len(net_text(key) + net_text(name))
        self.assertEqual(raw[:at], net_text(key) + net_text(name))

        def get(form):
            nonlocal at
            out = struct.unpack_from("<" + form, raw, at)
            at += struct.calcsize("<" + form)
            return out

        def block():
            nonlocal at
            n = get("i")[0]
            at += n
            return raw[at - n:at]
        self.assertEqual(get("Hi3f3d6f"), (1, 103, 10.5, 200.25, -3.0, 1e5, -2e5, 3e5, *[0.0] * 6))
        self.assertEqual(get("13d"), (2e8, 1e6, 2e6, *range(101, 111)))
        self.assertEqual(get("2i7f"), (3, 4, *range(1, 8)))
        self.assertEqual(get("2iB2i"), (12, 60, 1, 2, 1))       # drones, slots, logistics on, columns, stack
        self.assertEqual(get("diBf2q"), (111, 500, 1, 9.5, 7000, 1000))
        self.assertEqual(get("2f4i2i"), (50, 60, 1, 2, 3, 4, 3, 2))
        self.assertEqual(get("q2dB"), (4321, 1.5e8, 3e6, 1))
        self.assertEqual(get("3Biq"), (1, 1, 1, 1234, 6500))
        self.assertEqual(get("7i2Bq2i"), (1601, 2, 50, 0, 1, 2, 3, 1, 0, 900, 4, 5))
        target = struct.pack("<B3i", 3, 0, 0, 0)
        self.assertEqual(block(), made_storage(3, [(1601, 100)]) + made_storage(1) + target * 2
                         + made_storage(5, [(5101, 8)]) + made_fleets(3) + made_fleets(2))
        task = struct.pack("<2i", 0, 1) + struct.pack("<5i2i", 0, 1, 2, 3, 4, 1, 1) + struct.pack("<7i", *range(7))
        self.assertEqual(block(), made_storage(60, [(1101, 77), (1210, 5)]) + made_delivery([(1101,), (1104,)])
                         + made_storage(4, [(1801, 30)]) + made_storage(1, [(1210, 20)]) + task + made_drones())
        for armor in (True, False):
            self.assertEqual(get("B"), (1,))
            self.assertEqual(block(), made_appearance(armor))
        self.assertEqual(get("i2i"), (1, 1202, 3))
        self.assertEqual(at, len(raw))

    def test_the_host_gets_the_mecha(self):
        """A save hosted on a PC: the host's entry is filled, the others and the originals stay byte for byte."""
        guests = made_entry(GUEST, "Guest", bag=[(1104, 9)], looks=True), made_entry(OTHER, "Other", planet=-1, bag=[(1, 1)])
        self.put(made_server(*guests, made_entry(HOST, "Host")), armor=True)
        mecha, players, err = self.bring()
        self.assertEqual((mecha["way"], mecha["text"]),
                         ("joins", "The host's mecha came along: join from the PC that hosted this save."))
        self.assertEqual([e["key"] for e in players], [GUEST, OTHER, HOST])
        self.assertEqual(tuple(e["raw"] for e in players[:2]), guests)
        self.check_entry(players[2]["raw"], HOST, "Host")
        self.assertIn(mecha["text"], err)
        self.assertNotIn("someone", err)  # the account name in the .dsv
        self.assertNotIn("moving", self.w_.info("mine"))
        s, d = (self.root / "worlds" / "mine" / f"mine{x}" for x in (".server", ".dsv"))
        self.assertLess(s.stat().st_mtime, d.stat().st_mtime)  # its own time, by which a pair is known

    def test_the_host_who_loaded_his_own_save(self):
        """Nebula reads the first of two entries with one key, so an empty first one must not hide the filled one. Loaded
        and saved again, such an entry has a bag of 4 empty slots."""
        for first in (made_entry(HOST, "Host", planet=205), made_entry(HOST, "Host", planet=205, bag=[], slots=4)):
            self.put(made_server(first, made_entry(GUEST, "Guest"), made_entry(HOST, "Host")))
            mecha, players, _ = self.bring()
            self.assertEqual((mecha["way"], [e["key"] for e in players]), ("joins", [GUEST, HOST]))
            self.assertFalse(players[1]["blank"])
            shutil.rmtree(self.root / "worlds" / "mine")

    def test_the_formats_of_older_games(self):
        for mecha in (10, 11):
            self.put(made_server(made_entry(HOST, "Host")), gd=(13, 20), version=6, mecha=mecha, armor=True)
            got, players, _ = self.bring(wid=f"mine-{mecha}")
            self.assertEqual(got["way"], "joins")
            self.check_entry(players[0]["raw"], HOST, "Host")

    def test_in_space(self):
        self.put(made_server(made_entry(HOST, "Host", planet=-1, pos=(0, 0, 0), upos=(1e5, -2e5, 3.5e5))), planet=0,
                 pos=(0, 0, 0))
        mecha, players, _ = self.bring()
        self.assertEqual((mecha["way"], players[0]["planet"]), ("joins", -1))

    def test_a_real_mecha_is_never_replaced(self):
        """The host's key has a mecha from when he played on a server: that stays, the one in the .dsv comes beside it."""
        entries = (made_entry(HOST, "Host", bag=[(1104, 9)]), made_entry(HOST, "Host"))
        self.put(made_server(*entries), armor=True)
        mecha, players, _ = self.bring()
        self.assertEqual((mecha["way"], mecha["type"]), ("command", "/playerdata load mecha"))
        self.assertEqual(tuple(e["raw"] for e in players[1:]), entries)
        self.check_entry(players[0]["raw"], "mecha-from-the-imported-save", "imported-mecha")
        # One bag slot is enough to be a mecha, also without energy.
        self.assertFalse(bk.read_server(made_server(made_entry(HOST, "Host", bag=[], slots=40)))[0]["blank"])
        self.assertFalse(bk.read_server(made_server(made_entry(HOST, "Host", looks=True)))[0]["blank"])

    def test_no_server_file(self):
        """A single-player save: a .server with an entry the player fetches with a chat command."""
        self.put(None, armor=True)
        mecha, players, _ = self.bring()
        self.assertEqual((mecha["way"], mecha["type"], len(players)), ("command", "/playerdata load mecha", 1))
        self.assertIn("type /playerdata load mecha in the chat", mecha["text"])
        self.check_entry(players[0]["raw"], "mecha-from-the-imported-save", "imported-mecha")
        key = players[0]["key"]
        self.assertEqual((len(key), key[:5]), (28, "mecha"))  # Nebula cuts 5 characters off for its list

    def test_not_certain_which_entry(self):
        """The last entry stands somewhere else: another save's .server, or not the host's entry."""
        for n, other in enumerate((dict(planet=104), dict(pos=(10.5, 150.0, -3.0)))):
            entries = made_entry(GUEST, "Guest", bag=[(1, 1)]), made_entry(HOST, "Host", **other)
            self.put(made_server(*entries))
            mecha, players, _ = self.bring(wid=f"mine-{n}")
            self.assertEqual((mecha["way"], tuple(e["raw"] for e in players[1:])), ("command", entries))
        taken = made_entry("mecha-from-the-imported-save", "imported-mecha", bag=[(1, 1)])
        self.put(made_server(taken, made_entry(HOST, "Host", planet=104)))
        mecha, players, _ = self.bring(wid="again")
        self.assertEqual((mecha["type"], players[1]["raw"], len(players[0]["key"])), ("/playerdata load mech2", taken, 28))

    def same(self, way, server, text="", wid="mine", **player):
        """The .server of the import is the one that came, and the result says WAY and TEXT."""
        shutil.rmtree(self.root / "worlds" / wid, ignore_errors=True)
        self.put(server, **player)
        mecha, _, err = self.bring(wid)
        self.assertEqual((mecha["way"], self.now), (way, server))
        self.assertIn(text, mecha["text"])
        if not text:
            self.assertEqual(mecha["text"], "")
        self.said = mecha["text"]
        return err

    # What the result of an import says of a mecha that cannot be read. Why exactly is in the log only.
    PLAIN = ("The mecha of the player who hosted or played this save did not come along: its data could not be read, for example "
             "because of a mod. Everything else was imported.")

    def test_nothing_to_bring(self):
        # A dedicated server's own player: dead, his drones off. And a file that holds the mecha already.
        self.same("server", made_server(made_entry(HOST, "Host")), alive=0, drones_on=0)
        self.same("server", None, alive=0, drones_on=0)
        self.same("there", made_server(made_entry(HOST, "Host", bag=[(1, 1)])))

    def test_destroyed_with_the_drones_off(self):
        """A player can switch his drones off himself. Destroyed like that he is not a dedicated server, and hears why his
        mecha stayed behind."""
        for server in (made_server(made_entry(GUEST, "Guest", bag=[(1, 1)]), made_entry(HOST, "Host")), None):
            self.same("left", server, "respawn, save, and import that one", alive=0, drones_on=0, hp=0)

    def bag_of(self, entry):
        """The slots of the bag in an entry that hold something: {slot: (item, filter, count, stack size, proliferator)}."""
        at = entry.index(struct.pack("<10i", 2, 0, 0, 0, 0, 0, 0, 0, 60, 0)) + 40
        rows = [struct.unpack_from("<5i", entry, at + 20 * k) for k in range(60)]
        return {k: row for k, row in enumerate(rows) if row[0]}

    def test_what_the_player_held_in_hand(self):
        """A stack at the mouse pointer is in no slot: it goes into the first free one of the bag."""
        host, first, second = made_server(made_entry(HOST, "Host")), (1101, 0, 77, 100, 0), (1210, 0, 5, 100, 0)
        for n, (server, hand, slot) in enumerate((
                (host, (2001, 300, 40), (2001, 0, 300, 300, 40)), (None, (2303, 7, 0), (2303, 0, 7, 100, 0)),
                (host, (1101, 250, 3), (1101, 0, 250, 100, 3)),      # a slot of the bag says how many of these fit
                (host, (1210, 0, 9), None))):                        # builds from the bag: nothing is missing there
            with self.subTest(hand=hand):
                self.put(server, hand=hand)
                mecha, players, _ = self.bring(wid=f"mine-{n}")
                self.assertEqual(mecha["way"], "joins" if server else "command")
                self.assertEqual(self.bag_of(players[0]["raw"]), {0: first, 1: second, **({2: slot} if slot else {})})
                self.assertNotIn("in hand", mecha["text"])

    def test_no_place_for_what_was_held_in_hand(self):
        full = [(1101, 77)] * 60
        for server in (made_server(made_entry(HOST, "Host")), None):
            self.put(server, bag=full, hand=(2001, 300, 0), size=8000)
            mecha, players, err = self.bring()
            self.assertEqual(len(self.bag_of(players[0]["raw"])), 60)
            self.assertIn("Only the items held in hand when it was saved did not come along", mecha["text"])
            self.assertIn(mecha["text"], err)
            shutil.rmtree(self.root / "worlds" / "mine")

    def test_unknown_formats_leave_the_server_file(self):
        host = made_entry(HOST, "Host")
        good = made_server(host)
        for text, server, player in (
                ("revision 7", made_server(host, revision=7), {}), ("revision 9", made_server(host, revision=9), {}),
                ("more than Nebula writes", made_server(host, tail=b"\0\0mod"), {}),
                ("does not begin like", net_text("no") + good, {}), ("ends too early", good[:200], {}),
                ("another version of the game", good, dict(version=7)),
                ("another version of the game", good, dict(version=6)),
                ("another version of the game", good, dict(mecha=12)),
                ("Load it once in the current game", good, dict(gd=(13, 8), game=(0, 10, 29, 22015))),
                ("cannot be read here", good, dict(gd=(14, 23))), ("cannot be read here", good, dict(gd=(13, 24))),
                ("respawn", good, dict(alive=0)), ("item 12001", good, dict(bag=[(12001, 1)])),
                ("a part with version", good, dict(tail=b"a mod's data")), ("planet number", good, dict(planet=6501)),
                ("no number", good, dict(pos=(float("nan"), 0, 0))), ("a bag with 20", good, dict(slots=20))):
            with self.subTest(text=text, player=player):
                people = text in ("Load it once in the current game", "cannot be read here", "respawn")
                err = self.same("left", server, text if people else self.PLAIN, **player)
                self.assertIn(text, err)
                if not people:
                    self.assertEqual(self.said, self.PLAIN)
        # A fault of the program itself reads the same, and the log names it.
        with mock.patch.object(bk, "add_mecha", side_effect=KeyError("slots")):
            self.assertIn("KeyError('slots')", self.same("left", good, self.PLAIN))

    def test_cut_or_flipped_anywhere(self):
        """Any damage leaves the .server as it came or gives one that reads back: never an exception, never a half one."""
        rng = random.Random(7)
        body = made_player(armor=True)
        full_dsv(self.imp / "x.dsv", gd=(13, 23), body=body, size=0)
        dsv, good = (self.imp / "x.dsv").read_bytes(), made_server(made_entry(GUEST, "G", bag=[(1, 1)]), made_entry(HOST, "H"))
        d, s = Path(self.tmp.name) / "d.dsv", Path(self.tmp.name) / "s.server"
        ways = {}
        for n in range(600):
            a, b = bytearray(dsv), bytearray(good)
            hurt = a if n % 3 else b
            low = len(dsv) - len(body) if hurt is a else 0
            if n % 5 == 0:
                del hurt[rng.randrange(low, len(hurt)):]
            else:
                hurt[rng.randrange(low, len(hurt))] = rng.randrange(256)
            d.write_bytes(a), s.write_bytes(b)
            r, _ = quiet(bk.carry_mecha, d, s)
            ways[r["way"]] = ways.get(r["way"], 0) + 1
            self.assertFalse(s.with_name(".s.server.partial").exists())
            if r["way"] in ("joins", "command"):
                bk.read_server(s.read_bytes())
            else:
                self.assertEqual(s.read_bytes(), bytes(b))
        self.assertGreater(ways["left"], 100)
        self.assertGreater(ways["joins"], 100)

    def test_limits(self):
        """A file made to keep the import busy, or to fill the memory, is given up on."""
        good = made_server(made_entry(HOST, "Host"))
        end = struct.pack("<4i", 2119973658, 2, 0, 0)
        self.put(good, size=0)
        d, s = self.imp / "mine.dsv", self.imp / "mine.server"
        head = d.read_bytes()
        for text, data in (("too many places", head[:900] + end * 20),
                           ("no player was found", head[:900] + b"x" * 5000)):
            d.write_bytes(data)
            r, err = quiet(bk.carry_mecha, d, s)
            self.assertEqual((r["text"], text in err), (self.PLAIN, True))
        d.write_bytes(head)
        with self.assertRaisesRegex(bk.Unknown, "searching it took too long"):
            bk.read_player(d, seconds=-1)
        with self.assertRaisesRegex(bk.Unknown, "reading it took too long"):
            bk._Block(struct.pack("<i", 1), deadline=time.monotonic() - 1).count(5)
        with mock.patch.object(bk, "SERVER_MAX", 100):
            self.assertIn("too large", quiet(bk.carry_mecha, d, s)[1])
        self.assertEqual(s.read_bytes(), good)

    def test_found_across_the_pieces_it_is_read_in(self):
        """The player of a large save lies anywhere: also right where one piece ends and the next begins."""
        body = made_player()
        full_dsv(self.imp / "a.dsv", gd=(13, 23), body=body, size=0)
        data = (self.imp / "a.dsv").read_bytes()
        at = len(data) - len(body) + body.index(struct.pack("<4i", 2119973658, 2, 0, 0))
        for piece in (at, at + 1, at + 4, at + 15, at + 16, 997):
            with mock.patch.object(bk, "CHUNK", piece):
                self.assertEqual(bk.read_player(self.imp / "a.dsv")["sand"], 4321, piece - at)

    def test_a_full_disk_does_not_stop_the_import(self):
        self.put(made_server(made_entry(HOST, "Host")))
        with mock.patch.object(bk, "server_bytes", side_effect=OSError(28, "No space left on device")):
            mecha, _, _ = self.bring()
        self.assertEqual((mecha["way"], self.now), ("left", made_server(made_entry(HOST, "Host"))))
        self.assertIn("(No space left on device)", mecha["text"])
        self.assertNotIn("a mod", mecha["text"])

    def test_the_console_says_it(self):
        self.put(None)
        out = io.StringIO()
        with redirect_stdout(out):
            quiet(bk.main, ["world", "import", "mine"])
        self.assertRegex(out.getvalue(), r"^Imported as save made-up\. The mecha .* type /playerdata load mecha ")


class ImportLock(WBase):
    """One import at a time, also across a restart of the server."""

    def setUp(self):
        super().setUp()
        self.w_ = self.w()
        self.w_.layout()
        quiet(self.w_.init)
        self.imp = self.root / "import"

    def made(self):
        return [i for i in self.w_.ids() if i != self.w_.active()]

    def running_import(self, hold):
        """An import in a process of its own (the WebUI's job) that stands still at HOLD until it gets a line."""
        code = ("import sys; sys.argv = ['x']; sys.path.insert(0, %r)\n" % str(HERE)
                + "import test_backup as t; bk = t.bk; w = bk.Worlds(bk.Config())\n"
                + "def stop():\n    print('here', flush=True); sys.stdin.readline()\n" + hold
                + "\nprint(w.import_set('mine', wid='own-name')['id'], flush=True)")
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, env=dict(os.environ))
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        self.assertEqual(p.stdout.readline(), "here\n")
        return p

    COPYING = "copy = bk.copy_verified\ndef slow(*a):\n    stop(); return copy(*a)\nbk.copy_verified = slow"
    PLACED = "bk.Worlds.finish_moves = lambda w: w.info('own-name') and stop()"

    def test_a_start_waits_for_the_running_import(self):
        """The server restarts while the WebUI imports: the start does not import the same save again."""
        self.set_of(self.imp, "mine")
        p = self.running_import(self.COPYING)
        got = []
        t = threading.Thread(target=lambda: got.append(quiet(self.w().import_all)))
        t.start()
        wait_for(lambda: t.is_alive() and self.import_busy())
        with self.assertRaises(bk.Fail) as f:  # another import by hand
            with self.w().importing(0):
                pass
        self.assertEqual(f.exception.code, "busy")
        with self.w().lock(0):  # the saves lock is free: a switch does not wait for the import
            pass
        p.stdin.write("go\n" * 9)
        p.stdin.flush()
        self.assertEqual(p.stdout.readline(), "here\n")
        t.join(60)
        self.assertEqual((self.made(), got[0][0]), (["own-name"], []))
        self.assertIn("an import is running; waiting for it", got[0][1])

    def import_busy(self):
        try:
            with self.w().importing(0):
                return False
        except bk.Fail:
            return True

    def test_a_killed_import_leaves_no_lock(self):
        self.set_of(self.imp, "mine")
        p = self.running_import(self.COPYING)
        self.assertTrue(self.import_busy())
        p.kill()
        p.wait()
        got, _ = quiet(self.w().init)
        self.assertEqual((got, self.made()), (["my-cluster"], ["my-cluster"]))

    def test_a_start_gives_up_on_an_import_that_hangs(self):
        self.set_of(self.imp, "mine")
        self.running_import(self.COPYING)
        with mock.patch.object(bk, "IMPORT_WAIT_S", 0.3):
            got, err = quiet(self.w().import_all)
        self.assertEqual(got, [])
        self.assertIn("still running", err)

    def test_killed_before_the_originals_moved(self):
        """The save is in place, its originals still in import/: the next start moves them and makes no second save."""
        self.set_of(self.imp, "mine")
        self.set_of(self.imp, "next", name="Next")
        p = self.running_import(self.PLACED)
        p.kill()
        p.wait()
        self.assertEqual((self.made(), (self.imp / "mine.dsv").exists()), (["own-name"], True))
        (self.imp / "mine.server").write_bytes(b"a new file under that name")  # stays, it was not imported
        got, _ = quiet(self.w().import_all)
        self.assertEqual((got, self.made()), (["next"], ["next", "own-name"]))
        self.assertEqual(sorted(x.name for x in (self.imp / "done").iterdir()), ["mine.dsv", "next.dsv", "next.server"])
        self.assertTrue((self.imp / "mine.server").exists())
        self.assertNotIn("moving", self.w_.info("own-name"))

    def test_originals_that_cannot_move(self):
        """import/ is read-only: every start would make one more copy of the same save, until the disk is full."""
        self.set_of(self.imp, "mine")
        replace = os.replace

        def refuse(src, dst):
            if Path(dst).parent == self.imp / "done":
                raise PermissionError(13, "Permission denied")
            replace(src, dst)
        with mock.patch.object(bk.os, "replace", refuse):
            got = [quiet(self.w().import_all) for _ in range(3)]
            self.assertEqual(([ids for ids, _ in got], self.made()), ([["my-cluster"], [], []], ["my-cluster"]))
            self.assertIn("import/mine.dsv is the save my-cluster already", got[2][1])
            (self.imp / "mine.server").write_bytes(b"another file under that name")  # so this is another set
            os.utime(self.imp / "mine.server", (time.time() - 120,) * 2)
            self.assertEqual(quiet(self.w().import_all)[0], ["my-cluster-2"])
        self.assertEqual(quiet(self.w().import_all)[0], [])  # it can move again: so it does
        self.assertFalse((self.imp / "mine.dsv").exists())
        self.assertNotIn("moving", self.w_.info("my-cluster"))


class Switch(WBase):
    """main runs (Save: its exit save, autosaves, the start file); world b waits in saves/worlds/b."""

    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "main", age=900)
        self.set_of(self.saves, "_autosave_0", age=600)
        self.set_of(self.saves, "_lastexit_", sidecars=(".server", ".moddsv"), tick=999, age=60)
        w = self.w()
        quiet(w.init)
        bdir = self.root / "worlds" / "b"
        w.make_world("b", "World B", "test")
        self.set_of(bdir, "b", name="B")
        self.lastexit = (self.saves / "_lastexit_.dsv").read_bytes()

    def request(self):
        w = self.w()
        quiet(w.load, "b")
        return w

    def check_done(self, w):
        self.assertEqual(sorted(p.name for p in self.saves.iterdir()), ["b.dsv", "b.server"])
        mdir = self.root / "worlds" / "main"
        self.assertEqual(sorted(p.name for p in mdir.iterdir()),
                         ["main.dsv", "main.moddsv", "main.server", "previous", "world.json"])
        self.assertEqual((mdir / "main.dsv").read_bytes(), self.lastexit)
        self.assertEqual(sorted(p.name for p in (mdir / "previous").iterdir()),
                         ["_autosave_0.dsv", "_autosave_0.server", "main.dsv", "main.server"])
        self.assertTrue((self.root / "worlds" / "b" / "RUNNING.txt").exists())
        st = w.state()
        self.assertEqual((st["active"], st["previous"], st["pending_load"]["world"], st["pending_load"]["from"]),
                         ("b", "main", "b", "main"))
        self.assertIsNone(w.request())
        self.assertEqual(bk.Config().backups, self.backups / "b")

    def test_happy_path(self):
        w = self.request()
        self.assertEqual(w.request()["when"], "idle")
        r, err = quiet(w.apply)
        self.assertEqual((r["applied"], r["from"], r["to"], r["new_game"]), (True, "main", "b", False))
        self.check_done(w)
        self.assertIn("filing _lastexit_ as main.dsv", err)
        self.assertEqual(self.w().world_entry("main", "b")["save"]["game_tick"], 999)
        # and back: b's newest save (b.dsv itself, nothing newer) is filed; main's exit save comes back as main.dsv
        quiet(w.load, "main")
        r, _ = quiet(w.apply)
        self.assertEqual(sorted(p.name for p in self.saves.iterdir()), ["main.dsv", "main.moddsv", "main.server"])
        self.assertEqual((self.saves / "main.dsv").read_bytes(), self.lastexit)
        self.assertTrue((self.root / "worlds" / "b" / "b.dsv").exists())

    def test_previous_old_that_somebody_reads_in(self):
        """On an Unraid user share (FUSE) previous.old/ stays as long as a file in it is open. Switches go on all the same, also
        when they are killed at any step, and what stayed goes once nobody reads it."""
        worlds, rmtree, rename = self.root / "worlds", shutil.rmtree, os.rename

        class Killed(BaseException):
            pass

        def held(p, *a, **kw):  # previous.old/ of main keeps the open file
            if Path(p) == worlds / "main" / "previous.old" and Path(p).exists():
                for x in Path(p).iterdir():
                    if x.name != ".fuse_hidden01":
                        x.unlink()
                if kw.get("ignore_errors"):
                    return None
                raise OSError(bk.errno.ENOTEMPTY, "Directory not empty", str(p))
            return rmtree(p, *a, **kw)
        for at in range(0, 60):
            self.tearDown()
            self.setUp()
            worlds = self.root / "worlds"
            (worlds / "main" / "previous.old").mkdir()
            (worlds / "main" / "previous.old" / ".fuse_hidden01").write_bytes(b"open")
            (worlds / "main" / "previous").mkdir()
            (worlds / "main" / "previous" / "older.dsv").write_bytes(b"older")
            w, n = self.request(), []

            def step(do):
                def run(*a, **kw):
                    n.append(1)
                    if len(n) == at:
                        raise Killed
                    return do(*a, **kw)
                return run
            with mock.patch.object(bk.shutil, "rmtree", step(held)), mock.patch.object(bk.os, "rename", step(rename)), \
                    mock.patch.object(bk.os, "replace", step(os.replace)):
                try:
                    quiet(w.apply)
                    killed = False
                except Killed:
                    killed = True
            with mock.patch.object(bk.shutil, "rmtree", held):
                if killed:
                    quiet(self.w().apply)
                left = sorted(p.name for p in (worlds / "main").glob("previous*"))
                self.assertEqual(left, ["previous", "previous.old"], at)
                self.assertEqual(sorted(p.name for p in (worlds / "main" / "previous").iterdir()),
                                 ["_autosave_0.dsv", "_autosave_0.server", "main.dsv", "main.server"], at)
            # Nobody reads it anymore: the next switch away from main takes it along, and the check of the rest is as ever.
            bk.free_old(worlds / "main" / "previous.old")
            self.check_done(self.w())
            if at and not killed:
                break
        self.assertGreater(at, 5)
        self.assertLess(at, 59)

    def test_failure_at_each_step_then_resume(self):
        """A disk error at the n-th file operation (rename, copy), for every n: the switch stops, and the next
        world apply finishes it with the same result."""
        n = 0
        while True:
            n += 1
            self.tearDown()
            self.setUp()
            w = self.request()
            calls = [0]
            real_replace, real_rename = bk.os.replace, bk.os.rename

            def boom(fn):
                def f(*a, **k):
                    calls[0] += 1
                    if calls[0] == n:
                        raise OSError(28, "No space left on device")
                    return fn(*a, **k)
                return f
            bk.os.replace, bk.os.rename = boom(real_replace), boom(real_rename)
            try:
                quiet(w.apply)
                failed = False
            except OSError:
                failed = True
            finally:
                bk.os.replace, bk.os.rename = real_replace, real_rename
            if not failed:
                self.check_done(w)
                break
            self.assertIsNotNone(w.request(), n)
            r, _ = quiet(self.w().apply)
            self.assertTrue(r["applied"], n)
            self.check_done(w)
        self.assertGreater(n, 10)

    def test_cut_short_between_two_exit_saves(self):
        """The files go one by one, in the folder's order. What is left of two exit saves then looks like one that was being
        kept (finish_exit): the next start must not join files of the two."""
        for stem, tick in (("_lastexit_prev", 1), ("_lastexit_", 2)):
            self.set_of(self.saves, stem, sidecars=(".server", ".moddsv"), tick=tick, age=60)
            (self.saves / f"{stem}.moddsv").write_text(stem)
            when = (self.saves / f"{stem}.dsv").stat().st_mtime
            os.utime(self.saves / f"{stem}.moddsv", (when, when))
        self.set_of(self.saves, "_autosave_0", age=10)  # the save that is filed
        w, real = self.request(), bk.move_file
        new = self.root / "worlds" / "main" / "previous.new"

        class Killed(BaseException):
            pass

        def move_file(src, dst):
            if Path(dst).parent != new:
                return real(src, dst)
            for name in ("_lastexit_.dsv", "_lastexit_prev.moddsv", "_lastexit_prev.server"):
                real(self.saves / name, new / name)
            raise Killed()
        with mock.patch.object(bk, "move_file", move_file), self.assertRaises(Killed):
            quiet(w.apply)
        quiet(self.w().init)
        r, _ = quiet(self.w().apply)
        self.assertTrue(r["applied"])
        for stem in ("_lastexit_prev", "_lastexit_"):
            self.assertEqual((new.with_name("previous") / f"{stem}.moddsv").read_text(), stem)

    def test_stop_after_each_journal_step(self):
        """The container stopped right after each journal step was written: the next start goes on from it."""
        for stop_at in ("picked", "filed", "cleared", "swapped", "moved-in"):
            self.tearDown()
            self.setUp()
            w = self.request()
            real = bk.Worlds.journal

            class Killed(BaseException):
                pass

            def journal(self_, req, step, _real=real, _stop=stop_at):
                _real(self_, req, step)
                if step == _stop:
                    raise Killed()
            bk.Worlds.journal = journal
            try:
                if stop_at == "picked":
                    real_steps = bk.Worlds.switch_steps
                    bk.Worlds.switch_steps = lambda *a: (_ for _ in ()).throw(Killed())
                with self.assertRaises(Killed):
                    quiet(w.apply)
            finally:
                bk.Worlds.journal = real
                if stop_at == "picked":
                    bk.Worlds.switch_steps = real_steps
            w.unlock()
            req = self.w().request()
            self.assertEqual(req["journal"]["step"], stop_at)
            with self.assertRaises(bk.Fail):
                self.w().cancel()  # under way: cannot be canceled
            r, _ = quiet(self.w().apply)
            self.assertTrue(r["applied"], stop_at)
            self.check_done(self.w())

    def test_cross_filesystem_copy(self):
        real = bk.os.replace
        seen = []

        def exdev(src, dst):
            if Path(src).parent != Path(dst).parent and not str(dst).endswith(".partial") \
                    and ".partial" not in Path(src).name and Path(src).suffix in (".dsv", ".server", ".moddsv"):
                seen.append(Path(src).name)
                raise OSError(bk.errno.EXDEV, "Invalid cross-device link")
            return real(src, dst)
        w = self.request()
        bk.os.replace = exdev
        try:
            r, _ = quiet(w.apply)
        finally:
            bk.os.replace = real
        self.assertTrue(r["applied"])
        self.assertTrue(seen)
        self.check_done(w)

    def test_nothing_complete_refuses_and_moves_nothing(self):
        for p in self.saves.glob("*.dsv"):
            full_dsv(p, complete=False)
        before = self.layout()
        w = self.request()
        r, err = quiet(w.apply)
        self.assertFalse(r["applied"])
        self.assertIn("no complete save file to put away", err)
        self.assertEqual(self.layout(), before)
        self.assertEqual((w.active(), w.state()["switch_failed"]["world"]), ("main", "b"))
        self.assertIsNone(w.request())

    def test_switch_back_then_needs_attention(self):
        w = self.request()
        quiet(w.apply)
        log = Path(self.tmp.name) / "LogOutput.log"
        log.write_text("[Error  : Unity Log] NullReferenceException: \"x\"\\boom\n")
        self.assertEqual(bk.last_error(log), "[Error  : Unity Log] NullReferenceException: 'x'/boom")
        # The lines under an error that only say where in the program it was are not the error.
        log.write_text("OutOfMemoryException: Out of memory\n\nGameData.Import (System.IO.BinaryReader r); (IL_0313)\n"
                       "  at Foo.Bar (System.Exception e)\nUnityEngine.Debug:LogException(Exception)\n")
        self.assertEqual(bk.last_error(log), "OutOfMemoryException: Out of memory")
        self.assertEqual(quiet(w.failed, "the game ended before it had loaded (exit 1)")[0], 0)
        req = w.request()
        self.assertEqual((req["to"], req["back"], req["failed_world"]), ("main", True, "b"))
        r, _ = quiet(w.apply)
        self.assertEqual(w.active(), "main")
        st = w.state()
        self.assertEqual((st["switch_failed"]["world"], st["switch_failed"]["back_to"]), ("b", "main"))
        self.assertTrue(st["pending_load"]["back"])
        self.assertEqual(sorted(p.name for p in self.saves.iterdir()), ["main.dsv", "main.moddsv", "main.server"])
        self.assertTrue((self.root / "worlds" / "b" / "b.dsv").exists())  # b's own file went back untouched
        # main fails too: no loop, the server waits
        self.assertEqual(quiet(w.failed, "again")[0], 3)
        self.assertEqual(w.state()["needs_attention"]["world"], "main")
        self.assertIsNone(w.request())
        w.loaded()
        self.assertNotIn("needs_attention", w.state())
        # an ordinary failed start (no switch pending) is not ours
        self.assertEqual(quiet(w.failed, "x")[0], 1)
        self.assertNotIn("needs_attention", w.state())

    def test_a_save_the_game_refused_needs_attention(self):
        """Without a switch to go back from, it would be refused at every start: the server waits, over a restart too, until the
        save is tried again or another one is loaded. After a switch it goes back as always."""
        w = self.w()
        world = w.active()
        code, _ = quiet(bk.main, ["world", "failed", "the game refused it (Incomplete game save)", "--refused"])
        self.assertEqual(code, 3)
        st = bk.Worlds(bk.Config()).state()
        self.assertEqual((st["needs_attention"]["world"], "Incomplete game save" in st["needs_attention"]["error"]), (world, True))
        self.assertIsNone(w.request())
        w.loaded()
        self.assertNotIn("needs_attention", w.state())

    def test_a_refused_save_after_a_switch_goes_back(self):
        w = self.request()
        quiet(w.apply)
        self.assertEqual(quiet(w.failed, "the game refused it", True)[0], 0)
        self.assertEqual((w.request()["to"], w.request()["back"]), ("main", True))

    def test_new_world_and_restore_request(self):
        w = self.w()
        # No id: a galaxy name that no save, trashed save or backup folder has.
        (self.backups / "orion-drift").mkdir(parents=True, exist_ok=True)
        r, err = quiet(w.new)
        self.assertNotEqual(r["id"], "orion-drift")
        self.assertEqual((bk.id_problem(r["id"]), w.info(r["id"])["name"]), ("", r["id"]))
        self.assertIn(f"made the new save {r['id']}", err)
        cli = lambda *a: subprocess.run([sys.executable, "-I", PATH, "world", "new", *a, "--json"], capture_output=True,
                                        text=True, env=dict(os.environ), timeout=60)
        p = cli()
        out = json.loads(p.stdout)
        self.assertEqual((p.returncode, out["ok"]), (0, True))
        self.assertTrue((self.root / "worlds" / out["id"]).is_dir())
        self.assertEqual(cli("a", "b").returncode, 2)
        quiet(w.new, "fresh", "Fresh start")
        quiet(w.load, "fresh")
        r, _ = quiet(w.apply)
        self.assertTrue(r["new_game"])
        self.assertEqual(list(self.saves.iterdir()), [])

    def test_load_checks(self):
        w = self.w()
        for wid, code in (("main", "running"), ("nope", "not-found"), ("Bad", "bad-request")):
            with self.assertRaises(bk.Fail) as f:
                w.load(wid)
            self.assertEqual(f.exception.code, code)
        full_dsv(self.root / "worlds" / "b" / "b.dsv", complete=False)
        with self.assertRaises(bk.Fail) as f:
            w.load("b")
        self.assertEqual(f.exception.code, "refused")


class SaveOnce(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_", age=60)
        self.set_of(self.saves, "my-pc-save", age=900)
        quiet(self.w().init)
        self.w().make_world("other", "Other", "test")
        self.set_of(self.root / "worlds" / "other", "other")

    def test_save_folder_stem_once(self):
        w = self.w()
        self.assertEqual(quiet(w.save_var, "my-pc-save")[0], (0, "my-pc-save"))
        self.assertEqual(quiet(w.save_var, "my-pc-save")[0], (1, ""))  # an update restart: newest progress
        self.assertEqual(quiet(w.save_var, "my-pc-save.dsv")[0], (0, "my-pc-save"))  # another value
        self.set_of(self.saves, "my-pc-save", tick=5, age=30)  # a new file under the same name
        self.assertEqual(quiet(w.save_var, "my-pc-save.dsv")[0], (0, "my-pc-save"))
        full_dsv(self.saves / "cut.dsv", complete=False)
        self.assertEqual(quiet(w.save_var, "cut")[0], (2, ""))
        r, err = quiet(w.save_var, "nothing-here")
        self.assertEqual(r, (1, ""))
        self.assertIn("names no save id", err)

    def test_world_id_once(self):
        w = self.w()
        self.assertEqual(quiet(w.save_var, "other")[0], (1, ""))
        self.assertEqual(w.request()["to"], "other")
        self.assertEqual(w.request()["by"], "SAVE")
        quiet(w.apply)
        self.assertEqual(w.active(), "other")
        r, err = quiet(w.save_var, "other")
        self.assertEqual(r, (1, ""))
        self.assertIsNone(w.request())
        self.assertIn("applied at an earlier start", err)


class WorldBackups(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)

    def mk(self, folder, n, reason="hourly", size=1000, start=1):
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(start, start + n):
            p = folder / f"2026-12-{i:02d}_10-00-00_{reason}__lastexit_.tar.zst"
            with open(p, "wb") as f:
                f.truncate(size)  # sparse: the size is what counts

    def test_prune_per_world_and_legacy(self):
        self.mk(self.backups, 3)                   # 1.0, main's
        self.mk(self.backups / "main", 2, start=10)
        self.mk(self.backups / "other", 5, start=1)
        gone = bk.prune(self.cfg(BACKUP_KEEP=3))
        self.assertEqual(len(gone), 2)             # main: 5 (3 legacy + 2) -> 3; the two oldest legacy ones
        self.assertEqual(len(list((self.backups / "other").iterdir())), 5)
        self.assertEqual(len(bk.entries(self.backups)), 1)
        os.environ["DSP_WORLD"] = "other"
        bk.prune(self.cfg(BACKUP_KEEP=3))
        self.assertEqual(len(list((self.backups / "other").iterdir())), 3)
        self.assertEqual(len(bk.entries(self.backups)), 1)  # legacy is main's, not other's

    def test_space_warning_sums_worlds(self):
        self.mk(self.backups / "main", 1, size=int(1e3))
        self.mk(self.backups / "other", 4, size=int(5e9))
        cfg = self.cfg(BACKUP_KEEP=2)
        # Other worlds' backups get no new ones: they stay as they are, and the message counts them in.
        bk.free_bytes = lambda path: int(5e9)
        warn = bk.space_warning(cfg, 10_000)
        self.assertIn("plus 20.0 GB of other saves", warn)
        bk.free_bytes = lambda path: int(500e9)
        self.assertEqual(bk.space_warning(cfg, 10_000), "")

    @needs_zstd
    def test_backup_lands_in_world_folder_and_restore(self):
        name, _ = quiet(bk.backup_set, bk.Config(), "manual", "_lastexit_")
        self.assertTrue((self.backups / "main" / name).exists())
        self.assertTrue((self.backups / "main" / f".{name[:-8]}.meta.json").exists())
        listing = self.w().backups()["backups"]
        self.assertEqual((listing[0]["world"], listing[0]["reason"], listing[0]["legacy"], listing[0]["play_time_h"]),
                         ("main", "manual", False, 5.0))
        r, _ = quiet(self.w().restore_new, name, "copy")
        self.assertEqual(r["id"], "copy")
        self.assertEqual(sorted(p.name for p in (self.root / "worlds" / "copy").iterdir()),
                         ["copy.dsv", "copy.server", "world.json"])
        # Shown under the id the user chose; with a default one, or a display name of its own, under that.
        self.assertEqual(self.w().info("copy")["name"], "copy")
        for args, want in (((name,), r" \(restored "), ((name, "main-restored-20261221-1800"), r" \(restored "),
                           ((name, "copy2", "Mine"), "^Mine$")):
            self.assertRegex(self.w().info(quiet(self.w().restore_new, *args)[0]["id"])["name"], want)
        # over a world that is not running: done at once, its old save kept in previous/
        full_dsv(self.root / "worlds" / "copy" / "copy.dsv", tick=1)
        r, _ = quiet(self.w().restore_over, f"main/{name}")
        self.assertFalse(r["done"])  # main runs: a request
        self.assertEqual(self.w().request()["action"], "restore")
        quiet(self.w().cancel)
        # 1.0 RESTORE refuses another world's backup
        os.environ["DSP_WORLD"] = "copy"
        with self.assertRaises(SystemExit):
            bk.restore(bk.Config(), name)

    @needs_zstd
    def test_restore_over_inactive_world(self):
        name, _ = quiet(bk.backup_set, bk.Config(), "manual", "_lastexit_")
        w = self.w()
        w.make_world("main2", "x", "t")
        (self.backups / "main2").mkdir()
        shutil.move(str(self.backups / "main" / name), self.backups / "main2" / name)
        self.set_of(self.root / "worlds" / "main2", "main2", tick=7)
        r, _ = quiet(w.restore_over, name)
        self.assertTrue(r["done"])
        folder = self.root / "worlds" / "main2"
        self.assertEqual(bk.read_header(folder / "main2.dsv")["tick"], 5 * 3600 * 60)
        self.assertEqual(bk.read_header(folder / "previous" / "main2.dsv")["tick"], 7)


class CheckBackup(WBase):
    """Check backup (world verify): a damaged one gives the error code damaged, whatever is wrong with it, and nothing is
    ever restored from it. The backup itself is only read."""

    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)
        self.w().make_world("two", "Two", "t")
        self.set_of(self.root / "worlds" / "two", "two", tick=7)

    def make(self, step, stem="_lastexit_"):
        """A good backup of the save that does not run ("two"): its name and path."""
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=step), "manual", stem)
        path = self.backups / "two" / name
        path.parent.mkdir(exist_ok=True)
        os.rename(self.backups / "main" / name, path)
        return name, path

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", PATH, *args], capture_output=True, text=True, env=dict(os.environ), timeout=60)

    def is_damaged(self, name, why):
        """Checked: damaged, with WHY in the message. Restored in every way there is: refused, and no save changed."""
        before = self.layout()
        with self.assertRaises(bk.Fail) as f:
            quiet(self.w().verify, f"two/{name}")
        self.assertEqual(f.exception.code, "damaged")
        self.assertRegex(f.exception.message, f"^{re.escape(name)} .*{why}")
        for restore in (lambda: self.w().restore_new(f"two/{name}", "copy"), lambda: self.w().restore_over(f"two/{name}"),
                        lambda: bk.restore(bk.Config({**os.environ, "DSP_WORLD": "two"}), name)):
            with self.assertRaises(SystemExit) as e:
                quiet(restore)
            self.assertRegex(str(e.exception), f"^Backups: {re.escape(name)} .*{why}")
        self.assertEqual(self.layout(), before)
        self.assertEqual([p.name for top in (self.saves, self.root / "worlds") for p in top.iterdir() if p.name.startswith(".restore")], [])

    def folder(self):
        name, path = self.make(0)
        self.assertEqual(quiet(self.w().verify, f"two/{name}")[0]["files"], 2)
        return name, path

    def test_folder_backup(self):
        def meta(path, change):
            d = json.loads((path / "backup.json").read_text())
            change(d)
            (path / "backup.json").write_text(json.dumps(d))

        def one_byte(path):  # the size stays
            data = bytearray((path / "_lastexit_.dsv").read_bytes())
            data[len(data) // 2] ^= 1
            (path / "_lastexit_.dsv").write_bytes(data)

        def link(path):
            (path / "_lastexit_.server").unlink()
            (path / "_lastexit_.server").symlink_to("/etc/hostname")
        for what, harm, why in (
                ("a changed byte", one_byte, "does not match its own list of files"),
                ("a file that is cut short", lambda p: os.truncate(p / "_lastexit_.dsv", 100), "does not match"),
                ("an empty file", lambda p: os.truncate(p / "_lastexit_.server", 0), "does not match"),
                ("a file is gone", lambda p: (p / "_lastexit_.server").unlink(), "does not match"),
                ("a file too many", lambda p: (p / "_lastexit_.more").write_bytes(b"x"), "does not match"),
                ("a file missing from the list", lambda p: meta(p, lambda d: d["files"].pop("_lastexit_.server")), "does not match"),
                ("no backup.json", lambda p: (p / "backup.json").unlink(), "no readable backup.json"),
                ("half a backup.json", lambda p: os.truncate(p / "backup.json", 40), "is damaged"),
                ("an empty backup.json", lambda p: os.truncate(p / "backup.json", 0), "is damaged"),
                ("a backup.json without a list", lambda p: meta(p, lambda d: d.pop("files")), "no readable backup.json"),
                ("a link in place of a file", link, "not a plain file"),
                ("a folder in it", lambda p: (p / "sub").mkdir(), "not a plain file"),
                ("nothing in it", lambda p: [x.unlink() for x in list(p.iterdir())], "no readable backup.json")):
            with self.subTest(what):
                name, path = self.folder()
                harm(path)
                self.is_damaged(name, why)
                shutil.rmtree(path)

    def test_a_folder_with_a_file_that_is_not_part_of_it(self):
        """Windows and macOS leave such files in a shared folder. Refused, with the file's name; the backup itself is good."""
        def refuses(words):
            before = self.layout()
            with self.assertRaises(SystemExit) as f:  # not bk.Fail
                quiet(self.w().verify, f"two/{name}")
            self.assertNotIsInstance(f.exception, bk.Damaged)
            self.assertEqual(f.exception.code, f"Backups: {name} holds {words} and check again")
            for restore in (lambda: self.w().restore_new(f"two/{name}", "copy"), lambda: self.w().restore_over(f"two/{name}"),
                            lambda: bk.restore(bk.Config({**os.environ, "DSP_WORLD": "two"}), name)):
                with self.assertRaises(SystemExit) as e:
                    quiet(restore)
                self.assertEqual((e.exception.code, type(e.exception)), (f.exception.code, SystemExit))
            self.assertEqual(self.layout(), before)
        name, path = self.folder()
        for extra in ("Thumbs.db", ".DS_Store", "desktop.ini", "._x.dsv", "._" + "_lastexit_.dsv", "another.dsv"):
            with self.subTest(extra=extra):
                (path / extra).write_bytes(b"not a save")
                refuses(f"a file that is not part of it: {extra}. Delete that file")
                out = self.cli("world", "verify", f"two/{name}", "--json")
                self.assertEqual((out.returncode, json.loads(out.stdout)["error"]), (2, "refused"))
                (path / extra).unlink()
                self.assertEqual(quiet(self.w().verify, f"two/{name}")[0]["files"], 2)
        for extra in (".DS_Store", "Thumbs.db", "a\nb"):
            (path / extra).write_bytes(b"x")
        refuses("files that are not part of it: .DS_Store, 'a\\nb', Thumbs.db. Delete them")
        # With real damage as well, or a file that is named like the save's own: damaged, and no word about deleting anything.
        good = (path / "_lastexit_.dsv").read_bytes()
        (path / "_lastexit_.dsv").write_bytes(good[:-1])
        self.is_damaged(name, "does not match its own list of files")
        (path / "_lastexit_.dsv").write_bytes(good)
        for own in ("_lastexit_.more", "_lastexit_.a\nb"):
            (path / own).write_bytes(b"x")
            self.is_damaged(name, "does not match its own list of files")
            (path / own).unlink()
        (path / "Thumbs.db").unlink()
        (path / "Thumbs.db").symlink_to("/etc/hostname")
        self.is_damaged(name, "not a plain file")
        (path / "Thumbs.db").unlink()
        # A hidden file is never taken for one of the backup, whatever the list says.
        meta = json.loads((path / "backup.json").read_text())
        meta["files"][".DS_Store"] = {"size": 1, "sha256": hashlib.sha256(b"x").hexdigest()}
        (path / "backup.json").write_text(json.dumps(meta))
        self.is_damaged(name, "does not match its own list of files")

    def test_deleted_as_the_check_begins(self):
        """By the clean-up (Backups to keep), between the look for it and its lock: gone, which is not damaged."""
        name, path = self.folder()
        real = bk.fcntl.flock

        def flock(fd, how):
            if how == bk.fcntl.LOCK_SH and path.exists():
                shutil.rmtree(path)
            return real(fd, how)
        with mock.patch.object(bk.fcntl, "flock", flock), self.assertRaises(SystemExit) as f:  # not bk.Fail
            quiet(self.w().verify, f"two/{name}")
        self.assertEqual((f.exception.code, type(f.exception)), (f"Backups: {name} was deleted meanwhile (Backups to keep)", SystemExit))

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_no_permission_is_not_damage(self):
        name, path = self.folder()
        for what in (path, path / "_lastexit_.dsv"):
            mode = what.stat().st_mode
            what.chmod(0o600 if what is path else 0)
            try:
                for args in (("verify", f"two/{name}"), ("restore", f"two/{name}", "--new"), ("restore", f"two/{name}", "--over")):
                    out = self.cli("world", *args, "--json")
                    r = json.loads(out.stdout)
                    self.assertEqual((args, out.returncode, r["error"]), (args, 2, "io"))
                    self.assertRegex(r["message"], "^Permission denied")
            finally:
                what.chmod(mode)
        self.assertEqual(quiet(self.w().verify, f"two/{name}")[0]["files"], 2)

    @needs_zstd
    def test_packed_backup(self):
        name, path = self.make(2)
        good = path.read_bytes()
        r, err = quiet(self.w().verify, f"two/{name}")
        self.assertEqual((r["backup"], r["world"], r["files"]), (name.removesuffix(".tar.zst"), "two", 2))
        self.assertIn(f"Backups: {r['backup']} is OK (2 files, ", err)
        for data in (b"", good[:100], good[:len(good) // 2], good[:-20], b"x" * 500, good[:-20] + b"\0" * 20):
            with self.subTest(size=len(data)):
                path.write_bytes(data)
                self.is_damaged(name, "is damaged")
        # Without its backup.json, and with one that leaves a file out.
        with bk.zstd.ZstdFile(io.BytesIO(good)) as z, tarfile.open(fileobj=z, mode="r|") as tar:
            files = [(m, tar.extractfile(m).read()) for m in tar]
        for leave_out, why in (("backup.json", "no readable backup.json"), ("_lastexit_.server", "does not match")):
            with bk.zstd.ZstdFile(path, "w") as z, tarfile.open(fileobj=z, mode="w|") as tar:
                for info, data in files:
                    if info.name != leave_out:
                        tar.addfile(info, io.BytesIO(data))
            self.is_damaged(name, why)
        # The whole one again: nothing was wrong with it.
        path.write_bytes(good)
        self.assertEqual(quiet(self.w().verify, f"two/{name}")[0]["files"], 2)
        self.assertEqual(quiet(self.w().restore_new, f"two/{name}", "copy")[0]["id"], "copy")

    @needs_zstd
    def test_a_changed_byte_anywhere_in_a_packed_backup(self):
        """Each is called damaged, but for the few that change nothing of what comes out."""
        name, path = self.make(2)
        good, w, missed = path.read_bytes(), self.w(), 0
        for i in range(0, len(good), max(1, len(good) // 400)):
            data = bytearray(good)
            data[i] ^= 1 << i % 8
            path.write_bytes(data)
            try:
                quiet(w.verify, f"two/{name}")
            except bk.Fail as f:
                self.assertEqual(f.code, "damaged", i)
                continue
            missed += 1
            out = Path(tempfile.mkdtemp(dir=self.tmp.name))
            bk.unpack(bk.Config(), path, out)
            for p in ("_lastexit_.dsv", "_lastexit_.server"):
                self.assertEqual((out / p).read_bytes(), (self.saves / p).read_bytes(), i)
        self.assertLess(missed, 25)

    def test_a_disk_that_cannot_read_it(self):
        """The disk's own words for a part it cannot read are damaged too; anything else (no permission) is not the backup's fault."""
        for step in (0, 2) if HAVE_ZSTD else (0,):
            name, path = self.make(step)
            for number, damaged in ((5, True), (117, True), (74, True), (13, False), (12, False)):
                with self.subTest(step=step, errno=number), \
                        mock.patch.object(bk.Throttled, "read", side_effect=OSError(number, os.strerror(number))):
                    with self.assertRaises(bk.Fail if damaged else OSError) as f:
                        quiet(self.w().verify, f"two/{name}")
                    if damaged:
                        self.assertEqual((f.exception.code, f.exception.message),
                                         ("damaged", f"{name.removesuffix('.tar.zst')} cannot be read from the disk ({os.strerror(number)})"))
                    for restore in (lambda: self.w().restore_new(f"two/{name}", "copy"), lambda: self.w().restore_over(f"two/{name}")):
                        with self.assertRaises(OSError):
                            quiet(restore)
            self.assertEqual(quiet(self.w().verify, f"two/{name}")[0]["files"], 2)
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        self.assertEqual(sorted(p.name for p in (self.root / "worlds").iterdir()), ["main", "two"])

    def test_what_the_commands_say(self):
        name, path = self.folder()
        out = self.cli("world", "verify", f"two/{name}", "--json")
        self.assertEqual((out.returncode, json.loads(out.stdout)["ok"]), (0, True))
        (path / "_lastexit_.server").write_bytes(b"other")
        why = f"{name} does not match its own list of files (damaged)"
        out = self.cli("world", "verify", f"two/{name}", "--json")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (2, {"ok": False, "error": "damaged", "message": why}))
        out = self.cli("world", "verify", f"two/{name}")
        self.assertEqual((out.returncode, out.stdout), (2, ""))
        self.assertRegex(out.stderr, rf"^\[\d\d:\d\d:\d\d\] Saves: {re.escape(why)}\n$")
        # A name there is no backup of is not a damaged one.
        out = self.cli("world", "verify", "two/2026-01-01_00-00-00_manual_x", "--json")
        self.assertEqual((out.returncode, json.loads(out.stdout)["error"]), (2, "refused"))
        # A restore gives the same answer; in the log it says what it said before.
        before = self.layout()
        for how in ("--new", "--over"):
            out = self.cli("world", "restore", f"two/{name}", how, "--json")
            self.assertEqual((how, out.returncode, json.loads(out.stdout)), (how, 2, {"ok": False, "error": "damaged", "message": why}))
            out = self.cli("world", "restore", f"two/{name}", how)
            self.assertEqual((how, out.returncode, out.stdout), (how, 2, ""))
            self.assertIn(f"] Backups: {why}\n", out.stderr)
        out = self.cli("world", "restore", "two/2026-01-01_00-00-00_manual_x", "--new", "--json")
        self.assertEqual((out.returncode, json.loads(out.stdout)["error"]), (2, "refused"))
        self.assertEqual(self.layout(), before)
        # The other commands that read a backup say and end as before.
        os.environ["DSP_WORLD"] = "two"
        for args in (("verify", name), ("extract", name, str(Path(self.tmp.name) / "x")), ("restore", name)):
            out = self.cli(*args)
            self.assertEqual((args[0], out.returncode, out.stdout, out.stderr.splitlines()[-1]), (args[0], 1, "", f"Backups: {why}"))

    def test_a_roll_back_to_a_damaged_one_does_not_happen(self):
        """Damaged between the request and the restart: the current save is loaded, and the page says why."""
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")
        quiet(self.w().restore_over, f"main/{name}", now=True)
        (self.backups / "main" / name / "backup.json").unlink()
        was = (self.saves / "_lastexit_.dsv").read_bytes()
        r, err = quiet(self.w().apply)
        why = f"Backups: {name} has no readable backup.json"
        self.assertEqual((r["applied"], r["error"], self.w().state()["switch_failed"]["error"]), (False, why, why))
        self.assertIn(f"the restore did not happen: {why}", err)
        self.assertEqual((bk.newest_save(self.saves), (self.saves / "_lastexit_.dsv").read_bytes()), ("_lastexit_", was))


class WorldCommands(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)

    def run_cli(self, *args):
        env = dict(os.environ)
        p = subprocess.run([sys.executable, "-I", PATH, "world", *args], capture_output=True, text=True, env=env,
                           timeout=60)
        return p.returncode, json.loads(p.stdout) if p.stdout.strip().startswith("{") else p.stdout, p.stderr

    def test_json_interface(self):
        rc, out, _ = self.run_cli("list", "--json")
        self.assertEqual((rc, out["ok"], out["active"], out["worlds"][0]["id"], out["worlds"][0]["running"]),
                         (0, True, "main", "main", True))
        self.assertEqual(set(out), {"ok", "active", "since", "worlds_folder", "save_override", "request",
                                    "pending_load", "switch_failed", "needs_attention", "worlds", "ignored"})
        rc, out, _ = self.run_cli("new", "two", "--name", "Second", "--json")
        self.assertEqual((rc, out), (0, {"ok": True, "id": "two"}))
        rc, out, _ = self.run_cli("rename", "two", "Zweite Welt", "--json")
        self.assertEqual(out["name"], "Zweite Welt")
        rc, out, _ = self.run_cli("load", "nope", "--json")
        self.assertEqual((rc, out["ok"], out["error"]), (2, False, "not-found"))
        rc, out, _ = self.run_cli("load", "two", "--json")
        self.assertEqual((rc, out["requested"]["when"], out["signalled"]), (0, "idle", False))
        rc, out, _ = self.run_cli("delete", "two", "--confirm", "two", "--json")
        self.assertEqual(out["error"], "busy")
        rc, out, _ = self.run_cli("cancel", "--json")
        self.assertTrue(out["cancelled"])
        rc, out, _ = self.run_cli("delete", "main", "--confirm", "main", "--json")
        self.assertEqual(out["error"], "running")
        rc, out, _ = self.run_cli("delete", "two", "--confirm", "nope", "--json")
        self.assertEqual(out["error"], "bad-request")
        rc, out, _ = self.run_cli("delete", "two", "--confirm", "two", "--json")
        self.assertEqual(rc, 0)
        self.assertTrue((self.root / "trash" / out["trash"]).is_dir())
        rc, out, _ = self.run_cli("scan", "--json")
        self.assertEqual((rc, out["sets"], out["installed_game"]), (0, [], "0.10.35.29659"))
        rc, out, _ = self.run_cli("status", "--json")
        self.assertEqual((out["active"], out["server_running"]), ("main", False))
        rc, out, _ = self.run_cli("bogus", "--json")
        self.assertEqual(out["error"], "bad-request")

    def test_apply_stopped_halfway_waits_then_resumes(self):
        """world apply hits a folder it cannot write: exit 3 (server.sh waits on needs-attention), the journal stays,
        and the next world apply finishes the switch."""
        w = self.w()
        w.make_world("two", "Two", "t")
        self.set_of(self.root / "worlds" / "two", "two")
        quiet(w.load, "two")
        self.saves.chmod(0o555)
        try:
            rc, out, _ = self.run_cli("apply", "--json")
        finally:
            self.saves.chmod(0o755)
        if os.geteuid() == 0:
            self.skipTest("root writes anyway")
        self.assertEqual((rc, out["ok"], out["active"]), (3, False, "main"))
        self.assertIn("stopped halfway", out["error"])
        self.assertEqual(self.w().state()["needs_attention"]["world"], "two")
        self.assertEqual(self.w().request()["journal"]["step"], "picked")
        rc, out, _ = self.run_cli("apply", "--json")
        self.assertEqual((rc, out["applied"], out["active"]), (0, True, "two"))
        self.assertNotIn("needs_attention", self.w().state())

    def test_apply_stopped_by_a_full_disk(self):
        """Nothing can be written anymore, not even that the save needs attention: exit 3 all the same."""
        w = self.w()
        w.make_world("two", "Two", "t")
        self.set_of(self.root / "worlds" / "two", "two")
        quiet(w.load, "two")
        full = OSError(28, "No space left on device")
        out = io.StringIO()
        with mock.patch.object(bk, "move_file", side_effect=full), mock.patch.object(bk.Worlds, "set_state", side_effect=full), \
                redirect_stdout(out):
            rc, err = quiet(bk.world_main, bk.Config(), ["apply", "--json"])
        got = json.loads(out.getvalue())
        self.assertEqual((rc, got["ok"], got["active"]), (3, False, "main"))
        self.assertIn("No space left on device", got["error"])
        self.assertIn("could not note that", err)
        self.assertTrue(quiet(self.w().apply)[0]["applied"])

    def test_trash_purge(self):
        w = self.w()
        old = self.root / "trash" / "2020-01-01_00-00-00_gone"
        new = self.root / "trash" / f"{time.strftime('%Y-%m-%d_%H-%M-%S')}_kept"
        old.mkdir()
        new.mkdir()
        quiet(w.purge_trash)
        self.assertEqual([p.name for p in (self.root / "trash").iterdir()], [new.name])
        os.environ["TRASH_DAYS"] = "0"
        quiet(self.w().purge_trash)
        self.assertEqual(list((self.root / "trash").iterdir()), [])

    def test_request_and_sighup_to_server(self):
        """load --now against a stand-in server.sh: the request file, then SIGHUP; with players on, refused."""
        fake = Path(self.tmp.name) / "server.sh"
        mark = Path(self.tmp.name) / "hup"
        ready = Path(self.tmp.name) / "ready"
        fake.write_text(f"#!/bin/bash\ntrap 'echo hup >{mark}; exit 0' HUP\n: >{ready}\nwhile :; do sleep 0.1; done\n")
        fake.chmod(0o755)
        proc = subprocess.Popen([str(fake)])
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        try:
            self.pidfile.write_text(f"{proc.pid}\n")
            w = self.w()
            w.make_world("two", "Two", "t")
            real = bk.players
            bk.players = lambda port: 2
            try:
                with self.assertRaises(bk.Fail) as f:
                    w.load("two", now=True)
                self.assertEqual((f.exception.code, f.exception.extra), ("players-connected", {"players": 2}))
                self.assertIsNone(w.request())
                r, _ = quiet(w.load, "two", now=True, force=True)
            finally:
                bk.players = real
            self.assertTrue(r["signalled"])
            proc.wait(10)
            self.assertEqual(mark.read_text(), "hup\n")
            self.assertEqual(w.request()["when"], "now")
        finally:
            proc.kill()
        self.pidfile.write_text(f"{os.getpid()}\n")  # a pid that is not server.sh is never signaled
        self.assertEqual(self.w().server_pid(), 0)

    def test_idle_is_now_while_the_server_waits(self):
        """Without a game nobody can be connected, and no keeper is there to carry out a request later."""
        status = Path(self.tmp.name) / "status.json"
        os.environ["DSP_STATUS_FILE"] = str(status)
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")
        w = self.w()
        w.make_world("two", "Two", "t")
        mp = bk.Multiplayer(bk.Config())
        hups = []
        with mock.patch.object(bk.Worlds, "signal_server", lambda w: hups.append(1) or True), \
                mock.patch.object(bk.Worlds, "server_pid", lambda w: 1):
            for state, now in (("server-running", False), ("needs-attention", True), ("waiting-for-nebula", True)):
                status.write_text(json.dumps({"state": state}))
                for ask in (lambda: w.load("two"), lambda: w.restore_over(f"main/{name}"), lambda: mp.restart("idle")):
                    hups.clear()
                    r, err = quiet(ask)
                    self.assertEqual((r["signalled"], len(hups)), (now, int(now)), state)
                    self.assertIn("by console, now" if now else "once nobody has been connected for 5 minutes", err)
            # A restart for the settings is one more go for a save that did not load, as Try again is.
            self.assertNotIn("retry", w.state())
            w.set_state(needs_attention={"world": "main", "error": "x", "at": 1})
            quiet(mp.restart, "idle")
            self.assertTrue(w.state()["retry"])

    def test_stop_while_a_backup_is_checked(self):
        folder = self.backups / "main" / "2026-12-01_10-00-00_manual_x"
        folder.mkdir(parents=True)
        with open(folder / "x.dsv", "wb") as f:
            f.truncate(3 << 30)  # takes no room, and half a minute to read
        p = subprocess.Popen([sys.executable, "-I", PATH, "world", "verify", f"main/{folder.name}", "--json"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=dict(os.environ))
        try:
            fds = Path(f"/proc/{p.pid}/fd")
            for _ in range(400):
                if any(os.path.realpath(x).endswith("x.dsv") for x in fds.iterdir()):
                    break
                time.sleep(0.05)
            p.terminate()
            out = p.communicate(timeout=20)[0]
        finally:
            p.kill()
            p.wait()
        self.assertEqual(json.loads(out), {"ok": False, "error": "refused", "message": "The check was stopped."})


class KeeperWorlds(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)
        self.w().make_world("two", "Two", "t")
        self.set_of(self.root / "worlds" / "two", "two")

    def keeper(self):
        self.now = [1_000_000.0]
        self.glog = Path(self.tmp.name) / "LogOutput.log"
        self.glog.write_text("Listening server on port 8470\n")
        e = dict(os.environ, DSP_GAME_LOG=str(self.glog), DSP_SERVER_PID="424242", DSP_WORLD="main",
                 BACKUP_KEEP="0", UPDATE_IDLE_SECONDS="300", WORLD_LOAD_TIMEOUT_MIN="30")
        k = bk.Keeper(bk.Config(), env=e, clock=lambda: self.now[0])
        self.hups = []
        k.hup = lambda why: self.hups.append(why) or True
        return k

    def test_idle_switch_waits_for_load_and_nobody(self):
        k = self.keeper()
        quiet(self.w().load, "two")
        real = bk.players
        count = [1]
        bk.players = lambda port: count[0]
        try:
            self.assertFalse(quiet(k.step_world)[0])  # not loaded yet
            with open(self.glog, "a") as f:
                f.write("==== Game load completed ====\n")
            self.assertFalse(quiet(k.step_world)[0])  # a player is on
            count[0] = 0
            self.assertFalse(quiet(k.step_world)[0])
            self.now[0] += 299
            self.assertFalse(quiet(k.step_world)[0])
            self.now[0] += 2
            self.assertTrue(quiet(k.step_world)[0])
        finally:
            bk.players = real
        self.assertIn("nobody has been connected for 5 minutes: saving and restarting for the switch to two", self.hups[0])

    def test_the_time_before_the_request_counts(self):
        """A load "once nobody has been connected for 5 minutes" waited five minutes from the click, also on a server where nobody
        had ever been on (Matthew, 2026-12-24)."""
        real, count, left = bk.players, [0], Path(self.tmp.name) / "last-left"
        ports = []
        bk.players = lambda port: ports.append(port) or count[0]
        os.environ["DSP_LAST_LEFT_FILE"] = str(left)
        def loaded():
            k = self.keeper()
            with open(self.glog, "a") as f:
                f.write("==== Game load completed ====\n")
            self.assertFalse(quiet(k.step_world)[0])  # nothing asked for: only loaded
            return k
        try:
            left.write_text("5\n")  # from the run before
            k = loaded()
            self.assertFalse(left.exists())
            quiet(self.w().load, "two")
            ok, err = quiet(k.step_world)
            self.assertTrue(ok)  # nobody has been on: at once, and no word of 5 minutes
            self.assertEqual((self.hups, "5 minutes" in err), (["Saves: nobody is connected: saving and restarting for the switch to two"], False))
            self.assertEqual(set(ports), {8470})
            for before, wait in ((400, 0), (240, 60)):  # the last one left so long before the request
                quiet(self.w().cancel)
                k = loaded()
                count[0] = 2
                k.look()
                self.now[0] += 50
                count[0] = 0
                k.look()
                self.assertEqual(left.read_text(), f"{int(self.now[0])}\n")
                self.now[0] += before
                quiet(self.w().load, "two")
                if wait:
                    ok, err = quiet(k.step_world)
                    self.assertEqual((ok, "happens once nobody has been connected for 5 minutes" in err), (False, True))
                    self.now[0] += wait
                self.assertTrue(quiet(k.step_world)[0])
            # Not known who is on: as if somebody were. The clock set back: the wait starts over and does not last for hours.
            quiet(self.w().cancel)
            k = loaded()
            quiet(self.w().load, "two")
            count[0] = None
            self.assertFalse(quiet(k.step_world)[0])
            count[0] = 0
            self.assertFalse(quiet(k.step_world)[0])
            self.now[0] -= 7200
            self.assertFalse(quiet(k.step_world)[0])
            self.now[0] += 300
            self.assertTrue(quiet(k.step_world)[0])
        finally:
            bk.players = real
            os.environ["DSP_LAST_LEFT_FILE"] = self.env["DSP_LAST_LEFT_FILE"]

    def test_the_port_is_kept_only_once_the_log_tells_it(self):
        real, ports = bk.players, []
        bk.players = lambda port: ports.append(port) or 0
        try:
            k = self.keeper()
            self.glog.write_text("BepInEx\n")
            k.look()
            self.glog.write_text("BepInEx\nListening server on port 8470\n")
            k.look()
            self.glog.write_text("")  # not read again
            k.look()
        finally:
            bk.players = real
        self.assertEqual(ports, [8469, 8470, 8470])

    def test_now_and_load_confirm(self):
        w = self.w()
        quiet(w.load, "two")
        quiet(w.apply)
        self.assertIn("pending_load", w.state())
        k = self.keeper()
        status = Path(self.tmp.name) / "status.json"
        status.write_text('{"state":"server-loading","detail":"x","since":1,"step":"server-start","step_since":1,'
                          '"world":"two","notices":[]}\n')
        os.environ["DSP_STATUS_FILE"] = str(status)
        with open(self.glog, "a") as f:
            f.write("==== Game load completed ====\n")
        quiet(k.step_world)
        self.assertNotIn("pending_load", w.state())
        d = json.loads(status.read_text())
        self.assertEqual((d["state"], d["step"], d["world"]), ("server-running", "server-running", "two"))
        quiet(w.load, "main", now=True)
        self.assertTrue(quiet(k.step_world)[0])
        self.assertIn("switch to main", self.hups[-1])

    def test_load_timeout_switches_back(self):
        w = self.w()
        quiet(w.load, "two")
        quiet(w.apply)
        k = self.keeper()
        self.now[0] += 1799
        self.assertFalse(quiet(k.step_world)[0])
        self.now[0] += 2
        self.assertTrue(quiet(k.step_world)[0])
        self.assertEqual((w.request()["to"], w.request()["back"]), ("main", True))
        self.assertIn("30 minutes", w.state()["switch_failed"]["error"])

class SettingsStore(Base):
    """data/settings.json: the WebUI's values win; a template variable only seeds the first value."""

    def setUp(self):
        super().setUp()
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()

    def s(self):
        return bk.Settings(self.data)

    def stored(self):
        return json.loads((self.data / "settings.json").read_text())

    def test_precedence_seed_once_and_reset(self):
        # Nothing stored: the environment, as before (modes that never seed keep it).
        cfg = self.cfg(BACKUP_KEEP=5, BACKUP_EVERY=30, BACKUP_COMPRESSION=1)
        self.assertEqual((cfg.keep, cfg.every, cfg.step), (5, 30, 1 if HAVE_ZSTD else 0))  # no zstd: plain copies
        lines, err = quiet(self.s().seed)
        self.assertEqual(lines, [])
        d = self.stored()
        self.assertEqual(d["values"], {"backups_on": True, "backup_keep": 5, "backup_every": 30,
                                       "backup_compression": 1})
        self.assertEqual((d["origin"]["backup_keep"]["from"], d["origin"]["backup_keep"]["raw"]), ("template", "5"))
        self.assertEqual(oct((self.data / "settings.json").stat().st_mode & 0o777), "0o600")
        # The WebUI changes one; the template then says something else: the WebUI's value stays, one line says so.
        quiet(self.s().change, {"set": {"backup_keep": 24, "mods": ["A-B"]}})
        os.environ["BACKUP_KEEP"] = "7"
        lines, err = quiet(self.s().seed)
        self.assertIn("Settings: BACKUP_KEEP=7 in the template is ignored; the WebUI's value 24 is used", err)
        cfg = bk.Config()
        self.assertEqual((cfg.keep, cfg.every), (24, 30))
        show = self.s().show(mods_dir=str(Path(self.tmp.name) / "nomods"))
        self.assertEqual((show["origin"]["backup_keep"]["from"], show["env"]["backup_keep"]["differs"],
                          show["env"]["backup_every"]["differs"]), ("webui", True, False))
        self.assertEqual((show["values"]["mods"], show["restart_needed"]), (["A-B"], False))
        # Reset: the template's value applies at once.
        r, _ = quiet(self.s().change, {"reset": ["backup_keep"]})
        self.assertEqual((r["values"]["backup_keep"], r["origin"]["backup_keep"]["from"]), (7, "template"))
        self.assertEqual(bk.Config().keep, 7)
        # Seeding again stores it again (from: template).
        quiet(self.s().seed)
        self.assertEqual(self.stored()["origin"]["backup_keep"]["from"], "template")

    def test_backups_off_from_template_and_webui(self):
        os.environ["BACKUP_KEEP"] = "0"
        quiet(self.s().seed)
        self.assertEqual(self.stored()["values"], {"backups_on": False, "backup_compression": 2})
        cfg = bk.Config()
        self.assertEqual((cfg.on, cfg.keep, cfg.keep_setting), (False, 0, 12))
        self.assertIn("Backups: off (BACKUP_KEEP=0)", bk.status_line(cfg))
        quiet(self.s().change, {"set": {"backups_on": True}})
        self.assertEqual((bk.Config().on, bk.Config().keep), (True, 12))
        quiet(self.s().change, {"set": {"backups_on": False}})
        self.assertIn("turned off in the WebUI (Backups tab)", bk.status_line(bk.Config()))
        # A mode without backups (a hook): off, whatever is stored.
        quiet(self.s().change, {"set": {"backups_on": True}})
        os.environ["DSP_BACKUPS_OFF"] = "1"
        self.assertFalse(bk.Config().on)

    def test_validation_all_or_nothing(self):
        bad = [{"set": {"backup_keep": 0}}, {"set": {"backup_keep": 1001}}, {"set": {"backup_keep": "12"}},
               {"set": {"backup_keep": True}}, {"set": {"backup_every": -1}}, {"set": {"backup_compression": 5}},
               {"set": {"backups_on": "yes"}}, {"set": {"mods": ["not a mod"]}}, {"set": {"mods": ["A-B"] * 0 + ["x"]}},
               {"set": {"mods": [f"A-M{i}" for i in range(31)]}}, {"set": {"nope": 1}}, {"reset": ["nope"]},
               {"set": {"backup_keep": 3}, "reset": ["backup_keep"]}, {"other": 1}, [], {"set": []}]
        for p in bad:
            with self.assertRaises(bk.Fail, msg=p) as f:
                self.s().change(p)
            self.assertEqual(f.exception.code, "bad-request")
        with self.assertRaises(bk.Fail):
            self.s().change({"set": {"backup_keep": 3, "backup_every": "x"}})
        self.assertFalse((self.data / "settings.json").exists())  # nothing half-written
        ok, mods = bk.setting_check("mods", "A-B\nC-D-1.2.3, A-B")
        self.assertEqual((ok, mods), (True, ["A-B", "C-D-1.2.3"]))
        self.assertEqual(bk.mods_list("nebula-NebulaMultiplayerMod-0.9.27 Author.X-Some_Mod"),
                         ["nebula-NebulaMultiplayerMod-0.9.27", "Author.X-Some_Mod"])
        self.assertIsNone(bk.mods_list("a-b-c-d"))

    def test_template_values_that_are_not_valid(self):
        os.environ.update(BACKUP_COMPRESSION="9", BACKUP_EVERY="soon", MODS="Bad Mod!")
        lines, err = quiet(self.s().seed)
        self.assertNotIn("backup_compression", self.stored()["values"])
        self.assertIn("BACKUP_COMPRESSION='9' in the template is not valid; using 2", err)
        self.assertIn("MODS='Bad Mod!' in the template is not valid; using none", err)
        # The shell gets an unreadable MODS as it is (dsp-mods then says what is wrong), as in 1.0.
        out = subprocess.run([sys.executable, "-I", PATH, "settings", "get", "mods"], capture_output=True, text=True,
                             env=dict(os.environ))
        self.assertEqual(out.stdout, "Bad Mod!\n")

    def test_cli_get_set_show_and_pin(self):
        def cli(*args, stdin=None):
            p = subprocess.run([sys.executable, "-I", PATH, "settings", *args], input=stdin, capture_output=True,
                               text=True, env=dict(os.environ, MODS="A-B,C-D"))
            return p.returncode, p.stdout, p.stderr
        self.assertEqual(cli("get", "mods")[1], "A-B C-D\n")
        self.assertEqual(cli("get", "backups_on")[1], "on\n")
        rc, out, _ = cli("set", "--json", stdin=json.dumps({"set": {"mods": ["X-Y"], "backup_every": 0}}))
        out = json.loads(out)
        self.assertEqual((rc, out["ok"], out["values"]["mods"], out["values"]["backup_every"]), (0, True, ["X-Y"], 0))
        self.assertEqual(cli("get", "mods")[1], "X-Y\n")
        rc, out, _ = cli("set", "--json", stdin="not json")
        self.assertEqual((rc, json.loads(out)["error"]), (2, "bad-request"))
        rc, out, err = cli("pin", "--json", stdin=json.dumps({"new": "8642"}))
        self.assertEqual((rc, json.loads(out)["pin"]["state"]), (0, "set"))
        self.assertNotIn("8642", err + (self.data / "settings.json").read_text())
        rec = self.stored()["pin"]
        self.assertTrue(bk.pin_matches("8642", rec))
        self.assertFalse(bk.pin_matches("8643", rec))
        self.assertFalse(bk.pin_matches(None, rec))
        self.assertEqual((rec["from"], rec["iter"], rec["ver"]), ("webui", 200000, 1))
        rc, out, _ = cli("pin", "--json", stdin=json.dumps({"new": "123"}))
        self.assertEqual(json.loads(out)["error"], "bad-request")  # 4 to 64
        rc, out, _ = cli("pin", "--json", stdin=json.dumps({"remove": True}))
        self.assertEqual((self.stored()["pin"]["state"], self.stored()["pin"]["ver"]), ("off", 2))
        self.assertIn("pin", cli("show")[1])

    def test_pin_only_from_the_webui_and_reset(self):
        os.environ["WEBUI_PIN"] = "1357"  # no longer read: the PIN is set in the WebUI only
        try:
            quiet(self.s().seed)
            self.assertNotIn("pin", self.stored())
            self.assertEqual(self.s().show()["pin"]["state"], "off")
        finally:
            del os.environ["WEBUI_PIN"]
        quiet(self.s().set_pin, {"new": "2468"})
        self.assertEqual(self.s().show()["pin"], {"state": "set", "from": "webui"})
        quiet(self.s().seed)  # a start keeps it
        self.assertTrue(bk.pin_matches("2468", self.stored()["pin"]))
        r, err = quiet(self.s().reset_pin)  # the console recovery: no PIN until one is set in the WebUI
        self.assertEqual(r["pin"]["state"], "off")
        self.assertEqual((self.stored()["pin"]["state"], self.stored()["pin"]["ver"]), ("off", 2))
        self.assertIsNone(self.s().pin())
        self.assertIn("the WebUI has no PIN now", err)
        self.assertNotIn("2468", err)

    def test_keeper_reloads_settings(self):
        k = KeeperSteps.keeper(self)
        self.assertFalse(quiet(k.reload_settings)[0])
        quiet(self.s().change, {"set": {"backup_every": 5, "backup_keep": 3}})
        changed, err = quiet(k.reload_settings)
        self.assertTrue(changed)
        self.assertEqual((k.cfg.every, k.cfg.keep), (5, 3))
        self.assertIn("Backups: settings changed: keeping 3, every 5 min", err)
        if HAVE_ZSTD:
            # From one fixed number to another: Auto may be 1 already on a machine with few CPUs.
            quiet(self.s().change, {"set": {"backup_threads": 1}})
            quiet(k.reload_settings)
            self.assertEqual(k.cfg.threads, 1)
            with mock.patch.object(bk, "cpus_allowed", lambda *a, **k: 8):
                quiet(self.s().change, {"set": {"backup_threads": 2}})
                self.assertIn("compression 2, 2 threads, extra after big changes on", quiet(k.reload_settings)[1])
        quiet(self.s().change, {"set": {"backups_on": False}})
        quiet(k.reload_settings)
        self.assertFalse(k.cfg.on)


class EnvWins(Base):
    """ENV_WINS=on: a settings variable with a value overrules the WebUI (Settings.fixed, mp_fixed)."""
    # Each settings variable: a value, what it gives, and another value the WebUI has stored.
    VARS = {"BACKUP_EVERY": ("backup_every", "30", 30, 45), "BACKUP_COMPRESSION": ("backup_compression", "1", 1, 3),
            "BACKUP_THREADS": ("backup_threads", "3", "3", "2"), "BACKUP_ACTIVITY": ("backup_activity", "off", False, True),
            "MODS": ("mods", "A-B C-D-1.2.3", ["A-B", "C-D-1.2.3"], ["X-Y"]), "AUTO_UPDATE": ("auto_update", "off", False, True),
            "UPDATE_CHECK_HOURS": ("update_check_hours", "0.5", 0.5, 12),
            "NEBULA_VERSION": ("nebula_version", "0.9.20", "0.9.20", "0.9.21"), "WORKERS": ("workers", "8", "8", "game"),
            "STEAM_OFFLINE": ("steam_offline", "0", False, True), "STOP_WAIT": ("stop_wait", "60", 60, 70),
            "WORLD_LOAD_TIMEOUT_MIN": ("world_load_timeout_min", "45", 45, 50), "TRASH_DAYS": ("trash_days", "3", 3, 5),
            "STEAM_WAIT": ("steam_wait", "200", 200, 100), "STEAM_CLOSE_WINDOWS": ("steam_close_windows", "on", True, False),
            "EXTRA_ARGS": ("extra_args", "-a -b", "-a -b", "-c"),
            "UPDATE_NOTICES": ("update_notices", "off", False, True), "BACKUP_KEEP": ("backup_keep", "5", 5, 24)}

    def setUp(self):
        super().setUp()
        self.data = Path(self.tmp.name) / "data"
        self.path = self.data / "game" / "BepInEx" / "config" / "nebula.cfg"
        self.path.parent.mkdir(parents=True)
        self.env = {"DSP_DATA": str(self.data), "DSP_MODS_DIR": str(self.data / "nomods")}

    def s(self, **env):
        return bk.Settings(self.data, {**self.env, **env})

    def mp(self, **env):
        return bk.Multiplayer(bk.Config({**self.env, **env}))

    def cfg_now(self):
        found = bk.cfg_read(self.path.read_text())
        return {k: bk.cfg_unescape(found.get((bk.NEBULA_SECTION, key), "")) for k, (key, _, _) in bk.MP_KEYS.items()}

    def test_every_variable(self):
        self.assertEqual({v[0] for v in self.VARS.values()} | {"backups_on"}, set(bk.SETTINGS_ENV))
        for var, (key, raw, want, webui) in self.VARS.items():
            with self.subTest(var):
                (self.data / "settings.json").unlink(missing_ok=True)
                quiet(self.s().change, {"set": {key: webui}})
                for off in ({}, {"ENV_WINS": "off"}, {"ENV_WINS": ""}, {"ENV_WINS": "maybe"}):  # as before: the WebUI wins
                    env = {var: raw, **off}
                    _, err = quiet(self.s(**env).seed)
                    self.assertIn(f"{var}={raw} in the template is ignored", err)
                    self.assertEqual(self.s(**env).effective(key), (webui, "webui"))
                    self.assertEqual(self.s(**env).show()["fixed"], {})
                env = {var: raw, "ENV_WINS": "on"}
                _, err = quiet(self.s(**env).seed)
                self.assertIn(f"Settings: ENV_WINS=on; set by variables, over the WebUI: {var}\n", err)
                self.assertNotIn("ignored", err)
                self.assertEqual(self.s(**env).effective(key), (want, "env"))
                show = self.s(**env).show()
                self.assertEqual((show["values"][key], show["fixed"][key], show["env"][key]["differs"]), (want, var, False))
                for payload in ({"set": {key: webui}}, {"reset": [key]}, {"set": {"join_port": 1234, key: webui}}):
                    with self.assertRaises(bk.Fail) as cm:
                        quiet(self.s(**env).change, payload)
                    self.assertEqual((cm.exception.code, cm.exception.extra), ("fixed", {"key": key}))
                quiet(self.s(**env).change, {"set": {"join_port": 8470}})  # the others go on as usual
                # The variable is gone or empty: the WebUI's own value again.
                for gone in ({"ENV_WINS": "on"}, {"ENV_WINS": "on", var: " "}):
                    quiet(self.s(**gone).seed)
                    self.assertEqual(self.s(**gone).effective(key), (webui, "webui"))

    def test_not_stored_while_fixed_and_backups_off(self):
        env = {"ENV_WINS": "on", "BACKUP_KEEP": "0", "WORKERS": "8"}
        quiet(self.s(**env).seed)
        self.assertEqual(json.loads((self.data / "settings.json").read_text())["values"], {})
        cfg = bk.Config({**self.env, **env})
        self.assertFalse(cfg.on)
        self.assertIn("off (BACKUP_KEEP=0)", bk.status_line(cfg))
        self.assertEqual(self.s(**env).show()["fixed"], {"backups_on": "BACKUP_KEEP", "workers": "WORKERS"})
        self.assertEqual(self.s().effective("workers"), ("auto", "default"))

    def test_not_valid_sets_nothing(self):
        quiet(self.s().change, {"set": {"auto_update": False, "backup_keep": 24, "backup_compression": 3}})
        env = {"ENV_WINS": "on", "AUTO_UPDATE": "banana", "BACKUP_KEEP": "many", "BACKUP_COMPRESSION": "9",
               "MODS": "Bad Mod!", "STOP_WAIT": "9999"}
        _, err = quiet(self.s(**env).seed)
        for line in ("AUTO_UPDATE='banana' is not valid, so it sets nothing; using off",
                     "BACKUP_KEEP='many' is not valid", "BACKUP_COMPRESSION='9' is not valid, so it sets nothing; using 3",
                     "MODS='Bad Mod!' is not valid, so it sets nothing; using none",
                     "STOP_WAIT=9999 is outside 5 to 3600; using 3600", "over the WebUI: STOP_WAIT\n"):
            self.assertIn(line, err)
        self.assertEqual({k: self.s(**env).effective(k)[0] for k in ("auto_update", "backup_keep", "backup_compression")},
                         {"auto_update": False, "backup_keep": 24, "backup_compression": 3})
        self.assertIn("DSP_CFG_MODS=", self.s(**env).shell())

    def test_update_notices_with_a_file_that_cannot_be_read(self):
        self.data.joinpath("settings.json").write_text("{")
        for env, want in (({}, False), ({"UPDATE_NOTICES": "on"}, False), ({"ENV_WINS": "on"}, False),
                          ({"ENV_WINS": "on", "UPDATE_NOTICES": "on"}, True), ({"ENV_WINS": "on", "UPDATE_NOTICES": "off"}, False),
                          ({"ENV_WINS": "on", "UPDATE_NOTICES": "maybe"}, False)):
            self.assertIs(quiet(self.s(**env).notices_on)[0], want, env)

    def test_update_notices_with_an_unknown_word_is_off(self):
        for wins, text in (({}, "in the template is not valid; using off"), ({"ENV_WINS": "on"}, "is not valid, so it sets nothing; using off")):
            env = {"UPDATE_NOTICES": "disabled", **wins}
            with self.subTest(env):
                (self.data / "settings.json").unlink(missing_ok=True)
                self.assertIn(f"UPDATE_NOTICES='disabled' {text}", quiet(self.s(**env).seed)[1])
                self.assertNotIn("update_notices", json.loads((self.data / "settings.json").read_text())["values"])
                self.assertIs(self.s(**env).notices_on(), False)
                self.assertIs(self.s(**env).show()["values"]["update_notices"], False)
                self.assertIs(self.s(**{**env, "UPDATE_NOTICES": " "}).notices_on(), True)
                quiet(self.s(**env).change, {"set": {"update_notices": True}})  # the WebUI's value still counts
                self.assertIs(self.s(**env).notices_on(), True)

    def test_upgrade_from_1_0_changes_nothing(self):
        # The nine variables of the 1.0 template, without ENV_WINS: seeded once, then the WebUI's.
        env = {"AUTO_UPDATE": "on", "UPDATE_CHECK_HOURS": "6", "NEBULA_VERSION": "", "MODS": "A-B", "WORKERS": "auto",
               "STEAM_OFFLINE": "1", "BACKUP_KEEP": "12", "BACKUP_EVERY": "60", "BACKUP_COMPRESSION": "2"}
        _, err = quiet(self.s(**env).seed)
        self.assertEqual(err, "")
        quiet(self.s(**env).change, {"set": {"backup_keep": 30}})
        self.assertEqual(self.s(**env).effective("backup_keep"), (30, "webui"))

    def test_keeper_and_worker_take_the_variable(self):
        os.environ.update(ENV_WINS="on", BACKUP_KEEP="5")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("ENV_WINS", "BACKUP_KEEP")])
        quiet(self.s().change, {"set": {"backup_keep": 24}})
        self.assertEqual(bk.Config().keep, 5)
        k = KeeperSteps.keeper(self)
        quiet(self.s().change, {"set": {"backup_every": 7}})  # live, next to a fixed one
        quiet(k.reload_settings)
        self.assertEqual((k.cfg.keep, k.cfg.every), (5, 7))

    def test_multiplayer_fixed_and_back(self):
        self.path.write_text(NEBULA_CFG)
        quiet(self.mp().change, {"set": {"invincible": True, "commands_on": True, "commands_password": "webui-cmd"}})
        env = {"JOIN_PASSWORD": "env-join", "PLAYER_COMMANDS": "off", "COMMANDS_PASSWORD": 'e"n\\v', "AUTO_PAUSE": "off",
               "INVINCIBLE": "off"}
        quiet(self.mp(**env).apply)  # without ENV_WINS: not looked at
        self.assertEqual(self.cfg_now(), {"join_password": "old-join", "commands_on": "true", "invincible": "true",
                                          "commands_password": "webui-cmd", "auto_pause": "true"})
        _, err = quiet(self.s(**env).seed)
        self.assertIn("used only with ENV_WINS=on", err)
        env["ENV_WINS"] = "on"
        said = quiet(self.s(**env).seed)[1]
        self.assertIn("JOIN_PASSWORD, PLAYER_COMMANDS, COMMANDS_PASSWORD, AUTO_PAUSE, INVINCIBLE\n", said)
        for _ in range(2):  # a second start changes nothing, and keeps the WebUI's own values
            said += quiet(self.mp(**env).apply)[1]
            self.assertEqual(self.cfg_now(), {"join_password": "env-join", "commands_on": "false", "invincible": "false",
                                              "commands_password": 'e"n\\v', "auto_pause": "false"})
        own = self.data / ".multiplayer-webui.json"
        self.assertEqual(json.loads(own.read_text())["values"], {"commands_on": True, "auto_pause": True, "invincible": True})
        self.assertEqual(own.stat().st_mode & 0o777, 0o600)
        r = self.mp(**env).show()
        self.assertEqual(r["fixed"], bk.MP_ENV)
        for k, v in (("join_password", ""), ("join_password", "x"), ("invincible", True)):
            with self.assertRaises(bk.Fail) as cm:
                quiet(self.mp(**env).change, {"set": {k: v}})
            self.assertEqual((cm.exception.code, cm.exception.extra), ("fixed", {"field": k}))
        for secret in ("env-join", 'e"n', "old-join", "webui-cmd"):
            self.assertNotIn(secret, said + json.dumps(r) + str(cm.exception))
        # The variables are gone: the WebUI's own switches come back, the last passwords stay (never an open server).
        self.assertEqual(self.mp().show()["values"], {"commands_on": True, "auto_pause": True, "invincible": True})
        quiet(self.mp().apply)
        self.assertEqual(self.cfg_now(), {"join_password": "env-join", "commands_on": "true", "invincible": "true",
                                          "commands_password": 'e"n\\v', "auto_pause": "true"})
        self.assertFalse(own.exists())

    def test_multiplayer_pending_change_is_kept_for_later(self):
        # Saved in the WebUI before the first start; then the variables come. The WebUI's switch waits, off the file.
        quiet(self.mp().change, {"set": {"invincible": True, "auto_pause": False}})
        quiet(self.mp(ENV_WINS="on", INVINCIBLE="off").apply)
        self.assertEqual((self.cfg_now()["invincible"], self.cfg_now()["auto_pause"]), ("false", "false"))
        # A change between the start without the variable and its apply wins over the kept value.
        quiet(self.mp().change, {"set": {"invincible": False}})
        quiet(self.mp().apply)
        self.assertEqual(self.cfg_now()["invincible"], "false")
        self.assertFalse((self.data / ".multiplayer-webui.json").exists())

    def test_apply_cut_short_loses_no_own_value(self):
        self.path.write_text(NEBULA_CFG)
        quiet(self.mp().change, {"set": {"invincible": True}})
        quiet(self.mp().apply)
        mp = self.mp(ENV_WINS="on", INVINCIBLE="off")
        real = bk.os.replace

        def after_cfg(src, dst):
            real(src, dst)
            if Path(dst) == self.path:
                raise OSError(28, "No space left on device")
        with mock.patch.object(bk.os, "replace", after_cfg), self.assertRaises(OSError):
            quiet(mp.apply)
        self.assertEqual(self.cfg_now()["invincible"], "false")
        quiet(mp.apply)
        quiet(self.mp().apply)
        self.assertEqual(self.cfg_now()["invincible"], "true")

    def test_commands_stay_off_without_a_password(self):
        self.path.write_text(NEBULA_CFG)
        env = {"ENV_WINS": "on", "PLAYER_COMMANDS": "on"}
        _, err = quiet(self.mp(**env).apply)
        self.assertIn("PLAYER_COMMANDS is on, but there is no password for them; they stay off", err)
        self.assertEqual(self.cfg_now()["commands_on"], "false")
        r = self.mp(**env).show()
        self.assertEqual((r["values"]["commands_on"], r["commands_need_password"]), (False, True))
        quiet(self.mp(**env).change, {"set": {"invincible": True}})  # another change is not refused for it
        r, _ = quiet(self.mp(**env).change, {"set": {"commands_password": "typed"}})
        self.assertEqual((r["values"]["commands_on"], r["commands_need_password"]), (True, False))
        quiet(self.mp(**env).apply)
        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["commands_password"]), ("true", "typed"))
        with self.assertRaises(bk.Fail) as cm:
            quiet(self.mp(**env).change, {"set": {"commands_password": ""}})
        self.assertIn("PLAYER_COMMANDS", cm.exception.message)
        # On in the WebUI, off by the variable; the password is removed meanwhile: back without the variable, still off.
        quiet(self.mp().apply)
        quiet(self.mp().change, {"set": {"commands_on": True, "commands_password": "typed"}})
        quiet(self.mp().apply)
        off = {"ENV_WINS": "on", "PLAYER_COMMANDS": "off"}
        quiet(self.mp(**off).apply)
        quiet(self.mp(**off).change, {"set": {"commands_password": ""}})
        quiet(self.mp(**off).apply)
        _, err = quiet(self.mp().apply)
        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["commands_password"]), ("false", ""))
        self.assertIn("player commands were turned on, but there is no password for them", err)

    def test_variables_that_go_leave_no_warning(self):
        """On by the variables only: without them the WebUI's own "off" is back, which is no problem to warn about."""
        self.path.write_text(NEBULA_CFG)
        env = {"ENV_WINS": "on", "PLAYER_COMMANDS": "on", "COMMANDS_PASSWORD": "from-env", "AUTO_PAUSE": "off"}
        quiet(self.mp(**env).apply)
        self.assertEqual(self.cfg_now()["commands_on"], "true")
        _, err = quiet(self.mp().apply)
        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["auto_pause"]), ("false", "true"))
        self.assertIn("Multiplayer: applied commands_on off", err)
        self.assertNotIn("WARNING", err)

    def test_commands_on_waits_for_apply_with_a_fixed_password(self):
        self.path.write_text(NEBULA_CFG)
        env = {"ENV_WINS": "on", "COMMANDS_PASSWORD": "from-env"}
        quiet(self.mp(**env).change, {"set": {"commands_on": True}})
        self.assertEqual(self.cfg_now()["commands_on"], "false")  # never on in the file without its password
        quiet(self.mp(**env).apply)
        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["commands_password"]), ("true", "from-env"))

    def test_commands_waiting_for_a_password_that_is_gone(self):
        # Turned on in the WebUI while a variable gives the password, which is gone at the next start: never on without.
        f = Path(self.tmp.name) / "cmd.txt"
        for env in ({"COMMANDS_PASSWORD": "x"}, {"COMMANDS_PASSWORD_FILE": str(f)}):
            for cfg in (None, NEBULA_CFG):
                for later in ({}, {"ENV_WINS": "on"}, {"ENV_WINS": "on", "COMMANDS_PASSWORD_FILE": str(f)}):
                    with self.subTest(env=env, cfg=bool(cfg), later=later):
                        f.write_text("x")
                        self.path.unlink(missing_ok=True)
                        if cfg:
                            self.path.write_text(cfg)
                        quiet(self.mp(ENV_WINS="on", **env).change, {"set": {"commands_on": True}})
                        f.unlink()
                        self.assertFalse(self.mp(**later).show()["values"]["commands_on"])
                        quiet(self.mp(**later).change, {"set": {"invincible": True}})  # not refused, and not on by it
                        if cfg:
                            self.assertEqual(self.cfg_now()["commands_on"], "false")
                        _, err = quiet(self.mp(**later).apply)
                        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["commands_password"]), ("false", ""))
                        self.assertIn("player commands were turned on, but there is no password for them", err)
        # A file edited by hand that nothing here touches stays as it is.
        self.path.write_text(NEBULA_CFG.replace("RemoteAccessEnabled = false", "RemoteAccessEnabled = true"))
        quiet(self.mp(ENV_WINS="on", AUTO_PAUSE="off").apply)
        self.assertEqual((self.cfg_now()["commands_on"], self.cfg_now()["auto_pause"]), ("true", "false"))

    def apply_cli(self, **env):
        """(exit code, log) of `dsp-backup multiplayer apply`, as server.sh runs it."""
        return quiet(bk.multiplayer_main, bk.Config({**self.env, **env}), ["apply"], "multiplayer")

    def test_no_start_without_the_join_password(self):
        f = Path(self.tmp.name) / "join.txt"
        f.write_text("good-one\n")
        (Path(self.tmp.name) / "dir").mkdir()
        for bad in ({"JOIN_PASSWORD_FILE": str(f) + "-not"}, {"JOIN_PASSWORD_FILE": str(f.parent / "dir")},
                    {"JOIN_PASSWORD": "a" * 65}, {"JOIN_PASSWORD": " pw "}, {"JOIN_PASSWORD": "a\nb"},
                    {"JOIN_PASSWORD": " pw ", "JOIN_PASSWORD_FILE": "nofile"}):
            with self.subTest(bad):
                self.path.unlink(missing_ok=True)
                quiet(self.mp().change, {"set": {"invincible": True}})
                rc, err = self.apply_cli(ENV_WINS="on", **bad)
                self.assertEqual(rc, 3)
                self.assertIn("ERROR: there is no join password", err)
                self.assertFalse(self.path.exists())
                self.assertEqual(self.mp().pending(), {"invincible": True})  # kept for the next start
                self.assertEqual(self.apply_cli(**bad)[0], 0)  # without ENV_WINS nothing asks for one
                # Another join password is there: it stays in use.
                self.path.write_text(NEBULA_CFG)
                self.assertEqual(self.apply_cli(ENV_WINS="on", **bad)[0], 0)
                self.assertEqual(self.cfg_now()["join_password"], "old-join")
        # The plain one cannot be used, the file can.
        self.path.unlink()
        env = {"ENV_WINS": "on", "JOIN_PASSWORD": " pw ", "JOIN_PASSWORD_FILE": str(f)}
        self.assertIn("both set; using JOIN_PASSWORD_FILE", quiet(self.s(**env).seed)[1])
        self.assertEqual(self.apply_cli(**env)[0], 0)
        self.assertEqual(self.cfg_now()["join_password"], "good-one")
        # Set but empty (an unset ${VAR} in Compose) asks for nothing: a warning, only while there is none.
        self.path.unlink()
        for name in ("JOIN_PASSWORD", "JOIN_PASSWORD_FILE"):
            rc, err = self.apply_cli(ENV_WINS="on", **{name: ""})
            self.assertEqual(rc, 0)
            self.assertIn(f"WARNING: {name} is empty and no other join password is set", err)
        self.assertEqual(self.apply_cli(ENV_WINS="on"), (0, ""))
        self.path.write_text(NEBULA_CFG)
        self.assertEqual(self.apply_cli(ENV_WINS="on", JOIN_PASSWORD=""), (0, ""))

    def test_no_start_when_the_join_password_cannot_be_written(self):
        full = OSError(28, "No space left on device")
        for err in (full, KeyError("x")):
            for cfg, env, want in ((None, {"JOIN_PASSWORD": "new"}, 3), (NEBULA_CFG, {"JOIN_PASSWORD": "new"}, 3),
                                   (NEBULA_CFG, {"JOIN_PASSWORD": "old-join"}, None), (None, {}, None)):
                with self.subTest(err=err, cfg=bool(cfg), env=env):
                    self.path.unlink(missing_ok=True)
                    if cfg:
                        self.path.write_text(cfg)
                    with mock.patch.object(bk.Multiplayer, "write_cfg", side_effect=err):
                        run = lambda: self.apply_cli(ENV_WINS="on", INVINCIBLE="on", **env)
                        if want is None and err is not full:
                            self.assertRaises(KeyError, run)
                        else:
                            rc, said = run()
                            self.assertEqual(rc, want or 2)
                            self.assertNotIn("new", said)

    def test_a_password_in_the_wrong_variable_is_not_logged(self):
        self.path.write_text(NEBULA_CFG)
        for name in ("JOIN_PASSWORD_FILE", "COMMANDS_PASSWORD_FILE", "PLAYER_COMMANDS", "AUTO_PAUSE", "INVINCIBLE"):
            env = {"ENV_WINS": "on", name: "hunter2-secret"}
            err = quiet(self.s(**env).seed)[1] + self.apply_cli(**env)[1]
            self.assertIn(name, err)
            self.assertNotIn("hunter2", err)
            if name.endswith("_FILE"):
                self.assertIn("must be the full path of a file", err)
                self.assertIn("hunter2-secret", bk.mp_secrets(env))
        self.assertIn("/no/such cannot be read", quiet(self.s(ENV_WINS="on", JOIN_PASSWORD_FILE="/no/such").seed)[1])

    def test_overruled_values_are_named(self):
        quiet(self.s().change, {"set": {"backup_keep": 60, "workers": "game", "stop_wait": 60}})

        def said(**env):
            return quiet(self.s(ENV_WINS="on", **env).seed)[1]
        err = said(BACKUP_KEEP="12", WORKERS="8", STOP_WAIT="60")
        self.assertIn("WARNING: BACKUP_KEEP=12 is used instead of the WebUI's 60; the next backup deletes the older", err)
        self.assertIn("Settings: WORKERS=8 is used instead of the WebUI's game\n", err)
        self.assertNotIn("STOP_WAIT=", err)
        err = said(BACKUP_KEEP="90")
        self.assertIn("Settings: BACKUP_KEEP=90 is used instead of the WebUI's 60\n", err)
        self.assertNotIn("WARNING", err)
        for raw in ("0", "-5"):
            self.assertIn(f"WARNING: BACKUP_KEEP={raw} turns backups off, over the WebUI", said(BACKUP_KEEP=raw))
        quiet(self.s().change, {"set": {"backups_on": False}})
        self.assertNotIn("WARNING", said(BACKUP_KEEP="0"))
        self.assertIn("BACKUP_KEEP=90 turns backups on; they are off in the WebUI", said(BACKUP_KEEP="90"))
        (self.data / "settings.json").unlink()  # a new server: nothing to compare with
        self.assertNotIn("instead of", said(BACKUP_KEEP="5"))
        self.assertNotIn("WARNING", said(BACKUP_KEEP="0"))

    def test_values_left_from_an_earlier_start_are_named(self):
        # Seeded without ENV_WINS, then the variables are gone: still used (safe for backups and mods), and said.
        quiet(self.s(MODS="A-B", EXTRA_ARGS="-x", BACKUP_KEEP="60", WORKERS="auto").seed)
        _, err = quiet(self.s(ENV_WINS="on").seed)
        for key, var, text in (("mods", "MODS", "A-B"), ("extra_args", "EXTRA_ARGS", "-x"), ("backup_keep", "BACKUP_KEEP", "60")):
            self.assertIn(f"{var} is not set, so its value from an earlier start is still used: {text}. "
                          f"`dsp-backup settings reset {key}`", err)
        self.assertNotIn("WORKERS", err)
        self.assertEqual(self.s(ENV_WINS="on").effective("backup_keep"), (60, "template"))
        quiet(self.s(ENV_WINS="on").change, {"reset": ["mods"]})
        self.assertNotIn("MODS", quiet(self.s(ENV_WINS="on").seed)[1])
        self.assertEqual(self.s(ENV_WINS="on").effective("mods"), ([], "default"))
        quiet(self.s().change, {"set": {"mods": ["X-Y"]}})  # the WebUI's own values are no surprise
        self.assertNotIn("MODS", quiet(self.s(ENV_WINS="on").seed)[1])

    def test_password_files(self):
        f = Path(self.tmp.name) / "join.txt"
        self.path.write_text("[Nebula - Settings]\nServerPassword = \n")
        for raw in (b"s3cret pw\n", b"s3cret pw", b"\xef\xbb\xbfs3cret pw\r\n"):
            f.write_bytes(raw)
            self.assertEqual(bk.mp_fixed({"ENV_WINS": "on", "JOIN_PASSWORD_FILE": str(f)}),
                             ({"join_password": "s3cret pw"}, {"join_password": "JOIN_PASSWORD_FILE"}, []))
        env = {"ENV_WINS": "on", "JOIN_PASSWORD_FILE": str(f), "JOIN_PASSWORD": "plain"}
        self.assertEqual(bk.mp_fixed(env)[0], {"join_password": "plain"})
        # Not usable: named, never shown, nothing set, and no start (the exit code: test_no_start_without_the_join_password).
        bad = [("missing", None), ("empty", b"\n"), ("long", b"q7" * 40), ("binary", b"\xff\xfe\x00q7q7"), ("spaces", b" q7q7 ")]
        for name, raw in bad:
            with self.subTest(name):
                p = Path(self.tmp.name) / name
                if raw is not None:
                    p.write_bytes(raw)
                env = {"ENV_WINS": "on", "JOIN_PASSWORD_FILE": str(p)}
                self.assertEqual(bk.mp_fixed(env)[0], {})
                err = quiet(self.s(**env).seed)[1] + self.apply_cli(**env)[1]
                self.assertIn("JOIN_PASSWORD_FILE", err)
                self.assertIn("anyone who can reach the game port could join", err)
                self.assertNotIn("q7q7", err)
        self.assertEqual(self.cfg_now()["join_password"], "")
        _, _, problems = bk.mp_fixed({"ENV_WINS": "on", "JOIN_PASSWORD": "q7" * 40, "AUTO_PAUSE": "perhaps"})
        self.assertEqual(len(problems), 2)
        self.assertNotIn("q7q7", str(problems))


class ServerSettings(Base):
    """The server settings that moved from the template to the WebUI (Settings > Game, Updates, Advanced): each is
    seeded once from its variable, the WebUI's value wins, "Use template value" takes the variable again, the
    scripts read the stored value, and the WebUI's values are checked as the scripts checked them."""

    def setUp(self):
        super().setUp()
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()

    s, stored = SettingsStore.s, SettingsStore.stored

    # key: (variable, its text, the value it seeds, a value set in the WebUI)
    CASES = {
        "auto_update": ("AUTO_UPDATE", "off", False, True),
        "update_check_hours": ("UPDATE_CHECK_HOURS", "12", 12, 0.5),
        "nebula_version": ("NEBULA_VERSION", "0.9.20", "0.9.20", ""),
        "workers": ("WORKERS", "4", "4", "game"),
        "steam_offline": ("STEAM_OFFLINE", "0", False, True),
        "stop_wait": ("STOP_WAIT", "120", 120, 60),
        "world_load_timeout_min": ("WORLD_LOAD_TIMEOUT_MIN", "45", 45, 0),
        "trash_days": ("TRASH_DAYS", "3", 3, 30),
        "steam_wait": ("STEAM_WAIT", "300", 300, 200),
        "steam_close_windows": ("STEAM_CLOSE_WINDOWS", "on", True, False),
        "extra_args": ("EXTRA_ARGS", " -a   -b ", "-a -b", ""),
        "backup_activity": ("BACKUP_ACTIVITY", "off", False, True),
        "update_notices": ("UPDATE_NOTICES", "off", False, True),
        "backup_threads": ("BACKUP_THREADS", "6", "6", "auto"),
    }

    def shell(self, *args, **env):
        p = subprocess.run([sys.executable, "-I", PATH, "settings", "shell", *args], capture_output=True, text=True,
                           env=dict(os.environ, **env))
        self.assertEqual(p.returncode, 0, p.stderr)
        return dict(line.split("=", 1) for line in p.stdout.splitlines())

    def test_every_key_is_in_the_tables(self):
        self.assertEqual(set(self.CASES) | {"backups_on", "backup_keep", "backup_every", "backup_compression", "mods",
                                            "join_port"}, set(bk.SETTINGS_DEFAULTS))
        # Every setting has a variable that seeds it, except the WebUI-only ones.
        self.assertEqual(set(bk.SETTINGS_ENV) | {"join_port"}, set(bk.SETTINGS_DEFAULTS))
        for key, (var, *_rest) in self.CASES.items():
            self.assertEqual(bk.SETTINGS_ENV[key], var)

    def test_seed_once_webui_wins_and_reset(self):
        for key, (var, raw, seeded, webui) in self.CASES.items():
            with self.subTest(key=key):
                (self.data / "settings.json").unlink(missing_ok=True)
                os.environ[var] = raw
                try:
                    quiet(self.s().seed)
                    d = self.stored()
                    self.assertEqual((d["values"][key], d["origin"][key]["from"]), (seeded, "template"))
                    # The WebUI changes it: its value wins, also when the variable stays; the next start says so.
                    r, _ = quiet(self.s().change, {"set": {key: webui}})
                    self.assertEqual((r["values"][key], r["origin"][key]["from"]), (webui, "webui"))
                    self.assertTrue(r["env"][key]["differs"])
                    _, err = quiet(self.s().seed)
                    self.assertIn(f"Settings: {var}={raw.strip()} in the template is ignored", err)
                    self.assertEqual(self.s().effective(key)[0], webui)
                    # Use template value: the variable's value again, at once.
                    r, _ = quiet(self.s().change, {"reset": [key]})
                    self.assertEqual((r["values"][key], r["origin"][key]["from"]), (seeded, "template"))
                finally:
                    del os.environ[var]

    def test_defaults_without_a_variable(self):
        quiet(self.s().seed)
        self.assertEqual(self.stored()["values"], {"backups_on": True, "backup_compression": 2, "backup_keep": 12})
        show = self.s().show(mods_dir=str(Path(self.tmp.name) / "nomods"))
        for key in self.CASES:
            self.assertEqual((show["values"][key], show["origin"][key]["from"]), (bk.SETTINGS_DEFAULTS[key], "default"))
        self.assertEqual(show["restart_keys"], ["nebula_version", "workers", "steam_offline", "steam_close_windows", "extra_args"])
        self.assertEqual((show["pending_restart"], show["restart"]), ([], None))

    def test_webui_values_are_checked(self):
        bad = {"auto_update": ["on", 1, None], "steam_offline": ["1", 0], "steam_close_windows": ["on", 1, None],
               "update_check_hours": [-1, 721, "6", True, float("nan")],
               "stop_wait": [4, 3601, 1.5, None],
               "world_load_timeout_min": [-1, 1441, 0.5], "trash_days": [-1, 100001, "14"],
               "steam_wait": [9, 3601], "workers": ["1000", "-1", "lots", 2.5, True, None, "", "cpus:", "cpus:,", "cpus", "cpus:3-0", "cpus:0-3,a",
                                                   "cpus:0-10000", "cpus:0-99999999999999", "cpus:-1", "cpus 0-3", "cpus:0 1", "0-3", ["cpus:0"]],
               "nebula_version": ["0.9", "v0.9.27", "0.9.27-beta", 927, None],
               "backup_threads": ["0", 65, "-1", "game", 2.5, True, None, ""],
               "extra_args": ["a\nb", "x" * 1001, 5, None]}
        for key, values in bad.items():
            for v in values:
                with self.subTest(key=key, value=v), self.assertRaises(bk.Fail) as f:
                    self.s().change({"set": {key: v}})
                self.assertEqual((f.exception.code, f.exception.extra.get("key")), ("bad-request", key))
        self.assertFalse((self.data / "settings.json").exists())
        good = {"update_check_hours": (0.25, 0.25), "nebula_version": ("latest", ""),
                "workers": (12, "12"), "backup_threads": (64, "64"), "extra_args": ("  -x   y ", "-x y"), "stop_wait": (90.0, 90)}
        for key, (sent, want) in good.items():
            r, _ = quiet(self.s().change, {"set": {key: sent}})
            self.assertEqual(r["values"][key], want, key)
        # The chosen CPU cores are kept in one form, whatever way they were written.
        for sent, want in (("cpus:0-3,16-19", "cpus:0-3,16-19"), (" CPUS: 19,16-18 ,0-3,2 ", "cpus:0-3,16-19"),
                           ("cpus:0,1,2,3", "cpus:0-3"), ("cpus:7", "cpus:7"), ("cpus:0-9999", "cpus:0-9999")):
            r, _ = quiet(self.s().change, {"set": {"workers": sent}})
            self.assertEqual((r["values"]["workers"], self.stored()["values"]["workers"]), (want, want), sent)
        # Ticks per second is gone (Nebula's -ups never holds on a dedicated server): not a setting anymore.
        self.assertEqual(bk.setting_check("ups", 90), (False, "not a setting"))
        for payload in ({"set": {"ups": 90}}, {"set": {"ups": None}}, {"reset": ["ups"]}):
            with self.subTest(payload=payload), self.assertRaises(bk.Fail) as f:
                self.s().change(payload)
            self.assertEqual(f.exception.code, "bad-request")

    def test_cpus_in_the_answer(self):
        cg = Path(self.tmp.name) / "cg"
        cg.mkdir()
        (cg / "cpuset.cpus.effective").write_text("0-15\n")
        (Path(self.tmp.name) / "online").write_text("0-31\n")
        sysfs = Path(self.tmp.name) / "cpu"
        for n in range(8, 16):
            (sysfs / f"cpu{n}" / "topology").mkdir(parents=True)
            (sysfs / f"cpu{n}" / "topology" / "thread_siblings_list").write_text(f"{n},{n + 16}\n" if n > 9 else "8-9\n")
        os.environ.update(DSP_CGROUP_ROOT=str(cg), DSP_CPU_ONLINE=str(Path(self.tmp.name) / "online"), DSP_CPU_SYS=str(sysfs))
        self.assertEqual(self.s().show()["cpus"], {"allowed": 16, "host": 32, "quota": False, "workers_auto": 15, "backup_threads_auto": 4,
                                                   "cores": [[n] for n in range(8)] + [[8, 9]] + [[n] for n in range(10, 16)], "isolated": []})
        # Those the host keeps isolated: not to choose from, and named; Auto stays as it was.
        (sysfs / "isolated").write_text("9-14\n")
        self.assertEqual(self.s().show()["cpus"], {"allowed": 16, "host": 32, "quota": False, "workers_auto": 15, "backup_threads_auto": 4,
                                                   "cores": [[n] for n in range(9)] + [[15]], "isolated": [9, 10, 11, 12, 13, 14]})
        (sysfs / "isolated").write_text("\n")
        # A CPU quota changes the numbers, not which cores there are to choose from.
        (cg / "cpu.max").write_text("400000 100000\n")
        cpus = self.s().show()["cpus"]
        self.assertEqual((cpus["allowed"], cpus["workers_auto"], sum(map(len, cpus["cores"]))), (4, 3, 16))
        self.assertNotIn("backup_threads", self.s().show()["ranges"])

    def test_join_port_is_webui_only(self):
        """The port players join on (the container cannot see Docker's mapping): WebUI only, 1 to 65535, default
        8469; no variable seeds it, and it is not passed to server.sh."""
        os.environ["JOIN_PORT"] = "9000"
        try:
            quiet(self.s().seed)
            self.assertNotIn("join_port", self.stored()["values"])
            show = self.s().show(mods_dir=str(Path(self.tmp.name) / "nomods"))
            self.assertEqual((show["values"]["join_port"], show["origin"]["join_port"]["from"]), (8469, "default"))
            self.assertEqual(show["env"]["join_port"], {"var": "", "raw": "", "valid": False, "value": None,
                                                        "differs": False})
            self.assertEqual(show["ranges"]["join_port"], [1, 65535])
        finally:
            del os.environ["JOIN_PORT"]
        for v in (0, 65536, "8460", 84.5, True, None):
            with self.subTest(value=v), self.assertRaises(bk.Fail) as f:
                self.s().change({"set": {"join_port": v}})
            self.assertEqual(f.exception.extra.get("key"), "join_port")
        r, err = quiet(self.s().change, {"set": {"join_port": 8460}})
        self.assertEqual((r["values"]["join_port"], r["origin"]["join_port"]["from"]), (8460, "webui"))
        self.assertIn("join_port = 8460", err)
        quiet(self.s().seed)  # a later start keeps it
        self.assertEqual(self.s().effective("join_port")[0], 8460)
        self.assertNotIn("DSP_CFG_JOIN_PORT", self.shell())
        r, _ = quiet(self.s().change, {"reset": ["join_port"]})
        self.assertEqual((r["values"]["join_port"], r["origin"]["join_port"]["from"]), (8469, "default"))

    def test_variable_values_as_the_scripts_took_them(self):
        f = bk.setting_from_env
        self.assertEqual([f("auto_update", v) for v in ("on", "OFF", "0", "false", "no", "yes", "x")],
                         [(True, True), (True, False), (True, False), (True, False), (True, False), (True, True),
                          (True, True)])
        self.assertEqual([f("steam_offline", v) for v in ("1", "0", "off", "on", "2")],
                         [(True, True), (True, False), (True, False), (True, True), (False, None)])
        self.assertEqual(f("nebula_version", "Latest"), (True, ""))
        self.assertEqual(f("nebula_version", "0.9.x"), (False, None))
        self.assertEqual(f("workers", "AUTO"), (True, "auto"))
        self.assertEqual(f("workers", "07"), (True, "7"))
        self.assertEqual([f("workers", v) for v in ("cpus:0-3,16-19", " Cpus:3, 0-2\n", "cpus:4,4", "cpus:0-9999")],
                         [(True, "cpus:0-3,16-19"), (True, "cpus:0-3"), (True, "cpus:4"), (True, "cpus:0-9999")])
        for v in ("cpus:", "cpus:3-0", "cpus:0-3,x", "cpus:0-10000", "cpus:0 1", "0-3"):
            self.assertEqual(f("workers", v), (False, None), v)
        self.assertEqual(f("trash_days", "-4"), (True, 0))  # moved into range, as env_int did
        self.assertEqual(f("stop_wait", "100000"), (True, 3600))
        self.assertEqual(f("update_check_hours", "0.5"), (True, 0.5))
        self.assertEqual(f("world_load_timeout_min", "2.4"), (True, 2))
        os.environ.update(UPS="fast", STOP_WAIT="later")
        lines, err = quiet(self.s().seed)
        self.assertNotIn("UPS", err)  # not a setting: server.sh says it is ignored, the seed does not look at it
        self.assertIn("STOP_WAIT='later' in the template is not valid; using 90", err)
        self.assertNotIn("ups", self.stored()["values"])

    def test_variable_numbers_moved_into_range_say_so(self):
        f = bk.setting_from_env
        # A value above 0 never becomes 0 (0 turns the time-out off); 0 stays 0.
        self.assertEqual([f("world_load_timeout_min", v) for v in ("0.4", "0.5", "0", "1.5")],
                         [(True, 1), (True, 1), (True, 0), (True, 2)])
        self.assertEqual(f("trash_days", "0.2"), (True, 1))
        # EXTRA_ARGS: tabs and line breaks split arguments, as the scripts split them before.
        self.assertEqual(f("extra_args", "-a\t-b\n -c"), (True, "-a -b -c"))
        self.assertEqual(f("extra_args", "-a\x01"), (False, None))
        n = bk.setting_env_note
        self.assertEqual(n("stop_wait", "2"), "Settings: STOP_WAIT=2 is outside 5 to 3600; using 5")
        self.assertEqual(n("steam_wait", "99999"), "Settings: STEAM_WAIT=99999 is outside 10 to 3600; using 3600")
        self.assertEqual(n("world_load_timeout_min", "0.4"),
                         "Settings: WORLD_LOAD_TIMEOUT_MIN=0.4 is not a whole number; using 1")
        self.assertEqual([n("stop_wait", "90"), n("update_check_hours", "0.5"), n("auto_update", "on"),
                          n("extra_args", "-a"), n("stop_wait", "")], [""] * 5)
        os.environ.update(UPS="0", STOP_WAIT="2", WORLD_LOAD_TIMEOUT_MIN="0.5", BACKUP_KEEP="5000")
        _, err = quiet(self.s().seed)
        self.assertNotIn("UPS", err)
        self.assertIn("STOP_WAIT=2 is outside 5 to 3600; using 5", err)
        self.assertIn("WORLD_LOAD_TIMEOUT_MIN=0.5 is not a whole number; using 1", err)
        self.assertIn("BACKUP_KEEP=5000 is outside 1 to 1000; using 1000", err)
        v = self.stored()["values"]
        self.assertEqual((v.get("ups", "none"), v["stop_wait"], v["world_load_timeout_min"]), ("none", 5, 1))
        # Said once, at the seed: a later start (the value is stored) does not repeat it.
        _, err = quiet(self.s().seed)
        self.assertNotIn("is outside", err)
        self.assertNotIn("DSP_CFG_UPS", self.shell())

    def test_shell_for_server_sh_and_the_restart_marks(self):
        os.environ.update(UPS="40", WORKERS="", MODS="A-B", STEAM_OFFLINE="1")
        quiet(self.s().seed)
        sh = self.shell("--started")
        self.assertEqual(sh, {"DSP_CFG_AUTO_UPDATE": "on", "DSP_CFG_NEBULA_VERSION": "", "DSP_CFG_WORKERS": "",
                              "DSP_CFG_STEAM_OFFLINE": "1", "DSP_CFG_STOP_WAIT": "90", "DSP_CFG_STEAM_WAIT": "180", "DSP_CFG_STEAM_CLOSE_WINDOWS": "off",
                              "DSP_CFG_EXTRA_ARGS": "", "DSP_CFG_MODS": "A-B"})
        started = json.loads((self.data / ".settings-started.json").read_text())["values"]
        self.assertEqual(started, {"nebula_version": "", "workers": "auto", "steam_offline": True,
                                   "steam_close_windows": False, "extra_args": ""})
        mods = str(Path(self.tmp.name) / "nomods")
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], [])
        # Changed in the WebUI: the ones read only at a start wait for a restart; the others do not.
        quiet(self.s().change, {"set": {"nebula_version": "0.9.27", "auto_update": False, "stop_wait": 30,
                                        "workers": "6"}})
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["nebula_version", "workers"])
        sh = self.shell()  # without --started: the marks stay
        self.assertEqual((sh["DSP_CFG_NEBULA_VERSION"], sh["DSP_CFG_AUTO_UPDATE"], sh["DSP_CFG_STOP_WAIT"],
                          sh["DSP_CFG_WORKERS"]), ("0.9.27", "off", "30", "6"))
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["nebula_version", "workers"])
        # Changed back: nothing waits. A restart (server.sh runs shell --started again) clears it too.
        quiet(self.s().change, {"set": {"nebula_version": ""}})
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["workers"])
        self.shell("--started")
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], [])
        # A restart asked for in the WebUI shows in the settings too.
        (self.data / ".restart-request.json").write_text('{"when": "idle", "by": "web", "created": 1}')
        self.assertEqual(self.s().show(mods_dir=mods)["restart"]["when"], "idle")
        # The values the scripts get: one line each, text without line breaks; get answers the same way.
        quiet(self.s().change, {"set": {"extra_args": "-x  1", "steam_offline": False}})
        sh = self.shell()
        self.assertEqual((sh["DSP_CFG_EXTRA_ARGS"], sh["DSP_CFG_STEAM_OFFLINE"]), ("-x 1", "0"))
        for key, want in (("stop_wait", "30"), ("steam_offline", "0"), ("auto_update", "off"), ("workers", "6")):
            p = subprocess.run([sys.executable, "-I", PATH, "settings", "get", key], capture_output=True, text=True,
                               env=dict(os.environ))
            self.assertEqual(p.stdout, want + "\n", key)

    def test_chosen_cores_from_the_page_to_server_sh(self):
        mods = str(Path(self.tmp.name) / "nomods")
        self.shell("--started")
        r, err = quiet(self.s().change, {"set": {"workers": "cpus:16-17,0-1"}})
        self.assertEqual((r["values"]["workers"], r["origin"]["workers"]["from"]), ("cpus:0-1,16-17", "webui"))
        self.assertIn("workers = cpus:0-1,16-17", err)
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["workers"])
        self.assertEqual(self.shell("--started")["DSP_CFG_WORKERS"], "cpus:0-1,16-17")
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], [])
        # The same cores written another way (by hand, in the file): no change that waits for a restart.
        d = self.stored()
        d["values"]["workers"] = "CPUS:17,16,1,0"
        (self.data / "settings.json").write_text(json.dumps(d))
        show = self.s().show(mods_dir=mods)
        self.assertEqual((show["values"]["workers"], show["pending_restart"]), ("cpus:0-1,16-17", []))
        self.assertEqual(self.shell()["DSP_CFG_WORKERS"], "cpus:0-1,16-17")
        quiet(self.s().change, {"set": {"workers": "cpus:0-2"}})
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["workers"])
        # Back to Auto; and the template's variable can name cores as well.
        quiet(self.s().change, {"set": {"workers": "auto"}})
        self.assertEqual(self.s().show(mods_dir=mods)["pending_restart"], ["workers"])
        quiet(self.s().change, {"reset": ["workers"]})
        self.assertEqual(self.shell(WORKERS="cpus:3,2")["DSP_CFG_WORKERS"], "cpus:2-3")
        # A list that is damaged in the file is as if it was not there.
        d["values"]["workers"] = "cpus:0-"
        (self.data / "settings.json").write_text(json.dumps(d))
        self.assertEqual(self.s().effective("workers"), ("auto", "default"))
        self.assertEqual(self.shell()["DSP_CFG_WORKERS"], "")

    def test_shell_passes_an_unreadable_mods_on_and_works_with_a_broken_file(self):
        sh = self.shell(MODS="Bad Mod!")
        self.assertEqual(sh["DSP_CFG_MODS"], "Bad Mod!")
        (self.data / "settings.json").write_text("{not json")
        sh = self.shell(WORKERS="5", MODS="")
        self.assertEqual(sh["DSP_CFG_WORKERS"], "5")  # the template's values and the defaults, as for the backups
        self.assertEqual((self.data / "settings.json").read_text(), "{not json")

    def test_an_old_stored_ups_does_no_harm(self):
        # A settings.json and a started file from a 1.1 test build that still had ticks per second.
        (self.data / "settings.json").write_text(json.dumps({
            "version": 1, "values": {"ups": 90, "workers": "6"},
            "origin": {"ups": {"from": "webui", "at": 1}, "workers": {"from": "webui", "at": 1}}}))
        (self.data / ".settings-started.json").write_text(json.dumps({"values": {"ups": 40, "workers": "6"}, "at": 1}))
        mods = str(Path(self.tmp.name) / "nomods")
        show = self.s().show(mods_dir=mods)
        self.assertNotIn("ups", show["values"])
        self.assertNotIn("ups", show["env"])
        self.assertEqual((show["values"]["workers"], show["pending_restart"]), ("6", []))
        sh = self.shell("--started", UPS="40")
        self.assertNotIn("DSP_CFG_UPS", sh)
        self.assertEqual(sh["DSP_CFG_WORKERS"], "6")
        self.assertNotIn("ups", json.loads((self.data / ".settings-started.json").read_text())["values"])
        # Other changes keep working; the next seed drops it from the file, without a word about UPS.
        quiet(self.s().change, {"set": {"stop_wait": 60}})
        os.environ["UPS"] = "40"
        try:
            _, err = quiet(self.s().seed)
        finally:
            del os.environ["UPS"]
        self.assertNotIn("UPS", err)
        d = self.stored()
        self.assertEqual(("ups" in d["values"], "ups" in d["origin"], d["values"]["workers"], d["values"]["stop_wait"]),
                         (False, False, "6", 60))
        p = subprocess.run([sys.executable, "-I", PATH, "settings", "show"], capture_output=True, text=True,
                           env=dict(os.environ))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("ups", [line.split()[0] for line in p.stdout.splitlines()])

    def test_trash_days_from_the_settings(self):
        os.environ["TRASH_DAYS"] = "5"
        self.assertEqual(bk.Config().trash_days, 5)
        quiet(self.s().change, {"set": {"trash_days": 9}})
        self.assertEqual(bk.Config().trash_days, 9)
        quiet(self.s().change, {"reset": ["trash_days"]})
        self.assertEqual(bk.Config().trash_days, 5)

    def test_keeper_reads_and_reloads_updates_and_load_timeout(self):
        k = KeeperSteps.keeper(self, AUTO_UPDATE="on", UPDATE_CHECK_HOURS="6", WORLD_LOAD_TIMEOUT_MIN="30")
        self.assertEqual((k.updates, k.check_s, k.load_timeout), (True, 6 * 3600, 1800))
        self.assertEqual(k.next_check, self.now[0] + 3600)
        quiet(self.s().change, {"set": {"update_check_hours": 0.5, "world_load_timeout_min": 10}})
        changed, err = quiet(k.reload_settings)
        self.assertTrue(changed)
        self.assertEqual((k.check_s, k.load_timeout, k.next_check), (1800, 600, self.now[0] + 1800))
        self.assertIn("Updates: settings changed: checking every 0.5 h", err)
        quiet(self.s().change, {"set": {"auto_update": False}})
        _, err = quiet(k.reload_settings)
        self.assertFalse(k.updates)
        self.assertIn("Updates: settings changed: off", err)
        self.assertFalse(quiet(k.step_update)[0])
        quiet(self.s().change, {"set": {"auto_update": True, "update_check_hours": 0}})
        quiet(k.reload_settings)
        self.assertEqual((k.updates, k.next_check), (True, None))
        # A stored value wins over the keeper's environment; DSP_UPDATES_OFF (a mode without updates) over both.
        quiet(self.s().change, {"set": {"auto_update": False}})
        self.assertFalse(KeeperSteps.keeper(self, AUTO_UPDATE="on").updates)
        quiet(self.s().change, {"set": {"auto_update": True}})
        self.assertFalse(KeeperSteps.keeper(self, DSP_UPDATES_OFF="1").updates)
        self.assertEqual(KeeperSteps.keeper(self, WORLD_LOAD_TIMEOUT_MIN="99").load_timeout, 600)


class BackUpNow(Base):
    def test_json_and_lock(self):
        self.save("mysave")
        data = Path(self.tmp.name) / "data"

        def now():
            p = subprocess.run([sys.executable, "-I", PATH, "now", "manual", "--json"], capture_output=True, text=True,
                               env=dict(os.environ, BACKUP_COMPRESSION="0"))
            return p.returncode, json.loads(p.stdout)
        rc, out = now()
        self.assertEqual((rc, out["ok"], out["skipped"]), (0, True, ""))
        self.assertTrue(out["backup"].endswith("_manual_mysave"))
        self.assertIn(out["backup"], [b["name"] for b in bk.Worlds(bk.Config()).backups()["backups"]])
        # While another backup is written (the lock is held): busy, exit 5.
        import fcntl
        fd = os.open(data / ".backup.lock", os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            rc, out = now()
            self.assertEqual((rc, out["ok"], out["error"]), (5, False, "busy"))
            # The keeper's worker skips its backup then.
            job = Path(self.tmp.name) / "job.json"
            job.write_text(json.dumps({"reason": "hourly", "stem": "mysave"}))
            r, err = quiet(bk.worker, bk.Config(), str(job))
            self.assertEqual(r, 0)
            self.assertIn("another backup is being written", err)
        finally:
            os.close(fd)
        os.environ["BACKUP_KEEP"] = "0"
        rc, out = now()
        self.assertEqual((rc, out), (0, {"ok": True, "backup": None, "skipped": "backups are off"}))


class Players(unittest.TestCase):
    def test_proc_net_tcp(self):
        with tempfile.TemporaryDirectory() as d:
            head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            Path(d, "tcp").write_text(head
                                      + "   0: 00000000:2116 00000000:0000 0A 00000000:00000000 00:00000000 00000000\n"
                                      + "   1: 0100007F:2116 0100007F:C350 01 00000000:00000000 00:00000000 00000000\n"
                                      + "   2: 0100007F:C350 0100007F:2116 01 00000000:00000000 00:00000000 00000000\n"
                                      + "   3: 0100007F:2116 0100007F:C351 06 00000000:00000000 00:00000000 00000000\n")
            Path(d, "tcp6").write_text(head + "   0: 00000000000000000000000000000000:2116 "
                                       "0000000000000000FFFF00000A000002:D000 01 00000000:00000000 00:00000000 0\n")
            self.assertEqual(bk.players(8470, proc_net=d), 2)  # established on the server's port only
            self.assertEqual(bk.players(8471, proc_net=d), 0)


class WorldExtras(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)

    def test_dismiss_retry_save_override(self):
        w = self.w()
        self.assertEqual(w.dismiss(), {"dismissed": False})
        w.set_state(switch_failed={"world": "x", "back_to": "main", "error": "x did not load", "at": 1})
        self.assertEqual(quiet(w.dismiss)[0], {"dismissed": True})
        self.assertNotIn("switch_failed", w.state())
        with self.assertRaises(bk.Fail) as f:
            w.retry()
        self.assertEqual(f.exception.code, "refused")
        w.set_state(needs_attention={"world": "main", "error": "x", "at": 1})
        self.assertEqual(quiet(w.retry)[0], {"signalled": False})  # no server.sh: at the next start
        self.assertIsNone(w.save_override())
        os.environ["SAVE"] = "main"
        self.assertEqual(w.save_override(), {"value": "main", "applied": False, "at": None})
        quiet(w.save_var, "main")
        so = w.save_override()
        self.assertEqual((so["value"], so["applied"]), ("main", True))
        self.assertEqual(w.status()["save_override"], so)
        self.assertEqual(w.list()["save_override"], so)

    def test_verify_and_restore_over_names_the_world(self):
        cfg = bk.Config()
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")
        w = self.w()
        r, _ = quiet(w.verify, f"main/{name}")
        self.assertEqual((r["backup"], r["world"], r["stem"], r["files"]), (name, "main", "_lastexit_", 2))
        r, _ = quiet(w.restore_over, f"main/{name}", by="web")
        self.assertEqual((r["world"], r["done"]), ("main", False))
        self.assertEqual(w.request()["by"], "web")
        del cfg

    def roll_back(self):
        """A roll back of the running save that waits; the backup's name and the save's bytes."""
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")
        was = (self.saves / "_lastexit_.dsv").read_bytes()
        quiet(self.w().restore_over, f"main/{name}", now=True)
        return name, was

    def test_a_roll_back_that_fails_loads_the_save_there_is(self):
        """No room, or a backup that cannot be read: the current save is untouched, so the server goes on with it."""
        for err, why in ((OSError(28, "No space left on device"), "No space left on device"), (SystemExit("damaged"), "damaged")):
            _, was = self.roll_back()
            with mock.patch.object(bk, "unpack", side_effect=err):
                r, log = quiet(self.w().apply)
            self.assertEqual((r["applied"], r["error"]), (False, why))
            self.assertIn(f"the restore did not happen: {why}", log)
            w = self.w()
            self.assertEqual(w.state()["switch_failed"]["error"], why)
            self.assertIsNone(w.request())
            self.assertEqual(quiet(w.apply, True)[0], {"applied": False})  # it starts
            self.assertEqual((bk.newest_save(self.saves), (self.saves / "_lastexit_.dsv").read_bytes()), ("_lastexit_", was))

    def test_a_roll_back_cut_short_is_said_and_not_repeated(self):
        self.roll_back()
        # Killed while it unpacks (nothing of Python's own end runs then).
        code = ("import importlib.machinery, importlib.util, os, sys\n"
                "l = importlib.machinery.SourceFileLoader('b', sys.argv[1])\n"
                "b = importlib.util.module_from_spec(importlib.util.spec_from_loader('b', l)); l.exec_module(b)\n"
                "b.unpack_it = lambda *a: os.kill(os.getpid(), 9)\n"
                "b.lower_priority = lambda: None\n"
                "b.main(['world', 'apply', '--json'])\n")
        p = subprocess.run([sys.executable, "-B", "-c", code, PATH], env=dict(os.environ, DSP_AT_START="1"),
                           stderr=subprocess.DEVNULL)
        self.assertEqual(p.returncode, -9)
        left = list(self.saves.glob(".restore-*"))
        self.assertEqual((len(left), self.w().request()["begun"]), (1, True))
        (self.saves / f".restore-{os.getppid()}").mkdir()  # one that is at work
        quiet(self.w().init)
        self.assertEqual([p.name for p in self.saves.glob(".restore-*")], [f".restore-{os.getppid()}"])
        r, _ = quiet(self.w().apply)
        self.assertEqual((r["applied"], self.w().request()), (False, None))
        self.assertIn("cut short", self.w().state()["switch_failed"]["error"])
        self.assertIn("ask for it again", self.w().state()["switch_failed"]["error"])
        self.assertEqual(bk.newest_save(self.saves), "_lastexit_")
        # Asked for again, it is done, and nothing is said about it at the next start.
        self.roll_back()
        r, _ = quiet(self.w().apply)
        self.assertEqual((r["applied"], bk.newest_save(self.saves), self.w().request()), (True, r["restored"], None))
        quiet(self.w().apply, True)
        self.assertNotIn("switch_failed", self.w().state())



class SwitchSafety(Switch):
    """The review's data-safety cases: a SAVE over a journal, a switch back after a failed load, named 1.0 saves,
    the id "world", a restore over a world cut short, needs attention across restarts, a lost journal."""

    def stop_after(self, step):
        """main -> b, the container stopped right after journal STEP was written."""
        w = self.request()
        real = bk.Worlds.journal

        class Killed(BaseException):
            pass

        def journal(self_, req, s):
            real(self_, req, s)
            if s == step:
                raise Killed()
        bk.Worlds.journal = journal
        try:
            with self.assertRaises(Killed):
                quiet(w.apply)
        finally:
            bk.Worlds.journal = real
            w.unlock()
        return self.w()

    def test_save_never_replaces_a_journal(self):
        self.w().make_world("c", "C", "t")
        self.set_of(self.root / "worlds" / "c", "c")
        w = self.stop_after("filed")
        r, err = quiet(w.save_var, "c")
        self.assertEqual(r, (1, ""))
        self.assertIn("waits", err)
        self.assertEqual(w.request()["to"], "b")
        self.assertFalse((self.data / ".save-applied").exists())  # applied at the next start instead
        quiet(w.apply)
        self.check_done(w)
        self.assertEqual(quiet(w.save_var, "c")[0], (1, ""))
        self.assertEqual(w.request()["to"], "c")  # now it applies

    def test_lost_journal_half_swapped_needs_attention(self):
        w = self.stop_after("moved-in")
        w.drop_request()  # the journal is gone (the case the fsync and the SAVE rule now prevent)
        w.make_world("c", "C", "t")
        self.set_of(self.root / "worlds" / "c", "c")
        quiet(w.load, "c")
        before = self.layout()
        with self.assertRaises(bk.Attention) as a:
            quiet(w.apply)
        w.unlock()
        self.assertIn("b.dsv", str(a.exception))
        self.assertEqual(self.layout(), before)  # nothing moved
        # the CLI waits on it (exit 3, needs attention), never files b over main
        p = subprocess.run([sys.executable, "-I", bk.__file__, "world", "apply", "--json"], capture_output=True,
                           text=True)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self.w().state()["needs_attention"]["world"], "c")
        self.assertEqual((self.root / "worlds" / "main" / "main.dsv").read_bytes(), self.lastexit)

    def test_a_1_0_save_named_like_a_new_world_is_no_half_swap(self):
        self.set_of(self.saves, "fresh", age=3000)
        w = self.w()
        quiet(w.new, "fresh")
        quiet(w.load, "b")
        r, _ = quiet(w.apply)
        self.assertTrue(r["applied"])
        self.assertTrue((self.root / "worlds" / "main" / "kept" / "fresh.dsv").exists())

    def test_lost_journal_empty_save_folder_gets_its_save_back(self):
        w = self.stop_after("cleared")
        w.drop_request()
        self.assertEqual(list(self.saves.glob("*.dsv")), [])
        r, err = quiet(w.apply, True)
        self.assertIn("moved it back", err)
        self.assertEqual((self.saves / "main.dsv").read_bytes(), self.lastexit)
        self.assertFalse((self.root / "worlds" / "main" / "main.dsv").exists())

    def test_switch_back_keeps_previous(self):
        bdir = self.root / "worlds" / "b"
        (bdir / "previous").mkdir()
        self.set_of(bdir / "previous", "_autosave_0", tick=77)
        b_dsv = (bdir / "b.dsv").read_bytes()
        w = self.request()
        quiet(w.apply)
        # the stop during the load wrote an exit save, newer than b.dsv
        self.set_of(self.saves, "_lastexit_", tick=5, age=1)
        self.assertEqual(quiet(w.failed, "did not load")[0], 0)
        quiet(w.apply)
        self.assertEqual(w.active(), "main")
        self.assertEqual((bdir / "b.dsv").read_bytes(), b_dsv)  # its own save, not the exit save
        self.assertEqual(bk.read_header(bdir / "previous" / "_autosave_0.dsv")["tick"], 77)  # kept
        failed = list((bdir / "previous").glob("failed-*"))
        self.assertEqual(len(failed), 1)
        self.assertTrue((failed[0] / "_lastexit_.dsv").exists())
        # Retry burns nothing either: the same again
        quiet(w.load, "b")
        quiet(w.apply)
        self.assertEqual(quiet(w.failed, "again")[0], 0)
        quiet(w.apply)
        self.assertEqual(bk.read_header(bdir / "previous" / "_autosave_0.dsv")["tick"], 77)
        self.assertEqual((bdir / "b.dsv").read_bytes(), b_dsv)

    def test_switch_away_before_the_keeper_confirmed_keeps_the_progress(self):
        # b loaded (its log says so) but the keeper never confirmed it (it ends with its restart, or had no round
        # yet): b's newest save, the exit save of this run, is real progress and goes with b.
        bdir = self.root / "worlds" / "b"
        glog = self.root / "LogOutput.log"
        glog.write_text("...\n==== Game load completed ====\n")
        with mock.patch.dict(os.environ, {"DSP_GAME_LOG": str(glog)}):
            w = self.request()
            quiet(w.apply)
            self.assertEqual((w.state().get("pending_load") or {}).get("world"), "b")
            self.set_of(self.saves, "_lastexit_", tick=999, age=1)
            quiet(w.load, "main")
            quiet(w.apply)
            self.assertEqual(w.active(), "main")
            self.assertEqual(bk.read_header(bdir / "b.dsv")["tick"], 999)
            self.assertEqual(list((bdir / "previous").glob("failed-*")) if (bdir / "previous").exists() else [], [])
        # Without that line in the log it stays the careful way: b's own save, the rest aside
        glog.write_text("...\n")
        with mock.patch.dict(os.environ, {"DSP_GAME_LOG": str(glog)}):
            w = self.w()
            quiet(w.load, "b")
            quiet(w.apply)
            self.set_of(self.saves, "_lastexit_", tick=1500, age=1)
            quiet(w.load, "main")
            quiet(w.apply)
            self.assertEqual(bk.read_header(bdir / "b.dsv")["tick"], 999)

    def test_empty_previous_new_does_not_rotate(self):
        mdir = self.root / "worlds" / "main"
        w = self.request()
        quiet(w.apply)
        quiet(w.load, "main")
        quiet(w.apply)  # b had only b.dsv: nothing else to keep
        self.assertFalse((self.root / "worlds" / "b" / "previous").exists())
        self.assertTrue((mdir / "previous").is_dir())  # main's had autosaves: rotated as before

    def test_named_saves_survive_switches(self):
        self.set_of(self.saves, "MyOtherWorld", age=3000, name="Other")
        for to in ("b", "main", "b", "main", "b"):
            w = self.w()
            quiet(w.load, to)
            quiet(w.apply)
            self.w().loaded()
        kept = self.root / "worlds" / "main" / "kept"
        self.assertEqual(sorted(p.name for p in kept.iterdir()), ["MyOtherWorld.dsv", "MyOtherWorld.server"])

    def test_world_is_reserved_and_never_a_save_file(self):
        self.assertTrue(bk.id_problem("world"))
        self.assertTrue(bk.id_problem("kept"))
        d = self.root / "worlds" / "x"
        d.mkdir(parents=True)
        self.set_of(d, "world")
        (d / "world.json").write_text("{}")
        self.assertEqual(sorted(p.name for p in bk.save_set(d, "world")), ["world.dsv", "world.server"])
        self.assertEqual(self.w().free_id("!!!"), "save")

    def test_needs_attention_survives_a_restart(self):
        w = self.request()
        quiet(w.apply)
        quiet(w.failed, "x")
        quiet(w.apply)  # back to main
        self.assertEqual(quiet(w.failed, "main too")[0], 3)
        # a docker restart: no request, the server must not start the broken world again
        r, _ = quiet(self.w().apply, True)
        self.assertIn("did not load", r["needs_attention"])
        self.assertIsNone(quiet(self.w().apply)[0].get("needs_attention"))  # only the final call holds
        # Try again: one more go
        quiet(self.w().retry)
        r, _ = quiet(self.w().apply, True)
        self.assertNotIn("needs_attention", r)
        self.assertEqual(quiet(self.w().failed, "still")[0], 3)  # fails again: waits, no loop
        r, _ = quiet(self.w().apply, True)
        self.assertIn("still", r["needs_attention"])
        # A roll back meanwhile is one more go too, for what it restored; when that fails as well, it waits again.
        name, _ = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", bk.newest_save(self.saves))
        quiet(self.w().restore_over, f"main/{name}", now=True)
        self.assertTrue(quiet(self.w().apply)[0]["applied"])
        self.assertNotIn("needs_attention", quiet(self.w().apply, True)[0])
        self.assertEqual(quiet(self.w().failed, "the old one too")[0], 3)
        self.assertIn("the old one too", quiet(self.w().apply, True)[0]["needs_attention"])
        self.w().loaded()
        self.assertNotIn("needs_attention", self.w().state())

    def test_journal_written_whole(self):
        w = self.request()
        req = w.request()
        self.assertEqual(req["to"], "b")
        self.assertEqual([p.name for p in self.data.glob(".*.tmp")], [])


class RestoreOverCutShort(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)
        w = self.w()
        w.make_world("two", "Two", "t")
        self.folder = self.root / "worlds" / "two"
        self.set_of(self.folder, "two", tick=7)
        self.before = (self.folder / "two.dsv").read_bytes()

    @needs_zstd
    def test_stop_halfway_puts_the_save_back(self):
        name, _ = quiet(bk.backup_set, bk.Config(), "manual", "_lastexit_")
        shutil.move(str(self.backups / "main" / name), self.backups / "main" / name)
        os.makedirs(self.backups / "two", exist_ok=True)
        shutil.move(str(self.backups / "main" / name), self.backups / "two" / name)
        real = bk.os.replace
        n = [0]

        class Killed(BaseException):
            pass

        def replace(src, dst):
            if Path(dst).parent == self.folder and Path(src).parent.name.startswith(".restore-"):
                n[0] += 1
                if n[0] == 1:
                    raise Killed()  # the first staged file is about to move in
            return real(src, dst)
        bk.os.replace = replace
        try:
            with self.assertRaises(Killed):
                quiet(self.w().restore_over, f"two/{name}")
        finally:
            bk.os.replace = real
        self.assertFalse((self.folder / "two.dsv").exists())
        with self.assertRaises(bk.Fail) as f:
            self.w().load("two")  # it would load as a new game
        self.assertEqual(f.exception.code, "refused")
        # a second restore never deletes the only copy
        _, err = quiet(self.w().init)
        self.assertIn("back in place", err)
        self.assertEqual((self.folder / "two.dsv").read_bytes(), self.before)
        self.assertFalse((self.folder / "previous.restore").exists())
        r, _ = quiet(self.w().restore_over, f"two/{name}")
        self.assertTrue(r["done"])
        self.assertEqual(bk.read_header(self.folder / "previous" / "two.dsv")["tick"], 7)

    def test_stopped_at_every_rename_gives_one_save_or_the_other(self):
        """The save has a mod's file, the backup another one: whatever was moved by then, never files of both."""
        (self.saves / "_lastexit_.server").write_bytes(b"players of the backup")
        (self.saves / "_lastexit_.moddsv").write_bytes(b"mod of the backup")
        name = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")[0]
        (self.backups / "two").mkdir()
        shutil.move(str(self.backups / "main" / name), self.backups / "two" / name)
        self.folder.joinpath("two.server").unlink()
        self.folder.joinpath("two.oldmod").write_bytes(b"mod of the save")
        files = lambda d: {p.name[len("two"):]: p.read_bytes() for p in bk.save_set(d, "two")}
        old = files(self.folder)
        new = {p.name[len("_lastexit_"):]: p.read_bytes() for p in bk.save_set(self.saves, "_lastexit_")}
        real, seen = os.replace, []

        class Killed(BaseException):
            pass
        for at in range(1, 7):
            shutil.rmtree(self.folder)
            self.w().make_world("two", "Two", "t")
            for ext, data in old.items():
                (self.folder / f"two{ext}").write_bytes(data)
            (self.folder / "previous").mkdir()
            (self.folder / "previous" / "two.dsv").write_bytes(b"older")
            n = []

            def replace(src, dst):
                if Path(src).suffix != ".tmp":
                    n.append(1)
                    if len(n) == at:
                        raise Killed
                return real(src, dst)
            with mock.patch.object(bk.os, "replace", replace):
                try:
                    quiet(self.w().restore_over, f"two/{name}")
                except Killed:
                    pass
            quiet(self.w().init)
            got = files(self.folder)
            self.assertIn(got, (old, new), at)
            self.assertFalse((self.folder / "previous.restore").exists())
            self.assertEqual(files(self.folder / "previous"), {".dsv": b"older"} if got == old else old, at)
            self.assertFalse((self.folder / "previous" / bk.HELD_ALL).exists())
            seen.append(got == new)
        self.assertEqual(seen, [False] * 5 + [True])

    def test_killed_at_its_last_steps_it_is_finished(self):
        """The save before had lost its .dsv, so only the mark tells that everything is in place."""
        (self.saves / "_lastexit_.moddsv").write_bytes(b"mod of the backup")
        name = quiet(bk.backup_set, self.cfg(BACKUP_COMPRESSION=0), "manual", "_lastexit_")[0]
        (self.backups / "two").mkdir()
        shutil.move(str(self.backups / "main" / name), self.backups / "two" / name)
        files = lambda d: {p.name.split(".", 1)[1]: p.read_bytes() for p in Path(d).iterdir() if p.name != "world.json"
                           and p.is_file()}
        new = {p.name.split(".", 1)[1]: p.read_bytes() for p in bk.save_set(self.saves, "_lastexit_")}

        class Killed(BaseException):
            pass
        real, ends = bk.Worlds.finish_restore, 0
        for at in range(1, 6):
            shutil.rmtree(self.folder)
            self.w().make_world("two", "Two", "t")
            (self.folder / "two.server").write_bytes(b"players of the old save")
            (self.folder / "previous").mkdir()
            (self.folder / "previous" / "two.dsv").write_bytes(b"older")
            n = []

            def step(do):
                def run(*a, **k):
                    n.append(1)
                    if len(n) == at:
                        raise Killed
                    return do(*a, **k)
                return run

            def finish(w, folder):
                with mock.patch.object(bk.os, "rename", step(os.rename)), \
                        mock.patch.object(bk.shutil, "rmtree", step(shutil.rmtree)), \
                        mock.patch.object(bk.Path, "unlink", step(Path.unlink)):
                    real(w, folder)
            with mock.patch.object(bk.Worlds, "finish_restore", finish):
                try:
                    quiet(self.w().restore_over, f"two/{name}")
                    ends += 1
                except Killed:
                    pass
            quiet(self.w().init)
            self.assertEqual(files(self.folder), new, at)
            self.assertEqual(files(self.folder / "previous"), {"server": b"players of the old save"}, at)
            self.assertFalse((self.folder / "previous.restore").exists())
        self.assertEqual(ends, 1)  # the last round was not killed

    def test_finished_while_somebody_reads_in_previous_old(self):
        """On an Unraid user share (FUSE) that folder stays; the restore is finished all the same, in one go or after a kill."""
        for at in range(0, 5):
            shutil.rmtree(self.folder)
            self.w().make_world("two", "Two", "t")
            (self.folder / "two.dsv").write_bytes(self.before)
            for d, f in (("previous.old", ".fuse_hidden01"), ("previous", "two.dsv"), ("previous.restore", "two.dsv"),
                         ("previous.restore", bk.HELD_ALL)):
                (self.folder / d).mkdir(exist_ok=True)
                (self.folder / d / f).write_bytes(d.encode())
            real, n = (shutil.rmtree, os.rename), []

            def rmtree(p, *a, **kw):
                return None if Path(p).name == "previous.old" else real[0](p, *a, **kw)

            def rename(*a):
                n.append(1)
                if len(n) == at:
                    raise OSError(5, "Input/output error")
                return real[1](*a)
            with mock.patch.object(bk.shutil, "rmtree", rmtree), mock.patch.object(bk.os, "rename", rename):
                quiet(self.w().recover_restores)
                quiet(self.w().recover_restores)
            self.assertEqual(sorted(p.name for p in self.folder.glob("previous*")), ["previous", "previous.old"], at)
            self.assertEqual({p.name: p.read_bytes() for p in (self.folder / "previous").iterdir()},
                             {"two.dsv": b"previous.restore"}, at)

    def test_refused_while_a_switch_of_it_is_under_way(self):
        w = self.w()
        w.put_request({"action": "switch", "to": "two", "journal": {"from": "main", "step": "filed"}})
        with self.assertRaises(bk.Fail) as f:
            w.delete("two", "two")
        self.assertEqual(f.exception.code, "busy")
        w.put_request({"action": "switch", "to": "main", "journal": {"from": "two", "step": "filed"}})
        with self.assertRaises(bk.Fail) as f:
            w.delete("two", "two")
        self.assertEqual(f.exception.code, "busy")


class RollbackBackups(WBase):
    """Root backups (1.0's place) written after the migration (1.0 run again after a switch) are no world's."""

    def mk(self, folder, when, reason="hourly"):
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / f"{time.strftime('%Y-%m-%d_%H-%M-%S', time.localtime(when))}_{reason}__lastexit_.tar.zst"
        p.write_bytes(b"x")
        os.utime(p, (when, when))
        return p.name[:-len(".tar.zst")]

    def test_newer_root_backups_are_unknown(self):
        self.set_of(self.saves, "_lastexit_")
        now = time.time()
        old = self.mk(self.backups, now - 86400)
        quiet(self.w().init)
        w = self.w()
        self.assertEqual(w.state()["legacy_world"], "main")
        st = w.state()
        st["migrated_at"] = now - 3600
        bk.write_json(self.data / ".world-state.json", st)
        new = self.mk(self.backups, now - 60)
        got = {b["name"]: b["world"] for b in self.w().backups()["backups"]}
        self.assertEqual(got, {old: "main", new: ""})
        self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=1)), [])  # the unknown one is never pruned
        self.assertTrue((self.backups / f"{new}.tar.zst").exists())
        with self.assertRaises(bk.Fail) as f:
            self.w().restore_over(new)
        self.assertEqual(f.exception.code, "refused")
        with self.assertRaises(SystemExit):
            bk.restore(bk.Config(), new)

    def test_a_copy_made_after_the_migration_is_of_the_migrated_save(self):
        """Old backups that the user copied into the new folder himself, with plain cp: they have the time of the copy."""
        self.set_of(self.saves, "_lastexit_")
        now = time.time()
        quiet(self.w().init)
        st = self.w().state()
        bk.write_json(self.data / ".world-state.json", {**st, "migrated_at": now - 600})
        old = [self.mk(self.backups, now - s) for s in (90000, 20000, 1800)]  # the last one: just before the update
        for n in old:
            os.utime(self.backups / f"{n}.tar.zst", None)
        got = {b["name"]: b["world"] for b in self.w().backups()["backups"]}
        self.assertEqual(got, dict.fromkeys(old, "main"))

    def test_fresh_install_keeps_old_backups_unknown(self):
        old = self.mk(self.backups, time.time() - 86400)
        quiet(self.w().init)  # no saves: a new main, no migration
        self.assertEqual(bk.Config().legacy_world, "")
        self.assertEqual([b["world"] for b in self.w().backups()["backups"]], [""])
        self.assertEqual(bk.prune(self.cfg(BACKUP_KEEP=1)), [])
        self.assertTrue((self.backups / f"{old}.tar.zst").exists())


class SafetyMisc(WBase):
    def setUp(self):
        super().setUp()
        self.set_of(self.saves, "_lastexit_")
        quiet(self.w().init)

    def test_back_up_now_waits_for_a_switch(self):
        w = self.w()
        w.make_world("two", "Two", "t")
        w.put_request({"action": "switch", "to": "two", "journal": {"from": "main", "step": "filed"}})
        out = io.StringIO()
        with redirect_stderr(io.StringIO()):
            import contextlib
            with contextlib.redirect_stdout(out):
                rc = bk.cmd_now(bk.Config(), "manual", True)
        self.assertEqual((rc, json.loads(out.getvalue())["error"]), (5, "busy"))

    def test_keeper_confirms_the_load_with_backups_on(self):
        w = self.w()
        w.make_world("two", "Two", "t")
        self.set_of(self.root / "worlds" / "two", "two")
        quiet(w.load, "two")
        quiet(w.apply)
        glog = Path(self.tmp.name) / "LogOutput.log"
        glog.write_text("Listening server on port 8470\n==== Game load completed ====\n")
        status = Path(self.tmp.name) / "status.json"
        status.write_text('{"state":"server-loading","since":1}\n')
        os.environ["DSP_STATUS_FILE"] = str(status)
        e = dict(os.environ, DSP_GAME_LOG=str(glog), DSP_SERVER_PID="424242", DSP_WORLD="two", BACKUP_KEEP="12")
        k = bk.Keeper(bk.Config(), env=e, clock=time.time)
        k.spawn = lambda *a: None
        quiet(k.reload_settings)
        quiet(k.step_backup)  # runs first, and sees the load too
        quiet(k.step_world)
        self.assertNotIn("pending_load", self.w().state())
        self.assertEqual(json.loads(status.read_text())["state"], "server-running")

    def test_settings_file_unreadable_is_never_written_over(self):
        s = bk.Settings(self.data)
        quiet(s.set_pin, {"new": "1234"})
        good = (self.data / "settings.json").read_text()
        (self.data / "settings.json").write_text(good[:-5])
        with self.assertRaises(bk.SettingsUnreadable):
            quiet(s.pin)
        with self.assertRaises(bk.Fail) as f:
            quiet(s.change, {"set": {"backup_keep": 3}})
        self.assertEqual(f.exception.code, "settings-unreadable")
        self.assertEqual((self.data / "settings.json").read_text(), good[:-5])
        self.assertEqual(quiet(bk.Config)[0].keep, 12)  # backups go on with the template's values
        quiet(s.reset_pin)  # the console's recovery
        self.assertIsNone(s.pin())
        self.assertTrue(list(self.data.glob("settings.json.bad-*")))

    def test_root_reexecs_as_puid(self):
        calls = []
        real_uid, real_exec = bk.os.geteuid, bk.os.execvp
        bk.os.geteuid = lambda: 0
        bk.os.execvp = lambda f, a: calls.append(a)
        os.environ.update(PUID="99", PGID="100")
        os.environ.pop("DSP_BACKUP_AS_ROOT", None)
        try:
            bk.drop_root(["settings", "reset", "pin"])
        finally:
            bk.os.geteuid, bk.os.execvp = real_uid, real_exec
        self.assertEqual(calls[0][:6], ["setpriv", "--reuid", "99", "--regid", "100", "--init-groups"])
        self.assertEqual(calls[0][-3:], ["settings", "reset", "pin"])


NEBULA_CFG = (
    "## Settings file was created by plugin NebulaMultiplayerMod v0.9.12\n"
    "## Plugin GUID: dsp.nebula-multiplayer\n"
    "\n"
    "[Nebula - Settings]\n"
    "\n"
    "# Setting type: String\n"
    "# Default value: \n"
    "Nickname = Host\n"
    "\n"
    "# Setting type: String\n"
    "# Default value: \n"
    "ServerPassword=old-join\n"
    "\n"
    "# Setting type: Boolean\n"
    "# Default value: false\n"
    "#RemoteAccessEnabled = true\n"
    "RemoteAccessEnabled = false\n"
    "\n"
    "RemoteAccessPassword = \n"
    "\n"
    "  AutoPauseEnabled   =   true   \n"
    "\n"
    "EnableInvincibleMode = false\n"
    "\n"
    "[Other]\n"
    "\n"
    "ServerPassword = not-nebula\n"
)


class MultiplayerCfg(Base):
    def setUp(self):
        super().setUp()
        self.data = Path(self.tmp.name) / "data"
        self.path = self.data / "game" / "BepInEx" / "config" / "nebula.cfg"
        self.path.parent.mkdir(parents=True)

    def mp(self):
        return bk.Multiplayer(bk.Config())

    def test_round_trip_changes_only_the_values(self):
        self.path.write_bytes(NEBULA_CFG.encode())
        r, err = quiet(self.mp().change, {"set": {"join_password": "n3w", "commands_on": True,
                                                  "commands_password": 'a\\b"c', "auto_pause": False,
                                                  "invincible": True}})
        want = (NEBULA_CFG.replace("ServerPassword=old-join\n", "ServerPassword=n3w\n")
                .replace("RemoteAccessEnabled = false\n", "RemoteAccessEnabled = true\n")
                .replace("RemoteAccessPassword = \n", 'RemoteAccessPassword = a\\\\b\\"c\n')
                .replace("  AutoPauseEnabled   =   true   \n", "  AutoPauseEnabled   =   false   \n")
                .replace("EnableInvincibleMode = false\n", "EnableInvincibleMode = true\n"))
        self.assertEqual(self.path.read_bytes().decode(), want)
        self.assertEqual((self.path.parent / "nebula.cfg.bak").read_bytes().decode(), NEBULA_CFG)
        self.assertIn("ServerPassword = not-nebula", self.path.read_text())  # another section: untouched
        self.assertEqual(r["values"], {"commands_on": True, "auto_pause": False, "invincible": True})
        self.assertEqual(r["passwords"], {"join_password": True, "commands_password": True})
        self.assertTrue(r["restart_needed"])
        # What BepInEx reads back (trimmed, unescaped): the password as typed.
        found = bk.cfg_read(self.path.read_text())
        self.assertEqual(bk.cfg_unescape(found[(bk.NEBULA_SECTION, "RemoteAccessPassword")]), 'a\\b"c')
        # Never a password in the answer or the log.
        for secret in ("n3w", 'a\\b"c', "old-join"):
            self.assertNotIn(secret, json.dumps(r))
            self.assertNotIn(secret, err)
        self.assertIn("join_password set", err)
        # The same values again: nothing written (byte for byte the same file, no new .bak).
        before = self.path.stat().st_mtime_ns
        (self.path.parent / "nebula.cfg.bak").unlink()
        quiet(self.mp().change, {"set": {"invincible": True, "auto_pause": False}})
        self.assertEqual((self.path.stat().st_mtime_ns, self.path.read_text()), (before, want))
        self.assertFalse((self.path.parent / "nebula.cfg.bak").exists())

    def test_crlf_and_no_final_newline_kept(self):
        text = "[Nebula - Settings]\r\nServerPassword = x\r\nEnableInvincibleMode = false"
        self.path.write_bytes(text.encode())
        quiet(self.mp().change, {"set": {"invincible": True}})
        self.assertEqual(self.path.read_bytes(), b"[Nebula - Settings]\r\nServerPassword = x\r\nEnableInvincibleMode = true")

    def test_missing_keys_go_into_their_section(self):
        self.path.write_text("[Nebula - Settings]\n\nNickname = Host\n\n[Later]\nX = 1\n")
        quiet(self.mp().change, {"set": {"invincible": True, "join_password": "pw"}})
        text = self.path.read_text()
        self.assertTrue(text.startswith("[Nebula - Settings]\n\nNickname = Host\n\n# Setting type: Boolean\n"
                                        "# Default value: false\nEnableInvincibleMode = true\n\n# Setting type: String\n"
                                        "# Default value: \nServerPassword = pw\n\n[Later]\nX = 1\n"), text)
        # No section at all: added at the end (after a start, so nothing is still waiting to be applied).
        quiet(self.mp().apply)
        self.path.write_text("[Other]\nA = 1\n")
        quiet(self.mp().change, {"set": {"auto_pause": False}})
        self.assertEqual(self.path.read_text(), "[Other]\nA = 1\n\n[Nebula - Settings]\n\n# Setting type: Boolean\n"
                                                "# Default value: true\nAutoPauseEnabled = false\n")
        self.assertEqual(bk.cfg_read(self.path.read_text())[(bk.NEBULA_SECTION, "AutoPauseEnabled")], "false")

    def test_commands_on_needs_a_password(self):
        self.path.write_text(NEBULA_CFG)
        for change in ({"commands_on": True}, {"commands_on": True, "commands_password": ""}):
            with self.assertRaises(bk.Fail) as cm:
                quiet(self.mp().change, {"set": change})
            self.assertEqual((cm.exception.code, cm.exception.extra.get("field")), ("bad-request", "commands_password"))
        self.assertEqual(self.path.read_text(), NEBULA_CFG)  # nothing written
        quiet(self.mp().change, {"set": {"commands_on": True, "commands_password": "pw"}})
        with self.assertRaises(bk.Fail):  # removing the password while they are on
            quiet(self.mp().change, {"set": {"commands_password": ""}})
        r, _ = quiet(self.mp().change, {"set": {"commands_on": False, "commands_password": ""}})
        self.assertEqual(r["passwords"]["commands_password"], False)
        for bad in (" pw", "pw ", "a\nb", "x" * 65, 5, None):
            with self.assertRaises(bk.Fail):
                quiet(self.mp().change, {"set": {"join_password": bad}})
        for bad in ({"set": {"nope": 1}}, {"set": {"commands_on": "yes"}}, {"x": {}}, []):
            with self.assertRaises(bk.Fail):
                quiet(self.mp().change, bad)

    def test_before_the_first_start_then_apply(self):
        r, _ = quiet(self.mp().change, {"set": {"join_password": "secret1", "invincible": True}})
        self.assertFalse(self.path.exists())
        self.assertEqual((r["file"], r["pending"], r["passwords"]["join_password"], r["values"]["invincible"]),
                         (False, True, True, True))
        pend = self.data / ".multiplayer-pending.json"
        self.assertEqual(pend.stat().st_mode & 0o777, 0o600)
        (self.data / ".restart-request.json").write_text('{"when": "idle"}')
        _, err = quiet(self.mp().apply)
        self.assertNotIn("secret1", err)
        found = bk.cfg_read(self.path.read_text())
        self.assertEqual((found[(bk.NEBULA_SECTION, "ServerPassword")],
                          found[(bk.NEBULA_SECTION, "EnableInvincibleMode")]), ("secret1", "true"))
        self.assertFalse(pend.exists())
        self.assertFalse((self.data / ".multiplayer-restart").exists())
        self.assertFalse((self.data / ".restart-request.json").exists())
        r = self.mp().show()
        self.assertEqual((r["file"], r["pending"], r["restart_needed"]), (True, False, False))
        # Applied over a file the game wrote: only those keys change.
        self.path.write_text(NEBULA_CFG)
        quiet(self.mp().change, {"set": {"invincible": True}})
        self.assertEqual(self.path.read_text(), NEBULA_CFG.replace("EnableInvincibleMode = false", "EnableInvincibleMode = true"))

    def test_files_are_private(self):
        # nebula.cfg and its .bak hold the passwords: 0600 whatever the old file had; a link as .bak is replaced.
        self.path.write_text(NEBULA_CFG)
        self.path.chmod(0o644)
        target = Path(self.tmp.name) / "elsewhere"
        target.write_text("keep\n")
        bak = self.path.parent / "nebula.cfg.bak"
        bak.symlink_to(target)
        quiet(self.mp().change, {"set": {"join_password": "pw1"}})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(bak.is_symlink())
        self.assertEqual((bak.stat().st_mode & 0o777, bak.read_text()), (0o600, NEBULA_CFG))
        self.assertEqual(target.read_text(), "keep\n")
        # A file made by apply before the first start, and the wanted values: never wider than 0600, not even the
        # temporary file before its rename.
        self.path.unlink()
        modes, real = [], os.replace

        def replace(src, dst):
            modes.append((Path(dst).name, os.stat(src).st_mode & 0o777))
            return real(src, dst)
        with mock.patch.object(bk.os, "replace", replace):
            quiet(self.mp().change, {"set": {"join_password": "pw2"}})
            quiet(self.mp().apply)
        self.assertEqual(modes, [(".multiplayer-pending.json", 0o600), ("nebula.cfg", 0o600)])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_white_space_password_in_the_file_is_none(self):
        # Nebula treats a password that is empty or white space after BepInEx's unescaping as none.
        self.path.write_text(NEBULA_CFG.replace("RemoteAccessPassword = \n", "RemoteAccessPassword = \\t\n")
                             .replace("ServerPassword=old-join\n", "ServerPassword = \\n \\r\n"))
        r = self.mp().show()
        self.assertEqual(r["passwords"], {"join_password": False, "commands_password": False})
        with self.assertRaises(bk.Fail) as cm:
            quiet(self.mp().change, {"set": {"commands_on": True}})
        self.assertEqual(cm.exception.extra.get("field"), "commands_password")
        # BepInEx's unescaping: unknown escapes keep their backslash, a Windows path is taken as it is.
        self.assertEqual(bk.cfg_unescape(r"x\q\0\v"), "x\\q\0\v")
        self.assertEqual(bk.cfg_unescape(r"C:\games\dsp"), r"C:\games\dsp")
        self.assertEqual(bk.cfg_unescape(bk.cfg_escape(r"C:\x")), r"C:\x")

    def test_unchanged_values_are_no_change(self):
        # Saving what is already in effect marks no restart and logs nothing.
        self.path.write_text(NEBULA_CFG)
        r, err = quiet(self.mp().change, {"set": {"auto_pause": self.mp().show()["values"]["auto_pause"]}})
        self.assertFalse(r.get("restart_needed"), r)
        self.assertNotIn("Multiplayer:", err)
        quiet(self.mp().change, {"set": {"invincible": True}})
        r, err = quiet(self.mp().change, {"set": {"invincible": True}})
        self.assertNotIn("Multiplayer:", err)

    def test_newer_change_wins_over_waiting_values(self):
        # Saved before the file exists, then the game makes the file, then a newer change: the newer one is shown,
        # written and applied at the next start; the older one never comes back.
        quiet(self.mp().change, {"set": {"auto_pause": False, "commands_on": True, "commands_password": "pw"}})
        self.path.write_text(NEBULA_CFG)  # the first start's file, without the values above
        r, _ = quiet(self.mp().change, {"set": {"auto_pause": True, "commands_on": False}})
        self.assertEqual((r["values"]["auto_pause"], r["values"]["commands_on"]), (True, False))
        found = bk.cfg_read(self.path.read_text())
        self.assertEqual((found[(bk.NEBULA_SECTION, "AutoPauseEnabled")], found[(bk.NEBULA_SECTION, "RemoteAccessEnabled")],
                          found[(bk.NEBULA_SECTION, "RemoteAccessPassword")]), ("true", "false", "pw"))
        quiet(self.mp().apply)
        found = bk.cfg_read(self.path.read_text())
        self.assertEqual((found[(bk.NEBULA_SECTION, "AutoPauseEnabled")], found[(bk.NEBULA_SECTION, "RemoteAccessEnabled")]),
                         ("true", "false"))
        self.assertEqual(self.mp().show()["values"]["auto_pause"], True)
        # A change lost to BepInEx rewriting the file while the game starts comes back at the next start.
        quiet(self.mp().change, {"set": {"invincible": True}})
        self.path.write_text(NEBULA_CFG)  # BepInEx's save from what it read before the change
        r = self.mp().show()
        self.assertEqual((r["values"]["invincible"], r["restart_needed"]), (True, True))
        quiet(self.mp().apply)
        self.assertEqual(bk.cfg_read(self.path.read_text())[(bk.NEBULA_SECTION, "EnableInvincibleMode")], "true")
        self.assertFalse((self.data / ".multiplayer-pending.json").exists())

    def test_apply_that_fails_still_uses_up_the_restart_request(self):
        self.path.write_text(NEBULA_CFG)
        quiet(self.mp().change, {"set": {"invincible": True}})
        (self.data / ".restart-request.json").write_text('{"when": "now"}')
        mp = self.mp()
        with mock.patch.object(bk.Multiplayer, "write_cfg", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(OSError):
                quiet(mp.apply)
        self.assertFalse((self.data / ".restart-request.json").exists())  # no restart again and again
        self.assertTrue((self.data / ".multiplayer-pending.json").exists())  # tried again at the next start
        self.assertTrue(self.mp().show()["restart_needed"])

    def test_cli_and_restart(self):
        self.path.write_text(NEBULA_CFG)

        def cli(*args, stdin=None):
            p = subprocess.run([sys.executable, "-I", PATH, *args], input=stdin, capture_output=True, text=True)
            return p.returncode, json.loads(p.stdout) if p.stdout.strip().startswith("{") else p.stdout, p.stderr
        rc, out, err = cli("multiplayer", "set", "--json", stdin=json.dumps({"set": {"join_password": "topsecret"}}))
        self.assertEqual((rc, out["ok"], out["passwords"]["join_password"]), (0, True, True))
        self.assertNotIn("topsecret", json.dumps(out) + err)
        rc, out, _ = cli("multiplayer", "show", "--json")
        self.assertNotIn("topsecret", json.dumps(out))
        rc, out, _ = cli("multiplayer", "set", "--json", stdin=json.dumps({"set": {"commands_on": True}}))
        self.assertEqual((rc, out["error"], out["field"]), (2, "bad-request", "commands_password"))
        rc, out, _ = cli("restart", "--by", "web", "--json")
        self.assertEqual((rc, out["error"]), (2, "refused"))  # no server.sh running
        # A stand-in server.sh: "now" signals it at once; with a player on, "now" is refused.
        base = Path(self.tmp.name)
        fake, mark, ready = base / "server.sh", base / "hup", base / "ready"
        fake.write_text(f"#!/bin/bash\ntrap 'echo hup >{mark}; exit 0' HUP\n: >{ready}\nwhile :; do sleep 0.1; done\n")
        fake.chmod(0o755)
        server = subprocess.Popen([str(fake)])
        try:
            for _ in range(200):
                if ready.exists():
                    break
                time.sleep(0.05)
            (base / "server.pid").write_text(f"{server.pid}\n")
            rc, out, _ = cli("restart", "--by", "web", "--json")
            self.assertEqual((rc, out["requested"]["when"], out["signalled"]), (0, "idle", False))
            self.assertEqual(self.mp().show()["restart"]["when"], "idle")
            rc, out, _ = cli("restart", "--cancel", "--json")
            self.assertEqual((rc, out["cancelled"]), (0, True))
            real = bk.players
            with mock.patch.object(bk, "players", lambda port: 2):
                with self.assertRaises(bk.Fail) as cm:
                    quiet(self.mp().restart, "now")
            self.assertEqual(cm.exception.code, "players-connected")
            self.assertIs(bk.players, real)
            self.assertFalse((self.data / ".restart-request.json").exists())
            # After Save and stop server.sh only waits: refused, as in the WebUI, and nothing stays behind.
            status = base / "status.json"
            os.environ["DSP_STATUS_FILE"] = str(status)
            for state in ("stopping", "stopped"):
                status.write_text(json.dumps({"state": state}))
                for how in ([], ["--now"]):
                    rc, out, _ = cli("restart", *how, "--json")
                    self.assertEqual((rc, out["error"], out["message"]), (2, "refused", "The server is stopped; the settings apply when it starts."))
            self.assertFalse((self.data / ".restart-request.json").exists() or mark.exists())
            status.write_text(json.dumps({"state": "server-running"}))
            rc, out, _ = cli("restart", "--now", "--json")
            self.assertEqual((rc, out["signalled"]), (0, True))
            server.wait(10)
            self.assertEqual(mark.read_text(), "hup\n")
        finally:
            server.kill()
            server.wait()


class KeeperReloadRestart(Base):
    def keeper(self):
        self.now = [1_000_000.0]
        base = Path(self.tmp.name)
        self.glog = base / "LogOutput.log"
        self.glog.write_text("Listening server on port 8470\n")
        self.status = base / "status.json"
        os.environ["DSP_STATUS_FILE"] = str(self.status)
        e = dict(os.environ, DSP_GAME_LOG=str(self.glog), DSP_SERVER_PID="424242", BACKUP_KEEP="0",
                 UPDATE_IDLE_SECONDS="300")
        k = bk.Keeper(bk.Config(), env=e, clock=lambda: self.now[0])
        self.hups = []
        k.hup = lambda why: self.hups.append(why) or True
        return k

    def loaded(self, k):
        with open(self.glog, "a") as f:
            f.write("[Info   :NebulaMultiplayerMod] ==== Game load completed ====\n")
        return k.game_loaded()

    def test_server_load_resets_the_game_speed(self):
        k = self.keeper()
        self.status.write_text(json.dumps({"state": "server-running", "since": 100, "step_since": 100}))
        self.assertFalse(k.step_reload())  # not loaded yet
        self.assertTrue(self.loaded(k))
        self.assertFalse(k.step_reload())  # the start's own load
        with open(self.glog, "a") as f:
            f.write("Get RemoteServerCommand: ServerLoad\nReceived command to load _autosave_2\n")
        self.assertFalse(k.step_reload())
        self.now[0] += 60
        with open(self.glog, "a") as f:  # the mark arrives in two writes
            f.write("[Info   :NebulaMultiplayerMod] ==== Game load ")
        self.assertFalse(k.step_reload())
        with open(self.glog, "a") as f:
            f.write("completed ====\n")
        self.assertTrue(quiet(k.step_reload)[0])
        st = json.loads(self.status.read_text())
        self.assertEqual((st["since"], st["step_since"]), (100, 100))  # the uptime stays
        self.assertGreater(st["loaded_at"], 100)
        self.assertFalse(k.step_reload())  # once per load

    def test_restart_when_nobody_is_on(self):
        k = self.keeper()
        mp = bk.Multiplayer(bk.Config())
        self.assertFalse(k.step_restart())
        mp.restart_path.parent.mkdir(parents=True, exist_ok=True)
        bk.write_json(mp.restart_path, {"when": "idle", "created": 1})
        count = [1]
        with mock.patch.object(bk, "players", lambda port: count[0]):
            self.assertFalse(quiet(k.step_restart)[0])  # not loaded yet
            self.loaded(k)
            self.assertFalse(quiet(k.step_restart)[0])  # a player is on
            count[0] = 0
            self.assertFalse(quiet(k.step_restart)[0])
            self.now[0] += 299
            self.assertFalse(quiet(k.step_restart)[0])
            count[0] = 1
            self.assertFalse(quiet(k.step_restart)[0])  # somebody came back: the 5 minutes start over
            count[0] = 0
            self.now[0] += 10
            self.assertFalse(quiet(k.step_restart)[0])
            self.now[0] += 301
            self.assertTrue(quiet(k.step_restart)[0])
        self.assertIn("new settings", self.hups[-1])
        bk.write_json(mp.restart_path, {"when": "now", "created": 2})
        self.assertTrue(quiet(k.step_restart)[0])

    def test_a_server_that_does_not_react_keeps_its_backups(self):
        """The signal to restart is lost (1.1.0 on Unraid: a container that had started with SIGHUP ignored): the keeper goes on
        with the backups, leaves one under way alone, and asks again after ten minutes. It ends with the server."""
        k = self.keeper()
        del k.hup  # the real one
        mp = bk.Multiplayer(bk.Config())
        mp.restart_path.parent.mkdir(parents=True, exist_ok=True)
        bk.write_json(mp.restart_path, {"when": "now", "created": 2})
        self.loaded(k)
        k.worker, asked, backups, t = FakeProc(), [], [], [5000.0]

        def kill(pid, sig):
            if sig == 0 and t[0] > 5000 + 1500:
                raise ProcessLookupError
            if sig:
                asked.append((pid, sig, t[0] - 5000))

        def sleep(s):
            t[0] += s
        k.step_backup = lambda: backups.append(t[0] - 5000)
        ended = []
        k.stop_worker = lambda: ended.append(t[0] - 5000)
        with mock.patch.object(bk.os, "kill", kill), mock.patch.object(bk.time, "sleep", sleep), \
                mock.patch.object(bk.time, "monotonic", lambda: t[0]), mock.patch.object(bk.signal, "signal"):
            code, err = self.run_to_the_end(k)
        self.assertEqual(asked, [(424242, signal.SIGHUP, 0), (424242, signal.SIGHUP, 600), (424242, signal.SIGHUP, 1200)])
        self.assertEqual(backups, list(range(0, 1501, 15)))  # every round, also right after it was asked
        self.assertEqual(ended, [1515])  # the backup under way is ended with the server only
        self.assertEqual((code, err.count("restarting for the new settings"), err.count("10 minutes ago and still runs")), (0, 3, 2), err)

    def test_a_canceled_restart_is_not_announced_again(self):
        """The server did not react, and the restart was canceled: ten minutes later the log says that it is not asked again."""
        k, asked, t = self.keeper(), [], [5000.0]
        del k.hup  # the real one
        mp = bk.Multiplayer(bk.Config())
        mp.restart_path.parent.mkdir(parents=True, exist_ok=True)
        bk.write_json(mp.restart_path, {"when": "now", "created": 2})
        self.loaded(k)

        def kill(pid, sig):
            if sig == 0 and t[0] > 5000 + 1500:
                raise ProcessLookupError
            if sig:
                asked.append(t[0] - 5000)

        def sleep(s):
            t[0] += s
            if t[0] - 5000 == 300:
                mp.restart_path.unlink()
        k.step_backup = lambda: None
        with mock.patch.object(bk.os, "kill", kill), mock.patch.object(bk.time, "sleep", sleep), \
                mock.patch.object(bk.time, "monotonic", lambda: t[0]), mock.patch.object(bk.signal, "signal"):
            code, err = self.run_to_the_end(k)
        self.assertEqual((code, asked, err.count("canceled meanwhile"), err.count("it is asked again")), (0, [0], 1, 0), err)

    def run_to_the_end(self, k):
        """(exit code, log) of the keeper's loop."""
        def go():
            try:
                k.run()
            except SystemExit as e:
                return e.code
        return quiet(go)


class MoveOld(WBase):
    """`world move-backups`: the backups left in the old folder go to the one in use, and none is ever lost."""

    def setUp(self):
        super().setUp()
        self.old = Path(self.tmp.name) / "old"
        self.old.mkdir()
        bk.write_json(self.data / ".world-state.json", {"active": "main", "legacy_world": "main", "migrated_at": 2e9})
        self.save()

    def archive(self, rel, name, size=5000, root=None, meta=True):
        """A made-up compressed backup (the move never looks inside)."""
        p = (root or self.old) / rel / f"{name}.tar.zst"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((name.encode() * (size // len(name) + 1))[:size])
        os.utime(p, (1_700_000_000, 1_700_000_000))
        if meta:
            bk.write_json(bk.meta_path(p), {"reason": "hourly", "stem": "_autosave_0", "game_tick": size})
        return p

    def plain(self, rel, name, root=None):
        """A made-up backup at compression 0: a folder with its backup.json."""
        p = (root or self.old) / rel / name
        p.mkdir(parents=True)
        files = {"_autosave_0.dsv": b"dsv" + name.encode() * 50, "_autosave_0.server": b"players"}
        for n, b in files.items():
            (p / n).write_bytes(b)
        (p / "backup.json").write_text(json.dumps({"stem": "_autosave_0", "files": {
            n: {"size": len(b), "sha256": bk.hashlib.sha256(b).hexdigest()} for n, b in files.items()}}))
        bk.write_json(bk.meta_path(p), {"reason": "manual", "stem": "_autosave_0"})
        return p

    def some(self):
        self.archive("main", "2026-12-20_10-00-00_hourly__autosave_0")
        self.plain("main", "2026-12-20_09-00-00_manual__autosave_0")
        self.archive("", "2026-12-01_09-00-00_start_mysave")
        self.archive("two", "2026-12-10_09-00-00_update__autosave_0", meta=False)
        return self.whole(self.old)

    @staticmethod
    def whole(root):
        """{save id/name: content} of every backup in ROOT."""
        def content(p):
            return {q.name: q.read_bytes() for q in p.iterdir()} if p.is_dir() else p.read_bytes()
        return {f"{rel}/{e[1].name}": content(e[1]) for rel, f in bk.save_folders(root)[0] for e in bk.entries(f)}

    def everything(self, root):
        return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*"))

    def move(self, **env):
        return quiet(bk.MoveBackups(self.cfg(**env)).run)

    def tidy(self):
        return quiet(bk.move_tidy, self.cfg())[1]

    def assert_safe(self, want, msg=""):
        """Every backup of WANT is whole in at least one of the two folders, and nothing under a backup's name is not."""
        old, new = self.whole(self.old), self.whole(self.backups)
        for k, v in want.items():
            self.assertIn(v, (old.get(k), new.get(k)), f"{msg}: {k} is lost")
            self.assertIn(new.get(k, v), (v,), f"{msg}: {k} is damaged in the new folder")

    def test_moves_everything_and_nothing_else(self):
        want = self.some()
        (self.old / "notes.txt").write_text("mine")
        (self.old / "main" / ".2026-12-20_11-00-00_hourly_x.tar.zst.partial").write_bytes(b"half")
        self.archive("main", "2026-12-19_10-00-00_hourly__autosave_0", root=self.backups)
        self.assertIsNone(bk.old_backups(self.cfg()))  # not looked at yet: nothing is offered
        self.tidy()
        got = bk.old_backups(self.cfg())
        self.assertEqual((got["count"], got["over"], got["over_later"]), (4, 0, 0))
        r, err = self.move()
        self.assertEqual((r["moved"], r["left"], r["stopped"], r["cancelled"], r["bytes"]), (4, [], "", False, got["size"]))
        new = self.whole(self.backups)
        for k, v in want.items():
            self.assertEqual(new[k], v)
        p = self.backups / "main" / "2026-12-20_10-00-00_hourly__autosave_0.tar.zst"
        self.assertEqual(p.stat().st_mtime, 1_700_000_000)
        self.assertEqual(bk.read_json(bk.meta_path(p))["game_tick"], 5000)
        # What is not a backup stays; a save's folder that is empty goes; the old folder itself stays.
        self.assertEqual(self.everything(self.old), ["main", "main/.2026-12-20_11-00-00_hourly_x.tar.zst.partial", "notes.txt"])
        self.assertFalse([p for p in self.everything(self.backups) if "moving" in p or "probe" in p])
        self.assertEqual(len([x for x in err.splitlines() if "Backups:" in x]), 2, err)
        self.assertIsNone(bk.old_backups(self.cfg()))
        self.assertEqual(len(bk.own_entries(self.cfg())), 4)  # the 1.0 one counts as main's here too
        self.assertEqual(self.move()[0]["moved"], 0)  # again: nothing to do

    def test_command(self):
        want = self.some()
        env = dict(os.environ, DSP_BACKUP_AS_ROOT="1", DSP_JOB_PROGRESS=str(self.data / "progress.json"))
        # The real disk's free room counts here: a small one would stop it.
        p = subprocess.run([sys.executable, "-I", PATH, "world", "move-backups", "--json"], capture_output=True, text=True, env=env)
        out = json.loads(p.stdout)
        self.assertEqual((p.returncode, out["ok"], out["moved"], out["left"]), (0, True, 4, []), p.stderr)
        self.assert_safe(want)
        self.assertEqual(json.loads((self.data / "progress.json").read_text())["count"], 4)
        env["DSP_OLD_BACKUPS"] = str(self.backups)
        p = subprocess.run([sys.executable, "-I", PATH, "world", "move-backups", "--json"], capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, json.loads(p.stdout)["error"]), (2, "refused"))

    def test_killed_at_every_step(self):
        """The process ends (as by kill -9) before the 1st, 2nd, 3rd... file operation. Each time every backup is whole
        somewhere; the next start tidies up and offers the rest; the next move ends it."""
        want = self.some()
        keep = Path(self.tmp.name) / "keep"
        shutil.copytree(self.old, keep)
        steps, kills, offered = {}, 0, 0
        for k in range(1, 2000):
            shutil.rmtree(self.old)
            shutil.rmtree(self.backups)
            shutil.copytree(keep, self.old)
            self.backups.mkdir()
            self.tidy()
            pid = os.fork()
            if not pid:
                left = [k]

                def deadly(fn):
                    def call(*a, **kw):
                        left[0] -= 1
                        if not left[0]:
                            os._exit(9)
                        return fn(*a, **kw)
                    return call
                try:
                    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
                    for name in ("open", "mkdir", "rename", "replace", "unlink", "rmdir", "fsync", "fdatasync", "utime"):
                        setattr(os, name, deadly(getattr(os, name)))
                    bk.rename_new = deadly(bk.rename_new)
                    bk.Sink.write = deadly(bk.Sink.write)
                    bk.MoveBackups(bk.Config()).run()
                    os._exit(0)
                except BaseException:
                    os._exit(1)
            code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
            self.assertIn(code, (0, 9), k)
            self.assert_safe(want, f"step {k}")
            if code == 0:
                break
            kills += 1
            self.tidy()
            self.assert_safe(want, f"step {k}, after the start")
            self.assertFalse([p for r in (self.old, self.backups) for p in self.everything(r)
                              if p.endswith((".moving", ".moved", ".deleting", ".probe"))], k)
            # The offer is there as long as something is left in the old folder, an equal twin of a moved one too.
            rest = len(self.whole(self.old))
            offered += bool(rest)
            self.assertEqual((bk.old_backups(self.cfg()) or {}).get("count", 0), rest, k)
            r, _ = self.move()
            self.assertEqual((r["left"], r["stopped"], self.whole(self.old)), ([], "", {}), k)
            self.assertEqual(self.whole(self.backups), want, k)
            self.assertEqual([p for p in self.everything(self.old)], [], k)
        self.assertGreater(kills, 100)
        self.assertGreater(offered, 90)

    def linked(self, fn):
        """FN with the new folder being the old one under another path, and stat not showing it."""
        self.backups.rmdir()
        self.backups.symlink_to(self.old)
        with mock.patch.object(bk, "one_place", lambda cfg: False), \
                mock.patch.object(bk.os.path, "realpath", os.path.abspath):
            return fn()

    def test_one_folder_by_two_paths_the_probe(self):
        want, before = self.some(), self.everything(self.old)

        def go():
            self.tidy()
            self.assertIs(bk.read_json(self.data / ".old-backups.json")["same"], True)
            self.assertIsNone(bk.old_backups(self.cfg()))  # nothing is offered
            with self.assertRaises(bk.Fail) as e:
                self.move()
            self.assertIn("same folder", e.exception.message)
        self.linked(go)
        self.assertEqual((self.whole(self.old), self.everything(self.old)), (want, before))

    def test_one_folder_by_two_paths_the_second_guard_alone(self):
        want, before = self.some(), self.everything(self.old)
        with mock.patch.object(bk.MoveBackups, "shows_in", lambda *a: False):
            r = self.linked(lambda: self.move()[0])
        self.assertEqual(r["moved"], 0)
        self.assertIn("put back", r["stopped"])
        self.assertEqual((self.whole(self.old), self.everything(self.old)), (want, before))

    def test_one_inside_the_other(self):
        want = self.some()
        for new in (self.old / "main", self.old / "new", self.old.parent):
            new.mkdir(exist_ok=True)
            with self.assertRaises(bk.Fail):
                self.move(DSP_BACKUPS=new)
            # Also when only the probe can tell.
            with mock.patch.object(bk.os.path, "commonpath", lambda x: ""), self.assertRaises(bk.Fail):
                bk.MoveBackups(self.cfg(DSP_BACKUPS=new)).check_apart()
            self.assertEqual(self.whole(self.old), want)

    def test_a_save_folder_that_is_the_same_one(self):
        want = self.some()
        (self.backups / "main").symlink_to(self.old / "main")
        for probe in (True, False):
            with mock.patch.object(bk.MoveBackups, "shows_in", bk.MoveBackups.shows_in if probe else lambda *a: False):
                r, _ = self.move()
            self.assertEqual({k: v for k, v in self.whole(self.old).items() if k.startswith("main/")},
                             {k: v for k, v in want.items() if k.startswith("main/")})
            self.assert_safe(want)
            self.assertEqual(r["moved"], 2 if probe else 0)
            if probe:
                self.assertEqual({x["why"] for x in r["left"]}, {"this folder is the same one in both places"})

    def test_links_and_odd_folders_stay(self):
        self.some()
        elsewhere = Path(self.tmp.name) / "elsewhere"
        kept = self.archive("", "2026-12-18_10-00-00_hourly__autosave_0", root=elsewhere)
        (self.old / "three").symlink_to(elsewhere)
        (self.old / "main" / "2026-12-17_10-00-00_hourly__autosave_0.tar.zst").symlink_to(kept)
        odd = self.plain("main", "2026-12-16_10-00-00_hourly__autosave_0")
        (odd / "sub").mkdir()
        self.tidy()
        self.assertEqual(bk.old_backups(self.cfg())["count"], 5)
        r, _ = self.move()
        self.assertEqual((r["moved"], sorted(x["name"] for x in r["left"])), (4, [
            "main/2026-12-16_10-00-00_hourly__autosave_0", "main/2026-12-17_10-00-00_hourly__autosave_0", "three/"]))
        self.assertTrue(kept.exists() and (self.old / "three").is_symlink() and (odd / "_autosave_0.dsv").exists())

    def test_a_backup_with_that_name_is_there(self):
        n = "2026-12-20_10-00-00_hourly__autosave_0"
        a = self.archive("main", n)
        self.archive("main", n, root=self.backups, meta=False)
        r, _ = self.move()  # an equal one: the old one goes, its record comes along
        self.assertEqual((r["moved"], a.exists()), (1, False))
        self.assertTrue(bk.meta_path(self.backups / "main" / a.name).exists())
        for other in (lambda: self.archive("main", n, size=5000).write_bytes(b"x" * 5000),
                      lambda: self.plain("main", n)):
            shutil.rmtree(self.old / "main", ignore_errors=True)
            other()
            before = self.whole(self.old), self.whole(self.backups)
            r, _ = self.move()
            self.assertEqual((r["moved"], len(r["left"])), (0, 1))
            self.assertIn("another backup with this name", r["left"][0]["why"])
            self.assertEqual((self.whole(self.old), self.whole(self.backups)), before)

    # -- what "newest" goes by (entry_order), on both sides of a move

    def zone(self, tz):
        self.addCleanup(time.tzset)
        os.environ["TZ"] = tz
        time.tzset()

    def made(self, tick, at, root, **env):
        """A real backup at compression 0, written at the time AT into ROOT; its entry's name."""
        self.save(tick=tick)
        c = self.cfg(**{"DSP_BACKUPS": root, "BACKUP_COMPRESSION": 0, "BACKUP_KEEP": 12, **env})
        with mock.patch.object(bk.time, "time", lambda: at):
            name = quiet(bk.backup_set, c, "hourly", "_autosave_0")[0]
        os.environ["DSP_BACKUPS"] = str(self.backups)
        self.assertTrue(name)
        return name

    def ticks(self):
        """The backups in the new folder, newest first."""
        return [bk.entry_meta(e)["game_tick"] for e in bk.own_entries(self.cfg())]

    def test_moved_backups_keep_their_place(self):
        """The names go back by the time zone. As 1.2 writes them, as 1.1.0 did (no order), and as 1.0 did (no record next
        to an archive: its own time)."""
        now = time.time()
        for version in ("1.2", "1.1.0"):
            self.zone("XXX-10")
            self.made(1, now - 9000, self.old)
            self.made(2, now - 8000, self.old)
            self.zone("XXX+5")
            self.made(3, now - 7000, self.old)
            if version == "1.1.0":
                for p in [*self.old.glob("*/.*.meta.json"), *self.old.glob("*/*/backup.json")]:
                    d = json.loads(p.read_text())
                    self.assertTrue(d.pop("order"))
                    d["created"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 10000 + 1000 * d["game_tick"]))
                    p.write_text(json.dumps(d))
            self.tidy()
            self.assertEqual(bk.old_backups(self.cfg(BACKUP_KEEP=2))["over"], 2)
            order = []
            real = bk.MoveBackups.move_one
            with mock.patch.object(bk.MoveBackups, "move_one", lambda m, rel, e: (order.append(e[1]), real(m, rel, e))[1]):
                r, _ = self.move(BACKUP_KEEP=2)
            self.assertEqual((r["moved"], r["over"]), (3, 2))
            self.assertEqual(self.ticks(), [3, 2, 1])  # and in this order they came: the newest first
            self.assertEqual([p.name for p in order], [e[1].name for e in bk.own_entries(self.cfg())])
            self.assertEqual([x["name"] for x in self.w().backups()["backups"]], [p.name for p in order])
            self.made(4, now, self.backups, BACKUP_KEEP=2)
            self.assertEqual(self.ticks(), [4, 3])
            shutil.rmtree(self.backups)
            self.backups.mkdir()
        named = lambda t, h: time.strftime("%Y-%m-%d_%H-%M-%S", time.gmtime(t + h * 3600)) + "_hourly_x"
        a, b, c = named(now - 9000, 10), named(now - 8000, -5), named(now - 7000, 0)
        for n, t in ((a, now - 9000), (b, now - 8000), (c, now - 7000)):
            os.utime(self.archive("", n, meta=False), (t, t))
        self.assertEqual(self.move(BACKUP_KEEP=2)[0]["over"], 2)
        self.assertEqual([e[0] for e in bk.own_entries(self.cfg())], [c, b, a])
        self.assertEqual(sorted(quiet(bk.prune, self.cfg(BACKUP_KEEP=1))[0]), sorted([a, b]))

    def test_how_many_are_over_the_number_to_keep(self):
        """An old one with the later name (another time zone) is still older than the one made in the new folder."""
        self.zone("XXX-10")
        self.made(1, time.time() - 60, self.old)
        self.zone("XXX+5")
        self.made(2, time.time(), self.backups)
        self.tidy()
        self.assertEqual(bk.old_backups(self.cfg(BACKUP_KEEP=2))["over"], 1)
        self.assertEqual(self.move(BACKUP_KEEP=2)[0]["over"], 1)
        self.made(3, time.time(), self.backups, BACKUP_KEEP=2)
        self.assertEqual(self.ticks(), [3, 2])

    def test_new_backups_before_the_move(self):
        """The first backups in the new folder, before the old ones are moved here: newer than those, also when a clock was
        ahead for them and nothing else says so (1.1.0), and with names those do not have."""
        now = time.time()
        first = self.made(1, now, self.old)
        self.made(2, now + 5 * 365 * 86400, self.old)
        (Path(self.tmp.name) / "state.json").unlink()
        again = self.made(3, now, self.backups)
        self.assertNotEqual(again, first)
        r, _ = self.move()
        self.assertEqual((r["moved"], r["left"]), (2, []))
        self.assertEqual(self.ticks(), [3, 2, 1])

    def test_a_record_that_is_left_of_another_one(self):
        for meta in (True, False):
            n = f"2026-12-20_10-00-0{int(meta)}_hourly__autosave_0"
            old = self.archive("main", n, meta=meta)
            left = bk.meta_path(self.backups / "main" / old.name)
            left.parent.mkdir(exist_ok=True)
            bk.write_json(left, {"order": 9e9})
            before = bk.entry_order(bk.entries(self.old / "main")[0])
            self.assertEqual(self.move()[0]["moved"], 1)
            e = [e for e in bk.entries(self.backups / "main") if e[0] == n][0]
            self.assertEqual(bk.entry_order(e), before)
            self.assertEqual(left.exists(), meta)

    def test_the_same_one_is_there_without_its_time(self):
        """Copied by hand, by something that does not keep the time of a file: an archive of 1.0 has only that."""
        t = time.time() - 7200
        n = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(t)) + "_hourly_x"
        for root in (self.old, self.backups):
            p = self.archive("", n, root=root, meta=False)
        os.utime(p, None)
        os.utime(self.old / p.name, (t, t))
        self.assertEqual(self.move()[0]["moved"], 1)
        self.assertEqual(round(bk.entry_order(bk.entries(self.backups)[0])), round(t))

    def test_half_backups_in_the_old_folder(self):
        """What a killed backup left there before Backups pointed elsewhere: gone a day later, with its small record."""
        for n, age in (("a", 2), ("b", 0)):
            p = self.old / "main" / f".{n}.partial"
            p.mkdir(parents=True)
            (p.parent / f".{n}.meta.json").write_text("{}")
            os.utime(p, (time.time() - age * 86400,) * 2)
        KeeperSteps.keeper(self).clear_partials()
        self.assertEqual(self.everything(self.old), ["main", "main/.b.meta.json", "main/.b.partial"])

    def test_room_while_a_restore_waits(self):
        """The backup it was asked of is not deleted meanwhile, so one more has to fit."""
        for h in (1, 2):
            self.archive("main", f"2026-12-20_0{h}-00-00_hourly__autosave_0", size=100, root=self.backups)
        m = bk.MoveBackups(self.cfg(BACKUP_KEEP=2, BACKUP_ACTIVITY="off"))
        with mock.patch.object(bk, "same_disk", lambda a, b: False):
            before = m.to_come(100, 50, "")
            self.w().put_request({"action": "restore", "backup": "main/2026-12-20_01-00-00_hourly__autosave_0", "when": "idle"})
            self.assertEqual(m.to_come(100, 50, ""), before + 100)

    def test_a_folder_backup_that_loses_a_file_meanwhile(self):
        """Somebody else removes files of the new copy after it got its name (a clean-up that began before): the old one
        is not deleted."""
        src = self.plain("main", "2026-12-20_09-00-00_manual__autosave_0")
        want = self.whole(self.old)
        real = bk.rename_new

        def rename(a, b):
            real(a, b)
            if Path(b).name.endswith(".moved") or Path(a).name.endswith(".moving") and self.when == "early":
                (self.backups / "main" / src.name / "_autosave_0.server").unlink(missing_ok=True)
        for self.when in ("early", "late"):
            with mock.patch.object(bk, "rename_new", rename):
                r, _ = self.move()
            self.assertEqual((r["moved"], self.whole(self.old)), (0, want))
            self.assertTrue(r["stopped"])
            shutil.rmtree(self.backups / "main")

    def test_the_keeper_cleans_up_during_a_move(self):
        want = self.some()
        real = bk.MoveBackups.copy

        def copy(m, src, tmp, have):
            real(m, src, tmp, have)
            (tmp.parent / ".x.partial").mkdir()
            KeeperSteps.keeper(self).clear_partials()
            self.assertTrue(tmp.exists())
        with mock.patch.object(bk.MoveBackups, "copy", copy):
            r, _ = self.move()
        self.assertEqual((r["moved"], self.whole(self.backups)), (4, want))

    def test_a_backup_without_the_lock_during_a_move(self):
        """`now update` takes no lock and prunes: moved ones may go (the keep rule), nothing else."""
        for h in range(4):
            self.archive("main", f"2026-12-20_0{h}-00-00_hourly__autosave_0")
        real = bk.MoveBackups.drop

        def drop(m, *a):
            quiet(bk.cmd_now, self.cfg(), "update")
            real(m, *a)
        with mock.patch.object(bk.MoveBackups, "drop", drop):
            r, _ = self.move(BACKUP_KEEP=2)
        names = {k for d in (self.old, self.backups) for k in self.whole(d) if "hourly" in k}
        self.assertLessEqual({f"main/2026-12-20_0{h}-00-00_hourly__autosave_0.tar.zst" for h in (2, 3)}, names)
        self.assertEqual(r["left"], [])

    def test_copies_that_do_not_match(self):
        want = self.some()
        real = bk.Sink.write
        with mock.patch.object(bk.Sink, "write", lambda s, b: real(s, b"X" + bytes(b)[1:])):
            r, _ = self.move()
        self.assertEqual((r["moved"], {x["why"] for x in r["left"]}), (0, {"its copy did not match, so the old one stays"}))
        self.assertEqual((self.whole(self.old), self.whole(self.backups)), (want, {}))
        self.assertEqual(self.everything(self.backups), ["main", "two"])

    def test_disk_errors(self):
        want = self.some()
        for code, stops in ((bk.errno.ENOSPC, True), (bk.errno.EIO, False)):
            with mock.patch.object(bk.Sink, "write", mock.Mock(side_effect=OSError(code, "no"))):
                r, _ = self.move()
            self.assertEqual((r["moved"], bool(r["stopped"]), bool(r["left"])), (0, stops, not stops))
            self.assertEqual((self.whole(self.old), self.whole(self.backups)), (want, {}))

    def small_disk(self, total, floor):
        """The new folder on a disk of its own of TOTAL bytes that keeps FLOOR free; backups get a name each."""
        n = iter(range(10 ** 6))
        for name, fn in (("free_bytes", lambda p: total - sum(bk.size_of(e[1]) for _, f in bk.save_folders(self.backups)[0]
                                                              for e in bk.entries(f))),
                         ("disk_bytes", lambda p: total), ("backups_floor", lambda total: floor),
                         ("same_disk", lambda a, b: False),
                         ("backup_name", lambda reason, stem, when=None: "2026-12-21_{:02}-{:02}-00_{}_{}".format(
                             *divmod(next(n), 60), reason, stem))):
            p = mock.patch.object(bk, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_backups_go_on_after_a_move_that_ran_out_of_room(self):
        """Not only the next one: only the running save's own backups are deleted for new ones, so all it keeps must fit."""
        env = dict(BACKUP_COMPRESSION=0, BACKUP_ACTIVITY="off")
        self.save(size=100_000)
        size = bk.size_of(self.backups / "main" / quiet(bk.backup_set, self.cfg(**env), "hourly", "_autosave_0")[0])
        self.small_disk(0, 0)
        for whose, keep, moves in (("gone-save", 3, 3), ("gone-save", 6, 3), ("", 3, 3), ("main", 3, 6), ("main", 6, 8)):
            shutil.rmtree(self.old)
            shutil.rmtree(self.backups)
            self.backups.mkdir()
            for h in range(8):
                self.archive(whose, f"2026-12-20_0{h}-00-00_hourly__autosave_0", size=size)
            bk.write_json(self.data / ".world-state.json", {"active": "main"})  # those of 1.0 belong to no save
            # What the running save fills (keep, an update backup, one before the oldest goes), and 3 backups and a half.
            total = 1000 + int(size * (keep + 2 + 3.5))
            with mock.patch.object(bk, "disk_bytes", lambda p: total), mock.patch.object(bk, "backups_floor", lambda x: 1000), \
                    mock.patch.object(bk, "free_bytes", lambda p, free=bk.free_bytes: total + free(p)):
                r, _ = self.move(BACKUP_KEEP=keep, **env)
                self.assertEqual((r["moved"], bool(r["stopped"])), (moves, moves < 8), (whose, keep))
                if r["stopped"]:
                    self.assertIn(f"(Backups to keep: {keep})", r["stopped"])
                for n in range(keep + 4):
                    name, err = quiet(bk.backup_set, self.cfg(BACKUP_KEEP=keep, **env), "update" if n == 2 else "hourly",
                                      "_autosave_0")
                    self.assertTrue(name, (whose, keep, n, err))
            self.assertEqual(len(self.whole(self.old)), 8 - moves)

    def test_room_on_one_disk(self):
        """Both folders on one disk: a move takes nothing, so room for the next backup is enough. Not when only the
        device number says so: all shares of Unraid have the same one."""
        m = bk.MoveBackups(self.cfg(BACKUP_KEEP=4, BACKUP_ACTIVITY="on"))
        for major, same, want in ((8, True, 100), (0, True, 900), (8, False, 900)):
            with mock.patch.object(bk.os, "major", lambda dev: major), mock.patch.object(bk, "same_disk", lambda a, b: same):
                self.assertEqual(m.to_come(100, 50, ""), want)  # 4, 3 after big changes, an update, one more
        self.archive("main", "2026-12-20_10-00-00_update__autosave_0", size=40, root=self.backups)
        self.archive("main", "2026-12-20_09-00-00_update__autosave_0", size=40, root=self.backups)  # goes at the next one
        with mock.patch.object(bk, "same_disk", lambda a, b: False):
            self.assertEqual([m.to_come(100, 50, x) for x in ("", "hourly", "update")], [860, 810, 860])

    def test_a_record_that_cannot_be_written(self):
        """The old backup stays with its record; the next move ends it."""
        p = self.archive("main", "2026-12-20_10-00-00_hourly__autosave_0")
        want, real = self.whole(self.old), bk.rename_new

        def rename(a, b):
            if Path(b).name.endswith(".meta.json"):
                raise OSError(self.code, "no")
            real(a, b)
        for self.code in (bk.errno.ENOSPC, bk.errno.EIO):
            with mock.patch.object(bk, "rename_new", rename):
                r, _ = self.move()
            self.assertEqual((r["moved"], bool(r["stopped"]), len(r["left"])), (0, *((True, 0) if self.code == bk.errno.ENOSPC else (False, 1))))
            self.assertEqual((self.whole(self.old), bk.meta_path(p).exists()), (want, True))
            self.assertEqual(self.everything(self.backups), ["main", f"main/{p.name}"])
        self.assertEqual(self.move()[0]["moved"], 1)
        self.assertEqual(bk.read_json(bk.meta_path(self.backups / "main" / p.name))["game_tick"], 5000)
        self.assertEqual(self.everything(self.old), [])

    def test_a_record_that_cannot_be_read(self):
        """The backup moves; the record, which is nowhere else, stays, also at the next move."""
        p = self.archive("main", "2026-12-20_10-00-00_hourly__autosave_0")
        real = bk.Path.read_bytes

        def read(path):  # not chmod: root reads those too, and CI runs this file as root in the image
            if path.name == bk.meta_path(p).name:
                raise PermissionError(13, "no")
            return real(path)
        with mock.patch.object(bk.Path, "read_bytes", read):
            self.assertEqual([self.move()[0]["moved"] for _ in range(2)], [1, 0])
        self.assertEqual(self.everything(self.old), ["main", f"main/{bk.meta_path(p).name}"])
        (self.backups / "main" / p.name).unlink()  # its backup is gone: so may the record
        self.move()
        self.assertEqual(self.everything(self.old), [])

    def test_two_servers_with_one_backups_folder(self):
        """A start or a move of the other server leaves this one's working copies alone; its own go at its next start."""
        want = self.some()
        other = Path(self.tmp.name) / "other"
        for d in ("data", "old"):
            (other / d).mkdir(parents=True)
        real, seen = bk.MoveBackups.copy, []

        def copy(m, src, tmp, have):
            real(m, src, tmp, have)
            if m.old == self.old:
                shutil.copytree(self.old, other / "old", dirs_exist_ok=True)  # backups with the same names
                env = dict(DSP_DATA=other / "data", DSP_OLD_BACKUPS=other / "old")
                quiet(bk.move_tidy, self.cfg(**env))
                seen.append(self.move(**env)[0])
                self.cfg(DSP_DATA=self.data, DSP_OLD_BACKUPS=self.old)
                self.assertTrue(m.there(tmp, have))
        with mock.patch.object(bk.MoveBackups, "copy", copy):
            r, _ = self.move()
        self.assertEqual(len(seen), 1)  # the other one was first with all of them; the rest here were equal by then
        self.assertEqual((seen[0]["moved"], r["moved"], [x["why"] for x in r["left"]]),
                         (4, 3, ["the new folder has another backup with this name"]))
        self.assertEqual(self.whole(self.backups), want)
        self.assertIsNotNone(bk.old_backups(self.cfg()))  # an equal one: still offered, and the next move ends it
        self.assertEqual((self.move()[0]["moved"], self.whole(self.old)), (1, {}))
        mine, theirs = (self.backups / "main" / f".2026-12-20_10-00-00_hourly_x.{x * 8}.moving" for x in "ab")
        for p in (mine, theirs):
            p.mkdir()
        bk.write_json(self.data / ".move.json", {"copies": [str(mine)]})
        self.tidy()
        self.assertEqual((mine.exists(), theirs.exists(), (self.data / ".move.json").exists()), (False, True, False))

    def test_what_cannot_be_moved_is_not_offered_again(self):
        name = "2026-12-20_10-00-00_hourly__autosave_0"
        self.archive("main", name)
        self.archive("main", name, root=self.backups).write_bytes(b"x" * 5000)
        odd = self.plain("main", "2026-12-16_10-00-00_hourly__autosave_0")
        (odd / "sub").mkdir()
        self.archive("two", name)
        self.tidy()
        got = bk.old_backups(self.cfg())
        self.assertEqual((got["count"], got["stay"]), (3, []))  # not tried yet
        self.assertEqual(self.move()[0]["moved"], 1)
        for _ in range(2):
            got = bk.old_backups(self.cfg())
            self.assertEqual((got["count"], got["size"], got["over"], got["stay"]), (0, 0, 0, [
                {"name": f"main/{name}", "why": "the new folder has another backup with this name"},
                {"name": f"main/{odd.name}", "why": "it holds something that is not a plain file"}]))
            self.tidy()  # a start keeps that
        self.archive("two", name.replace("_10-", "_11-"))  # a new one is offered, alone
        got = bk.old_backups(self.cfg())
        self.assertEqual((got["count"], got["size"], len(got["stay"])), (1, 5000, 2))
        (self.backups / "main" / f"{name}.tar.zst").unlink()  # what was in the way is gone: offered again
        (odd / "sub").rmdir()
        self.assertEqual((bk.old_backups(self.cfg())["count"], bk.old_backups(self.cfg())["stay"]), (3, []))
        self.assertEqual((self.move()[0]["moved"], bk.old_backups(self.cfg())), (3, None))

    def test_over_the_keep_limit(self):
        """The number told before and after is what the next backup really deletes."""
        for h in range(8):
            self.archive("main", f"2026-12-20_0{h}-00-00_{'activity' if h > 3 else 'hourly'}__autosave_0")
        self.archive("", "2026-12-01_09-00-00_start_mysave")
        for h in range(3):
            self.archive("two", f"2026-12-10_0{h}-00-00_hourly__autosave_0")
            self.archive("main", f"2026-12-21_0{h}-00-00_hourly__autosave_0", root=self.backups)
            self.archive("main", f"2026-12-19_0{h}-00-00_update__autosave_0")
        for keep in (0, 1, 2, 4, 6, 12):
            c = self.cfg(BACKUP_KEEP=keep)
            now, later = bk.over_keep(c, bk.old_items(self.old)[0])
            with tempfile.TemporaryDirectory() as d:
                shutil.copytree(self.old, d, dirs_exist_ok=True)
                shutil.copytree(self.backups, d, dirs_exist_ok=True)
                moved = {e[0] for r, e in bk.old_items(self.old)[0] if r != "two"}
                c.backup_root, c.backups = Path(d), Path(d) / "main"
                self.archive("main", "2026-12-22_00-00-00_hourly__autosave_0", root=Path(d))
                self.assertEqual(now, len(moved & set(bk.prune(c))) if keep else 0, keep)
            self.assertEqual(later, max(0, 3 - (keep - 1)) if keep else 0)
        self.cfg(BACKUP_KEEP=4)
        self.tidy()
        told = bk.old_backups(self.cfg())
        r, _ = self.move()
        self.assertEqual((r["over"], r["over_later"]), (told["over"], told["over_later"]))
        self.assertGreater(r["over"], 0)

    def test_stop_keeps_everything(self):
        want = self.some()
        for at in range(1, 12):
            m, n = bk.MoveBackups(self.cfg()), [0]
            real = m.tell

            def tell(*a, **k):
                n[0] += 1
                if n[0] == at:
                    m.cancel()
                real(*a, **k)
            m.tell = tell
            r, _ = quiet(m.run)
            self.assert_safe(want, at)
            self.assertTrue(r["cancelled"] or not self.whole(self.old), (at, r))
            self.assertFalse([p for p in self.everything(self.backups) if "moving" in p])

    def test_sigterm(self):
        self.archive("main", "2026-12-20_10-00-00_hourly__autosave_0", size=40 << 20)
        want = self.whole(self.old)
        p = subprocess.Popen([sys.executable, "-I", PATH, "world", "move-backups", "--json"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=dict(os.environ))
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.stderr.close)
        deadline = time.time() + 60
        while time.time() < deadline and not list(self.backups.glob("main/.*.moving")):
            time.sleep(0.01)
        p.send_signal(signal.SIGTERM)
        out, _ = p.communicate(timeout=60)
        out = json.loads(out)
        self.assertEqual((p.returncode, out["cancelled"], out["moved"]), (0, True, 0))
        self.assertEqual((self.whole(self.old), self.everything(self.backups)), (want, ["main"]))

    def test_one_at_a_time_and_no_data_folder(self):
        want = self.some()
        m = bk.MoveBackups(self.cfg())
        m.lock()
        with self.assertRaises(bk.Fail) as e:
            self.move()
        self.assertEqual(e.exception.code, "busy")
        self.archive("main", "2026-12-20_10-00-00_hourly_x", root=self.backups).rename(
            self.backups / "main" / ".2026-12-20_10-00-00_hourly_x.tar.zst.moving")
        bk.write_json(self.data / ".move.json", {"copies": [str(p) for p in self.backups.glob("main/.*.moving")]})
        self.tidy()  # a start while a move runs leaves its files alone
        self.assertTrue(list(self.backups.glob("main/.*.moving")))
        m.unlock()
        with mock.patch.object(bk, "backup_lock", lambda cfg: -1), self.assertRaises(bk.Fail):
            self.move()
        self.assertEqual(self.whole(self.old), want)

    def test_a_scheduled_backup_waits_for_a_move(self):
        """The worker of the keeper: with the lock held it skips its backup, unless a move runs; then it waits, goes
        first at the move's next backup, and takes the autosave there is by then."""
        self.some()
        m = bk.MoveBackups(self.cfg())
        m.lock()
        m.take()
        old = bk.identity(bk.read_header(self.saves / "_autosave_0.dsv"))
        job = Path(self.tmp.name) / "job.json"
        job.write_text(json.dumps({"reason": "hourly", "stem": "_autosave_0", "identity": old}))
        code = ("import importlib.machinery, importlib.util\n"
                f"l = importlib.machinery.SourceFileLoader('b', {PATH!r})\n"
                "b = importlib.util.module_from_spec(importlib.util.spec_from_loader('b', l)); l.exec_module(b)\n"
                "b.POLL_S = 0.1; b.free_bytes = lambda p: 500 * b.GB; b.lower_priority = lambda: None\n"
                f"b.finish(b.worker(b.Config(), {str(job)!r}))\n")
        p = subprocess.Popen([sys.executable, "-c", code], env=dict(os.environ), stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 60
        while time.time() < deadline and not bk.flock_held(self.data / ".backup.wait"):
            time.sleep(0.02)
        self.assertIsNone(p.poll())
        self.save(tick=9000, utc=638000009000000000)  # the game wrote its next autosave meanwhile
        m.release()
        m.take()  # the move's next one: the waiting backup was first
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("waits for the one under way", err)
        made = [e for e in bk.entries(self.backups / "main") if e[2] == "hourly"]
        self.assertEqual(len(made), 1, err)
        self.assertEqual(bk.read_json(bk.meta_path(made[0][1]))["game_tick"], 9000)
        m.release()
        m.unlock()
        self.assertFalse(bk.wait_for_move(self.cfg(), {"stem": "_autosave_0"}))  # no move: skipped, as ever

    def test_other_folders_in_the_new_place_do_not_matter(self):
        """Backups may be a share with other files: a folder the server may not read does not stop the move."""
        self.some()
        for n in ("other", "Another App", "lost+found"):
            (self.backups / n).mkdir(mode=0)
        try:
            r, _ = self.move()
            self.assertEqual((r["moved"], r["left"]), (4, []))
        finally:
            for n in ("other", "Another App", "lost+found"):
                (self.backups / n).chmod(0o700)


if __name__ == "__main__":
    unittest.main()
