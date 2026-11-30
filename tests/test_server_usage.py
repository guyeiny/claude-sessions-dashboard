import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

import server


class ServerUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DEMO = True
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.DEMO = False

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            self.assertEqual(r.status, 200)
            return json.loads(r.read())

    def test_usage_endpoint_demo(self):
        body = self.get("/api/usage")
        self.assertEqual(len(body["windows"]), 3)
        self.assertEqual(body["plan"], "Max 5x")
        self.assertEqual(len(body["spend"]["days"]), 7)
        self.assertEqual(body["windows"][0]["label"], "On track")
        self.assertIn("elapsed", body["windows"][0])

    def test_sessions_have_cost(self):
        for s in self.get("/api/sessions"):
            self.assertIsInstance(s["cost"], (int, float))
            self.assertIsInstance(s["tokens"], int)


if __name__ == "__main__":
    unittest.main()
