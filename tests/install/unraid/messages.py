"""Stands in for the part of Unraid's web server that shows progress in the browser. Its update script tells everything there and
nowhere else, also that something failed, so the lines are kept in /pretend/messages for the tests to read."""
import http.server
import os
import socketserver

SOCKET, KEPT = "/var/run/nginx.socket", "/pretend/messages"


class Listener(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        said = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode(errors="replace")
        with open(KEPT, "a") as kept:
            kept.write(said.replace("\0", " ") + "\n")
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def address_string(self):
        return "unraid"  # a connection through a file has no address

    def log_message(self, *_):
        pass


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


if os.path.exists(SOCKET):
    os.unlink(SOCKET)
Server(SOCKET, Listener).serve_forever()
