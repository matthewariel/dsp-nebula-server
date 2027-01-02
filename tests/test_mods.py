#!/usr/bin/env python3
"""Offline checks for bin/dsp-mods, against a made-up Thunderstore. Usage: python3 tests/test_mods.py"""
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
_path = str(Path(__file__).resolve().parent.parent / "bin" / "dsp-mods")
_loader = importlib.machinery.SourceFileLoader("dsp_mods", _path)
mods = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_mods", _loader))
_loader.exec_module(mods)
REAL_GET = mods.get  # Build swaps in a made-up Thunderstore


def package(files, deps=(), manifest=True, key="x-x-0"):
    """A package zip as Thunderstore serves it; KEY (Author-Name-Version) names it in its manifest (with a BOM)."""
    name, ver = key.split("-")[1], key.split("-")[-1]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if manifest:
            z.writestr("manifest.json", "\ufeff" + json.dumps({"name": name, "version_number": ver,
                                                                "dependencies": list(deps)}))
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


STORE_FILES = {
    "nebula-NebulaMultiplayerMod-0.9.27": (
        {"NebulaPatcher.dll": "n", "icon.png": "i"},
        ["xiaoye97-BepInEx-5.4.17", "nebula-NebulaMultiplayerModApi-2.1.0"]),
    "nebula-NebulaMultiplayerMod-0.9.28": ({"NebulaPatcher.dll": "n28"}, ["xiaoye97-BepInEx-5.4.17"]),
    "nebula-NebulaMultiplayerModApi-2.1.0": ({"plugins/NebulaAPI.dll": "a"}, ["xiaoye97-BepInEx-5.4.17"]),
    "xiaoye97-BepInEx-5.4.17": ({
        "BepInExPack/winhttp.dll": "w", "BepInExPack/doorstop_config.ini": "d",
        "BepInExPack/BepInEx/core/BepInEx.dll": "b", "BepInExPack/BepInEx/config/BepInEx.cfg": "c"}, []),
    "some-Extra-1.0.0": ({"BepInEx/plugins/Extra.dll": "e", "config/extra.cfg": "cfg", "patchers/p.dll": "p"}, []),
    "some-Extra-1.1.0": ({"BepInEx/plugins/Extra.dll": "e11"}, []),
    "evil-Mod-1.0.0": ({"../../outside.txt": "x"}, []),
    "no-Loader-1.0.0": ({"a.dll": "a"}, []),
}
STORE = {k: package(files, deps, key=k) for k, (files, deps) in STORE_FILES.items()}
LATEST = {"nebula-NebulaMultiplayerMod": "0.9.28", "some-Extra": "1.1.0"}
# Thunderstore's changelog endpoint, per version (markdown as Thunderstore returns it, CRLF).
CHANGELOGS = {
    "nebula-NebulaMultiplayerMod-0.9.27": "## Changelog\r\n\r\n0.9.27:\r\n- Compatible with game version 0.10.35.29659\r\n"
                                          "- Keep things\r\n\r\n0.9.26:\r\n- Compatible with game version 0.10.35.29642\r\n",
    "nebula-NebulaMultiplayerMod-0.9.28": "## Changelog\r\n\r\n0.9.28:\r\n- Compatible with game version 0.10.36.30100\r\n"
                                          "\r\n0.9.27:\r\n- Compatible with game version 0.10.35.29659\r\n",
}


class FakeStore:
    def __init__(self):
        self.calls = []
        self.down = False

    def __call__(self, url):
        self.calls.append(url)
        if self.down:
            raise OSError("network is down")
        parts = url.rstrip("/").split("/")
        if url.endswith("/changelog/"):
            key = "-".join(parts[-4:-1])
            if key not in CHANGELOGS:
                raise mods.urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
            return json.dumps({"markdown": CHANGELOGS[key]}).encode()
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
            "doorstop_config.ini", "managed.txt", "profile.lock", "state.json", "winhttp.dll"])
        state = json.loads((self.root / "state.json").read_text())
        self.assertEqual((state["nebula"], state["spec"]), ("0.9.27", ["nebula-NebulaMultiplayerMod-0.9.27"]))
        self.assertEqual((self.root / "profile.lock").read_text().split(), [
            "nebula-NebulaMultiplayerMod-0.9.27", "xiaoye97-BepInEx-5.4.17", "nebula-NebulaMultiplayerModApi-2.1.0"])
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27\n")
        self.assertEqual(out.count("\n"), 1)
        self.assertIn("Nebula 0.9.27, BepInEx 5.4.17 and 1 more", out)
        # A pinned build never asks which version is the newest; it asks which game build that Nebula is made for.
        self.assertEqual([u.split("/package/")[1] for u in self.store.calls if "/api/" in u],
                         ["nebula/NebulaMultiplayerMod/0.9.27/changelog/"])
        self.assertEqual(state["needs_game"], "0.10.35.29659")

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
        files = [f for f in tree(self.root) if not f.startswith(".previous/")]
        self.assertIn("user/mine.dll", files)
        self.assertNotIn("BepInEx/plugins/stray.dll", files)
        self.assertFalse([f for f in files if ("some-Extra" in f or "Api" in f or "0.9.27" in f)
                          and not f.startswith("cache/")], files)
        # The replaced profile is kept whole for a rollback, and the zips it uses stay in the cache.
        self.assertIn(".previous/BepInEx/plugins/stray.dll", tree(self.root))
        self.assertEqual((self.root / ".previous" / "managed.txt").read_text(),
                         "nebula-NebulaMultiplayerMod-0.9.27 some-Extra-1.0.0\n")
        self.assertIn("cache/some-Extra-1.0.0.zip", files)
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

    def test_rollback_restores_exactly(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27", "some-Extra-1.0.0")
        (self.root / "BepInEx" / "config" / "edited.cfg").write_text("mine")
        before = [f for f in tree(self.root) if not f.startswith("cache/")]
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        out = io.StringIO()
        with redirect_stdout(out):
            mods.rollback(self.root)
        self.assertIn("went back to Nebula 0.9.27", out.getvalue())
        self.assertEqual([f for f in tree(self.root) if not f.startswith("cache/")], before)
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27 some-Extra-1.0.0\n")
        # Only once: nothing older is kept.
        with self.assertRaises(mods.Problem):
            mods.rollback(self.root)
        # The next build prunes the zips that only the 0.9.28 profile used.
        self.build("nebula-NebulaMultiplayerMod-0.9.27", "some-Extra-1.0.0")
        self.assertNotIn("cache/nebula-NebulaMultiplayerMod-0.9.28.zip", tree(self.root))

    def test_a_folder_that_cannot_be_removed_yet(self):
        """An open file on an Unraid user share keeps its folder until it is closed: neither an update nor a roll back fails."""
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        real = mods.shutil.rmtree

        def rmtree(path, ignore_errors=False, **kw):
            path = Path(path)
            if path.exists() and path.name != ".build":
                (path / ".fuse_hidden01").touch()
                if not ignore_errors:
                    raise OSError(39, "Directory not empty", str(path))
        with mock.patch.object(mods.shutil, "rmtree", rmtree):
            self.build("nebula-NebulaMultiplayerMod-0.9.27")
            self.assertEqual(mods.lock_versions(self.root / ".previous" / "profile.lock")["nebula-NebulaMultiplayerMod"], "0.9.28")
            with redirect_stdout(io.StringIO()):
                mods.rollback(self.root)
        self.assertEqual(mods.lock_versions(self.root / "profile.lock")["nebula-NebulaMultiplayerMod"], "0.9.28")
        self.assertTrue((self.root / "BepInEx" / "core").is_dir())
        self.assertTrue(mods.complete(self.root))
        # What stayed goes the next time.
        self.assertTrue(list((self.root / "cache").glob("old-*")))
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        self.assertEqual(list((self.root / "cache").glob("old-*")), [])
        self.assertIs(mods.shutil.rmtree, real)

    def test_a_cache_folder_from_elsewhere(self):
        """On another file system nothing can be renamed into it."""
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        real = Path.rename

        def rename(path, target):
            if (self.root / "cache") in Path(target).parents:
                raise OSError(18, "Invalid cross-device link")
            return real(path, target)
        with mock.patch.object(Path, "rename", rename):
            for ver in ("0.9.28", "0.9.27"):
                self.build(f"nebula-NebulaMultiplayerMod-{ver}")
            with redirect_stdout(io.StringIO()):
                mods.rollback(self.root)
        self.assertEqual(mods.lock_versions(self.root / "profile.lock")["nebula-NebulaMultiplayerMod"], "0.9.28")
        self.assertTrue(mods.complete(self.root))

    def test_rollback_without_previous(self):
        with self.assertRaises(mods.Problem):
            mods.rollback(self.root)
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        with self.assertRaises(mods.Problem):
            mods.rollback(self.root)
        self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27\n")

    def test_cut_short_build_keeps_the_last_complete_previous(self):
        self.build("nebula-NebulaMultiplayerMod-0.9.27")
        real = Path.rename
        calls = []
        def cut(self_, target):
            calls.append(target)
            if ".previous" not in str(target):
                raise OSError("power cut")
            return real(self_, target)
        Path.rename = cut
        try:
            with self.assertRaises(OSError):
                self.build("nebula-NebulaMultiplayerMod-0.9.28")
        finally:
            Path.rename = real
        self.assertEqual((self.root / "managed.txt").read_text(), mods.INCOMPLETE)
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        # .previous is still the complete 0.9.27 profile, not the half-swapped folder.
        self.assertEqual((self.root / ".previous" / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27\n")
        with redirect_stdout(io.StringIO()):
            mods.rollback(self.root)
        self.assertEqual(mods.lock_versions(self.root / "profile.lock")["nebula-NebulaMultiplayerMod"], "0.9.27")

    def test_a_rollback_cut_short_is_finished_by_the_next_one(self):
        """A kill at every rename of a rollback, and right before its last line: the next one ends with the whole old profile."""
        old = None
        for n in range(1, 12):
            shutil.rmtree(self.root, ignore_errors=True)
            self.root.mkdir(parents=True)
            self.build("nebula-NebulaMultiplayerMod-0.9.27", "some-Extra-1.0.0")
            old = [f for f in tree(self.root) if not f.startswith("cache/")]
            self.build("nebula-NebulaMultiplayerMod-0.9.28")
            real, calls = Path.rename, []

            def cut(path, target):
                calls.append(target)
                if len(calls) == n:
                    raise KeyboardInterrupt
                return real(path, target)
            with redirect_stdout(io.StringIO()):
                with mock.patch.object(Path, "rename", cut):
                    try:
                        mods.rollback(self.root)
                        done = True
                    except KeyboardInterrupt:
                        done = False
                if not done:
                    mods.rollback(self.root)
            self.assertEqual([f for f in tree(self.root) if not f.startswith("cache/")], old, n)
            self.assertEqual((self.root / "managed.txt").read_text(), "nebula-NebulaMultiplayerMod-0.9.27 some-Extra-1.0.0\n")
            with self.assertRaises(mods.Problem):
                mods.rollback(self.root)
            if done:
                break
        self.assertTrue(done and n > 6, n)  # all of them were tried

    def test_first_download_checksum_is_kept(self):
        self.build("some-Extra-1.0.0", "xiaoye97-BepInEx-5.4.17")
        sums = (self.root / "cache" / "SHA256SUMS").read_text()
        self.assertIn(f"{hashlib.sha256(STORE['some-Extra-1.0.0']).hexdigest()}  some-Extra-1.0.0.zip", sums)
        self.assertNotIn("xiaoye97", sums)  # the tested set has its own checksums
        (self.root / "cache" / "some-Extra-1.0.0.zip").unlink()
        good = STORE["some-Extra-1.0.0"]
        STORE["some-Extra-1.0.0"] = package({"BepInEx/plugins/Extra.dll": "changed"}, key="some-Extra-1.0.0")
        try:
            with self.assertRaises(mods.Problem) as ctx:
                self.build("some-Extra-1.0.0", "xiaoye97-BepInEx-5.4.17")
            self.assertIn("changed on Thunderstore since it was first downloaded", str(ctx.exception))
            self.assertFalse((self.root / "cache" / "some-Extra-1.0.0.zip").exists())
        finally:
            STORE["some-Extra-1.0.0"] = good
        self.build("some-Extra-1.0.0", "xiaoye97-BepInEx-5.4.17")
        self.assertEqual((self.root / "cache" / "SHA256SUMS").read_text(), sums)

    def test_manifest_must_name_the_package(self):
        STORE["some-Swap-1.0.0"] = package({"a.dll": "a"}, key="some-Other-1.0.0")
        STORE["some-Ver-1.0.0"] = package({"a.dll": "a"}, key="some-Ver-2.0.0")
        STORE["some-Bare-1.0.0"] = package({"a.dll": "a"}, manifest=False)
        STORE["some-Empty-1.0.0"] = b""
        try:
            for spec, words in (("some-Swap-1.0.0", "holds Other 1.0.0"), ("some-Ver-1.0.0", "holds Ver 2.0.0"),
                                ("some-Bare-1.0.0", "no readable manifest"), ("some-Empty-1.0.0", "empty download")):
                with self.assertRaises(mods.Problem, msg=spec) as ctx:
                    self.build("xiaoye97-BepInEx-5.4.17", spec)
                self.assertIn(words, str(ctx.exception))
                self.assertFalse((self.root / "cache" / f"{spec}.zip").exists())
        finally:
            for k in ("some-Swap-1.0.0", "some-Ver-1.0.0", "some-Bare-1.0.0", "some-Empty-1.0.0"):
                del STORE[k]

    def test_latest_and_fetch(self):
        self.assertEqual(mods.latest("nebula", "NebulaMultiplayerMod"), "0.9.28")
        mods.main(["fetch", str(self.root), "nebula-NebulaMultiplayerMod"])
        self.assertEqual(tree(self.root), ["cache/SHA256SUMS", "cache/nebula-NebulaMultiplayerMod-0.9.28.zip",
                                           "cache/xiaoye97-BepInEx-5.4.17.zip"])
        # A build afterwards downloads nothing again.
        self.store.calls.clear()
        self.build("nebula-NebulaMultiplayerMod-0.9.28")
        self.assertFalse([u for u in self.store.calls if "/download/" in u])


class NeedsGame(unittest.TestCase):
    def setUp(self):
        self.store = mods.get = FakeStore()
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_changelog_endpoint(self):
        self.assertEqual(mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.27"), "0.10.35.29659")
        self.assertEqual(mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.28"), "0.10.36.30100")
        # No changelog for that version on Thunderstore (404): unknown, not an error.
        self.assertEqual(mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.1"), "")
        self.store.down = True
        with self.assertRaises(OSError):
            mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.27")

    def test_changelog_sections(self):
        text = "## Changelog\r\n\r\n0.9.28:\r\n- Fix\r\n\r\n0.9.27:\r\n- Compatible with game version 0.10.35.29659\r\n"
        self.assertEqual(mods.build_from_changelog(text, "0.9.28"), "")  # no line in its own section
        self.assertEqual(mods.build_from_changelog(text, "0.9.27"), "0.10.35.29659")
        self.assertEqual(mods.build_from_changelog(text, "0.9.2"), "")
        self.assertEqual(mods.build_from_changelog("0.9.27:\n- Compatible with game version 0.10.35.1\n"
                                                   "- Compatible with game version 0.10.35.2\n", "0.9.27"), "")
        self.assertEqual(mods.build_from_changelog("v1.2.3:\n- Compatible with game version 1.2.3.4", "1.2.3"), "1.2.3.4")

    def test_from_the_cached_zip(self):
        (self.cache / "nebula-NebulaMultiplayerMod-0.9.30.zip").write_bytes(package(
            {"CHANGELOG.md": "## Changelog\r\n\r\n0.9.30:\r\n- Compatible with game version 0.10.37.31000\r\n"},
            key="nebula-NebulaMultiplayerMod-0.9.30"))
        self.assertEqual(mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.30", self.cache), "0.10.37.31000")
        self.assertFalse(self.store.calls)  # no network when the zip says it

    def test_from_the_dll(self):
        dll = b"MZ\x90junk" + "0.10.35.29659".encode("utf-16-le") + b"\x00\x00more" + "1.2.3".encode("utf-16-le")
        (self.cache / "nebula-NebulaMultiplayerMod-0.9.31.zip").write_bytes(package(
            {"NebulaPatcher.dll": dll}, key="nebula-NebulaMultiplayerMod-0.9.31"))
        self.assertEqual(mods.needs_game("nebula", "NebulaMultiplayerMod", "0.9.31", self.cache, online=False),
                         "0.10.35.29659")
        two = dll + "0.10.36.30000".encode("utf-16-le")
        self.assertEqual(mods.build_from_dll(two), "")
        self.assertEqual(mods.build_from_dll(b"0.10.35.29659"), "")  # plain bytes are not the stored string

    def test_main_prints(self):
        out = io.StringIO()
        with redirect_stdout(out):
            mods.main(["needs-game", "nebula-NebulaMultiplayerMod-0.9.27"])
            mods.main(["needs-game", "nebula-NebulaMultiplayerMod-0.9.1"])
            mods.main(["latest", "nebula-NebulaMultiplayerMod"])
        self.assertEqual(out.getvalue(), "0.10.35.29659\n\n0.9.28\n")


A, B = "0.10.35.29659", "0.10.36.30100"


class Plan(unittest.TestCase):
    """The decision table (docs/how-it-works.md, Updates), one row at a time."""

    def p(self, game=A, nebula="0.9.27", needs=A, cur="0.9.27", cur_needs=A, others=(), record=None, now=1e9):
        return mods.plan(game, nebula, needs, cur, cur_needs, list(others), record or {}, now)

    def test_up_to_date(self):
        r = self.p()
        self.assertEqual((r["action"], r["watch"]), ("none", False))
        self.assertEqual(r["text"], f"Updates: up to date (game {A}, Nebula 0.9.27)")

    def test_new_nebula_same_game(self):
        r = self.p(nebula="0.9.28", cur="0.9.27")
        self.assertEqual((r["action"], r["watch"]), ("mods", True))
        self.assertEqual(r["text"], f"Updating Nebula 0.9.27 \u2192 0.9.28 (made for game {A})")

    def test_other_mods_only(self):
        r = self.p(others=["some-Extra 1.0.0 \u2192 1.1.0"])
        self.assertEqual(r["action"], "mods")
        self.assertIn("some-Extra 1.0.0 \u2192 1.1.0", r["text"])

    def test_nebula_moved_on(self):
        r = self.p(nebula="0.9.28", needs=B)
        self.assertEqual((r["action"], r["watch"]), ("game", True))
        self.assertEqual(r["text"], f"Updating the game {A} \u2192 {B} and Nebula 0.9.27 \u2192 0.9.28")

    def test_steam_had_another_build_recently(self):
        rec = {"steam": {"wanted": B, "had": "0.10.36.30200", "at": 1e9 - 3600}}
        r = self.p(nebula="0.9.28", needs=B, record=rec)
        self.assertEqual(r["action"], "keep")
        self.assertEqual(r["text"], f"Nebula 0.9.28 needs game {B}, but Steam offered 0.10.36.30200. Staying on game "
                                    f"{A} with Nebula 0.9.27; checking again later.")
        # After 24 hours, or for another build, it is tried again.
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + 24 * 3600)["action"], "game")
        self.assertEqual(self.p(nebula="0.9.29", needs="0.10.36.30300", record=rec)["action"], "game")

    def test_pinned_older_nebula(self):
        r = self.p(game=B, nebula="0.9.27", needs=A, cur="0.9.28", cur_needs=B)
        self.assertEqual(r["action"], "keep")
        self.assertEqual(r["text"], f"Nebula 0.9.27 is made for game {A}, older than this server's game {B}. "
                                    f"Staying on Nebula 0.9.28.")
        self.assertFalse(r["watch"])

    def test_game_ahead_of_nebula_is_tried_then_waits(self):
        # A fresh install after a game patch: the newest Nebula is made for the build before. Tried and watched.
        r = self.p(game=B, nebula="0.9.27", needs=A, cur="0.9.27", cur_needs=A)
        self.assertEqual((r["action"], r["watch"]), ("none", True))
        r = self.p(game=B, nebula="0.9.27", needs=A, cur="0.9.26", cur_needs="0.10.35.29642")
        self.assertEqual((r["action"], r["watch"]), ("mods", True))
        self.assertTrue(r["text"].startswith(f"Nebula 0.9.27 is made for game {A}; this server has game {B}. Trying it."))
        # Once it did not load: wait, with the plain text.
        rec = {"bad": [{"game": B, "nebula": "0.9.27"}]}
        r = self.p(game=B, nebula="0.9.27", needs=A, cur="0.9.27", cur_needs=A, record=rec)
        self.assertEqual((r["action"], r["watch"]), ("wait", False))
        self.assertEqual(r["text"], f"The game was updated to {B}, and Nebula does not support it yet (newest: 0.9.27, "
                                    f"made for {A}). The server starts by itself once a Nebula release for {B} is out. "
                                    f"Players who have not updated their game yet cannot join a server either way.")
        # A pair that loaded before is not watched again.
        r = self.p(game=B, nebula="0.9.27", needs=A, cur="0.9.27", cur_needs=A, record={"good": [{"game": B, "nebula": "0.9.27"}]})
        self.assertEqual((r["action"], r["watch"]), ("none", False))

    def test_unknown_build(self):
        r = self.p(nebula="0.9.28", needs="")
        self.assertEqual((r["action"], r["watch"]), ("mods", True))
        self.assertTrue(r["text"].startswith("Could not tell which game build Nebula 0.9.28 needs; trying it."))
        r = self.p(needs="", cur_needs="")
        self.assertEqual((r["action"], r["watch"]), ("none", True))

    def test_bad_pair_is_not_tried_again(self):
        rec = {"bad": [{"game": A, "nebula": "0.9.28"}]}
        r = self.p(nebula="0.9.28", record=rec)
        self.assertEqual(r["action"], "keep")
        self.assertIn("did not load with game", r["text"])
        rec = {"bad": [{"game": B, "nebula": "0.9.28"}]}
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec)["action"], "keep")
        # A newer Nebula is tried at once.
        self.assertEqual(self.p(nebula="0.9.29", needs=B, record=rec)["action"], "game")

    def test_crash_is_tried_again_after_a_day(self):
        # The game ended before it had loaded, without Nebula's own words (memory, a one-off): 24 hours, not for good.
        rec = {"bad": [{"game": B, "nebula": "0.9.28", "why": "crash", "at": 1e9 - 3600}]}
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec)["action"], "keep")
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + 24 * 3600)["action"], "game")
        # Nebula's own words: never again.
        rec = {"bad": [{"game": B, "nebula": "0.9.28", "at": 1e9 - 3600}]}
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + 30 * 24 * 3600)["action"], "keep")

    def test_a_pair_that_hung_waits_longer_each_time(self):
        """Each try that hangs ends the running server for up to half an hour. bin/update.sh notes how long to wait."""
        day = 24 * 3600
        for hours, held, tried in ((24, 0.9, 1), (72, 2.9, 3), (168, 6.9, 7)):
            rec = {"bad": [{"game": B, "nebula": "0.9.28", "why": "crash", "at": 1e9, "retry_h": hours}]}
            r = self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + held * day)
            then = time.strftime("%Y-%m-%d %H:%M", time.localtime(1e9 + tried * day))
            self.assertEqual((r["action"], r["text"].split(" until ")[1]), ("keep", f"a newer Nebula is out. It is tried again after {then}."))
            self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + tried * day)["action"], "game")

    def test_a_newer_nebula_that_hung_where_the_old_one_runs(self):
        """Both are made for an older game. The old one is known to run with this one, so the server does not stand still."""
        behind = dict(game=B, nebula="0.9.28", needs=A, cur="0.9.27", cur_needs=A)
        rec = {"bad": [{"game": B, "nebula": "0.9.28", "why": "crash", "at": 1e9 - 3600, "retry_h": 168}]}
        self.assertEqual(self.p(**behind, record=rec)["action"], "wait")
        r = self.p(**behind, record={**rec, "good": [{"game": B, "nebula": "0.9.27"}]})
        self.assertEqual((r["action"], r["watch"]), ("keep", False))

    def test_a_change_of_the_other_mods_that_did_not_load(self):
        """The rollback put the old mods back: the server runs with them (never "wait": Nebula does support the game), and
        starts as usual once the change is taken back."""
        for why in ({"why": "crash", "at": 1e9 - 3600}, {}):
            rec = {"bad": [{"game": A, "nebula": "0.9.27", **why}]}
            r = self.p(others=["X-Y none \u2192 1.0.0"], record=rec)
            text, _, then = r["text"].partition(". It is tried again after ")
            self.assertEqual((r["action"], text), ("keep", "The last change of the mods did not load; staying with the "
                                                   "ones installed. Held back: X-Y none \u2192 1.0.0"))
            self.assertEqual(bool(then), bool(why), "only a one-off is tried again")
            self.assertEqual(self.p(record=rec)["action"], "none")
        rec["bad"][0].update(why="crash", at=1e9 - 25 * 3600)
        self.assertEqual(self.p(others=["X-Y none \u2192 1.0.0"], record=rec)["action"], "mods")
        # The same where Nebula is made for an older game and ran with this one; "mods": noted by the rollback.
        behind = dict(game=B, needs=A)
        rec = {"bad": [{"game": B, "nebula": "0.9.27", "mods": "nebula-NebulaMultiplayerMod X-Y"}]}
        self.assertEqual(self.p(**behind, others=["X-Y none \u2192 1.0.0"], record=rec)["action"], "keep")
        self.assertEqual([self.p(**behind, record=rec)[k] for k in ("action", "watch")], ["none", True])
        # Without a change of the mods it was Nebula itself.
        del rec["bad"][0]["mods"]
        self.assertEqual(self.p(**behind, others=["X-Y none \u2192 1.0.0"], record=rec)["action"], "wait")

    def test_failed_game_update_waits_a_day(self):
        # No room, a sign-in needed, no download: not tried again at every check (each one is a restart).
        rec = {"steam": {"wanted": B, "had": "", "why": "Steam needs a new sign-in", "at": 1e9 - 3600}}
        r = self.p(nebula="0.9.28", needs=B, record=rec)
        self.assertEqual(r["action"], "keep")
        self.assertEqual(r["text"], f"Nebula 0.9.28 needs game {B}; the last try to update the game did not work "
                                    f"(Steam needs a new sign-in). Staying on game {A} with Nebula 0.9.27; trying "
                                    f"again in 24 hours, or at the next start of the container.")
        self.assertEqual(self.p(nebula="0.9.28", needs=B, record=rec, now=1e9 + 24 * 3600)["action"], "game")

    def test_no_game_version(self):
        self.assertEqual(self.p(game="")["action"], "none")
        self.assertEqual(self.p(game="", nebula="0.9.28")["action"], "mods")

    def test_versions_compare_by_number(self):
        self.assertEqual(self.p(game="0.10.35.29659", nebula="0.9.28", needs="0.10.36.100")["action"], "game")
        self.assertEqual(self.p(game="0.10.36.100", nebula="0.9.28", needs="0.10.35.29659", cur="0.9.28",
                                cur_needs="0.10.35.29659")["action"], "none")


class Check(unittest.TestCase):
    """dsp-mods check: the look-ups behind the plan, against the made-up Thunderstore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "mods"
        self.root.mkdir()
        self.record = Path(self.tmp.name) / "updates.json"
        self.store = mods.get = FakeStore()
        self.real_sha = mods.SHA256
        mods.SHA256 = {}

    def tearDown(self):
        mods.SHA256 = self.real_sha
        self.tmp.cleanup()

    def check(self, game, *specs):
        out = io.StringIO()
        with redirect_stdout(out):
            mods.main(["check", str(self.root), game, str(self.record), *specs])
        return json.loads(out.getvalue())

    def test_from_an_old_profile(self):
        with redirect_stdout(io.StringIO()):
            mods.build(self.root, ["nebula-NebulaMultiplayerMod-0.9.27"])
        r = self.check(A, "nebula-NebulaMultiplayerMod-0.9.27")
        self.assertEqual((r["action"], r["from_needs_game"]), ("none", A))
        # Unpinned: the newest (0.9.28) is made for a newer game.
        r = self.check(A, "nebula-NebulaMultiplayerMod")
        self.assertEqual((r["action"], r["nebula"], r["needs_game"]), ("game", "0.9.28", B))
        self.assertEqual(self.check(B, "nebula-NebulaMultiplayerMod")["action"], "mods")

    def test_other_mods(self):
        with redirect_stdout(io.StringIO()):
            mods.build(self.root, ["nebula-NebulaMultiplayerMod-0.9.27", "some-Extra"])
        self.assertEqual(self.check(A, "nebula-NebulaMultiplayerMod-0.9.27", "some-Extra")["action"], "none")
        LATEST["some-Extra"] = "1.2.0"
        try:
            r = self.check(A, "nebula-NebulaMultiplayerMod-0.9.27", "some-Extra")
        finally:
            LATEST["some-Extra"] = "1.1.0"
        self.assertEqual(r["action"], "mods")
        self.assertIn("some-Extra 1.1.0 \u2192 1.2.0", r["text"])

    def test_state_json_missing_reads_the_cached_zip(self):
        with redirect_stdout(io.StringIO()):
            mods.build(self.root, ["nebula-NebulaMultiplayerMod-0.9.27"])
        (self.root / "state.json").unlink()
        self.store.calls.clear()
        r = self.check(A, "nebula-NebulaMultiplayerMod-0.9.27")
        self.assertEqual(r["action"], "none")

    def test_offline(self):
        with redirect_stdout(io.StringIO()):
            mods.build(self.root, ["nebula-NebulaMultiplayerMod-0.9.27"])
        self.store.down = True
        r = self.check(A, "nebula-NebulaMultiplayerMod")
        self.assertEqual(r["action"], "offline")
        self.assertTrue(r["text"].startswith("Updates: could not reach Thunderstore (network is down); starting with"))

    def test_record_is_read(self):
        with redirect_stdout(io.StringIO()):
            mods.build(self.root, ["nebula-NebulaMultiplayerMod-0.9.27"])
        self.record.write_text(json.dumps({"bad": [{"game": B, "nebula": "0.9.28"}]}))
        self.assertEqual(self.check(A, "nebula-NebulaMultiplayerMod")["action"], "keep")
        self.record.write_text("not json")
        self.assertEqual(self.check(A, "nebula-NebulaMultiplayerMod")["action"], "game")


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
