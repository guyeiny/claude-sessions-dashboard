# Usage sidebar: one window for Claude usage and sessions

Date: 2026-11-29 · Status: approved by Guy

## Why

Guy runs two menu bar apps: this dashboard (open sessions) and Claude Usage
(israelio/claude-usage-widget: limits and cost). He wants one overview of "my Claude":
how much is used and what is open, in his own repo. The usage app is someone else's
project, and it stays untouched. We rewrite only the parts we keep.

## What it looks like (layout B, picked from the mockup)

- **Left sidebar, about 300px**, top to bottom:
  - **Limits**: 5-hour, Weekly, and one card per per-model weekly window (Fable today).
    Each card has a percent, a bar colored by level (<50 green, <80 amber, else red), a tick
    for where an even pace would be now, a verdict (On track / Ahead of pace / Will run out)
    and a reset countdown, with the clock time on hover.
  - **Spend**: today's cost, 7-day cost and 7 daily bars (today highlighted).
  - **By project · 7 days**: name, cost and a share bar for each project.
  - **By model · 30 days**: share of spend.
  - **Plan**: plan name and the line "costs are API-equivalent estimates".
- **Main area**: the existing grouped cards, with these changes:
  - Each project group header shows that project's 7-day cost and a share bar.
  - Each card shows that session's cost and token count at the top right.
  - Cards are slimmer: the "Started with" block and the asks/tools/files `<details>` row
    are removed. That makes Compact mode almost a no-op, so the Compact toggle goes too.
- **Menu bar item**: the template gauge plus `42% · 61%` (5-hour · weekly).
- **Alerts** (Mac app only): one notification per window at the highest of 50/75/90%
  crossed, and one "will run out before reset" warning per window.
- Light and dark mode both follow the system, as now.
- **Minimum width, no stacking**: the sidebar always stays a fixed column. The page gets
  `min-width: 960px` (it scrolls sideways below that), and the Mac window's `minSize` is
  the same width. The mockup stacked the sidebar under 900px, which made the usage boxes
  stretch full width; Guy flagged that, so there's no stacking breakpoint.

Reference mockup: the throwaway `unified-mockup.html` from the brainstorm (layout B).

## Goals, non-goals and anti-goals

- Goals: the sidebar, cost on cards and groups, the menu bar percent, and the alerts above.
- Non-goals (dropped from the usage app): the pace chart, the token table, the Usage
  window with its Days/Sessions switch, CSV export, desktop widgets, daily/weekly digests,
  quiet hours, the editable price table UI, and self-update.
- Anti-goals:
  - Getting Guy rate-limited by Anthropic's usage endpoint.
  - Keychain password prompts.
  - Slowing the 10-second session refresh by re-reading every log file each time.

## Constraints

- `server.py` stays Python 3 standard library only. The Mac app stays Swift built by
  `mac-app/build.sh`, with no Xcode project.
- Limits come from `GET https://api.anthropic.com/api/oauth/usage` with headers
  `Authorization: Bearer <token>`, `anthropic-beta: oauth-2025-04-20` and
  `Accept: application/json`.
  - Read the token with `/usr/bin/security find-generic-password -s "Claude Code-credentials" -w`
    (JSON, `claudeAiOauth.accessToken`). Going through `security` avoids the prompt.
  - Response: `five_hour` and `seven_day` are `{utilization, resets_at}`. Per-model windows
    come from `limits[]` items with `kind == "weekly_scoped"` and
    `scope.model.display_name`; `seven_day_<name>` is the fallback.
  - The plan comes from `/api/oauth/profile`.
  - Fetch at most every 5 minutes while sessions are working and every 15 minutes when idle.
    Honour `Retry-After` on 429.
  - Cache the last good answer on disk, so a restart doesn't trigger a fetch. When a fetch
    fails, show the cached values marked "updated Xm ago".
- Cost comes from `~/.claude/projects/**/*.jsonl` assistant lines that have
  `message.usage` and `message.model` (skip `<synthetic>`).
  - De-duplicate by `message.id` + `requestId`.
  - Price per million tokens (input / output / cache write / cache read):
    - opus and fable: 15 / 75 / 18.75 / 1.50
    - sonnet: 3 / 15 / 3.75 / 0.30
    - haiku: 1 / 5 / 1.25 / 0.10
  - Scan only files whose size or mtime changed since the last scan, and keep per-file
    totals in memory.
  - Attribute cost to a project by the line's `cwd`, run through the existing
    `project_of()`.

## Approaches considered

1. **Port the needed logic into `server.py` and `index.html` (picked).** About 200 lines of
   Python for the token read, the fetch, the log scan and pricing. It's one code path, runs
   in the browser too (`python3 server.py`), and has no dependency on the other app.
2. Link the Swift `UsageCore` package into the Mac app and hand its data to the web view.
   This reuses tested code, but adds a Swift package build to `build.sh`, works only inside
   the Mac app, and splits the logic across two languages.
3. Keep Claude Usage installed and read the snapshot file it already writes. This is the
   least code, but it needs his app running and breaks when his format changes, so it
   isn't really one app.

## Decided

- Build on this repo, layout B, with the dropped features listed above.
- Alerts: thresholds and "will run out" only.

## Left to the builder (Claude's calls, open to correction)

- The new endpoint is `GET /api/usage`, which returns limits, spend, by-project, by-model
  and plan. `/api/sessions` gains `cost` and `tokens` per session. The browser polls usage
  every 60 seconds; only the server talks to Anthropic, on the schedule above.
- Alerts and the menu bar text live in `mac-app/main.swift`. It polls the local
  `/api/usage` once a minute and posts through `UNUserNotificationCenter`. It remembers the
  thresholds already sent per window and reset time in `UserDefaults`.
- If there's no CLI login, the sidebar shows the usage app's message: run `claude` in
  Terminal and sign in.
- Demo mode (`--demo`) gets made-up usage data, so screenshots still work.
- The `README.md` and `CLAUDE.md` sections for the removed compact mode and the
  asks/tools/files row are updated.
