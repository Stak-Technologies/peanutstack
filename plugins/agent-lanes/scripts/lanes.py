#!/usr/bin/env python3
"""List live Claude CLI lanes running in tmux, from the CLI's own session registry.

  lanes.py [--filter PREFIX]   one JSON object per line per live lane

Every live interactive `claude` process keeps a record <cli config dir>/sessions/<pid>.json with its pid,
sessionId, cwd and status (and, inside tmux, a `tmux` field "session:@window.%pane"). A record whose
process is gone, or whose tmux session no longer exists, is skipped. Without a `tmux` field the lane is
matched by pane pid: lane.sh execs claude as the pane's own process.

Each row also carries `account`, `account_source` and `log` from lane.sh's provenance:
  1. the durable record LANES_HOME/state/<name>.json ("state"), unless it is older than the live
     process (a reused session name must not inherit a previous launch's account);
  2. else the newest `[lane] account=... asserted=<ISO>` line at the start of a line in
     LANES_HOME/logs/<name>.log ("log");
  3. else all three are null, which callers report as "no recorded account".
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lanes_common import cli_config_dir, lanes_home  # noqa: E402

PROVENANCE_RE = re.compile(
    r"^\[lane\] account=(\S+) token_fp=(?:[0-9a-f]{16}|none) auth=\S+ validated=\S+ asserted=(\S+)\s*$")


def _asserted_epoch(asserted):
    """Epoch seconds for an `asserted` stamp, or None when missing or unparseable (treated as stale)."""
    if not asserted:
        return None
    try:
        return datetime.strptime(asserted, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def process_start_epoch(record):
    """When a registry record's process started (`startedAt` in ms, else `procStart` in local ctime form)."""
    if not isinstance(record, dict):
        return None
    started = record.get("startedAt")
    if isinstance(started, (int, float)):
        return started / 1000.0
    proc_start = record.get("procStart")
    if proc_start:
        try:
            return time.mktime(time.strptime(proc_start, "%a %b %d %H:%M:%S %Y"))
        except (TypeError, ValueError):
            pass
    return None


def lane_provenance(name, since=None):
    """{'account', 'account_source', 'log'} for lane `name`; all None when nothing is recorded."""
    home = lanes_home()
    try:
        with open(os.path.join(home, "state", "%s.json" % name)) as f:
            record = json.load(f)
        if isinstance(record, dict) and record.get("account"):
            asserted = _asserted_epoch(record.get("asserted"))
            # `asserted` has whole-second precision and `since` does not: same second counts as current.
            stale = since is not None and (asserted is None or asserted < int(since))
            if not stale:
                return {"account": record["account"], "account_source": "state", "log": record.get("log")}
    except (OSError, ValueError):
        pass
    log_path = os.path.join(home, "logs", "%s.log" % name)
    best = None
    try:
        with open(log_path, errors="replace") as f:
            for line in f:
                m = PROVENANCE_RE.match(line)
                if m and (best is None or m.group(2) >= best[0]):
                    best = (m.group(2), m.group(1))
    except OSError:
        pass
    if best:
        return {"account": best[1], "account_source": "log", "log": log_path}
    return {"account": None, "account_source": None, "log": None}


def lane_record(name):
    try:
        with open(os.path.join(lanes_home(), "state", "%s.json" % name)) as f:
            record = json.load(f)
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def pane_sessions():
    """{pane pid: session name} for every pane on the current tmux server."""
    out = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{pane_pid} #{session_name}"],
                         capture_output=True, text=True)
    panes = {}
    for line in out.stdout.splitlines():
        pid, _, name = line.partition(" ")
        if pid.isdigit():
            panes[int(pid)] = name
    return panes


def live_lanes(prefix=""):
    panes = None
    rows = []
    for path in sorted(glob.glob(os.path.join(cli_config_dir(), "sessions", "*.json"))):
        try:
            with open(path) as f:
                record = json.load(f)
        except ValueError:
            print("lanes: skipping %s: not valid JSON" % path, file=sys.stderr)
            continue
        except OSError:
            continue
        if not isinstance(record, dict) or not str(record.get("pid", "")).isdigit():
            print("lanes: skipping %s: no pid" % path, file=sys.stderr)
            continue
        pid = int(record["pid"])
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        tmux = record.get("tmux") or ""
        name = tmux.split(":")[0]
        if not name:
            if panes is None:
                panes = pane_sessions()
            name = panes.get(pid, "")
            tmux = name and "%s:" % name
        if not name or (prefix and not name.startswith(prefix)):
            continue
        if subprocess.run(["tmux", "has-session", "-t", "=" + name], capture_output=True).returncode:
            continue
        extra = lane_record(name)
        rows.append(dict({"name": name, "pid": pid, "sessionId": record.get("sessionId"), "cwd": record.get("cwd"),
                          "tmux": tmux, "status": record.get("status"), "registry": path,
                          "model": extra.get("model"), "monitors": bool(extra.get("monitors"))},
                         **lane_provenance(name, since=process_start_epoch(record))))
    return rows


def main(argv):
    prefix = ""
    if "--filter" in argv:
        i = argv.index("--filter")
        if i + 1 >= len(argv):
            print("usage: lanes.py [--filter PREFIX]", file=sys.stderr)
            return 2
        prefix = argv[i + 1]
    for row in live_lanes(prefix):
        print(json.dumps(row))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
