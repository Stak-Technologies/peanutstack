#!/usr/bin/env python3
"""resume_work.py [--dry-run] [--only processes|containers] [<paused-dir>|latest]   (default: latest)

Replays a pause_work manifest:
  stop mode   -> relaunch every ROOT process (cd <cwd> && nohup <cmd>), skipping ones already running (same cmd);
                 standalone containers are restarted with `docker start` when they still exist; containers run by a
                 host `docker run` root come back with that root.
  freeze mode -> SIGCONT (after a pid + start-time check) and `docker unpause`.
Subagents and scheduled jobs live in the Claude session: this prints the exact SendMessage / CronCreate calls to
issue from the session (the /checkpoint-resume procedure does that); bash cannot run them.
Stdlib only.
"""
import json
import os
import re
import shlex
import signal
import subprocess
import sys

from checkpoint_dir import checkpoint_dir

HOME = os.path.expanduser("~")


def say(*a, **k):
    try:
        print(*a, **k)
        sys.stdout.flush()
    except BrokenPipeError:
        pass


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout
    except OSError:
        return ""


def lstart(pid):
    return re.sub(r"\s+", " ", sh(["ps", "-o", "lstart=", "-p", str(pid)]).strip())


def running(cmd):
    for ln in sh(["ps", "-axww", "-o", "pid=,command="]).splitlines():
        pid, _, c = ln.strip().partition(" ")
        if c.strip() == cmd.strip() and pid != str(os.getpid()):
            return int(pid)
    return None


def resolve_dir(target):
    if target == "latest":
        return os.path.realpath(str(checkpoint_dir() / "paused" / "latest"))
    return os.path.expanduser(target)


def resume_processes(man, d, dry):
    procs = man["processes"]
    if man["mode"] == "freeze":
        for p in sorted(procs, key=lambda p: p["depth"]):
            ok = lstart(p["pid"]) == re.sub(r"\s+", " ", p["lstart"])
            say(f"  CONT pid {p['pid']} {'(verified)' if ok else '(GONE or reused pid — skipped)'} {p['cmd'][:90]}")
            if ok and not dry:
                try:
                    os.kill(p["pid"], signal.SIGCONT)
                except ProcessLookupError:
                    say(f"  pid {p['pid']} exited before SIGCONT")
        return
    for p in [p for p in procs if p["root"]]:
        if p.get("redacted"):
            say("  MANUAL (not relaunched: its command line held a secret-looking argument, which was not recorded): "
                f"{p['cmd'][:100]}  [cwd {p.get('cwd', '')}]")
            continue
        pid = running(p["cmd"])
        if pid:
            say(f"  SKIP (already running as pid {pid}): {p['cmd'][:100]}")
            continue
        if p.get("pre"):
            say(f"  PRE: {p['pre'][:160]}")
            if not dry:
                subprocess.run(["bash", "-c", p["pre"]])
        log = os.path.join(d, f"relaunch-{p['pid']}.log")
        cmdline = shlex.join(p["argv"]) if p.get("argv") else p["cmd"]
        line = f"cd {shlex.quote(p.get('cwd') or HOME)} && nohup {cmdline} > {shlex.quote(log)} 2>&1 &"
        say(f"  RELAUNCH: {line[:200]}")
        say("            NOTE: fresh start — wall-clock deadlines (timeout wrappers, test timeouts) restart from zero.")
        if not dry:
            subprocess.Popen(["bash", "-c", line], start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def resume_containers(man, dry):
    procs = man["processes"]
    for c in man["containers"]:
        if man["mode"] == "freeze":
            say(f"  docker unpause {c['name']}")
            if not dry:
                sh(["docker", "unpause", c["id"]])
            continue
        if not any(p["root"] and "docker" in p["cmd"] and c["name"] in p["cmd"] for p in procs):
            ex = sh(["docker", "ps", "-a", "--filter", f"id={c['id']}", "--format", "{{.ID}}"]).strip()
            say(f"  container {c['name']}: {'docker start' if ex else 'gone (--rm) — recreate from its root job'}")
            if ex and not dry:
                sh(["docker", "start", c["id"]])


def main():
    args = sys.argv[1:]
    dry = "--dry-run" in args
    only = None
    if "--only" in args:
        only = args[args.index("--only") + 1]
    targets = [a for a in args if not a.startswith("--") and a != only]
    d = resolve_dir(targets[-1] if targets else "latest")
    try:
        with open(os.path.join(d, "manifest.json")) as f:
            man = json.load(f)
    except (OSError, ValueError) as exc:
        print(f"resume_work: no manifest readable in {d} ({exc})", file=sys.stderr)
        return 2
    if man.get("processes") and not sh(["ps", "-axww", "-o", "pid=,command="]).strip():
        # Without a process list every process looks gone: relaunching would duplicate live jobs.
        print("resume_work: could not read the process list with `ps` (missing, or blocked by a sandbox); nothing resumed",
              file=sys.stderr)
        return 3
    say(f"== resume {man['name']} paused {man['paused_at']} mode={man['mode']}{' (DRY RUN)' if dry else ''}")
    if only in (None, "processes"):
        resume_processes(man, d, dry)
    if only in (None, "containers"):
        resume_containers(man, dry)
    say("\n== HARNESS ITEMS (issue these from the Claude session; bash cannot) ==")
    for c in man.get("cron", []):
        say(f"  CronCreate(cron={c['cron']!r}, recurring={c.get('recurring', True)}, prompt={c['prompt'][:120]!r}...)")
    for a in man.get("agents", []):
        say(f"  SendMessage(to={a['id']!r}, message={a.get('resume_message','Resume from your handoff; read your PAUSED section.')[:160]!r})   [state at pause: {a.get('state','?')}]")
    if man.get("notes"):
        say("\nNOTES:", man["notes"])
    say("== done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
