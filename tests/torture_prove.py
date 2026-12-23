#!/usr/bin/env python3
"""Checks tests/torture_backup.py itself: takes one safety step at a time out of a copy of bin/dsp-backup (WITHOUT)
and runs scenarios until one fails. A copy that is not caught means the runner cannot see that kind of mistake.
Run it after a change to the runner; it takes about 20 minutes. bin/dsp-backup itself is never changed.

  python3 tests/torture_prove.py [--jobs 4] [--count 500] [--seed 1] [--only TEXT] [--dsp-backup PATH]
  --count N   give up on a copy after N scenarios; --only TEXT: the ones whose name holds TEXT

Then the same numbers run with nothing taken out, and none may fail. So a scenario that fails on a copy fails because of
what the copy lacks; it is also run once more, to see that its number replays the failure."""
import argparse
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import torture_backup as torture  # noqa: E402

# (what is missing, [(text of dsp-backup, what takes its place)]); each text is there exactly once.
WITHOUT = [
    ("a backup is written under its final name at once",
     [('    partial = cfg.backups / f".{final.name}.partial"\n', "    partial = final\n")]),
    ("what a killed backup left is taken for a whole one",
     [('        for p in self.cfg.backups.glob(".*.partial") if self.cfg.backups.is_dir() else []:\n'
       "            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)",
       '        for p in self.cfg.backups.glob(".2*.partial") if self.cfg.backups.is_dir() else []:\n'
       '            os.replace(p, p.with_name(p.name[1:-len(".partial")]))')]),
    ("one backup too many is deleted",
     [('reason != "update" and kept < cfg.keep:', 'reason != "update" and kept < cfg.keep - 1:')]),
    ("the oldest backup is deleted before the new one is written",
     [('    folder = cfg.backups / f".stage-{stem}.partial" if staged else None\n',
       '    folder = cfg.backups / f".stage-{stem}.partial" if staged else None\n'
       "    cfg.keep -= 1\n    prune(cfg)\n    cfg.keep += 1\n")]),
    ("the number to keep counts the backups of all saves together",
     [("    for name, path, reason, _ in own_entries(cfg):", "    for name, path, reason, _ in [x[2] for x in all_entries(cfg)]:")]),
    ("a save that changes while it is read is backed up anyway",
     [("        if self.st is not None:\n            now = os.fstat", "        if False:\n            now = os.fstat"),
      ('def unchanged(opened):\n', 'def unchanged(opened):\n    return ""\n')]),
    ("a restore does not back up the running save first", [("    if newest and cfg.on:\n", "    if False:\n")]),
    ("a damaged backup is restored", [("    if want != seen:\n", "    if False:\n"),
                                      ("P.checksum_flag: 1", "P.checksum_flag: 0")]),
    ("a restore over a save deletes what was there",
     [("os.replace(p, hold / p.name)  # the .dsv first", "p.unlink()  # the .dsv first")]),
    ("a restore over a save that was cut short is not finished",
     [('            if wid == a or wid in busy or not hold.is_dir():\n', "            if True:\n")]),
    ("a switch does not write down how far it got",
     [('        req["journal"]["step"] = step\n        self.put_request(req)\n', '        req["journal"]["step"] = step\n')]),
    ("a switch puts saves with names of their own with the old autosaves",
     [('            kept = [s for s in kept if not s.startswith("_") and not s.startswith("restored-")]\n',
       "            kept = []\n")]),
    ("a backup does not wait for a switch", [("            w.lock(0.0)\n", "            pass\n"),
                                             ("        if w.active() != cfg.world:\n", "        if False:\n")]),
    ("a save that was cut short is loaded",
     [("        why = why_not(read_header(p))\n        if not why:\n            best", "        why = why_not(read_header(p))\n"
       "        if True:\n            best")]),
    ("an exit save that was cut short replaces the good one",
     [("    why = why_not(read_header(dsv))\n    if why:\n        return f\"Saves: {LAST_EXIT} is",
       "    why = why_not(read_header(dsv))\n    if False:\n        return f\"Saves: {LAST_EXIT} is")]),
    ("a deleted save does not go to the trash", [("            os.rename(src, dst)\n        log(f\"Saves: moved the save",
                                                  "            shutil.rmtree(src)\n        log(f\"Saves: moved the save")]),
    ("the save the game writes while closing, without the players, is loaded",
     [('    if newest.name != "_autosave_errored.dsv":\n        return newest\n', "    return newest\n")]),
    ("a restore leaves out the players",
     [("        for p in parts:\n            target =", '        for p in parts:\n            if p.suffix == ".server":\n'
       "                continue\n            target =")]),
    ("an import is copied under its final name",
     [('        stage = self.dir / f".import-{wid}-{os.getpid()}"\n', "        stage = self.dir / wid\n"),
      ('                if (self.dir / wid).exists():\n                    raise Fail("exists", f"there is a save {wid} already")\n'
       "                os.rename(stage, self.dir / wid)\n                fsync_dir(self.dir)\n", "                pass\n")]),
    ("two commands change the saves at the same time",
     [("                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait is None else fcntl.LOCK_NB))\n", "")]),
    ("the room to keep free is not looked at",
     [("    if free_b - size < backups_floor(disk_backups):\n", "    if False:\n")]),
]
# The move has more than one guard against most mistakes; both go then, or the other one does its work.
WITHOUT_MOVE = [
    ("move: the old backup is renamed before the copy is made",
     [("                    self.copy(src, tmp, have)\n                    rename_new(tmp, dst)\n",
       "                    away = src.with_name(f\"away-{src.name}\")\n                    src.rename(away)\n"
       "                    self.copy(away, tmp, have)\n                    rename_new(tmp, dst)\n"
       "                    away.rename(src)\n")]),
    ("move: the copy is made under its final name",
     [('folder / f".{src.name}{MOVING}"', "folder / src.name"),
      ("                    rename_new(tmp, dst)\n", '                    tmp = tmp.with_name("no-such-file")\n')]),
    ("move: the same folder by another way is not noticed",
     [("            p.unlink(missing_ok=True)\n        return found\n", "            p.unlink(missing_ok=True)\n        return False\n"),
      ("        if not sure or changed:\n", "        if changed:\n")]),
    ("move: another backup of the same name counts as the same one",
     [('        """DST (there already) is the same backup as SRC, byte for byte."""\n',
       '        """DST (there already) is the same backup as SRC, byte for byte."""\n        return True\n'),
      ("                    if not stat.S_ISREG(st.st_mode) or st.st_size != size or", "                    if False and")]),
    ("move: the backup loses its time",
     [("                os.utime(to, ns=(want[1], want[1]))\n", ""), ("            os.utime(tmp, ns=(t, t))\n", "")]),
    ("move: the old folders are deleted with what is left in them",
     [("                    folder.rmdir()\n", "                    shutil.rmtree(folder)\n")]),
]


def change(text, changes, what):
    for old, new in changes:
        if text.count(old) != 1:
            raise SystemExit(f"\"{what}\" does not fit this dsp-backup any more: its text is there {text.count(old)} times:\n{old}")
        text = text.replace(old, new)
    return text


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dsp-backup", default=str(Path(__file__).resolve().parent.parent / "bin" / "dsp-backup"))
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    text = Path(a.dsp_backup).read_text()
    steps = list(WITHOUT)
    if "def move_one(" in text:
        steps += WITHOUT_MOVE
    else:
        print("This dsp-backup does not move old backups yet; the steps of the move are left out.")
    steps = [x for x in steps if a.only in x[0]]
    bodies = [change(text, changes, name) for name, changes in steps]  # all of them fit, before the long part
    base, missed, most = Path(tempfile.mkdtemp(prefix="dsp-prove-")), [], 0

    def run(body, seed=a.seed, count=a.count):
        path = base / "dsp-backup"
        path.write_text(body)
        t0 = time.monotonic()
        ran, failed, _ = torture.run_many(torture.Program(path), base / "scenarios", seed, count, jobs=a.jobs, max_failures=1)
        for f in failed:
            shutil.rmtree(f[2])
        return ran, failed, time.monotonic() - t0
    try:
        for (name, _), body in zip(steps, bodies):
            ran, failed, s = run(body)
            number, why = failed[0][:2] if failed else (0, "")
            if not failed or why.startswith("the runner itself"):  # a mistake in the runner proves nothing
                missed.append(name)
                print(f"MISSED  {name}\n        after {ran} scenarios, {s:.0f} s" + (f"; number {number}: {why}" if why else ""), flush=True)
                continue
            most = max(most, max(f[0] for f in failed) - a.seed + 1)
            again = run(body, number, 1)[1]
            same = "again the same" if again and again[0][1][:12] == why[:12] else \
                f"again: {again[0][1][:150]}" if again else "NOT AGAIN when its number was run once more"
            print(f"caught  {name}\n        in {ran} scenarios, {s:.0f} s; number {number}: {why[:150]}\n        {same}", flush=True)
        ran, failed, s = run(text, count=most)
        if failed:
            print(f"With nothing taken out number {failed[0][0]} fails too, so this proves nothing: {failed[0][1]}")
            return 1
        print(f"nothing taken out: the same {ran} scenarios, {s:.0f} s, nothing was lost")
    finally:
        shutil.rmtree(base)
    print(f"{len(missed)} not noticed." if missed else "Every step that was taken out was noticed.")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
