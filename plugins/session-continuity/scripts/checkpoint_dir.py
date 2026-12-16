#!/usr/bin/env python3
"""Resolve where session-continuity keeps its files, and the checkpoint name for this session.

Directory: $SESSION_CONTINUITY_DIR, else `.claude/checkpoints` in the home directory.
Name: the explicit argument, else the tmux session name (only when running inside tmux),
else the basename of the git repo (or working directory), else `default`.

Usage: checkpoint_dir.py [--name ARG] [--cwd DIR] [--ensure]
Prints JSON: {"dir", "name", "name_source", "file", "file_exists", "checkpoints", "latest_auto", "latest_paused"}:
the saved checkpoint names (newest first), this name's newest automatic breadcrumb and the newest pause
manifest dir (null when absent), so callers never need to list a directory outside their project.
--ensure creates the directory (mode 700).
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ENV_DIR = "SESSION_CONTINUITY_DIR"


def checkpoint_dir():
    configured = os.environ.get(ENV_DIR, "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".claude" / "checkpoints"


def safe_name(raw):
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "-", raw.strip()).strip(".")
    return cleaned or "default"


def quiet(cmd, cwd=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def tmux_session():
    # Outside tmux, `tmux display-message` still answers with whichever session a running
    # tmux server considers current, which belongs to some other terminal.
    if not os.environ.get("TMUX"):
        return ""
    return quiet(["tmux", "display-message", "-p", "#S"])


def resolve_name(arg="", cwd=None):
    cwd = cwd or os.getcwd()
    if arg and arg.strip():
        return safe_name(arg), "argument"
    session = tmux_session()
    if session:
        return safe_name(session), "tmux session"
    top = quiet(["git", "rev-parse", "--show-toplevel"], cwd=cwd)
    if top:
        return safe_name(os.path.basename(top)), "git repo name"
    base = os.path.basename(os.path.abspath(cwd))
    if base:
        return safe_name(base), "directory name"
    return "default", "default"


def ensure_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def newest(paths):
    paths = [p for p in paths if p.exists()]
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def inventory(base, name):
    checkpoints = sorted(base.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True) if base.is_dir() else []
    auto = newest(list((base / "auto" / name).glob("*.md")))
    latest = base / "paused" / "latest"
    paused = latest.resolve() if latest.is_symlink() and (latest.resolve() / "manifest.json").is_file() else None
    return {"checkpoints": [p.stem for p in checkpoints], "latest_auto": str(auto) if auto else None,
            "latest_paused": str(paused) if paused else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", default="")
    ap.add_argument("--cwd")
    ap.add_argument("--ensure", action="store_true")
    a = ap.parse_args(argv)
    base = checkpoint_dir()
    if a.ensure:
        ensure_dir(base)
    name, source = resolve_name(a.name, a.cwd)
    file = base / (name + ".md")
    info = {"dir": str(base), "name": name, "name_source": source, "file": str(file), "file_exists": file.is_file()}
    info.update(inventory(base, name))
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
