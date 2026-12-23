#!/usr/bin/env python3
"""Checks tests/torture_backup.py itself: takes one safety step at a time out of a copy of bin/dsp-backup (WITHOUT)
and runs scenarios until one fails. A copy that is not caught means the runner cannot see that kind of mistake.
Run it after a change to the runner; it takes about 20 minutes. bin/dsp-backup itself is never changed.

  python3 tests/torture_prove.py [--jobs 4] [--count 500] [--seed 1] [--only TEXT] [--dsp-backup PATH]
  --count N   give up on a copy after N scenarios; --only TEXT: the ones whose name holds TEXT

A dsp-backup without `world move-backups` gets a small stand-in for it (MOVE), written after its description, so the
scenarios of the move are checked too; with the real one, the steps of the stand-in are left out."""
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

MOVE = '''
def move_backups(cfg):
    old, new, left, moved, size = Path(os.environ["DSP_OLD_BACKUPS"]), cfg.backup_root, [], 0, 0

    def inside(a, b):
        return a == b or b in a.parents

    def term(*_):
        raise Stop("cancelled")
    signal.signal(signal.SIGTERM, term)
    a, b = old.resolve(), new.resolve()
    if not old.is_dir() or not new.is_dir() or inside(a, b) or inside(b, a):
        raise Fail("refused", "the two folders are not apart")
    for x, y in ((new, old), (old, new)):
        probe = x / f".probe-{os.urandom(8).hex()}.partial"
        probe.write_text("")
        try:
            if any(probe.name in names for _, _, names in os.walk(y)):
                raise Fail("refused", "both paths are the same folder")
        finally:
            probe.unlink()

    def same(p, q):
        if p.is_dir() != q.is_dir():
            return False
        if p.is_dir():
            return {x.name: file_sha(x) for x in p.iterdir()} == {x.name: file_sha(x) for x in q.iterdir()}
        return file_sha(p) == file_sha(q)
    folders = [old] + [d for d in old.iterdir() if d.is_dir() and not d.is_symlink()
                       and WORLD_ID.fullmatch(d.name) and not NAME.match(d.name)]
    for d in folders:  # moved, but not deleted yet, when a move was cut short
        for p in d.glob(".moved-*"):
            back = p.with_name(p.name[len(".moved-"):])
            there = new / back.relative_to(old)
            try:
                whole = bool(unpack(cfg, p, None))
            except (SystemExit, ValueError):
                whole = False
            if back.exists() or there.exists() or not whole:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
            else:
                os.replace(p, back)
    found = sorted((e for d in folders for e in entries(d) if not e[1].is_symlink()), key=lambda e: e[3], reverse=True)
    for name, src, _, _ in found:
        dst = new / src.relative_to(old)
        partial = dst.with_name(f".{dst.name}.partial")
        fd = os.open(cfg.data / ".backup.lock", os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            n = size_of(src)
            if dst.exists():
                if not same(src, dst):
                    left.append({"name": name, "why": "another backup of that name is there"})
                    continue
            else:
                if free_bytes(new) - n < backups_floor(disk_bytes(new)):
                    left.append({"name": name, "why": "no room"})
                    break
                dst.parent.mkdir(exist_ok=True)
                shutil.rmtree(partial, ignore_errors=True) if partial.is_dir() else partial.unlink(missing_ok=True)
                if src.is_dir():
                    partial.mkdir()
                    for p in src.iterdir():
                        copy_verified(p, partial / p.name)
                    shutil.copystat(src, partial)
                else:
                    copy_verified(src, partial)
                os.replace(partial, dst)
                fsync_dir(dst.parent)
            if meta_path(src).exists():
                shutil.copy2(meta_path(src), meta_path(dst))
            aside = src.with_name(f".moved-{src.name}")
            os.replace(src, aside)
            if not dst.exists():
                os.replace(aside, src)
                raise Fail("refused", "both paths are the same folder")
            shutil.rmtree(aside) if aside.is_dir() else aside.unlink()
            meta_path(src).unlink(missing_ok=True)
            moved, size = moved + 1, size + n
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True) if partial.is_dir() else partial.unlink(missing_ok=True)
            raise
        finally:
            os.close(fd)
    for d in folders[1:]:
        if not any(d.iterdir()):
            d.rmdir()
    return {"moved": moved, "bytes": size, "left": left}


'''
MOVE_IN = [("def status_reloaded(", MOVE + "def status_reloaded("),
           ("  dismiss                               close", "  move-backups                          stand-in\n"
            "  dismiss                               close"),
           ('        if c == "dismiss":', '        if c == "move-backups":\n            try:\n'
            '                return out(move_backups(cfg), "Moved")\n            except Stop:\n                return 1\n'
            '        if c == "dismiss":')]

# (what is missing, [(text of dsp-backup, what takes its place)]); each text is there exactly once.
WITHOUT = [
    ("a backup is written under its final name at once",
     [('    partial = cfg.backups / f".{final.name}.partial"\n', "    partial = final\n")]),
    ("what a killed backup left is taken for a whole one",
     [("            if left and (p.parent == root or WORLD_ID.fullmatch(p.parent.name)):\n"
       "                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)",
       '            if p.name.startswith(".2"):\n'
       '                os.replace(p, p.with_name(p.name[1:-len(".partial")]))')]),
    ("one backup too many is deleted", [("kept < cfg.keep:", "kept < cfg.keep - 1:")]),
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
     [("            if wid == a or wid in busy:\n                continue\n            try:\n                if not hold",
       "            if True:\n                continue\n            try:\n                if not hold")]),
    ("a switch does not write down how far it got",
     [('        req["journal"]["step"] = step\n        self.put_request(req)\n', '        req["journal"]["step"] = step\n')]),
    ("a switch puts saves with names of their own with the old autosaves",
     [('            kept = [s for s in kept if not s.startswith("_") and not s.startswith("restored-")]\n',
       "            kept = []\n")]),
    ("a backup does not wait for a switch", [("            w.lock(0.0)\n", "            pass\n"),
                                             ("        if w.active() != cfg.world:\n", "        if False:\n")]),
    ("a save that was cut short is loaded", [("        why = why_not(read_header(p))\n        if not why:\n            best = with",
                                              "        why = why_not(read_header(p))\n        if True:\n            best = with")]),
    ("an exit save that was cut short replaces the good one",
     [("    why = why_not(read_header(dsv))\n    if why:\n        return f\"Saves: {LAST_EXIT} is",
       "    why = why_not(read_header(dsv))\n    if False:\n        return f\"Saves: {LAST_EXIT} is")]),
    ("a deleted save does not go to the trash", [("            os.rename(src, dst)\n        log(f\"Saves: moved the save",
                                                  "            shutil.rmtree(src)\n        log(f\"Saves: moved the save")]),
    ("the newest backup is the one with the latest name",
     [("    return sorted(have, key=lambda e: (entry_order(e), e[0]), reverse=True)\n",
       "    return sorted(have, key=lambda e: (e[3], e[0]), reverse=True)\n")]),
    ("a restore deletes the backup it is about to read", [("        if path in spare or name == asked:\n", "        if False:\n")]),
    ("an exit save whose rename was cut short stays in two parts",
     [("    rest = save_set(saves, LAST_EXIT)\n", "    return\n")]),
    ("the file of an exit save that got no .dsv goes to the exit save before",
     [("        if p.stat().st_mtime <= newest:\n", "        if True:\n")]),
    ("files of two saves are opened for one backup",
     [("        if half or now.keys() != {n for n, _, _ in out} or not all(same_file(st, now[n]) for n, _, st in out):\n",
       "        if False:\n")]),
    ("a plain backup is deleted under its own name",
     [("            os.replace(path, half)\n            shutil.rmtree(half)\n", "            shutil.rmtree(path)\n")]),
    ("what a restore that was cut short brought in stays", [("            (hold / HELD_ALL).touch()\n", "            pass\n")]),
    ("the room to keep free is not looked at",
     [("    if free_b - size < backups_floor(disk_backups):\n", "    if False:\n")]),
]
WITHOUT_MOVE = [
    ("move: the old backup goes before the copy is in place",
     [("                os.replace(partial, dst)\n                fsync_dir(dst.parent)\n",
       "                shutil.rmtree(src) if src.is_dir() else src.unlink()\n"
       "                os.replace(partial, dst)\n                src = dst\n"),
      ("            aside = src.with_name", "            if src == dst:\n                continue\n            aside = src.with_name")]),
    ("move: the copy is made under its final name",
     [('        partial = dst.with_name(f".{dst.name}.partial")\n        fd =', "        partial = dst\n        fd =")]),
    ("move: the same folder by another way is not noticed",
     [("            if any(probe.name in names", "            if False and any(probe.name in names"),
      ("            if not dst.exists():\n                os.replace(aside, src)", "            if False:\n                os.replace(aside, src)")]),
    ("move: another backup of the same name is written over",
     [("            if dst.exists():\n                if not same(src, dst):", "            if dst.exists() and same(src, dst):\n                if False:"),
      ("                os.replace(partial, dst)\n                fsync_dir(dst.parent)\n",
       "                shutil.rmtree(dst) if dst.is_dir() else None\n                os.replace(partial, dst)\n")]),
    ("move: a copy that failed counts as moved",
     [("                else:\n                    copy_verified(src, partial)\n",
       "                else:\n                    try:\n                        copy_verified(src, partial)\n"
       "                    except OSError:\n                        partial.touch()\n")]),
    ("move: the old folder is emptied at the end",
     [("    for d in folders[1:]:\n        if not any(d.iterdir()):\n            d.rmdir()\n",
       "    for d in folders[1:]:\n        shutil.rmtree(d)\n")]),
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
    if "move_backups" in text or "move-backups" in text:
        print("This dsp-backup moves old backups itself; the stand-in and its steps are left out.")
    else:
        text = change(text, MOVE_IN, "the stand-in for the move")
        steps += WITHOUT_MOVE
    base, missed = Path(tempfile.mkdtemp(prefix="dsp-prove-")), []

    def run(body):
        path = base / "dsp-backup"
        path.write_text(body)
        t0 = time.monotonic()
        ran, failed, _ = torture.run_many(torture.Program(path), base / "scenarios", a.seed, a.count, jobs=a.jobs, max_failures=1)
        for f in failed:
            shutil.rmtree(f[2])
        return ran, failed, time.monotonic() - t0
    try:
        # The same scenarios with nothing taken out first: what fails there says nothing about a missing step.
        ran, failed, s = run(text)
        if failed:
            raise SystemExit(f"dsp-backup as it is fails already, number {failed[0][0]}: {failed[0][1]}")
        print(f"nothing taken out: {ran} scenarios, {s:.0f} s, nothing was lost", flush=True)
        for name, changes in steps:
            if a.only not in name:
                continue
            ran, failed, s = run(change(text, changes, name))
            if failed:
                print(f"caught  {name}\n        in {ran} scenarios, {s:.0f} s; number {failed[0][0]}: {failed[0][1][:150]}", flush=True)
            else:
                missed.append(name)
                print(f"MISSED  {name}\n        after {ran} scenarios, {s:.0f} s", flush=True)
    finally:
        shutil.rmtree(base)
    print(f"{len(missed)} not noticed." if missed else "Every step that was taken out was noticed.")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
