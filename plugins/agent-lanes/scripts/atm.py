#!/usr/bin/env python3
"""atm.py: watch one CLI lane and print one line per state change, for a human or a Monitor-style tool.

Liveness is not progress: a live process or a redrawn screen proves nothing. Each tick samples
  1. the lane's transcript            <cli config>/projects/<slug>/<runtime-id>.jsonl  (line count)
  2. per-agent transcripts            <runtime-id>/subagents/agent-*.jsonl              (line count each)
  3. the lane log (pipe-pane output)  --log                                             (size)
  4. the tmux pane                    content hash, and permission-prompt patterns
and decides (decide_state):
  PROGRESS  two or more of signals 1-3 advanced
  BURSTY    something advanced, but fewer than two of 1-3 (output is bursty; never call this a stall)
  QUIET     nothing advanced, under --stall-secs
  STALL     nothing advanced for --stall-secs and no prompt on screen (logged, not notified)
  BLOCKED   nothing advanced and a permission prompt or menu is on the pane (notified once per episode)
  PAUSED    a pause sentinel sits beside --log (PAUSE, PAUSED.md, STOP or <session>.paused); never notifies
  GONE      the tmux session no longer exists; the monitor exits 0

Notifications go through lanes_common.notify (LANES_HOME/notifications.log, plus NOTIFY_COMMAND if set).
A lane re-notifies BLOCKED only after its transcripts have grown since the last notification.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lanes_common import cli_config_dir, notify  # noqa: E402

# Broad on purpose: a false BLOCKED costs a glance, a missed one costs the run.
PROMPT_PATTERNS = [
    r"Do you want to (proceed|make this edit|create|run)",
    r"❯?\s*1\.\s*Yes",
    r"2\.\s*(No|Yes, and don)",
    r"Allow .* to (run|edit|write|read)",
    r"requests? permission",
    r"Press .*(y/n|to continue)",
    r"\[y/N\]",
    r"Is this a project you (created|trust)",
    r"I trust this folder",
    r"Enter to confirm",
    r"❯\s*(Yes|No)\b",
    r"Enter to select",
    r"↑/↓ to navigate",
    r"Esc to cancel",
]
PROMPT_RE = re.compile("|".join(PROMPT_PATTERNS), re.IGNORECASE)
PAUSE_FILES = ("PAUSE", "PAUSED.md", "STOP")


def project_slug(cwd):
    """The CLI's transcript folder name for a working directory: every non-alphanumeric becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def session_alive(name, listing):
    """Whole-line match against `tmux ls -F '#S'`: a substring test stays true while '<name>-mon' lives."""
    return name in listing.splitlines()


def paused_by(log_path, session):
    if not log_path:
        return ""
    folder = Path(log_path).parent
    return next((f for f in PAUSE_FILES + ("%s.paused" % session,) if (folder / f).exists()), "")


def decide_state(*, paused, prompt, advanced, independent, idle_secs, stall_secs):
    """`advanced`: every signal that moved this tick (pane included); `independent`: how many of the
    transcript, agent transcripts and log moved."""
    if paused:
        return "PAUSED"
    if prompt and not advanced:
        return "BLOCKED"
    if independent >= 2:
        return "PROGRESS"
    if advanced:
        return "BURSTY"
    if idle_secs > stall_secs:
        return "STALL"
    return "QUIET"


def sh(argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def emit(state, msg):
    print("[%s] %s: %s" % (time.strftime("%H:%M:%S"), state, msg), flush=True)


def line_count(path):
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return -1


def file_size(path):
    try:
        return os.path.getsize(path) if path else -1
    except OSError:
        return -1


def last_text(path, maxlen=220):
    """The last assistant or user text in an agent transcript."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines[-60:]):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("assistant", "user"):
            continue
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text", "").strip():
                    return " ".join(block["text"].split())[:maxlen]
        elif isinstance(content, str) and content.strip():
            return " ".join(content.split())[:maxlen]
    return ""


def agents(subdir):
    """{name: jsonl path} for the lane's subagent transcripts."""
    out = {}
    if not subdir or not subdir.is_dir():
        return out
    for meta_path in sorted(subdir.glob("agent-*.meta.json")):
        jsonl = Path(str(meta_path).replace(".meta.json", ".jsonl"))
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            meta = {}
        out[meta.get("name") or meta.get("description") or jsonl.stem] = jsonl
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Watch one CLI lane; one line per state change.")
    ap.add_argument("--tmux", required=True, help="tmux session name of the lane")
    ap.add_argument("--cwd", help="the lane's working directory (locates its transcripts)")
    ap.add_argument("--project-slug", help="transcript folder name, if not derived from --cwd; "
                                           "use the = form (--project-slug=-a-b), the value starts with '-'")
    ap.add_argument("--runtime-id", help="the lane's session id; default: the newest transcript")
    ap.add_argument("--log", help="the lane log (pipe-pane output) to size-sample")
    ap.add_argument("--interval", type=int, default=30)
    ap.add_argument("--stall-secs", type=int, default=300)
    ap.add_argument("--heartbeat-secs", type=int, default=1800)
    ap.add_argument("--quote-agents", action="store_true", help="print each agent's latest words when it advances")
    a = ap.parse_args(argv)
    if not (a.project_slug or a.cwd):
        ap.error("give --cwd or --project-slug")

    root = Path(cli_config_dir()) / "projects" / (a.project_slug or project_slug(os.path.abspath(a.cwd)))

    def resolve():
        # A lane held at the trust prompt has no transcript yet; that must not blind the monitor.
        if a.runtime_id:
            rid = a.runtime_id
        else:
            found = sorted(root.glob("*.jsonl"), key=lambda q: q.stat().st_mtime, reverse=True)
            if not found:
                return None, None, None
            rid = found[0].stem
        return rid, root / ("%s.jsonl" % rid), root / rid / "subagents"

    rid, main_t, subdir = resolve()
    if rid is None:
        emit("WARN", "no transcript under %s yet; watching pane signals until one appears" % root)
    emit("START", "tmux=%s runtime=%s transcript=%s interval=%ds stall=%ds"
         % (a.tmux, rid or "pending", main_t or root, a.interval, a.stall_secs))

    prev = {"main": line_count(main_t) if main_t else -1, "log": file_size(a.log), "pane": "",
            "agents": {n: line_count(p) for n, p in agents(subdir).items()}}
    known, last_change, last_beat, last_state = set(), time.time(), time.time(), None
    notified_at_work = {}

    while True:
        time.sleep(a.interval)
        if not session_alive(a.tmux, sh(["tmux", "ls", "-F", "#S"])):
            emit("GONE", "tmux session '%s' no longer exists" % a.tmux)
            return 0

        pane = sh(["tmux", "capture-pane", "-p", "-t", "=%s:" % a.tmux])
        pane_hash = hashlib.sha1(pane.encode()).hexdigest()
        prompt = bool(PROMPT_RE.search(pane[-4000:]))
        if rid is None:
            rid, main_t, subdir = resolve()
            if rid is not None:
                emit("BOUND", "transcript appeared: %s" % main_t.name)
        cur_main = line_count(main_t) if main_t else -1
        cur_log = file_size(a.log)
        agent_paths = agents(subdir)
        cur_agents = {n: line_count(p) for n, p in agent_paths.items()}

        advanced = []
        if cur_main > prev["main"]:
            advanced.append("orchestrator+%d" % (cur_main - max(prev["main"], 0)))
        if cur_log > prev["log"] >= 0:
            advanced.append("log+%dB" % (cur_log - prev["log"]))
        if pane_hash != prev["pane"]:
            advanced.append("pane")
        moved = ["%s+%d" % (n, c - prev["agents"].get(n, 0)) for n, c in cur_agents.items()
                 if c > prev["agents"].get(n, 0)]
        advanced += moved

        for name in cur_agents:
            if name not in known:
                known.add(name)
                emit("AGENT-UP", "'%s' spawned (%d live)" % (name, len(cur_agents)))
        for name in list(known):
            if name not in cur_agents:
                known.discard(name)
                emit("AGENT-GONE", "'%s' transcript vanished" % name)
        if a.quote_agents:
            for m in moved:
                name = m.rsplit("+", 1)[0]
                said = last_text(agent_paths[name]) if name in agent_paths else ""
                if said:
                    emit("SAID", "%s: %s" % (name, said))

        independent = sum([cur_main > prev["main"], bool(moved), cur_log > prev["log"] >= 0])
        if advanced:
            last_change = time.time()
        idle = int(time.time() - last_change)
        pause = paused_by(a.log, a.tmux)
        state = decide_state(paused=pause, prompt=prompt, advanced=advanced, independent=independent,
                             idle_secs=idle, stall_secs=a.stall_secs)
        detail = ", ".join(advanced) if advanced else "no signal advanced for %ds" % idle
        due = state != last_state or (time.time() - last_beat) > a.heartbeat_secs
        work = (cur_main, tuple(sorted(cur_agents.items())))

        if state == "PAUSED":
            if due:
                emit("PAUSED", "'%s' beside the lane log; the lane is paused on purpose" % pause)
                last_beat = time.time()
        elif state == "BLOCKED":
            lines = [ln for ln in pane.splitlines() if ln.strip()]
            hit = next((i for i, ln in enumerate(lines) if PROMPT_RE.search(ln)), None)
            seg = lines[max(0, hit - 2):hit + 3] if hit is not None else lines[-4:]
            emit("BLOCKED", "permission prompt on '%s', idle %ds; the run is halted. %s"
                 % (a.tmux, idle, " | ".join(x.strip() for x in seg)[:320]))
            if notified_at_work.get("BLOCKED") != work:
                notified_at_work["BLOCKED"] = work
                ok = notify("%s is waiting on a permission prompt (tmux attach -t %s)" % (a.tmux, a.tmux),
                            "atm", a.tmux)
                emit("NOTIFIED" if ok else "NOTIFY-FAILED", "BLOCKED")
        elif state == "STALL":
            if due:
                emit("STALL", "no transcript, agent or log growth for %ds and no prompt on screen (agents: %s)"
                     % (idle, cur_agents))
                last_beat = time.time()
        elif due:
            emit(state, "%s | agents=%s" % (detail, cur_agents))
            last_beat = time.time()

        last_state = state
        prev = {"main": cur_main, "log": cur_log, "pane": pane_hash, "agents": cur_agents}


if __name__ == "__main__":
    sys.exit(main() or 0)
