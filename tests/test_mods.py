#!/usr/bin/env python3
"""Offline checks for bin/dsp-mods, against a made-up Thunderstore. Usage: python3 tests/test_mods.py"""
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
_path = str(Path(__file__).resolve().parent.parent / "bin" / "dsp-mods")
_loader = importlib.machinery.SourceFileLoader("dsp_mods", _path)
mods = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_mods", _loader))
_loader.exec_module(mods)
REAL_GET = mods.get  # Build swaps in a made-up Thunderstore


def package(files, deps=(), manifest=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if manifest:
            z.writestr("manifest.json", "﻿" + json.dumps({"name": "x", "dependencies": list(deps)}))
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


STORE = {
    "nebula-NebulaMultiplayerMod-0.9.27": package(
        {"NebulaPatcher.dll": "n", "icon.png": "i"},
        ["xiaoye97-BepInEx-5.4.17", "nebula-NebulaMultiplayerModApi-2.1.0"]),
    "nebula-NebulaMultiplayerMod-0.9.28": package({"NebulaPatcher.dll": "n28"}, ["xiaoye97-BepInEx-5.4.17"]),
    "nebula-NebulaMultiplayerModApi-2.1.0": package({"plugins/NebulaAPI.dll": "a"}, ["xiaoye97-BepInEx-5.4.17"]),
    "xiaoye97-BepInEx-5.4.17": package({
        "BepInExPack/winhttp.dll": "w", "BepInExPack/doorstop_config.ini": "d",
        "BepInExPack/BepInEx/core/BepInEx.dll": "b", "BepInExPack/BepInEx/config/BepInEx.cfg": "c"}),
    "some-Extra-1.0.0": package({"BepInEx/plugins/Extra.dll": "e", "config/extra.cfg": "cfg", "patchers/p.dll": "p"}),
    "evil-Mod-1.0.0": package({"../../outside.txt": "x"}),
    "no-Loader-1.0.0": package({"a.dll": "a"}),
}
LATEST = {"nebula-NebulaMultiplayerMod": "0.9.28"}


class FakeStore:
    def __init__(self):
        self.calls = []
        self.down = False

    def __call__(self, url):
        self.calls.append(url)
        if self.down:
            raise OSError("network is down")
        parts = url.rstrip("/").split("/")
        if "/api/experimental/package/" in url:
            return json.dumps({"latest": {"version_number": LATEST["-".join(parts[-2:])]}}).encode()
        key = "-".join(parts[-3:])
        if key not in STORE:
            raise OSError(f"404 {key}")
        return STORE[key]


def tree(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file())


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "mods"
        self.root.mkdir()
        self.store = mods.get = FakeStore()
        # The tested set's checksums, for the made-up files of the same names.
        self.real_sha = mods.SHA256
        mods.SHA256 = {k: hashlib.sha256(STORE[k]).hexdigest() for k in self.real_sha if k in STORE}

    def tearDown(self):
        mods.SHA256 = self.real_sha
        self.tmp.cleanup()

    def build(self, *specs):
        out = io.StringIO()
        with redirect_stdout(out):
            mods.build(self.root, list(specs))
        return out.getvalue()

    def test_pinned_profile(self):
        out = self.build("nebula-NebulaMultiplayerMod-0.9.27")
        self.assertEqual(tree(self.root), [
            "BepInEx/config/BepInEx.cfg", "BepInEx/core/BepInEx.dll",
            "BepInEx/plugins/nebula-NebulaMultiplayerMod/NebulaPatcher.dll",
            "BepInEx/plugins/nebula-NebulaMultiplayerMod/icon.png",
            "BepInEx/plugins/nebula-NebulaMultiplayerMod/manifest.json",
            "BepInEx/plugins/nebula-NebulaMultiplayerModApi/NebulaAPI.dll",
            "BepInEx/plugins/nebula-NebulaMultiplayerModApi/manifest.json",
            "BepInEx/plugins/xiaoye97-BepInEx/manifest.json",
            "cache/nebula-NebulaMultiplayerMod-0.9.27.zip", "cache/nebula-NebulaMultiplayerModApi-2.1.0.zip",
            "cache/xiaoye97-BepInEx-5.4.17.zip",
            "doorstop_config.ini", "managed.txt", "profile.lock", "winhttp.dll"])
        self.assertEqual((self.root / "profile.lock").read_text().split(), [
            "nebula-NebulaMultiplayerMod-0.9.27", "xiaoye97-BepInEx-5.4.17", "nebula-NebulaMultiplayerModApi-2.1.0"])
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27\n")
        self.assertEqual(out.count("\n"), 1)
        self.assertIn("Nebula 0.9.27, BepInEx 5.4.17 and 1 more", out)
        # A pinned build never asks which version is the newest.
        self.assertFalse([u for u in self.store.calls if "/api/" in u])

    def test_latest_and_extra_routing(self):
        self.build("nebula-NebulaMultiplayerMod", "some-Extra-1.0.0")
        self.assertIn("nebula-NebulaMultiplayerMod-0.9.28", (self.root / "profile.lock").read_text())
        files = tree(self.root)
        self.assertIn("BepInEx/plugins/some-Extra/Extra.dll", files)
        self.assertIn("BepInEx/config/extra.cfg", files)
        self.assertIn("BepInEx/patchers/some-Extra/p.dll", files)
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod some-Extra-1.0.0\n")

    def test_rebuild_replaces_profile_keeps_user_folder(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27", "some-Extra-1.0.0")
        (self.root / "user").mkdir()
        (self.root / "user" / "mine.dll").write_text("m")
        (self.root / "BepInEx" / "plugins" / "stray.dll").write_text("s")
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        files = tree(self.root)
        self.assertIn("user/mine.dll", files)
        self.assertNotIn("BepInEx/plugins/stray.dll", files)
        self.assertFalse([f for f in files if "some-Extra" in f or "Api" in f or "0.9.27" in f], files)
        self.assertEqual((self.root / "BepInEx/plugins/nebula-NebulaMultiplayerMod/NebulaPatcher.dll").read_text(), "n28")

    def test_network_error_leaves_old_profile(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        before = tree(self.root)
        self.store.down = True
        with self.assertRaises(OSError):
            self.build("nebula-NebulaMultiplayerMod-0.9.28")
        self.assertEqual(tree(self.root), before)
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27\n")

    def test_unsafe_zip_and_bad_names(self):
        with self.assertRaises(mods.Problem):
            self.build("xiaoye97-BepInEx-5.4.17", "evil-Mod-1.0.0")
        self.assertFalse((self.root.parent / "outside.txt").exists())
        self.assertFalse((self.root / "managed.txt").exists())
        for bad in ("nodash", "a-b/c", "a-../x-1.0.0", "-x"):
            with self.assertRaises(mods.Problem, msg=bad):
                mods.split(bad)

    def test_no_loader_is_refused(self):
        with self.assertRaises(mods.Problem):
            self.build("no-Loader-1.0.0")
        self.assertFalse((self.root / "managed.txt").exists())

    def test_corrupt_download(self):
        STORE["bad-Zip-1.0.0"] = b"not a zip"
        try:
            with self.assertRaises(mods.Problem):
                self.build("bad-Zip-1.0.0")
            self.assertEqual(tree(self.root), [])
        finally:
            del STORE["bad-Zip-1.0.0"]

    def test_checksum_of_tested_set(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        before = tree(self.root)
        (self.root / "cache" / "nebula-NebulaMultiplayerModApi-2.1.0.zip").unlink()
        before.remove("cache/nebula-NebulaMultiplayerModApi-2.1.0.zip")
        mods.SHA256["nebula-NebulaMultiplayerModApi-2.1.0"] = "0" * 64
        with self.assertRaises(mods.Problem) as ctx:
            self.build("nebula-NebulaMultiplayerMod-0.9.27")
        self.assertIn("checksum", str(ctx.exception))
        # Nothing of the refused file is kept, and the profile is the old one.
        self.assertEqual(tree(self.root), before)
        # A version outside the tested set has no checksum and is taken as it comes.
        self.build("nebula-NebulaMultiplayerMod-0.9.28")

    def test_interrupted_swap_is_rebuilt(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        real = Path.rename
        def cut(self_, target):
            raise OSError("power cut")
        Path.rename = cut
        try:
            with self.assertRaises(OSError):
                self.build("nebula-NebulaMultiplayerMod-0.9.28")
        finally:
            Path.rename = real
        # Neither profile: says so, so the next start builds again (firstrun.sh mods_needed).
        self.assertEqual((self.root / "managed.txt").read_text(), mods.INCOMPLETE)
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.28\n")
        self.assertIn("winhttp.dll", tree(self.root))

    def test_main_exit_message(self):
        self.store.down = True
        with self.assertRaises(SystemExit) as ctx:
            mods.main(["build", str(self.root), "nebula-NebulaMultiplayerMod-0.9.27"])
        self.assertTrue(str(ctx.exception).startswith("Mods: "), ctx.exception)
        self.assertNotIn("\n", str(ctx.exception))


class User(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.src, self.game = base / "user", base / "game"
        self.src.mkdir()
        (self.game / "BepInEx" / "plugins").mkdir(parents=True)
        self.lock = base / "profile.lock"
        self.lock.write_text("nebula-NebulaMultiplayerMod-0.9.27\nxiaoye97-BepInEx-5.4.17\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_user(self):
        out = io.StringIO()
        with redirect_stdout(out):
            mods.user(self.src, self.game, self.lock)
        return out.getvalue()

    def test_zip_folder_dll(self):
        (self.src / "Some-Mod-1.2.0.zip").write_bytes(package(
            {"Mod.dll": "m", "config/mod.cfg": "c"}, ["xiaoye97-BepInEx-5.4.17", "other-Lib-2.0.0"]))
        (self.src / "MyPlugin").mkdir()
        (self.src / "MyPlugin" / "My.dll").write_text("x")
        (self.src / "Loose.dll").write_text("l")
        (self.src / "README.txt").write_text("note")
        out = self.run_user()
        files = tree(self.game)
        for want in ("BepInEx/plugins/Some-Mod-1.2.0/Mod.dll", "BepInEx/config/mod.cfg",
                     "BepInEx/plugins/MyPlugin/My.dll", "BepInEx/plugins/user/Loose.dll"):
            self.assertIn(want, files)
        self.assertFalse([f for f in files if "README" in f])
        self.assertIn("Mods: added 3 of your own: Loose.dll, MyPlugin, Some-Mod-1.2.0.zip", out)
        self.assertIn("Some-Mod-1.2.0.zip needs other-Lib, not installed", out)
        self.assertNotIn("xiaoye97", out)
        self.assertEqual(out.count("\n"), 2)

    def test_dependency_dropped_in_too(self):
        (self.src / "Some-Mod-1.2.0.zip").write_bytes(package({"Mod.dll": "m"}, ["other-Lib-2.0.0"]))
        (self.src / "other-Lib-2.0.0.zip").write_bytes(package({"Lib.dll": "l"}))
        self.assertNotIn("needs", self.run_user())

    def test_loader_zip_and_broken_zip_are_skipped(self):
        (self.src / "xiaoye97-BepInEx-5.4.17.zip").write_bytes(STORE["xiaoye97-BepInEx-5.4.17"])
        (self.src / "broken.zip").write_text("nope")
        (self.src / "evil.zip").write_bytes(STORE["evil-Mod-1.0.0"])
        out = self.run_user()
        self.assertEqual(tree(self.game), [])
        self.assertEqual(out.count("skipped"), 3)
        self.assertNotIn("added", out)
        self.assertFalse((self.game.parent / "outside.txt").exists())

    def test_user_config_edits_survive_a_restart(self):
        (self.src / "Some-Mod-1.2.0.zip").write_bytes(package({"Mod.dll": "m", "config/mod.cfg": "default"}))
        self.run_user()
        cfg = self.game / "BepInEx" / "config" / "mod.cfg"
        cfg.write_text("edited")
        self.run_user()
        self.assertEqual(cfg.read_text(), "edited")

    def test_nothing_to_add_prints_nothing(self):
        (self.src / "README.txt").write_text("note")
        self.assertEqual(self.run_user(), "")


class Download(unittest.TestCase):
    def test_redirect_to_http_is_refused(self):
        class Reply(io.BytesIO):
            def __init__(self, final):
                super().__init__(b"data")
                self.final = final

            def geturl(self):
                return self.final

        real_open = mods.urllib.request.urlopen
        try:
            mods.urllib.request.urlopen = lambda req, timeout: Reply("http://cdn.example/x.zip")
            with self.assertRaises(mods.Problem):
                REAL_GET("https://thunderstore.io/x")
            mods.urllib.request.urlopen = lambda req, timeout: Reply("https://cdn.example/x.zip")
            self.assertEqual(REAL_GET("https://thunderstore.io/x"), b"data")
        finally:
            mods.urllib.request.urlopen = real_open


if __name__ == "__main__":
    unittest.main()
