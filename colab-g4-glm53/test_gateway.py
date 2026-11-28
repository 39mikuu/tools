"""Offline HTTP contract tests with a fake backend; no cloud allocation."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
import gateway

class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        body = b'{"data":[]}'
        self.send_response(200 if self.headers.get("Authorization") == "Bearer " + gateway.MAYA_KEY else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

class GatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gateway.KEY = "a" * 64
        gateway.MAYA_KEY = "b" * 64
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 8090), Fake)
        cls.proxy = gateway.Server(("127.0.0.1", 0), gateway.Handler)
        for server in (cls.backend, cls.proxy):
            threading.Thread(target=server.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        for server in (cls.proxy, cls.backend):
            server.shutdown()
            server.server_close()
    def req(self, path, headers=None, method="GET", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=3)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()
    def test_auth(self):
        self.assertEqual(self.req("/v1/models")[0], 401)
        self.assertEqual(self.req("/v1/models", {"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.req("/v1/models", {"Authorization": "Bearer " + gateway.KEY})[0], 200)
        self.assertEqual(self.req("/v1/models", {"x-api-key": gateway.KEY})[0], 200)
    def test_block_admin_and_origin(self):
        h = {"x-api-key": gateway.KEY}
        self.assertEqual(self.req("/settings", h)[0], 404)
        self.assertEqual(self.req("/v1/models?anything=1", h)[0], 404)
        self.assertEqual(self.req("/v1/models", {**h, "Origin": "https://other.example"})[0], 403)
        self.assertEqual(self.req("/v1/models", {**h, "Authorization": "Bearer " + gateway.KEY})[0], 401)
    def test_content_type(self):
        self.assertEqual(self.req("/v1/messages", {"x-api-key": gateway.KEY}, "POST", b"{}")[0], 415)

if __name__ == "__main__":
    unittest.main()
