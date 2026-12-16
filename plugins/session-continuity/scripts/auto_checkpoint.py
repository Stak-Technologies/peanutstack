#!/usr/bin/env python3
"""Mechanical breadcrumb written by the PreCompact and SessionEnd hooks.

Reads the hook event JSON on stdin and writes <checkpoint dir>/auto/<name>/<trigger>-<timestamp>.md
with the session's directory, id and transcript path and its git state (branch, HEAD, dirty files,
recent log); no narrative. It never writes curated checkpoints, keeps the newest 20 breadcrumbs per
name, and always exits 0 so it can never block the hook.
Set SESSION_CONTINUITY_AUTO=0 to turn it off.

Usage: auto_checkpoint.py [fallback-trigger-label] < hook-json
"""
import datetime
import json
import os
import re
import subprocess
import sys

from checkpoint_dir import checkpoint_dir, ensure_dir, resolve_name

KEEP = 20
MAX_LISTED = 30


def git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def read_payload():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def trigger_label(payload, fallback):
    label = str(payload.get("hook_event_name") or fallback or "auto")
    if payload.get("trigger"):
        label += "-" + str(payload["trigger"])
    return re.sub(r"[^A-Za-z0-9-]", "-", label)


def git_section(cwd):
    if git(cwd, "rev-parse", "--is-inside-work-tree") != "true":
        return ["Git: not a git repository (no branch, HEAD or log recorded)."]
    branch = git(cwd, "branch", "--show-current") or "(detached HEAD)"
    head = git(cwd, "log", "-1", "--format=%h %s") or "(no commits yet)"
    status = [ln for ln in (git(cwd, "status", "--porcelain") or "").splitlines() if ln.strip()]
    lines = ["Git branch: " + branch, "HEAD: " + head, "Dirty files: %d" % len(status), "",
             "## Modified and untracked files"]
    lines += [ln[3:] for ln in status[:MAX_LISTED]] or ["(none)"]
    if len(status) > MAX_LISTED:
        lines.append("(+%d more)" % (len(status) - MAX_LISTED))
    lines += ["", "## Recent git log", git(cwd, "log", "--oneline", "-8") or "(none)"]
    return lines


def unique_path(folder, stem):
    path = os.path.join(folder, stem + ".md")
    n = 1
    while os.path.exists(path):
        path = os.path.join(folder, "%s-%d.md" % (stem, n))
        n += 1
    return path


def prune(folder):
    files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".md")]
    files.sort(key=os.path.getmtime, reverse=True)
    for old in files[KEEP:]:
        try:
            os.remove(old)
        except OSError:
            pass


def write_breadcrumb(fallback):
    if os.environ.get("SESSION_CONTINUITY_AUTO", "1").strip() == "0":
        return
    payload = read_payload()
    cwd = str(payload.get("cwd") or os.getcwd())
    trigger = trigger_label(payload, fallback)
    name, _ = resolve_name("", cwd)
    folder = str(ensure_dir(checkpoint_dir() / "auto" / name))
    now = datetime.datetime.now(datetime.timezone.utc)
    path = unique_path(folder, "%s-%s" % (trigger, now.strftime("%Y%m%d-%H%M%S")))
    lines = ["# Auto-checkpoint: " + name, "Trigger: " + trigger, "Saved: " + now.isoformat(timespec="seconds"),
             "Directory: " + cwd, "Session ID: %s" % (payload.get("session_id") or "n/a"),
             "Transcript: %s" % (payload.get("transcript_path") or "n/a"), ""]
    lines += git_section(cwd)
    lines += ["", "## Note", "Mechanical snapshot of git state, no narrative.",
              "For a full handoff run /checkpoint inside the session.",
              "To reopen the conversation: `claude --continue` from " + cwd]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    prune(folder)


def main():
    try:
        write_breadcrumb(sys.argv[1] if len(sys.argv) > 1 else "auto")
    except Exception as exc:  # a hook must never fail the session it runs in
        print("auto_checkpoint: skipped (%s)" % exc, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
