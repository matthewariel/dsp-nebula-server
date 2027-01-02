"""Talks to the WebUI for the install tests, from this machine or from inside a box. Standard library only."""
import json
import subprocess
import sys
import time


class Failed(AssertionError):
    """The image, the form or the README did not do what the check expects."""


def expect(condition, message):
    if not condition:
        raise Failed(message)


def wait_for(probe, seconds, what, every=0.5):
    """Polls until probe() gives something and returns that. A probe may raise Failed to give up early."""
    end = time.monotonic() + seconds
    while True:
        value = probe()
        if value:
            return value
        if time.monotonic() >= end:
            raise Failed(f"{what} did not happen within {seconds} s")
        time.sleep(every)


# Runs with -c, here or in a box. Asks for a page, or opens the view of the Steam window as noVNC in the browser does and
# returns the first thing that comes back from it.
ASK = r"""
import base64, http.client, json, os, socket, sys
asked = json.load(sys.stdin)
host, port = asked["host"], asked["port"]
try:
    if asked["what"] == "window":
        line = socket.create_connection((host, port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        line.sendall(f"GET /websockify HTTP/1.1\r\nHost: {host}:{port}\r\nOrigin: http://{host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n\r\n".encode())
        got = b""
        while b"RFB 0" not in got:
            more = line.recv(4096)
            if not more: break
            got += more
        print(json.dumps([0, got.decode("latin-1")]))
    else:
        line = http.client.HTTPConnection(host, port, timeout=20)
        body = None if asked["body"] is None else json.dumps(asked["body"])
        line.request("GET" if body is None else "POST", asked["what"], body, {} if body is None else
                     {"Content-Type": "application/json", "X-DSP-Request": "1", "Origin": f"http://{host}:{port}"})
        reply = line.getresponse()
        print(json.dumps([reply.status, reply.read().decode(errors="replace")]))
except OSError as problem:
    print(json.dumps([-1, str(problem)]))
"""


class Page:
    def __init__(self, host, port, box=None):
        """With a box the questions come from inside it, which is how to reach a page that only answers on localhost."""
        self.host, self.port, self.box = host, port, box

    def ask(self, what, body=None):
        question = json.dumps({"host": self.host, "port": self.port, "what": what, "body": body}).encode()
        if self.box:
            said = self.box.run_inside(["python3", "-c", ASK], question)
        else:
            said = subprocess.run([sys.executable, "-c", ASK], input=question, stdout=subprocess.PIPE, check=True).stdout.decode()
        return json.loads(said)

    def get(self, path):
        """The answer as JSON. A page that does not answer that way is a fault, and the answer is named."""
        code, text = self.ask(path)
        expect(code == 200, f"{path} on port {self.port} answers {code}: {text[:200]}")
        return json.loads(text)

    def post(self, path, body):
        code, text = self.ask(path, body)
        expect(code in (200, 202), f"{path} with {body} answers {code}: {text[:300]}")
        return json.loads(text)

    def window(self):
        """Whether the view of the Steam window leads to a screen: VNC names itself first."""
        return "RFB 0" in self.ask("window")[1]

    def sign_in(self, seconds=240):
        """Waits until the page shows Steam's sign-in window. Returns the page's state.
        1.0.0 had no /api/state, only the setup's own file."""
        def shown():
            code, text = self.ask("/api/state")
            if code == 404:
                code, text = self.ask("/status.json")
            if code != 200:
                return None
            state = json.loads(text)
            status = state.get("status", state) or {}
            expect(status.get("state") not in ("failed", "steam-stopped"), f"the setup stopped: {status}")
            return status.get("state") == "waiting-for-sign-in" and state
        return wait_for(shown, seconds, "the Steam sign-in page")
