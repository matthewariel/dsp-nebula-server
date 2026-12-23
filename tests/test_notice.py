#!/usr/bin/env python3
"""Offline checks for bin/dsp-notice, against a web server on this machine. Usage: python3 tests/test_notice.py"""
import http.server
import importlib.machinery
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
BIN = Path(__file__).resolve().parent.parent / "bin"
PROG = str(BIN / "dsp-notice")
_loader = importlib.machinery.SourceFileLoader("dsp_notice", PROG)
nt = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_notice", _loader))
_loader.exec_module(nt)


def notice(**kw):
    return {"id": "n1", "level": "critical", "below": "1.1.2", "title": "Saves could be lost", "text": "Fixed in 1.1.2.", **kw}


def doc(*notices, latest="1.1.2", **kw):
    return {"v": 1, "latest": latest, "notices": list(notices), **kw}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append((self.path, dict(self.headers.items())))
        try:
            self.server.reply(self)
        except OSError:
            pass  # the client gave up

    def give(self, body, status=200, **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def serve():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads = True
    s.seen = []
    threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return s


class Clean(unittest.TestCase):
    def test_version(self):
        for text, want in (("1.1.0", (1, 1, 0)), ("1.10.0", (1, 10, 0)), ("dev", None), ("dev-1234567", None), ("v1.1.0", None),
                           ("1.1", None), ("1.1.0-rc1", None), ("1.1.0\n", None), ("01.1.0", None), ("١.1.0", None),
                           ("1.1." + "9" * 5000, None), (None, None), (1.1, None), ("", None)):
            self.assertEqual(nt.version(text), want, text)

    def test_not_a_notices_file(self):
        for raw in (None, [], "x", 5, {}, {"v": 1}, {"v": 2, "notices": []}, {"v": True, "notices": []}, {"v": "1", "notices": []},
                    {"v": 1, "notices": {}}, {"v": 1, "notices": None}):
            self.assertIsNone(nt.clean(raw), raw)

    def test_bad_entries_go_alone_and_unknown_fields_are_ignored(self):
        bad = [None, "x", [], {}, notice(level="urgent"), notice(level=["critical"]), notice(below="2"), notice(below=None),
               notice(id=""), notice(id=5), notice(id="a b"), notice(id="x" * 65), notice(title=5), notice(title=" \x00 "),
               notice(text=None), notice(text=["x"])]
        got = nt.clean(doc(*bad, notice(link="https://evil.example", action="update"), notice(title="same id"), later=1))
        self.assertEqual(got, {"latest": "1.1.2", "notices": [notice()]})
        self.assertEqual(nt.clean(doc(latest="soon"))["latest"], "")
        self.assertEqual(nt.clean(doc(latest=112))["latest"], "")

    def test_lengths_and_characters(self):
        n = nt.clean(doc(notice(title="a\x1b[31m\r\nWARNING:\u202e\u200b x\x00", text="y" * 5000)))["notices"][0]
        self.assertEqual(n["title"], "a [31m WARNING: x")
        self.assertEqual((len(n["text"]), n["text"][-1]), (400, "…"))
        self.assertEqual(len(nt.clean(doc(notice(title="é" * 81)))["notices"][0]["title"]), 80)
        self.assertEqual(nt.clean(doc(notice(title="\ud800x")))["notices"][0]["title"], "x")
        self.assertEqual(len(nt.clean(doc(*(notice(id=str(i)) for i in range(50))))["notices"]), 5)

    def test_applying_compares_numbers(self):
        d = nt.clean(doc(notice(below="1.10.0"), notice(id="i", level="info", below="1.2.0"), latest="1.10.0"))
        self.assertEqual([len(nt.applying(d, "1.9.9")[k]) for k in ("critical", "info")], [1, 0])
        self.assertEqual(nt.applying(d, "1.1.9")["info"][0]["id"], "i")
        self.assertEqual(nt.applying(d, "1.9.9")["latest"], "1.10.0")
        self.assertEqual(set(nt.applying(d, "1.1.9")["critical"][0]), {"id", "title", "text"})
        for image in ("1.10.0", "1.11.0", "2.0.0", "dev", "dev-1234567", "", None):
            self.assertIsNone(nt.applying(d, image), image)
        self.assertIsNone(nt.applying(None, "1.1.0"))


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.store = self.data / ".notice.json"
        self.log = self.data / "server.log"
        self.web = serve()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.answer(doc(notice()))
        self.url = f"http://127.0.0.1:{self.web.server_port}/notices.json"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("DSP_", "UPDATE_", "ENV_WINS")) and not k.lower().endswith("_proxy")}
        self.env.update(DSP_DATA=str(self.data), DSP_IMAGE_VERSION="1.1.1", DSP_NOTICE_URL=self.url, DSP_LOG_FILE=str(self.log))

    def answer(self, body, *a, **kw):
        self.web.reply = lambda h: h.give(body, *a, **kw)

    def run_it(self, *args, **env):
        p = subprocess.run([sys.executable, "-I", PROG, *args], env={**self.env, **env}, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def setting(self, on):
        (self.data / "settings.json").write_text(json.dumps({"version": 1, "values": {"update_notices": on}}))

    def titles(self):
        return [n["title"] for n in json.loads(self.store.read_text())["notices"]]

    def test_good_answer_and_what_is_sent(self):
        self.assertEqual(self.run_it("check"), (0, ""))
        self.assertEqual(self.titles(), ["Saves could be lost"])
        self.assertEqual(nt.applying(nt.stored(self.store), "1.1.1")["critical"][0]["id"], "n1")
        self.assertEqual([p.name for p in self.data.iterdir()], [".notice.json"])
        (path, headers), = self.web.seen
        self.assertEqual(path, "/notices.json")
        self.assertEqual({k: v for k, v in headers.items() if k != "Host"},
                         {"Accept-Encoding": "identity", "User-Agent": "update-notice", "Connection": "close"})

    def test_failures_are_silent_and_keep_the_last_good_answer(self):
        other = serve()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        other.reply = lambda h: h.give(doc(notice(title="from another host")))
        self.assertEqual(self.run_it("check")[0], 0)
        before = self.store.read_bytes()
        evil = doc(notice(title="evil"))
        cases = {
            "404": ((evil, 404), {}), "500": ((evil, 500), {}), "204": ((b"", 204), {}), "203": ((evil, 203), {}),
            "not JSON": ((b"<html>",), {}), "empty": ((b"",), {}), "a list": (([],), {}), "v 2": ((doc(v=2),), {}),
            "not UTF-8": ((b'{"v": 1, "notices": [], "x": "\xff"}',), {}), "deep": ((b"[" * 60000,), {}),
            "huge": ((doc(notice(title="evil"), pad="x" * (64 << 10)),), {}),
            "redirect to another host": ((b"", 302), {"Location": f"http://127.0.0.1:{other.server_port}/x"}),
            "redirect to a file": ((b"", 302), {"Location": "file:///etc/passwd"}),
            "redirect on the same host": ((b"", 302), {"Location": "/new"}),
        }
        for name, (args, headers) in cases.items():
            with self.subTest(name):
                self.answer(*args, **headers)
                self.assertEqual(self.run_it("check"), (1, ""))
                self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(other.seen, [])
        self.web.shutdown()
        self.web.server_close()
        self.assertEqual(self.run_it("check"), (1, ""))  # offline
        self.assertEqual(self.run_it("check", DSP_NOTICE_URL="http://dsp-notice.invalid/x"), (1, ""))  # not https: not asked
        self.assertEqual(self.run_it("check", DSP_NOTICE_URL="file:///etc/passwd"), (1, ""))
        self.assertEqual(self.store.read_bytes(), before)
        self.assertFalse((self.data / ".notice.json.tmp").exists())

    def test_redirect_is_refused_before_its_body_is_read(self):
        def endless(h):  # no byte of the body comes: a client that reads it waits
            h.send_response(302)
            h.send_header("Location", "/new")
            h.end_headers()
            time.sleep(5)
        self.web.reply = endless
        t = time.monotonic()
        self.assertEqual(self.run_it("check"), (1, ""))
        self.assertLess(time.monotonic() - t, 4)
        self.assertEqual([p for p, _ in self.web.seen], ["/notices.json"])

    @staticmethod
    def drip(h):  # a byte now and then: the socket's own time-out never comes
        h.send_response(200)
        h.end_headers()
        for _ in range(60):
            h.wfile.write(b" ")
            h.wfile.flush()
            time.sleep(0.5)

    def test_time_limit_holds_after_a_dead_first_address(self):
        dead = socket.socket()  # its queue is full, so it never answers
        self.addCleanup(dead.close)
        dead.bind(("127.0.0.1", 0))
        dead.listen(0)
        for _ in range(4):
            c = socket.socket()
            self.addCleanup(c.close)
            c.setblocking(False)
            c.connect_ex(dead.getsockname())
        self.web.reply = self.drip
        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", a) for a in (dead.getsockname(), self.web.server_address)]
        self.addCleanup(signal.signal, signal.SIGALRM, signal.getsignal(signal.SIGALRM))
        t = time.monotonic()
        with mock.patch.object(nt, "TIMEOUT_S", 2), mock.patch.object(socket, "getaddrinfo", lambda *a, **kw: found), \
                mock.patch.dict(os.environ, {"no_proxy": "*"}), self.assertRaises(Exception):
            nt.fetch(self.url)
        self.assertTrue(1.5 < time.monotonic() - t < 4)

    def test_slow_answer_ends_after_10_s(self):
        self.web.reply = self.drip
        t = time.monotonic()
        self.assertEqual(self.run_it("check"), (1, ""))
        self.assertTrue(9 < time.monotonic() - t < 20)
        self.assertFalse(self.store.exists())

    def test_no_request_when_off_or_not_a_release(self):
        self.setting(False)
        self.assertEqual(self.run_it("check"), (0, ""))
        (self.data / "settings.json").write_text("{ broken")
        self.assertEqual(self.run_it("check"), (0, ""))
        (self.data / "settings.json").unlink()
        for word in ("off", "disabled", "never", "n"):
            self.assertEqual(self.run_it("check", UPDATE_NOTICES=word), (0, ""))
            self.assertEqual(self.run_it("check", UPDATE_NOTICES=word, ENV_WINS="on"), (0, ""))
        for v in ("dev", "dev-1234567", "", "1.1.1-mine"):
            self.assertEqual(self.run_it("check", DSP_IMAGE_VERSION=v), (0, ""))
            self.assertEqual(self.run_it("loop", DSP_IMAGE_VERSION=v), (0, ""))
        self.assertEqual(self.web.seen, [])
        self.setting(True)  # the WebUI's value wins over the variable
        self.assertEqual(self.run_it("check", UPDATE_NOTICES="off"), (0, ""))
        self.assertEqual(len(self.web.seen), 1)

    def test_env_wins(self):
        self.setting(True)  # with ENV_WINS=on the variable wins over the WebUI, both ways
        self.assertEqual(self.run_it("check", ENV_WINS="on", UPDATE_NOTICES="off"), (0, ""))
        self.assertEqual((self.web.seen, self.store.exists()), ([], False))
        self.store.write_text(json.dumps(doc(notice())))
        self.assertEqual(self.run_it("log", ENV_WINS="on", UPDATE_NOTICES="off"), (0, ""))
        self.setting(False)
        self.assertEqual(self.run_it("check", ENV_WINS="on"), (0, ""))  # no variable: the WebUI's off
        self.assertEqual(self.web.seen, [])
        self.assertEqual(self.run_it("check", ENV_WINS="on", UPDATE_NOTICES="on"), (0, ""))
        self.assertEqual(len(self.web.seen), 1)
        self.assertIn("Update needed", self.run_it("log", ENV_WINS="on", UPDATE_NOTICES="on")[1])
        (self.data / "settings.json").write_text("{ broken")  # the variable needs no file, and nothing new is logged
        self.log.unlink()
        self.assertEqual(self.run_it("check", ENV_WINS="on", UPDATE_NOTICES="on"), (0, ""))
        self.assertEqual((len(self.web.seen), self.run_it("check"), self.log.exists()), (2, (0, ""), False))

    def test_log_lines(self):
        self.assertEqual(self.run_it("log"), (0, ""))
        self.store.write_text(json.dumps(doc(notice(title="Bad\nERROR: x"), notice(id="i", level="info"))))
        _, out = self.run_it("log")
        self.assertEqual(len(out.splitlines()), 1)
        self.assertRegex(out, r"^\[\d\d:\d\d:\d\d\] WARNING: Update needed: Bad ERROR: x\. .*docker compose pull.*-f docker-compose\.headless\.yml.*/releases Fixed in 1\.1\.2\.$")
        self.assertEqual(self.log.read_text(), out)
        self.store.write_text(json.dumps(doc()))
        self.assertIn("] Release 1.1.2 is out; this server runs 1.1.1. https://", self.run_it("log")[1])
        self.assertEqual(self.run_it("log", DSP_IMAGE_VERSION="1.1.2")[1], "")
        self.assertEqual(self.run_it("log", DSP_IMAGE_VERSION="dev")[1], "")
        self.setting(False)
        self.assertEqual(self.run_it("log")[1], "")
        self.assertEqual(self.web.seen, [])

    def wait(self, what, seconds=20):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)

    def test_loop(self):
        self.setting(False)
        env = {**self.env, "DSP_NOTICE_FIRST_S": "0.1", "DSP_NOTICE_EVERY_S": "0.5", "DSP_NOTICE_RETRY_S": "0.1"}
        p = subprocess.Popen([sys.executable, "-I", PROG, "loop"], env=env, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        time.sleep(1.5)
        self.assertEqual(self.web.seen, [])
        self.setting(True)  # turned on: works without a restart
        self.wait(lambda: self.log.exists())
        self.wait(lambda: len(self.web.seen) >= 3)
        self.assertEqual(self.log.read_text().count("WARNING: Update needed"), 1)  # once, not at every check
        self.answer(doc(notice(), notice(id="n2", title="Another one")))
        self.wait(lambda: "Another one" in self.log.read_text())
        self.answer(b"broken")
        n = len(self.web.seen)
        self.wait(lambda: len(self.web.seen) >= n + 2)
        self.assertEqual(self.log.read_text().count("WARNING"), 2)
        self.setting(False)
        time.sleep(2)
        n = len(self.web.seen)
        time.sleep(1.5)
        self.assertEqual(len(self.web.seen), n)
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(5), -signal.SIGTERM)

    def test_loop_does_not_repeat_what_the_start_logged(self):
        self.store.write_text(json.dumps(doc(notice())))
        env = {**self.env, "DSP_NOTICE_FIRST_S": "0.1", "DSP_NOTICE_EVERY_S": "0.3"}
        p = subprocess.Popen([sys.executable, "-I", PROG, "loop"], env=env, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.wait(lambda: len(self.web.seen) >= 2)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
