#!/usr/bin/env python3
"""Paths and the notifier shared by the agent-lanes scripts.

  lanes_common.py notify --source NAME [--session S] MESSAGE   append to the notifications log, run NOTIFY_COMMAND
  lanes_common.py home                                         print LANES_HOME

LANES_HOME (default $XDG_STATE_HOME/agent-lanes, else ~/.local/state/agent-lanes) holds every file the lane
scripts write: logs/, state/, watchdog/, pause/, checkpoints/, usage/ and notifications.log.

NOTIFY_COMMAND, if set, is split like a shell command line and run with the message as one extra argument,
for example NOTIFY_COMMAND="terminal-notifier -message". Every notification is appended to
LANES_HOME/notifications.log whether or not NOTIFY_COMMAND is set. A notifier that fails or hangs is
recorded there as NOTIFY-FAILED and never raises.
"""
import os
import shlex
import subprocess
import sys
import time

NOTIFY_TIMEOUT_SECS = 30


def lanes_home():
    explicit = os.environ.get("LANES_HOME")
    if explicit:
        return explicit
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "agent-lanes")


def cli_config_dir():
    """The Claude Code CLI's own config dir (session registry, transcripts)."""
    return os.environ.get("LANES_CLI_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def _append(line):
    path = os.environ.get("LANES_NOTIFY_LOG") or os.path.join(lanes_home(), "notifications.log")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(line + "\n")
    except OSError as exc:
        print("notify: cannot write %s: %s" % (path, exc), file=sys.stderr)


def notify(message, source, session=None):
    """Record `message`, then hand it to NOTIFY_COMMAND if one is set. Returns True unless the command failed."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _append("%s %s %s %s" % (stamp, source, session or "-", message))
    command = os.environ.get("NOTIFY_COMMAND", "").strip()
    if not command:
        return True
    try:
        argv = shlex.split(command) + [message]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=NOTIFY_TIMEOUT_SECS)
        if done.returncode == 0:
            return True
        reason = "exit %d: %s" % (done.returncode, (done.stderr or done.stdout).strip()[:200])
    except Exception as exc:  # noqa: BLE001 -- a notifier must never take its caller down
        reason = repr(exc)[:200]
    _append("%s %s %s NOTIFY-FAILED (%s): %s" % (stamp, source, session or "-", reason, message))
    return False


def main(argv):
    if argv[:1] == ["home"]:
        print(lanes_home())
        return 0
    if argv[:1] == ["notify"]:
        import argparse
        ap = argparse.ArgumentParser(prog="lanes_common.py notify")
        ap.add_argument("--source", required=True)
        ap.add_argument("--session")
        ap.add_argument("message")
        a = ap.parse_args(argv[1:])
        return 0 if notify(a.message, a.source, a.session) else 1
    print("usage: lanes_common.py notify --source NAME [--session S] MESSAGE | home", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
