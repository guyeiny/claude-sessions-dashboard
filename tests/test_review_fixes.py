import http.client
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import usage

RAW = {"five_hour": {"utilization": 42, "resets_at": None}, "seven_day": {"utilization": 61, "resets_at": None}}


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cache = self.dir / "c.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_cost_index_reads_wait_for_scan_lock(self):
        idx = usage.CostIndex(self.dir)
        idx.lock.acquire()
        t = threading.Thread(target=idx.summary, args=(time.time(), str))
        t.start()
        t.join(0.2)
        self.assertTrue(t.is_alive())
        idx.lock.release()
        t.join(1)
        self.assertFalse(t.is_alive())

    def test_short_retry_after_still_backs_off_ten_minutes(self):
        now = time.time()
        err = urllib.error.HTTPError("u", 429, "x", {"Retry-After": "30"}, io.BytesIO(b""))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            usage.Limits(self.cache, read=lambda: "t").get(now, True)
        self.assertEqual(json.loads(self.cache.read_text())["blockedUntil"], now + 600)

    def test_incomplete_read_backs_off_and_does_not_raise(self):
        now = time.time()
        with mock.patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"")):
            got = usage.Limits(self.cache, read=lambda: "t").get(now, True)
        self.assertEqual(got["error"], "Couldn't refresh")
        self.assertGreaterEqual(json.loads(self.cache.read_text())["blockedUntil"], now + 300)

    def test_profile_failure_keeps_fresh_usage_without_error(self):
        now = time.time()

        def fake(req, timeout):
            if req.full_url.endswith("/profile"):
                raise urllib.error.HTTPError("u", 404, "x", {}, io.BytesIO(b""))
            return io.BytesIO(json.dumps(RAW).encode())

        with mock.patch("urllib.request.urlopen", side_effect=fake):
            got = usage.Limits(self.cache, read=lambda: "t").get(now, True)
        self.assertIsNone(got["error"])
        self.assertEqual(len(got["windows"]), 2)
        self.assertEqual(json.loads(self.cache.read_text())["profileAt"], now)

    def test_no_pace_alert_for_early_small_burst(self):
        now = 1_000_000.0
        w = {"id": "five_hour", "name": "5-hour", "pct": 6, "resetsAt": now + 17400, "lengthS": 18000}
        self.assertEqual(usage.alerts([w], now), [])

    def test_alert_id_stable_when_reset_time_jitters(self):
        now = 1_000_000.0
        w = {"id": "five_hour", "name": "5-hour", "pct": 77, "lengthS": 18000}
        a = usage.alerts([{**w, "resetsAt": 1795968000.1}], now)
        b = usage.alerts([{**w, "resetsAt": 1795967999.9}], now)
        self.assertEqual(a[0]["id"], b[0]["id"])

    def test_odd_api_shape_does_not_break_get(self):
        now = time.time()
        self.cache.write_text(json.dumps({"usage": {"five_hour": {"utilization": "abc"}, "limits": {"x": 1}},
                                          "fetchedAt": now, "profileAt": now}))
        got = usage.Limits(self.cache, read=lambda: "t").get(now, True)
        self.assertEqual(got["windows"], [])


if __name__ == "__main__":
    unittest.main()
