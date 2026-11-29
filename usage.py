"""Claude usage for the dashboard sidebar: cost from the Claude Code logs, limits from Anthropic.

Stdlib only. Costs are API-equivalent estimates from PRICES, not the subscription bill.
"""
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# USD per million tokens: input, output, cache write, cache read. Matched by substring of the model name.
PRICES = {
    "opus": (15, 75, 18.75, 1.50),
    "fable": (15, 75, 18.75, 1.50),
    "sonnet": (3, 15, 3.75, 0.30),
    "haiku": (1, 5, 1.25, 0.10),
}
DAY = 86400


def cost(model, t):
    m = model.lower()
    p = next((v for k, v in PRICES.items() if k in m), None)
    if not p:
        return 0
    return (t["input"] * p[0] + t["output"] * p[1] + t["cacheWrite"] * p[2] + t["cacheRead"] * p[3]) / 1_000_000


def _iso_ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _read_records(path):
    """{dedup id: (ts, model, tokens, cwd)} for every assistant usage line in one transcript."""
    out = {}
    try:
        fh = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for raw in fh:
            if '"usage"' not in raw:
                continue
            try:
                obj = json.loads(raw)
                msg = obj["message"]
                u, model = msg["usage"], msg["model"]
            except (ValueError, KeyError, TypeError):
                continue  # partial line still being written, or not a usage line
            ts = _iso_ts(obj.get("timestamp"))
            if model == "<synthetic>" or ts is None:
                continue
            tokens = {"input": u.get("input_tokens") or 0, "output": u.get("output_tokens") or 0,
                      "cacheWrite": u.get("cache_creation_input_tokens") or 0,
                      "cacheRead": u.get("cache_read_input_tokens") or 0}
            out[f"{msg.get('id')}:{obj.get('requestId', '')}"] = (ts, model, tokens, obj.get("cwd") or "")
    return out


class CostIndex:
    """Per-transcript usage records, re-read only when a file's size or mtime changes."""

    def __init__(self, root):
        self.root = Path(root)
        self.files = {}  # path -> (size, mtime, records)

    def scan(self):
        seen = set()
        for f in self.root.rglob("*.jsonl"):  # includes <session>/subagents/*.jsonl
            try:
                st = f.stat()
            except OSError:
                continue
            seen.add(f)
            old = self.files.get(f)
            if old and old[:2] == (st.st_size, st.st_mtime):
                continue
            self.files[f] = (st.st_size, st.st_mtime, _read_records(f))
        for f in set(self.files) - seen:
            del self.files[f]

    def file_total(self, path):
        entry = self.files.get(Path(path)) if path else None
        recs = entry[2].values() if entry else ()
        return {"cost": sum(cost(m, t) for _, m, t, _ in recs),
                "tokens": sum(sum(t.values()) for _, _, t, _ in recs)}

    def summary(self, now, project_of):
        today = datetime.fromtimestamp(now).date()
        days = [datetime.fromtimestamp(now - i * DAY).date() for i in range(6, -1, -1)]
        by_day, by_project, by_model = defaultdict(float), defaultdict(float), defaultdict(float)
        seen = set()  # a resumed session repeats lines in a new transcript
        for _, _, recs in self.files.values():
            for rid, (ts, model, t, cwd) in recs.items():
                if rid in seen or now - ts > 30 * DAY:
                    continue
                seen.add(rid)
                c = cost(model, t)
                by_model[model.removeprefix("claude-")] += c
                d = datetime.fromtimestamp(ts).date()
                if d in days:
                    by_day[d] += c
                    by_project[project_of(cwd)] += c
        total30 = sum(by_model.values()) or 1
        return {
            "today": by_day[today],
            "week": sum(by_day[d] for d in days),
            "days": [{"date": d.isoformat(), "cost": by_day[d]} for d in days],
            "byProject": [{"name": n, "cost": c} for n, c in sorted(by_project.items(), key=lambda x: -x[1])],
            "byModel": [{"name": n, "share": round(c / total30 * 100)}
                        for n, c in sorted(by_model.items(), key=lambda x: -x[1]) if c > 0],
        }
