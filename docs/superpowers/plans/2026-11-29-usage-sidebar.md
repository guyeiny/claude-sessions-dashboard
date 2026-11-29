# Usage Sidebar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Claude usage (limits, spend, cost per project/session, alerts, menu bar percent) to the sessions dashboard as a left sidebar, packed into the existing Mac app.

**Architecture:** A new stdlib module `usage.py` does the token read, the usage-endpoint fetch, the log scan and pricing. `server.py` exposes it at `GET /api/usage` and adds `cost`/`tokens` to each session. `index.html` draws the sidebar and the cost on cards and group headers. `mac-app/main.swift` polls `/api/usage` for the menu bar text and posts the alerts the server lists.

**Tech Stack:** Python 3 stdlib (`unittest` for tests), vanilla HTML/CSS/JS, Swift (Cocoa, WebKit, UserNotifications) built by `mac-app/build.sh`.

**Spec:** `docs/superpowers/specs/2026-11-29-usage-sidebar-design.md`

## Global Constraints

- `server.py` and `usage.py`: Python 3 standard library only.
- Mac app: Swift via `swiftc` in `mac-app/build.sh`; no Xcode project.
- Endpoint: `GET https://api.anthropic.com/api/oauth/usage`; headers `Authorization: Bearer <token>`, `anthropic-beta: oauth-2025-04-20`, `Accept: application/json`. Plan: `GET https://api.anthropic.com/api/oauth/profile`, same headers.
- Token: `/usr/bin/security find-generic-password -s "Claude Code-credentials" -w` → JSON `claudeAiOauth.accessToken` (and `expiresAt`, ms). Never a direct Keychain API read.
- Fetch at most every 300 s while any session is working, 900 s otherwise; honour `Retry-After` on 429 (default 600 s when missing).
- Prices, USD per million tokens (input / output / cache write / cache read): opus and fable 15 / 75 / 18.75 / 1.50; sonnet 3 / 15 / 3.75 / 0.30; haiku 1 / 5 / 1.25 / 0.10. Matched by lowercase substring of the model name; unknown models cost 0.
- Log lines count only with `message.usage` and `message.model` != `<synthetic>`; de-duplicate by `message.id + ":" + requestId`.
- Bar colours: < 50 % `--ok`, < 80 % `--busy`, else `--danger`. Alert thresholds: 50, 75, 90.
- No-login message: "No Claude Code CLI login found — run `claude` in Terminal and sign in". Expired: "Claude Code CLI login expired — run `claude` in Terminal to renew it".
- Layout: sidebar is a fixed 300 px column, never stacks; `body { min-width: 960px }`; Mac window `minSize` width 960.
- Copy: the sidebar's plan block says "Costs are API-equivalent estimates."

## Review Focus

1. **No CLI login / `security` fails or hangs** → sidebar shows the no-login message, sessions still load; `security` call has a 10 s timeout.
2. **Usage endpoint returns 429 or is offline** → last cached values shown with "updated Xm ago", no retry before the back-off ends.
3. **Huge or half-written `.jsonl` (a session writing right now)** → partial last line is skipped, not a crash; unchanged files are not re-read.
4. **A window with `resets_at: null` or a per-model window that disappears** → card shows the percent without countdown; no exception.
5. **Restarting the server or app** → cached usage is used, no fetch on start if the last one is younger than the gap; alerts already posted for this reset are not posted again.

---

### Task 1: Cost from the logs (`usage.py`)

**Files:**
- Create: `usage.py`
- Create: `tests/test_usage_cost.py`

**Interfaces:**
- Produces:
  - `PRICES: dict[str, tuple[float, float, float, float]]`
  - `cost(model: str, t: dict) -> float` — `t` has keys `input`, `output`, `cacheWrite`, `cacheRead`.
  - `class CostIndex(root: Path)` with `scan() -> None` (re-reads only files whose `(size, mtime)` changed) and:
    - `file_total(path: Path) -> dict` → `{"cost": float, "tokens": int}` (tokens = all four counts summed)
    - `summary(now: float, project_of: Callable[[str], str]) -> dict` →
      `{"today": float, "week": float, "days": [{"date": "YYYY-MM-DD", "cost": float}] * 7 (oldest first, local time),
        "byProject": [{"name": str, "cost": float}] (7 days, desc), "byModel": [{"name": str, "share": int}] (30 days, desc, percent rounded)}`
  - Usage-line fields: `message.usage.input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`; `timestamp` (ISO, `Z`); `cwd`.

- [ ] **Step 1: Write the failing tests** in `tests/test_usage_cost.py` (`unittest`, fixtures written to a `tempfile.TemporaryDirectory()`):
  - `test_cost_opus`: `cost("claude-opus-5-5", {"input":1_000_000,"output":0,"cacheWrite":0,"cacheRead":0}) == 15.0`
  - `test_cost_unknown_model_is_zero`: `cost("gpt-x", {...1M input...}) == 0`
  - `test_dedup_same_message_and_request`: two identical usage lines in one file → `file_total` cost counted once.
  - `test_synthetic_and_no_usage_skipped`: lines with model `<synthetic>` or no `usage` add nothing.
  - `test_partial_last_line_ignored`: file ending in `{"message": {"usa` → no exception, earlier lines counted.
  - `test_rescan_skips_unchanged`: after `scan()`, patch the parser (count calls) and `scan()` again → 0 files parsed; append a line → 1 file parsed.
  - `test_summary_buckets`: one opus line today in cwd `/a`, one sonnet line 3 days ago in `/b`, one 40 days ago → `today` = first cost, `week` = both, `len(days) == 7`, `byProject[0]["name"] == project_of("/a")`, 40-day line excluded from `byModel`.

- [ ] **Step 2: Run to verify they fail**

Run: `python3 -m unittest tests.test_usage_cost -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'usage'`

- [ ] **Step 3: Implement `PRICES`, `cost()` and `CostIndex` in `usage.py`**

Keep one record per de-dup id: `(ts: float, model: str, tokens: dict, cwd: str)` per file in a dict `{path: (size, mtime, records)}`; `summary()` iterates all records. Read files line by line with `json.loads` in a `try`.

- [ ] **Step 4: Run to verify they pass**

Run: `python3 -m unittest tests.test_usage_cost -v`
Expected: 7 tests OK

- [ ] **Step 5: Commit**

```bash
git add usage.py tests/test_usage_cost.py
git commit -m "Add log-based cost index for the usage sidebar"
```

### Task 2: Limits, plan and alerts (`usage.py`)

**Files:**
- Modify: `usage.py`
- Create: `tests/test_usage_limits.py`
- Modify: `.gitignore` (add `usage-cache.json`)

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces:
  - `read_token(run=subprocess.run) -> str` — raises `LoginError(msg)` with the no-login message (missing item, non-zero exit, timeout 10 s, bad JSON).
  - `decode_limits(obj: dict) -> list[dict]` → `[{"id": "five_hour"|"seven_day"|<model lowercase>, "name": "5-hour"|"Weekly"|"Weekly <Display>", "pct": float, "resetsAt": float|None (epoch s), "lengthS": 18000|604800}]`, in that order; per-model windows from `limits[]` `kind == "weekly_scoped"` (`scope.model.display_name`), fallback `seven_day_<name>` dicts with `utilization`.
  - `plan_name(profile: dict) -> str` — `organization.organization_type` `claude_max` → `"Max"` + `" " + m.group(1)` when `rate_limit_tier` matches `r"(\d+x)$"`; `claude_pro` → `"Pro"`; `claude_team` → `"Team"`; `claude_enterprise` → `"Enterprise"`; else `""`.
  - `verdict(pct: float, resets_at: float|None, length_s: int, now: float) -> dict` → `{"elapsed": float 0–100, "pace": float (pct − elapsed), "label": "On track"|"Ahead of pace"|"Will run out"}`; projected = `pct / max(elapsed, 5) * 100`; `> 110` → Will run out; else `pace > 0` → Ahead of pace; else On track (the 10 % margin is what leaves room for "Ahead of pace"). `resets_at` None → elapsed 0, label On track.
  - `should_fetch(now: float, last: float|None, working: bool, blocked_until: float|None) -> bool` — gap 300 s when `working` else 900 s.
  - `alerts(windows: list[dict], now: float) -> list[dict]` → `[{"id": f"{w['id']}:{int(resetsAt)}:{level}", "title": str, "body": str}]`; `level` = highest of 50/75/90 crossed (one item per window), plus `f"{id}:{reset}:pace"` when the verdict is Will run out.
  - `class Limits(cache: Path)` with `get(now: float, working: bool) -> dict` →
    `{"windows": [...decode_limits items each merged with verdict(...)], "plan": str, "updatedAt": float|None, "error": str|None, "alerts": [...]}`.
    Loads/saves `cache` (`{"usage": raw, "profile": raw, "fetchedAt": float, "profileAt": float, "blockedUntil": float|None}`); fetches usage only when `should_fetch`; profile at most once per 86400 s; 401 → error = expired message; 429 → `blockedUntil = now + Retry-After or 600`; network error → keep cached values, error = `"Couldn't refresh"`.
  - HTTP via `urllib.request` with a 15 s timeout; header values from Global Constraints.

- [ ] **Step 1: Write the failing tests** in `tests/test_usage_limits.py`:
  - `test_decode_basic`: `{"five_hour":{"utilization":42,"resets_at":"2026-11-29T16:09:00.134955+00:00"},"seven_day":{"utilization":61,"resets_at":None}}` → ids `["five_hour","seven_day"]`, `pct == 42`, second `resetsAt is None`.
  - `test_decode_scoped_model`: `limits: [{"kind":"weekly_scoped","percent":18,"resets_at":None,"scope":{"model":{"display_name":"Fable"}}}]` → third item `{"id":"fable","name":"Weekly Fable","pct":18}`.
  - `test_plan_name`: `claude_max` + `default_claude_max_5x` → `"Max 5x"`; `claude_pro` → `"Pro"`.
  - `test_verdict`: 5-hour window half elapsed: pct 42 → `"On track"`, pace ≈ −8; pct 60 → `"Will run out"`; pct 52 → `"Ahead of pace"`.
  - `test_should_fetch`: last 200 s ago working → False; 301 s working → True; 600 s idle → False; blocked_until in future → False.
  - `test_alerts_levels`: pct 77 → one alert id ending `:75`; pct 30 and not running out → `[]`.
  - `test_read_token_missing`: `run` stub returning exit 44 → `LoginError` whose message starts "No Claude Code CLI login found".
  - `test_limits_uses_cache_on_restart`: write a cache with `fetchedAt = now - 60`; patch `urllib.request.urlopen` to fail the test if called; `Limits(cache).get(now, working=True)["windows"]` comes from the cache.
  - `test_limits_429_backoff`: `urlopen` raises `HTTPError` 429 with `Retry-After: 120` → `blockedUntil == now + 120`; a second `get(now + 60, True)` makes no request.

- [ ] **Step 2: Run to verify they fail**

Run: `python3 -m unittest tests.test_usage_limits -v`
Expected: FAIL — `AttributeError: module 'usage' has no attribute 'decode_limits'`

- [ ] **Step 3: Implement the functions and `Limits` in `usage.py`**

ISO parse: `datetime.fromisoformat()` handles the 6-digit fraction and `+00:00`. Guard `Limits.get` with a `threading.Lock` (the server is threaded).

- [ ] **Step 4: Run all tests**

Run: `python3 -m unittest discover tests -v`
Expected: all OK

- [ ] **Step 5: Commit**

```bash
git add usage.py tests/test_usage_limits.py .gitignore
git commit -m "Add usage limits, plan, pacing and alerts"
```

### Task 3: Server wiring and demo data

**Files:**
- Modify: `server.py` (imports, `load_sessions()`, `demo_sessions()`, `Handler.do_GET`)
- Create: `demo/usage.json`
- Create: `tests/test_server_usage.py`

**Interfaces:**
- Consumes: `CostIndex`, `Limits` from Tasks 1–2.
- Produces:
  - Module globals in `server.py`: `COSTS = usage.CostIndex(PROJECTS_DIR)`, `LIMITS = usage.Limits(HERE / "usage-cache.json")`.
  - `load_usage() -> dict` → `{**LIMITS.get(now, working), "spend": COSTS.summary(now, lambda cwd: project_of(cwd, None))}`; `working` = any `SESSIONS_DIR/*.json` with `status == "busy"` (read the registry files directly; don't call `load_sessions()`). In demo mode returns `demo/usage.json` with `updatedAt` set to now.
  - `GET /api/usage` → `json.dumps(load_usage())`.
  - Every session dict from `load_sessions()` gains `"cost": float` and `"tokens": int` from `COSTS.file_total(transcript)` (0 when no transcript). `COSTS.scan()` runs once at the top of `load_sessions()`.
  - `demo/usage.json`: the mockup's numbers — windows 5-hour 42 %, Weekly 61 %, Weekly Fable 18 %; today 32.71; seven days `[21, 48, 9, 2, 35, 38, 32.71]`; plan `"Max 5x"`; `alerts: []`. Each `demo/sessions.json` entry gains a `cost` and `tokens`.

- [ ] **Step 1: Write the failing tests** in `tests/test_server_usage.py`: start `ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)` in a thread with `server.DEMO = True`:
  - `test_usage_endpoint_demo`: `GET /api/usage` → 200, `len(body["windows"]) == 3`, `body["plan"] == "Max 5x"`, `len(body["spend"]["days"]) == 7`.
  - `test_sessions_have_cost`: `GET /api/sessions` → every item has numeric `cost` and `tokens`.

- [ ] **Step 2: Run to verify they fail**

Run: `python3 -m unittest tests.test_server_usage -v`
Expected: FAIL — `/api/usage` returns 404

- [ ] **Step 3: Implement the wiring and demo data**

- [ ] **Step 4: Run all tests**

Run: `python3 -m unittest discover tests -v`
Expected: all OK

- [ ] **Step 5: Check it live**

Run: `python3 server.py --no-open` (background), then `curl -s 127.0.0.1:8765/api/usage | python3 -m json.tool | head -40`
Expected: real windows (or the no-login `error`), non-zero `spend.week`

- [ ] **Step 6: Commit**

```bash
git add server.py demo/ tests/test_server_usage.py
git commit -m "Serve usage at /api/usage and add cost to each session"
```

### Task 4: Sidebar and card changes (`index.html`)

**Files:**
- Modify: `index.html` (CSS block, layout markup near the toolbar at line ~253, `chips()`/`context()`/`card()`/`render()`, compact code at lines ~279 and ~548–558)

**Interfaces:**
- Consumes: `GET /api/usage` and the session `cost`/`tokens` from Task 3.
- Produces: `renderUsage(u)`; `money(v) -> "$12.34"`; usage polled every 60 s, sessions keep their 10 s poll.

- [ ] **Step 1: Layout.** Wrap the groups in `<div class="split"><aside id="usage"></aside><main>…</main></div>`: `grid-template-columns: 300px 1fr`, no media query that stacks it; `body { min-width: 960px }`.
- [ ] **Step 2: `renderUsage(u)`.** Sections in the order of the spec: Limits, Spend, By project · 7 days, By model · 30 days, Plan. Use the mockup's markup and classes (`.limit`, `.bar` with `<i>` fill and `<b>` tick at `elapsed`%, `.spend`, `.bars`, `.share`). Countdown text from `resetsAt` (`2h 14m`, or the weekday when > 24 h), clock time in `title`. When `u.error` is set, show it in a muted note at the top of the sidebar and keep the values; when `updatedAt` is older than 20 min, show "updated Xm ago".
- [ ] **Step 3: Cards and groups.** Card: cost (`money(s.cost)`) and `fmtTokens(s.tokens)` (`2.1M tok`, `840k tok`) top right. Group header: the group's 7-day cost from `u.spend.byProject` matched by name, plus a 70 px share bar. Remove the "Started with" block, the `<details>` row, the `#compact` button, `compact` state and `body.compact` CSS. Keep "Latest ask" (one line) and the last reply (two-line clamp on an inner `<p>`).
- [ ] **Step 4: Search.** Nothing removed from the search filter; only rendering changes.
- [ ] **Step 5: Verify in the browser.** `python3 server.py --demo --no-open`, open `http://127.0.0.1:8765` in the built-in browser at 1280×860 and at 960×800, light and dark. Expected: sidebar stays a column at 960, nothing overlaps, cards show cost, no Compact button. Then the same with real data (no `--demo`).
- [ ] **Step 6: Update docs.** `README.md`: Features gets the usage sidebar and the cost; Compact mode bullet removed; demo screenshots retaken (`docs/dashboard-light.png`, `docs/dashboard-dark.png`) from `--demo`. `CLAUDE.md`: replace the Compact mode section with a Usage sidebar section (data sources, fetch gaps, min width, why no stacking).
- [ ] **Step 7: Commit**

```bash
git add index.html README.md CLAUDE.md docs/
git commit -m "Add the usage sidebar; show cost on cards and groups; drop compact mode"
```

### Task 5: Mac app — min width, menu bar percent, alerts

**Files:**
- Modify: `mac-app/main.swift` (`applicationDidFinishLaunching`, `setupStatusItem`, new usage poll)
- Modify: `mac-app/build.sh` (copy `usage.py`; keep `swiftc` single file)
- Modify: `CLAUDE.md` (Mac app section)

**Interfaces:**
- Consumes: `GET /api/usage` (`windows[0..1].pct`, `alerts[]`).
- Produces: `pollUsage()` on a 60 s `Timer`, started after `waitForServer` succeeds.

- [ ] **Step 1:** `window.minSize = NSSize(width: 960, height: 600)`.
- [ ] **Step 2:** Status item becomes `NSStatusItem.variableLength`; `button.imagePosition = .imageLeading`; title = `"\(Int(fiveHour))% · \(Int(weekly))%"` from the first two windows, monospaced-digit system font 12 pt; title empty when the fetch failed or `windows` is empty.
- [ ] **Step 3:** Alerts: `UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])` at launch; for each `alerts[]` item whose `id` is not in `UserDefaults` array `sentAlerts`, post a `UNNotificationRequest(identifier: id, …)` with its `title`/`body`, then store the id (keep the last 50).
- [ ] **Step 4:** `build.sh`: `cp server.py usage.py index.html …`.
- [ ] **Step 5: Verify by running the app.** `./mac-app/build.sh && open "build/Claude Sessions Dashboard.app"`. Expected: menu bar shows gauge + `NN% · NN%`; the window can't be dragged narrower than 960; the sidebar shows real data. For alerts, temporarily lower the threshold list in `usage.py` to `[1]`, rebuild, confirm one notification appears once and not again after relaunch, then restore `[50, 75, 90]`.
- [ ] **Step 6: Update `CLAUDE.md`** Mac app section (menu bar title, alerts via `/api/usage`, `sentAlerts`, min width).
- [ ] **Step 7: Commit**

```bash
git add mac-app/ CLAUDE.md
git commit -m "Mac app: usage percent in the menu bar, limit alerts, 960px min width"
```
