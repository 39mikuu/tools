"""Minimal authenticated, route-allowlisted, streaming HTTP reverse proxy."""
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
import threading

ROUTES = {("GET", "/v1/models"), ("POST", "/v1/chat/completions"),
          ("POST", "/v1/completions"), ("POST", "/v1/messages"),
          ("POST", "/v1/messages/count_tokens"), ("POST", "/v1/responses")}
BACKEND_PORT = 8090
MAX_BODY = 32 * 1024 * 1024
MAX_STREAMS = 8
TIMEOUT = 900
PASS_HEADERS = ("anthropic-version", "anthropic-beta")
KEY = ""
MAYA_KEY = ""

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16
    slots = threading.BoundedSemaphore(MAX_STREAMS)

    def process_request(self, request, addr):
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, addr)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, addr):
        try:
            super().process_request_thread(request, addr)
        finally:
            self.slots.release()

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(30)
        return sock, addr

    def handle_error(self, request, addr):
        # Do not echo user input, API headers or prompts into logs.
        pass

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "GLM-Gateway"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reject(self, code):
        self.close_connection = True
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def authorized(self):
        bearer = self.headers.get_all("Authorization", [])
        alt = self.headers.get_all("x-api-key", [])
        if len(bearer) + len(alt) != 1:
            return False
        given = bearer[0][7:] if bearer and bearer[0].startswith("Bearer ") else (alt[0] if alt else "")
        return hmac.compare_digest(given.encode("utf-8"), KEY.encode("ascii"))

    def forward(self):
        self.close_connection = True
        if not self.authorized():
            return self.reject(401)
        if self.headers.get("Origin"):
            return self.reject(403)
        # Exact paths only; never forward URL queries, arbitrary paths or management requests.
        route = self.path
        if route in ("/v1/messages?beta=true", "/v1/messages/count_tokens?beta=true"):
            route = route.split("?", 1)[0]
        if (self.command, route) not in ROUTES:
            return self.reject(404)
        if self.headers.get_all("Transfer-Encoding") or self.headers.get("Expect"):
            return self.reject(400)
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) > 1 or (lengths and not lengths[0].isascii()) or (lengths and not lengths[0].isdigit()):
            return self.reject(400)
        if self.command == "POST" and not lengths:
            return self.reject(411)
        if lengths and len(lengths[0]) > 10:
            return self.reject(413)
        n = int(lengths[0]) if lengths else 0
        if n > MAX_BODY:
            return self.reject(413)
        if self.command == "GET" and n:
            return self.reject(400)
        if self.command == "POST" and self.headers.get_content_type() != "application/json":
            return self.reject(415)
        try:
            body = self.rfile.read(n) if n else None
        except (OSError, socket.timeout):
            return self.reject(408)
        if n and len(body) != n:
            return self.reject(400)
        headers = {"Authorization": "Bearer " + MAYA_KEY, "Accept-Encoding": "identity"}
        if self.command == "POST":
            headers["Content-Type"] = "application/json"
        for name in PASS_HEADERS:
            vals = self.headers.get_all(name, [])
            if len(vals) > 1:
                return self.reject(400)
            if vals:
                headers[name] = vals[0]
        conn = http.client.HTTPConnection("127.0.0.1", BACKEND_PORT, timeout=TIMEOUT)
        started = False
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            response = conn.getresponse()
            self.connection.settimeout(TIMEOUT)
            self.send_response(response.status)
            started = True
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.send_header("Cache-Control", "no-store, no-transform")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            # http.client decodes upstream chunking; close-delimit the downstream body.
            while True:
                data = response.read1(16384)
                if not data:
                    break
                self.wfile.write(data)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not started:
                self.reject(502)
        finally:
            conn.close()

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = do_OPTIONS = do_HEAD = forward

def main():
    global KEY, MAYA_KEY
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    KEY, MAYA_KEY = cfg["api_key"], cfg["maya_key"]
    if any(len(x) != 64 or any(c not in "0123456789abcdef" for c in x) for x in (KEY, MAYA_KEY)):
        raise ValueError("Missing or invalid API key")
    Server(("127.0.0.1", 8091), Handler).serve_forever()

if __name__ == "__main__":
    main()
