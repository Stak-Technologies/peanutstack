"""Shared helpers for the agent-lanes tests.

Every test that touches tmux gets its own tmux server: TMUX_TMPDIR points at a fresh short temp dir and
TMUX is removed, so the scripts under test (which call plain `tmux`) talk only to that server. Teardown
kills that server and checks that no process started by the test survives.

Pane screens are synthesized here from the shapes the installed CLI renders (see the plugin README,
"Tested CLI version"); no real capture is stored in the repo.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugins" / "agent-lanes"
SCRIPTS = PLUGIN / "scripts"
LANE_SH = SCRIPTS / "lane.sh"
WATCHDOG = SCRIPTS / "lane_watchdog.sh"
ATM = SCRIPTS / "atm.py"
LANES_PY = SCRIPTS / "lanes.py"
PAUSE = SCRIPTS / "pause_lanes.sh"
RESUME = SCRIPTS / "resume_lanes.sh"
USAGE_WATCH = SCRIPTS / "usage_watch.py"
STATUSLINE = SCRIPTS / "statusline_record.sh"

RULE = "─" * 100
FOOTERS = {
    "AUTO": "⏵⏵ auto mode on (shift+tab to cycle)",
    "ACCEPT-EDITS": "⏵⏵ accept edits on (shift+tab to cycle)",
    "PLAN": "⏸ plan mode on (shift+tab to cycle)",
    "MANUAL": "⏸ manual mode on",
}


def screen(body=(), mode="AUTO", input_text='Try "refactor <filepath>"'):
    """A synthesized idle CLI screen: banner, body lines, the input box between two rules, the mode footer."""
    lines = ["", " * Claude Code", "   ~/work/demo", ""]
    lines += list(body)
    lines += ["", RULE, "❯ " + input_text, RULE, "  " + FOOTERS[mode], ""]
    return "\n".join(lines)


TRUST_SCREEN = "\n".join([
    "", RULE, " Accessing workspace:", "", " /work/demo", "",
    " Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known",
    " open source project, or work from your team).", "",
    " Claude Code'll be able to read, edit, and execute files here.", "",
    " ❯ No, exit", "   Yes, I trust this folder", "", " Enter to confirm · Esc to cancel", "",
])

PERMISSION_SCREEN = "\n".join([
    "", "⏺ Bash(touch probe.txt)", RULE, " Bash command", "", "   touch probe.txt", "   Create empty file probe.txt", "",
    " Do you want to proceed?", " ❯ 1. Yes", "   2. Yes, and always allow access to demo/ from this project",
    "   3. No", "", " Esc to cancel · Tab to amend", "",
])

KEYCHAIN_SCREEN = "\n".join([
    "", "security wants to use your confidential information stored in \"example\" in your keychain.",
    "To allow this, enter the login keychain password.", "",
])


def fp(value):
    return hashlib.sha256(value.replace("\r", "").replace("\n", "").encode()).hexdigest()[:16]


def wait_for(predicate, timeout=15.0, step=0.1):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(step)
    return predicate()


class LaneSandbox:
    """A private tmux server, a LANES_HOME and a fake CLI config dir, all under one temp dir."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="al-", dir="/tmp"))
        self.tmux_dir = self.root / "t"
        self.tmux_dir.mkdir()
        self.home = self.root / "lanes"
        self.cli = self.root / "cli"
        (self.cli / "sessions").mkdir(parents=True)
        (self.cli / "projects").mkdir()
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        for key in [k for k in self.env if k.startswith(("CLAUDE", "ANTHROPIC", "LANE_", "LANES_", "NOTIFY_"))]:
            del self.env[key]
        self.env.update(TMUX_TMPDIR=str(self.tmux_dir), LANES_HOME=str(self.home),
                        LANES_CLI_CONFIG_DIR=str(self.cli), LANG="en_US.UTF-8")

    def tmux(self, *args, check=False):
        return subprocess.run(["tmux", *args], capture_output=True, text=True, env=self.env, check=check)

    def sessions(self):
        out = self.tmux("list-sessions", "-F", "#S")
        return set(out.stdout.split()) if out.returncode == 0 else set()

    def new_session(self, name, command="cat", width=220, height=60, cwd=None):
        args = ["new-session", "-d", "-s", name, "-x", str(width), "-y", str(height)]
        if cwd:
            args += ["-c", str(cwd)]
        self.tmux(*args, command, check=True)
        return self.pane_pid(name)

    def pane_pid(self, name):
        out = self.tmux("list-panes", "-t", "=%s:" % name, "-F", "#{pane_pid}", check=True)
        return int(out.stdout.split()[0])

    def seed(self, name, text):
        """Show `text` in the pane from one program write, then hold the screen still."""
        seed_file = self.root / ("seed-%s-%d.txt" % (name, time.time_ns()))
        seed_file.write_text(text)
        self.tmux("respawn-pane", "-k", "-t", "=%s:" % name, "cat %s; sleep 999" % seed_file, check=True)
        needle = [ln for ln in text.splitlines() if ln.strip()][-1].strip()[:30]
        wait_for(lambda: needle in self.capture(name), timeout=5)

    def capture(self, name):
        return self.tmux("capture-pane", "-p", "-t", "=%s:" % name).stdout

    def register(self, name, pid, session_id="11111111-2222-3333-4444-555555555555", cwd="/work/demo",
                 status="idle", with_tmux_key=True):
        """Write a CLI registry record (<config>/sessions/<pid>.json) for a lane's process."""
        record = {"pid": pid, "sessionId": session_id, "cwd": str(cwd), "status": status, "kind": "interactive",
                  "startedAt": int((time.time() - 60) * 1000)}
        if with_tmux_key:
            record["tmux"] = "%s:@0.%%0" % name
        path = self.cli / "sessions" / ("%d.json" % pid)
        path.write_text(json.dumps(record))
        return path

    def run(self, argv, timeout=60, input=None, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run([str(a) for a in argv], capture_output=True, text=True, env=env,
                              timeout=timeout, input=input)

    def close(self):
        self.tmux("kill-server")
        marker = str(self.root)
        wait_for(lambda: not self.leftover_processes(marker), timeout=10)
        leftovers = self.leftover_processes(marker)
        shutil.rmtree(self.root, ignore_errors=True)
        return leftovers

    @staticmethod
    def leftover_processes(marker):
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
        return [ln.strip() for ln in out.splitlines() if marker in ln and "ps -axo" not in ln]


STUB_CLAUDE = r'''#!@PYTHON@
"""A stand-in for the `claude` CLI: prints scripted screens, never calls a model."""
import hashlib, json, os, re, signal, subprocess, sys, time
CONTROL = "@CONTROL@"
CLI = "@CLI@"
args = sys.argv[1:]
def opt(name):
    return args[len(args) - args[::-1].index(name)] if name in args else None
sid = opt("--resume") or opt("--session-id") or "none"
mode = {"auto": "AUTO", "acceptEdits": "ACCEPT-EDITS", "plan": "PLAN", "manual": "MANUAL"}.get(opt("--permission-mode"), "MANUAL")
try:
    control = json.load(open(os.path.join(CONTROL, "control.json")))
except Exception:
    control = {}
start = control.get("start", "idle")
token_fp = None
fd = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR")
if fd:
    token_fp = hashlib.sha256(os.read(int(fd), 4096).replace(b"\r", b"").replace(b"\n", b"")).hexdigest()[:16]
inherited = sorted(k for k in os.environ if k.startswith(("CLAUDE", "ANTHROPIC")))
with open(os.path.join(CONTROL, "launch-%s.json" % sid), "w") as f:
    json.dump({"argv": args, "inherited": inherited, "token_fp": token_fp, "cwd": os.getcwd(), "pid": os.getpid()}, f)
pane = os.environ.get("TMUX_PANE", "")
where = subprocess.run(["tmux", "display-message", "-p", "-t", pane, "#{session_name}:#{window_id}.#{pane_id}"],
                       capture_output=True, text=True).stdout.strip() if pane else ""
name = where.split(":")[0]
reg = os.path.join(CLI, "sessions", "%d.json" % os.getpid())
proj = os.path.join(CLI, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
os.makedirs(proj, exist_ok=True)
transcript = os.path.join(proj, sid + ".jsonl")
def register(status):
    rec = {"pid": os.getpid(), "sessionId": sid, "cwd": os.getcwd(), "status": status, "kind": "interactive",
           "startedAt": int(time.time() * 1000)}
    if where:
        rec["tmux"] = where
    tmp = reg + ".tmp"
    json.dump(rec, open(tmp, "w")); os.replace(tmp, reg)
def bye(*_):
    try: os.remove(reg)
    except OSError: pass
    sys.exit(0)
signal.signal(signal.SIGHUP, bye); signal.signal(signal.SIGTERM, bye)
RULE = "─" * 100
FOOT = {"AUTO": "⏵⏵ auto mode on (shift+tab to cycle)", "ACCEPT-EDITS": "⏵⏵ accept edits on (shift+tab to cycle)",
        "PLAN": "⏸ plan mode on (shift+tab to cycle)", "MANUAL": "⏸ manual mode on"}
def footer():
    print(RULE); print("❯ "); print(RULE); print("  " + FOOT[mode], flush=True)
register("busy")
print(" * Claude Code (stub)")
if start == "trust":
    print(" Quick safety check: Is this a project you created or one you trust?")
    print(" ❯ No, exit"); print("   Yes, I trust this folder"); print(" Enter to confirm · Esc to cancel", flush=True)
    time.sleep(600); bye()
if start == "usage":
    print("⎿  You've hit your session limit · resets 3pm")
if start == "auth":
    print("⚠ Remote managed settings failed to load (authentication rejected (401))")
footer()
register("idle")
for line in sys.stdin:
    text = line.strip()
    register("busy")
    with open(transcript, "a") as t:
        t.write(json.dumps({"type": "user", "message": {"content": text}}) + "\n")
    with open(os.path.join(CONTROL, "received-%s.txt" % sid), "a") as r:
        r.write(text + "\n")
    if "PAUSE NOW" in text:
        m = re.search(r"checkpoint to (\S+\.md)", text)
        if m:
            os.makedirs(os.path.dirname(m.group(1)), exist_ok=True)
            open(m.group(1), "w").write("# checkpoint\nnext: resume\n")
        print("⏺ PAUSED %s 1234567" % name)
    elif text.startswith("RESUME"):
        print("⏺ RESUMED %s" % name)
    elif control.get("after_brief") == "auth":
        print("⏺ Please run /login · API Error: 401 OAuth access token is invalid.")
    else:
        print("⏺ ok: " + text[:40])
    with open(transcript, "a") as t:
        t.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}) + "\n")
    footer()
    register("idle")
bye()
'''


def write_stub_claude(sandbox, control=None):
    control_dir = sandbox.root / "stub"
    control_dir.mkdir(exist_ok=True)
    (control_dir / "control.json").write_text(json.dumps(control or {}))
    stub = control_dir / "claude"
    stub.write_text(STUB_CLAUDE.replace("@PYTHON@", sys.executable).replace("@CONTROL@", str(control_dir))
                    .replace("@CLI@", str(sandbox.cli)))
    stub.chmod(0o755)
    return stub, control_dir


def write_notifier(sandbox, fail=False):
    """A NOTIFY_COMMAND that records each message; with fail=True it records then exits 1."""
    calls = sandbox.root / "notify-calls.txt"
    script = sandbox.root / ("notify-fail.sh" if fail else "notify.sh")
    script.write_text('#!/bin/sh\nprintf \'%%s\\n\' "$1" >> %s\nexit %d\n' % (calls, 1 if fail else 0))
    script.chmod(0o755)
    return script, calls


def lines_of(path):
    path = Path(path)
    return path.read_text().splitlines() if path.exists() else []
