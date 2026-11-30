import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import server

ASLEEP = {"pid": -181395847631017, "name": "Morning: sessions with uncommitted changes", "asleep": True}


class AsleepOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DEMO = True  # actions only report what they would do
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.DEMO = False

    def test_open_asleep_chat_with_negative_pid(self):
        req = urllib.request.Request(f"{self.base}/api/open/{ASLEEP['pid']}", method="POST",
                                     headers={"X-Token": server.TOKEN})
        with mock.patch("server.load_sessions", return_value=[ASLEEP]):
            with urllib.request.urlopen(req, timeout=5) as r:
                body = json.loads(r.read())
        self.assertTrue(body["ok"])
        self.assertIn("Morning", body["message"])


if __name__ == "__main__":
    unittest.main()
