import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import usage

M = 1_000_000


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def line(model="claude-opus-5-5", ts=None, cwd="/a", mid="m1", req="r1", inp=M, out=0):
    return json.dumps({
        "type": "assistant", "timestamp": iso(ts or time.time()), "cwd": cwd, "requestId": req,
        "message": {"id": mid, "model": model, "usage": {
            "input_tokens": inp, "output_tokens": out,
            "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}},
    })


class CostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "proj").mkdir()
        self.f = self.root / "proj" / "s.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, *lines, tail=""):
        self.f.write_text("\n".join(lines) + "\n" + tail)

    def test_cost_opus(self):
        self.assertEqual(usage.cost("claude-opus-5-5", {"input": M, "output": 0, "cacheWrite": 0, "cacheRead": 0}), 15.0)

    def test_cost_unknown_model_is_zero(self):
        self.assertEqual(usage.cost("gpt-x", {"input": M, "output": 0, "cacheWrite": 0, "cacheRead": 0}), 0)

    def test_dedup_same_message_and_request(self):
        self.write(line(), line())
        idx = usage.CostIndex(self.root)
        idx.scan()
        self.assertEqual(idx.file_total(self.f), {"cost": 15.0, "tokens": M})

    def test_synthetic_and_no_usage_skipped(self):
        no_usage = json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}})
        self.write(line(model="<synthetic>", mid="x"), no_usage, line(mid="m2"))
        idx = usage.CostIndex(self.root)
        idx.scan()
        self.assertEqual(idx.file_total(self.f)["cost"], 15.0)

    def test_partial_last_line_ignored(self):
        self.write(line(), tail='{"message": {"usa')
        idx = usage.CostIndex(self.root)
        idx.scan()
        self.assertEqual(idx.file_total(self.f)["cost"], 15.0)

    def test_rescan_skips_unchanged(self):
        self.write(line())
        idx = usage.CostIndex(self.root)
        idx.scan()
        real = usage._read_records
        with mock.patch("usage._read_records", side_effect=real) as spy:
            idx.scan()
            self.assertEqual(spy.call_count, 0)
            with self.f.open("a") as fh:
                fh.write(line(mid="m2") + "\n")
            idx.scan()
            self.assertEqual(spy.call_count, 1)
        self.assertEqual(idx.file_total(self.f)["cost"], 30.0)

    def test_nested_subagent_logs_counted(self):
        sub = self.root / "proj" / "s" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-1.jsonl").write_text(line(mid="sub") + "\n")
        idx = usage.CostIndex(self.root)
        idx.scan()
        self.assertAlmostEqual(idx.summary(time.time(), str)["today"], 15.0)

    def test_summary_buckets(self):
        now = time.time()
        self.write(
            line(model="claude-opus-5-5", ts=now - 60, cwd="/a", mid="a"),
            line(model="claude-sonnet-5-5", ts=now - 3 * 86400, cwd="/b", mid="b"),
            line(model="claude-haiku-5-5", ts=now - 40 * 86400, cwd="/c", mid="c"),
        )
        idx = usage.CostIndex(self.root)
        idx.scan()
        s = idx.summary(now, lambda cwd: "P" + cwd)
        self.assertAlmostEqual(s["today"], 15.0)
        self.assertAlmostEqual(s["week"], 18.0)
        self.assertEqual(len(s["days"]), 7)
        self.assertAlmostEqual(s["days"][-1]["cost"], 15.0)
        self.assertEqual(s["byProject"][0], {"name": "P/a", "cost": 15.0, "tokens": M})
        self.assertEqual([m["name"] for m in s["byModel"]], ["opus-5-5", "sonnet-5-5"])
        self.assertEqual(s["byModel"][0]["share"], 83)
        self.assertEqual((s["todayTokens"], s["weekTokens"], s["days"][-1]["tokens"]), (M, 2 * M, M))
        self.assertEqual(s["byModel"][0]["tokenShare"], 50)
        p = s["periods"]
        self.assertAlmostEqual(p["7"]["cost"], 18.0)
        self.assertAlmostEqual(p["30"]["cost"], 18.0)  # the 40-day-old haiku line is past every period
        self.assertEqual((p["1"]["tokens"], p["30"]["tokens"]), (M, 2 * M))
        self.assertEqual([x["name"] for x in p["30"]["byProject"]], ["P/a", "P/b"])
        self.assertEqual([m["name"] for m in p["1"]["byModel"]], ["opus-5-5"])
        self.assertEqual([m["share"] for m in p["7"]["byModel"]], [83, 17])


if __name__ == "__main__":
    unittest.main()
