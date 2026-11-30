#!/usr/bin/env python3
"""Local dashboard for running Claude sessions.

Run:  python3 server.py   (then open http://127.0.0.1:8765)
Reads ~/.claude/sessions/*.json and the session transcripts; stdlib only.
"""
import json
import re
import os
import secrets
import shlex
import signal
import subprocess
import sys
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import usage

HOME = Path.home()
SESSIONS_DIR = HOME / ".claude" / "sessions"
PROJECTS_DIR = HOME / ".claude" / "projects"
HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8765"))
TOKEN = secrets.token_hex(16)  # guards the POST endpoints against other sites
TAIL_BYTES = 3_000_000
ORCA_BIN = "/Applications/Orca.app/Contents/Resources/bin/orca"
ATTACH_TABS = HERE / "attach-tabs.json"  # jobId -> Orca tab opened by Attach
ORCA_HOOKS = HOME / "Library" / "Application Support" / "orca" / "agent-hooks" / "last-status.json"
DESKTOP_DIR = HOME / "Library" / "Application Support" / "Claude"  # Claude Desktop's own state (read-only)
SCRATCH = "/Library/Application Support/Claude/scratch-workspaces/"  # Desktop "No folder" sessions
COSTS = usage.CostIndex(PROJECTS_DIR)  # API-equivalent cost per transcript, rescanned incrementally
LIMITS = usage.Limits(HERE / "usage-cache.json")  # Anthropic usage endpoint, fetched at most every 5/15 min


def ps_info(pid):
    """Return (tty, command) for a live pid, or None."""
    try:
        out = subprocess.run(["ps", "-o", "tty=,command=", "-p", str(pid)],
                             capture_output=True, text=True).stdout.strip()
    except Exception:
        return None
    if not out:
        return None
    tty, _, cmd = out.partition(" ")
    return tty.strip(), cmd.strip()


def host_app(pid):
    """Walk up the process tree to the first .app bundle (the terminal hosting the session)."""
    seen = 0
    while pid and pid > 1 and seen < 30:
        seen += 1
        out = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)],
                             capture_output=True, text=True).stdout.strip()
        if not out:
            return None
        ppid, _, cmd = out.partition(" ")
        if ".app/Contents/MacOS/" in cmd and "Helper" not in cmd and "claude.app" not in cmd:
            return cmd.split(".app/Contents/MacOS/")[0] + ".app"
        pid = int(ppid)
    return None


def transcript_path(cwd, session_id):
    slug = "".join(c if c.isalnum() else "-" for c in cwd)
    p = PROJECTS_DIR / slug / f"{session_id}.jsonl"
    if p.exists():
        return p
    hits = list(PROJECTS_DIR.glob(f"*/{session_id}.jsonl"))
    return hits[0] if hits else None


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text")
    return ""


PR_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
TICKET_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{2,6}\b")
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_summary_cache = {}


PASTE_RE = re.compile(r"<pasted_content[^>]*>.*?(</pasted_content>|$)", re.S)


def clip(t, n):
    t = " ".join(PASTE_RE.sub(" [pasted text] ", t).split())
    return t if len(t) <= n else t[:n].rstrip() + "…"


def is_real_prompt(t):
    return t and not t.startswith(("<", "This session is being continued", "[Request interrupted"))


def summarize(path, cwd=""):
    """Pull reminders out of a transcript: title, asks, last reply, branch, files, PRs, activity."""
    empty = {"title": None, "first": None, "last": None, "reply": None, "mtime": None,
             "asks": [], "branch": None, "files": [], "prs": [], "tickets": [],
             "turns": 0, "toolCalls": 0, "topTools": []}
    if not path:
        return empty
    st = path.stat()
    key = (str(path), st.st_mtime, st.st_size)
    if _summary_cache.get(str(path), (None,))[0] == key:
        return _summary_cache[str(path)][1]
    res = dict(empty, mtime=st.st_mtime * 1000)
    try:
        with open(path, "rb") as f:
            head = f.read(min(st.st_size, 400_000)).decode("utf-8", "ignore").splitlines()
            f.seek(max(0, st.st_size - TAIL_BYTES))
            raw_tail = f.read().decode("utf-8", "ignore")
    except OSError:
        return res

    def records(lines):
        for line in lines:
            try:
                yield json.loads(line)
            except ValueError:
                continue

    for d in records(head):
        if d.get("type") == "user" and not d.get("isMeta"):
            t = text_of(d.get("message", {}).get("content")).strip()
            if is_real_prompt(t):
                res["first"] = clip(t, 300)
                break

    asks, files, tools, tickets, prs = [], {}, Counter(), Counter(), []
    for d in records(raw_tail.splitlines()):
        typ = d.get("type")
        res["branch"] = d.get("gitBranch") or res["branch"]
        if typ == "ai-title":
            res["title"] = d.get("aiTitle")
        elif typ == "custom-title":
            res["title"] = d.get("customTitle") or res["title"]
        elif typ == "user" and not d.get("isMeta"):
            t = text_of(d.get("message", {}).get("content")).strip()
            if is_real_prompt(t):
                res["turns"] += 1
                if not asks or asks[-1] != t:
                    asks.append(t)
                tickets.update(TICKET_RE.findall(t))
                prs.extend(PR_RE.findall(t))
        elif typ == "assistant":
            content = d.get("message", {}).get("content")
            t = text_of(content).strip()
            if t:
                res["reply"] = t
                prs.extend(PR_RE.findall(t))
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    tools[b.get("name", "?")] += 1
                    fp = (b.get("input") or {}).get("file_path") or (b.get("input") or {}).get("notebook_path")
                    if b.get("name") in EDIT_TOOLS and fp:
                        files.pop(fp, None)
                        files[fp] = True  # keep most-recent order

    if res["branch"]:
        tickets.update(TICKET_RE.findall(res["branch"]))
    res["asks"] = [clip(a, 220) for a in asks[-4:]][::-1]
    res["last"] = res["asks"][0] if res["asks"] else None
    res["reply"] = clip(res["reply"], 500) if res["reply"] else None
    prefix = cwd.rstrip("/") + "/"
    res["files"] = [f[len(prefix):] if f.startswith(prefix) else f.replace(str(HOME), "~")
                    for f in list(files)[::-1][:8]]
    res["prs"] = list(dict.fromkeys(reversed(prs)))[:4]  # only PRs you or Claude mentioned, newest first
    res["tickets"] = [t for t, _ in tickets.most_common(4)]
    res["toolCalls"] = sum(tools.values())
    res["topTools"] = [[n.replace("mcp__claude_ai_", "").replace("mcp__", ""), c] for n, c in tools.most_common(5)]
    _summary_cache[str(path)] = (key, res)
    return res


def project_of(cwd, entrypoint):
    if SCRATCH in cwd:
        return "Claude Desktop · scratch"
    home = str(HOME)
    rel = cwd[len(home):].lstrip("/") if cwd.startswith(home) else cwd
    return "~/" + rel if rel else "~"


_desktop_cache = {}


def desktop_meta():
    """Claude Desktop sidebar groups and environments: ({"code:local_…": group name}, {env id: name}).
    Read from Desktop's config files, cached by mtime; empty if the format isn't what we expect."""
    files = [DESKTOP_DIR / "claude_desktop_config.json", DESKTOP_DIR / "ccd-session-presets.json"]
    key = tuple(f.stat().st_mtime if f.exists() else 0 for f in files)
    if _desktop_cache.get("key") == key:
        return _desktop_cache["val"]
    sections, envs = {}, {"builtin_local": "Local"}
    try:
        prefs = json.loads(files[0].read_text())["preferences"]["epitaxyPrefs"]
        for scope in prefs.get("dframe-group-scopes", {}).values():
            names = {g["id"]: g["name"] for g in scope.get("groups", [])}
            for sid, gid in scope.get("assignments", {}).items():
                if gid in names:
                    sections[sid] = names[gid]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    try:
        for acct in json.loads(files[1].read_text())["byAccount"].values():
            for pr in acct.get("presets", []):
                envs[pr["id"]] = pr["name"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    _desktop_cache.update(key=key, val=(sections, envs))
    return sections, envs


def location_of(cwd, host_id):
    """Where a session lives: its working folder; for a Desktop "No folder" session, its sidebar
    section; failing that, its Desktop environment (Local by default)."""
    if cwd and SCRATCH not in cwd:
        return {"kind": "folder", "label": Path(cwd).name or cwd, "title": project_of(cwd, None)}
    sections, envs = desktop_meta()
    if host_id and f"code:{host_id}" in sections:
        return {"kind": "section", "label": sections[f"code:{host_id}"], "title": "Claude Desktop sidebar section"}
    env = "Local"
    if host_id and re.fullmatch(r"local_[0-9a-f-]+", host_id):
        for f in (DESKTOP_DIR / "claude-code-sessions").glob(f"*/*/{host_id}.json"):
            try:
                env = envs.get(json.loads(f.read_text()).get("envScopeId"), env)
            except (OSError, ValueError, AttributeError):
                pass
            break
    return {"kind": "env", "label": env, "title": "Claude Desktop environment (no folder or section)"}


DEMO = "--demo" in sys.argv  # serve made-up sessions from demo/ (for screenshots); actions do nothing


def demo_sessions():
    now = time.time() * 1000
    sessions = json.loads((HERE / "demo" / "sessions.json").read_text())
    for s in sessions:
        s["startedAt"] = now - s.pop("startedAgoMin") * 60_000
        s["updatedAt"] = now - s.pop("activeAgoMin") * 60_000
        s["lastPrompt"] = s["asks"][0] if s["asks"] else None
        if "location" not in s:  # scratch demo entries carry their own made-up section/env
            s["location"] = {"kind": "folder", "label": s["cwd"].rstrip("/").rsplit("/", 1)[-1], "title": s["cwd"]}
    return sessions


def asleep_desktop(known):
    """Unarchived Claude Desktop chats with no running process (Desktop unloads idle chats, so they
    have no ~/.claude/sessions file). Shaped like registry entries; `known` = hostSessionIds already listed."""
    out = []
    for f in (DESKTOP_DIR / "claude-code-sessions").glob("*/*/local_*.json"):
        try:
            d = json.loads(f.read_text())
            if not isinstance(d, dict) or d.get("isArchived") or d.get("sessionId") in known or not d.get("cliSessionId"):
                continue
        except (OSError, ValueError):
            continue
        out.append({
            # Cards and actions are keyed by pid; a stable negative one can never match a real process.
            "pid": -int(d["sessionId"].replace("-", "")[-12:], 16), "asleep": True,
            "sessionId": d["cliSessionId"], "cwd": d.get("cwd", ""), "name": d.get("title"),
            "kind": "interactive", "entrypoint": "claude-desktop", "status": "asleep",
            "hostSessionId": d["sessionId"], "startedAt": d.get("createdAt"), "updatedAt": d.get("lastActivityAt"),
        })
    return out


def load_sessions():
    if DEMO:
        return demo_sessions()
    sessions, raw = [], []
    for f in sorted(SESSIONS_DIR.glob("*.json")):
        try:
            raw.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            continue
    raw += asleep_desktop({r.get("hostSessionId") for r in raw})
    COSTS.scan()
    for s in raw:
        pid = s.get("pid")
        info = None if s.get("asleep") else ps_info(pid)
        alive = bool(info and "claude" in info[1].lower())
        tty = info[0] if alive and info[0] not in ("??", "") else None
        tpath = transcript_path(s.get("cwd", ""), s.get("sessionId", ""))
        summ = summarize(tpath, s.get("cwd", ""))
        spent = COSTS.file_total(tpath)
        sessions.append({
            "pid": pid,
            "sessionId": s.get("sessionId"),
            "name": s.get("name") or summ["title"] or s.get("sessionId", "")[:8],
            "title": summ["title"],
            "cwd": s.get("cwd", ""),
            "project": project_of(s.get("cwd", ""), s.get("entrypoint")),
            "location": location_of(s.get("cwd", ""), s.get("hostSessionId")),
            "kind": s.get("kind"),
            "entrypoint": s.get("entrypoint"),
            "status": s.get("status") or "unknown",
            "version": s.get("version"),
            "hostSessionId": s.get("hostSessionId"),
            "jobId": s.get("jobId"),
            "parkedJobId": s.get("parkedJobId"),
            "startedAt": s.get("startedAt"),
            "updatedAt": max(filter(None, [s.get("updatedAt"), summ["mtime"]]), default=None),
            "alive": alive,
            "asleep": bool(s.get("asleep")),
            "tty": tty,
            "firstPrompt": summ["first"],
            "lastPrompt": summ["last"],
            "lastReply": summ["reply"],
            "asks": summ["asks"],
            "branch": summ["branch"],
            "files": summ["files"],
            "prs": summ["prs"],
            "tickets": summ["tickets"],
            "turns": summ["turns"],
            "toolCalls": summ["toolCalls"],
            "topTools": summ["topTools"],
            "cost": spent["cost"],
            "tokens": spent["tokens"],
        })
    for s in sessions:
        # A bg job nobody has parked in a terminal lives only inside the Claude daemon.
        s["headless"] = s["alive"] and s["kind"] == "bg" and not any(
            o.get("parkedJobId") == s["jobId"] for o in sessions)
    if any(s["headless"] for s in sessions):
        tabs, live = load_attach_tabs(), orca_handles()
        for s in sessions:
            s["attachTab"] = s["headless"] and tabs.get(s["jobId"]) in live
    return sessions


def demo_usage(now):
    d = json.loads((HERE / "demo" / "usage.json").read_text())
    windows = []
    for w in d["windows"]:
        w = {**w, "resetsAt": now + w.pop("resetsInS")}
        windows.append({**w, **usage.verdict(w["pct"], w["resetsAt"], w["lengthS"], now)})
    tok = lambda c: round(c * 1.8e6)  # demo tokens: a flat, cache-heavy tokens-per-dollar rate
    days = [{"date": time.strftime("%Y-%m-%d", time.localtime(now - (6 - i) * 86400)), "cost": c, "tokens": tok(c)}
            for i, c in enumerate(d["days"])]
    return {"windows": windows, "plan": d["plan"], "updatedAt": now, "error": None, "alerts": [],
            "spend": {"today": d["days"][-1], "todayTokens": tok(d["days"][-1]),
                      "week": sum(d["days"]), "weekTokens": tok(sum(d["days"])), "days": days,
                      "byProject": [{**p, "tokens": tok(p["cost"])} for p in d["byProject"]],
                      "byModel": [{**m, "tokenShare": m["share"]} for m in d["byModel"]],
                      # demo 30/90-day figures: the 7-day ones scaled up
                      "periods": {str(n): {"cost": sum(d["days"]) * k, "tokens": tok(sum(d["days"]) * k),
                                           "byProject": [{**p, "cost": p["cost"] * k, "tokens": tok(p["cost"] * k)}
                                                         for p in d["byProject"]]}
                                  for n, k in ((7, 1), (30, 4.1), (90, 11.8))}}}


def anyone_working():
    for f in SESSIONS_DIR.glob("*.json"):
        try:
            if json.loads(f.read_text()).get("status") == "busy":
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


def load_usage():
    now = time.time()
    if DEMO:
        return demo_usage(now)
    COSTS.scan()
    return {**LIMITS.get(now, anyone_working()), "spend": COSTS.summary(now, lambda cwd: project_of(cwd, None))}


def find(pid):
    return next((s for s in load_sessions() if s["pid"] == pid), None)


def osascript(script):
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True)


def orca_handle(s):
    """Map a session to its Orca terminal handle via Orca's agent-hook pane registry."""
    if not os.path.exists(ORCA_BIN):
        return None
    try:
        entries = json.loads(ORCA_HOOKS.read_text()).get("entries", {})
    except (OSError, ValueError):
        return None
    pane = next((e for e in entries.values()
                 if (e.get("agentPresence") or {}).get("process", {}).get("pid") == s["pid"]), None)
    pane = pane or next((e for e in entries.values()
                         if (e.get("providerSession") or {}).get("id") == s["sessionId"]), None)
    if not pane or ":" not in pane.get("paneKey", ""):
        return None
    tab_id, leaf_id = pane["paneKey"].split(":", 1)
    out = subprocess.run([ORCA_BIN, "terminal", "list", "--json"], capture_output=True, text=True).stdout
    try:
        terms = json.loads(out)["result"]["terminals"]
    except (ValueError, KeyError, TypeError):
        return None
    t = next((t for t in terms if t.get("tabId") == tab_id and t.get("leafId") == leaf_id), None)
    return t and t.get("handle")


def open_session(s):
    if (s["alive"] or s.get("asleep")) and s["entrypoint"] == "claude-desktop":
        if s.get("hostSessionId"):
            subprocess.run(["open", f"claude://code/continue?session={s['hostSessionId']}&source=dashboard"])
            return "Opened conversation in Claude Desktop"
        subprocess.run(["open", "-a", "Claude"])
        return "Focused Claude Desktop"
    handle = s["alive"] and orca_handle(s)
    if s["alive"] and not handle and s.get("jobId"):
        # Background job: open the terminal session it was parked from.
        owner = next((o for o in load_sessions() if o.get("parkedJobId") == s["jobId"]), None)
        handle = owner and orca_handle(owner)
    if handle:
        subprocess.run([ORCA_BIN, "terminal", "switch", "--terminal", handle], capture_output=True)
        subprocess.run(["open", "-a", "Orca"])
        return "Switched to Orca tab"
    app = s["alive"] and s["tty"] and host_app(s["pid"])
    if app:
        dev = "/dev/" + s["tty"]
        name = Path(app).stem
        if name == "Terminal":
            osascript(f'''tell application "Terminal"
  activate
  repeat with w in windows
    repeat with t in tabs of w
      if tty of t is "{dev}" then
        set selected of t to true
        set index of w to 1
      end if
    end repeat
  end repeat
end tell''')
        elif name in ("iTerm", "iTerm2"):
            osascript(f'''tell application "iTerm"
  activate
  repeat with w in windows
    repeat with t in tabs of w
      repeat with ss in sessions of t
        if tty of ss is "{dev}" then
          select w
          select t
          select ss
        end if
      end repeat
    end repeat
  end repeat
end tell''')
        else:
            subprocess.run(["open", "-a", app])
        return f"Focused {name} ({s['tty']})"
    if s["alive"] and s.get("jobId"):
        # Headless background job (runs inside the Claude daemon, no window): reuse the tab
        # a previous Attach opened, or attach to it in a new one.
        cmd = f"claude attach {shlex.quote(s['jobId'])}"
        tabs = load_attach_tabs()
        handle = tabs.get(s["jobId"])
        if handle and handle in orca_handles():
            if not attach_running(s["jobId"]):  # tab is back at the shell: re-attach in place
                subprocess.run([ORCA_BIN, "terminal", "send", "--terminal", handle, "--text", cmd, "--enter"],
                               capture_output=True)
            subprocess.run([ORCA_BIN, "terminal", "switch", "--terminal", handle], capture_output=True)
            subprocess.run(["open", "-a", "Orca"])
            return "Switched to the attached Orca tab"
        where, handle = launch_in_terminal(s["cwd"], cmd, s["name"])
        if handle:
            tabs[s["jobId"]] = handle
            save_attach_tabs(tabs)
        return f"Attached to background session in a new {where} tab"
    if s["alive"]:
        return "Session is running but has no window to focus"
    where, _ = launch_in_terminal(s["cwd"], f"claude --resume {shlex.quote(s['sessionId'])}", s["name"])
    return f"Resumed in a new {where} tab"


def load_attach_tabs():
    try:
        return json.loads(ATTACH_TABS.read_text())
    except (OSError, ValueError):
        return {}


def save_attach_tabs(tabs):
    live = orca_handles()
    ATTACH_TABS.write_text(json.dumps({j: h for j, h in tabs.items() if h in live}, indent=2))


def orca_handles():
    out = subprocess.run([ORCA_BIN, "terminal", "list", "--json"], capture_output=True, text=True).stdout
    try:
        return {t["handle"] for t in json.loads(out)["result"]["terminals"]}
    except (ValueError, KeyError, TypeError):
        return set()


def attach_running(job_id):
    out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True).stdout
    return any(line.split()[:3] == ["claude", "attach", job_id] for line in out.splitlines())


def find_handle(obj):
    """Pull the terminal handle out of `orca terminal create --json` output, whatever its nesting."""
    if isinstance(obj, dict):
        if isinstance(obj.get("handle"), str):
            return obj["handle"]
        obj = list(obj.values())
    if isinstance(obj, list):
        return next(filter(None, map(find_handle, obj)), None)
    return None


def launch_in_terminal(cwd, cmd, title):
    """Run cmd in a new Orca tab (preferred), falling back to a Terminal.app window.
    Returns (app used, Orca terminal handle or None)."""
    if os.path.exists(ORCA_BIN):
        r = subprocess.run([ORCA_BIN, "terminal", "create", "--worktree", f"path:{cwd}", "--title", title,
                            "--command", f"cd {shlex.quote(cwd)} && {cmd}", "--focus", "--json"],
                           capture_output=True, text=True)
        try:
            res = json.loads(r.stdout)
        except ValueError:
            res = {}
        if res.get("ok"):
            subprocess.run(["open", "-a", "Orca"])
            return "Orca", find_handle(res.get("result"))
    osascript(f'tell application "Terminal"\n activate\n do script {json.dumps(f"cd {shlex.quote(cwd)} && {cmd}")}\nend tell')
    return "Terminal", None


def close_session(s):
    if s.get("asleep"):
        return "Asleep chats can't be closed; archive them in Claude Desktop"
    if not s["alive"]:
        (SESSIONS_DIR / f"{s['pid']}.json").unlink(missing_ok=True)
        return "Removed stale entry"
    os.kill(s["pid"], signal.SIGTERM)
    for _ in range(20):
        time.sleep(0.1)
        if not ps_info(s["pid"]):
            return "Closed"
    return "Sent SIGTERM (still shutting down)"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            html = (HERE / "index.html").read_text().replace("__TOKEN__", TOKEN)
            self.send(200, html, "text/html; charset=utf-8")
        elif path == "/api/sessions":
            self.send(200, json.dumps(load_sessions()))
        elif path == "/api/usage":
            self.send(200, json.dumps(load_usage()))
        else:
            self.send(404, '{"error":"not found"}')

    def do_POST(self):
        if self.headers.get("X-Token") != TOKEN:
            return self.send(403, '{"error":"bad token"}')
        parts = self.path.strip("/").split("/")  # api/<action>/<pid>
        # Asleep Desktop chats carry a negative stand-in pid (see asleep_desktop), so allow a leading minus.
        if len(parts) != 3 or parts[0] != "api" or not re.fullmatch(r"-?\d+", parts[2]):
            return self.send(404, '{"error":"not found"}')
        s = find(int(parts[2]))
        if not s:
            return self.send(404, '{"error":"session not found"}')
        try:
            if DEMO and parts[1] in ("open", "close"):
                msg = f"Demo mode: would {parts[1]} {s['name']}"
            elif parts[1] == "open":
                msg = open_session(s)
            elif parts[1] == "close":
                msg = close_session(s)
            else:
                return self.send(404, '{"error":"unknown action"}')
        except Exception as e:  # surface failures to the page
            return self.send(500, json.dumps({"error": str(e)}))
        self.send(200, json.dumps({"ok": True, "message": msg}))


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Claude sessions dashboard{' (demo data)' if DEMO else ''} → {url}")
    if "--no-open" not in sys.argv:
        subprocess.Popen(["open", url])
    srv.serve_forever()
