#!/usr/bin/env python3
"""Offline checks for bin/dsp-backup: save headers, when an autosave counts as finished, the save set, writing,
reading and restoring backups, keeping the newest N, the disk checks, the worker's stop, and the keeper's backup
and update steps (with stand-ins for the clock, the players and dsp-mods).
Compression needs Python 3.14 (compression.zstd, as in the image); with an older Python those checks are skipped.
Usage: python3 tests/test_backup.py"""
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.dont_write_bytecode = True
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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.saves, self.backups = base / "Save", base / "backups"
        self.saves.mkdir()
        self.backups.mkdir()
        self.env = {"DSP_SAVES": str(self.saves), "DSP_BACKUPS": str(self.backups),
                    "DSP_BACKUP_STATE": str(base / "state.json"), "BACKUP_COMPRESSION": "2", "BACKUP_KEEP": "12"}
        self.old_env = dict(os.environ)
        os.environ.update(self.env)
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

    def test_entries_match_kind(self):
        self.make("2026-12-01_10-00-00_hourly_x", kind="dir")
        (self.backups / "2026-12-01_10-00-01_hourly_y.tar.zst").mkdir()  # a folder named like an archive
        self.assertEqual([e[0] for e in bk.entries(self.backups)], ["2026-12-01_10-00-00_hourly_x"])


class Disk(Base):
    @needs_zstd
    def test_warning(self):
        cfg = self.cfg(BACKUP_KEEP=12)
        self.assertEqual(bk.space_warning(cfg, 860_000_000, free=50 * bk.GB), "")
        w = bk.space_warning(cfg, 860_000_000, free=12 * bk.GB)
        self.assertEqual(w, "Backups: 12 backups of about 559 MB need about 6.7 GB; the backups disk has 12.0 GB "
                            "free. Keep fewer, or point Backups at a bigger disk.")
        # Matthew's 12.5 GB save with 12 kept: about 98 GB before the first backup tells better.
        self.assertIn("need about 97.9 GB", bk.space_warning(cfg, 12_553_308_761, free=60 * bk.GB))
        # Plain copies (0) count the whole save.
        self.assertIn("about 860 MB", bk.space_warning(self.cfg(BACKUP_COMPRESSION=0), 860_000_000, free=1 * bk.GB))
        self.assertEqual(bk.space_warning(self.cfg(BACKUP_KEEP=0), 860_000_000, free=0), "")
        # A small disk with small saves: no warning just because the disk has less than 10 GB.
        self.assertEqual(bk.space_warning(cfg, 200_000, free=6.9 * bk.GB), "")
        # Once a backup exists, its size is the estimate, and what our backups use counts as free.
        (self.backups / "2026-12-01_10-00-00_hourly_x.tar.zst").write_bytes(b"x" * 1000)
        self.assertEqual(bk.space_warning(self.cfg(BACKUP_KEEP=12), 860_000_000, free=10 * bk.GB + 12000), "")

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
        new, err = quiet(bk.restore, bk.Config(), name[: -len(".tar.zst")])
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
        self.assertEqual(again, f"{new}-2")
        with self.assertRaises(SystemExit) as ctx:
            quiet(bk.restore, bk.Config(), "2026-01-01_00-00-00_hourly_nothing")
        self.assertIn("no backup named", str(ctx.exception))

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
        self.assertEqual(sorted(p.name for p in self.backups.iterdir()), [name])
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
        link = tarfile.TarInfo("x.dsv")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        self.refused(self.archive([(link, None)], good), "not a plain file")
        self.refused(self.archive([self.file("x.dsv", b"abd")], good), "does not match")
        self.refused(self.archive([self.file("x.dsv"), self.file("y.server")], dict(good, files=dict(
            good["files"], **{"y.server": {"size": 3, "sha256": good["files"]["x.dsv"]["sha256"]}}))), "not one save set")
        self.refused(self.archive([self.file("x.dsv")]), "no readable backup.json")
        path = self.archive([self.file("x.dsv")], good)
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        path.write_bytes(bytes(data))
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
            k.last_at = self.now[0]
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


if __name__ == "__main__":
    unittest.main()
