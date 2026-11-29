@AGENTS.md

## Claude Code notes

- This dashboard can see the Claude Code session you're running in (its card is titled after your conversation). Don't close it from the UI.
- To check the UI, use the Chrome tools on `http://127.0.0.1:8765` in a new tab, then close the tab. Toggling grouping or collapsing groups changes the user's saved `csd:*` preferences in that browser, so put them back afterwards.
- To restart the server, run `python3 server.py --no-open` as a background command after killing the old one; the previous background task then reports exit 143, which is expected.
- When adding a field to a session, update `load_sessions()` (server) and the card rendering (`chips` / `context` / `card` in `index.html`) together, and add it to the search filter in `render()` if it's text worth searching.

## Mac app (`mac-app/`)

- `./mac-app/build.sh` builds `build/Claude Sessions Dashboard.app` (git-ignored): a Swift/WKWebView wrapper, no Xcode project.
- On launch it copies the bundled `server.py`, `index.html`, `demo/` to `~/Library/Application Support/Claude Sessions Dashboard/` and runs them with `/usr/bin/python3` on a free port, so it never clashes with a manual server on 8765 and never writes `attach-tabs.json` inside the signed bundle.
- External links (Jira, PRs) open in the default browser. Quitting the app terminates the server.
- Icon: `mac-app/icon.png`, drawn in code by `swift mac-app/make-icon.swift b mac-app/icon.png` from `mac-app/claude-logo.png` (option B: dark tile, green/amber/red half gauge, the original Claude icon as a corner badge). Options A (burst as gauge hub) and C (burst bleeding off the corner) were rejected; the first try (thin drawn burst inside a 270° tick ring) was too subtle. Keep everything inside the 824px tile: anything sticking out (the first B had the badge overhang) makes macOS wrap the icon in a grey frame. `build.sh` turns the PNG into `AppIcon.icns`.
- After changing `server.py` or `index.html`, rerun `build.sh` — the app holds its own copy.
- Menubar app: a status item (`menuBarIcon()`, a one-colour template half gauge drawn in code) is always there. Left click toggles the window; right/control click opens Show/Hide, Set Shortcut…, Reload, Quit. Guy chose a normal window with a Dock icon over a popover: closing it (Cmd-W, close button, shortcut, icon) only hides it, and switches the activation policy to `.accessory` so the Dock icon goes too; showing switches back to `.regular`. The server keeps running while hidden. Cmd-H is the plain macOS hide and keeps the Dock icon.
- Global shortcut: Set Shortcut… records the next key press with ⌘/⌥/⌃ (Esc cancels, "Remove Shortcut" clears it) into `UserDefaults` (`shortcutKeyCode`, `shortcutMods`, `shortcutChar`) and registers it with Carbon `RegisterEventHotKey`, which needs no Accessibility permission. Toggle rule: hide if the dashboard is frontmost, otherwise show and bring it forward.
- Usage (2026-11-29): `pollUsage()` reads the local `/api/usage` every 60 s once the server is up. The status item is `variableLength` with the gauge plus `5% · 22%` (5-hour · weekly; empty on error). Alerts come from the server's `alerts[]`; the app posts each id once through `UNUserNotificationCenter` and keeps the last 50 ids in `UserDefaults` `sentAlerts`, so relaunches don't repeat them. `window.minSize` width is 960, matching the page's `min-width`.
- `build.sh` bundles `server.py`, `usage.py`, `index.html` and `demo/`; a new server-side module must be added to its `cp` line.
- Testing it: `osascript` via System Events can click the status item (`menu bar item 1 of menu bar 2` of process `ClaudeSessionsDashboard`) and press keys; `lsappinfo info -only ApplicationType` shows `Foreground` vs `UIElement`. Make sure the dashboard is frontmost before sending Cmd-W, or it lands on whatever app is in front.

## Grouping

- Age groups (`AGE` in `index.html`) bucket by time since `updatedAt` (else `startedAt`): 0–12 h, 12–24 h, 1–3 days, 3+ days. Ended sessions are bucketed by age too, not split out.
- Switching to Age always starts oldest-first; clicking Age while active flips the order (`csd:ageOldestFirst`).

## Location chip

- Each card shows one location chip (`location` from `location_of()`): the working folder name; for a Desktop "No folder" (scratch) session, its sidebar section; if it has no section either, its Desktop environment (Local by default). Folder sessions don't show their section — Guy chose this fallback order.

## Usage sidebar (merged from the Claude Usage app, 2026-11-29)

- Guy wanted one overview of usage and sessions, built on this repo. israelio/claude-usage-widget was the reference; nothing is linked to it. Design: `docs/superpowers/specs/2026-11-29-usage-sidebar-design.md`.
- `usage.py` (stdlib): `CostIndex` scans `~/.claude/projects/**/*.jsonl` (rglob, so subagent logs count), de-dups by `message.id:requestId`, re-reads only files whose size/mtime changed (first scan ~2.6 s for ~380 files, rescans ~4 ms). `Limits` calls `/api/oauth/usage` and `/api/oauth/profile` with the token from `security find-generic-password -s "Claude Code-credentials" -w` (never a direct Keychain read: that prompts).
- Fetch gaps: 300 s while any registry session is `busy`, 900 s otherwise; 429 waits `max(Retry-After, 600 s)` (a short Retry-After let the 60 s polls hammer the endpoint); login, HTTP, network and bad-JSON errors back off 300 s. A failed `/profile` is silent and retried after a day, so it can't hide fresh usage. State is cached in `usage-cache.json` (git-ignored) so restarts don't refetch. Anthropic rate-limits this endpoint hard; don't shorten the gaps.
- `CostIndex` has a lock: the threaded server ran scans in parallel and `summary()` crashed with "dictionary changed size during iteration". Alert ids round `resets_at` to 10 min because it jitters between fetches; the "will run out" alert needs pct >= 20 (early bursts always project over 100 %).
- Pace verdict: elapsed % of the window; "Will run out" when pct / max(elapsed, 5) > 110 %, else "Ahead of pace" when pct > elapsed, else "On track". Without the 10 % margin "Ahead of pace" could never show.
- `/api/usage` returns `windows`, `plan`, `updatedAt`, `error`, `alerts` and `spend` (`today`, `week`, `days`, `byProject`, `byModel`); the page polls it every 60 s. `byProject` names use `project_of()`, so they match the group names.
- Layout: the sidebar is a fixed 300px column that never stacks; `body` has `min-width: 960px` (Guy found the stacked version stretched the usage boxes full width). The sidebar sticks under the header via `--head-h`, set by a ResizeObserver because the header wraps to two rows near 960px.
- Removed on purpose: Compact mode, the "Started with" block and the asks/tools/files `<details>` row (cards are slim enough without them); from the usage app, the pace chart, token table, Usage window, CSV export, widgets, digests, quiet hours and self-update.

## Text size

- Toolbar button `#large` ("aA", saved as `csd:large`, off by default) adds `body.large`: `zoom: 1.15` on `main` and on the sidebar's children (not the sticky `aside` itself, so its `top` stays right), and widens the sidebar column to 330px. Zoom because font sizes are px all over; switching them to rem would touch every rule. The header keeps its size.
- Adding the button wrapped the 1280px toolbar, so the idle search box is now 140px and the bar's column gap 10px.

## Asleep chats

- Desktop stops a chat's process when it goes idle, so it drops out of `~/.claude/sessions/`. Showing only running sessions made the dashboard look empty. `asleep_desktop()` adds every unarchived chat from `claude-code-sessions/*/*/local_*.json` (`cliSessionId` → transcript, `title`, `createdAt`, `lastActivityAt`, `isArchived`), skipping any already in the registry.
- They have no pid, so they get a stable negative one (taken from the `local_…` id) to key the cards and `find()`. Status is `asleep` (own color `--sleep`); Open uses the Desktop deep link, which wakes the chat; there is no Close (the server refuses it too). The POST route accepts `-?\d+` pids for this; it used to check `isdigit()`, so every asleep Open returned "not found" (fixed 2026-11-29, `tests/test_server_actions.py`).
- Toolbar knob toggle `#asleep` (saved as `csd:asleep`, on by default) hides them.

## Groups

- Alt-clicking a group header applies that group's new collapsed/expanded state to every group (any grouping mode).
