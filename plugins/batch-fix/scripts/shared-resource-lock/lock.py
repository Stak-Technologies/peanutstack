#!/usr/bin/env python3
"""Machine-global advisory lock for a shared test resource.

Use it when several agents or test runs on one machine share something that cannot be used by two
of them at once: a test database, a shared staging environment, a seeded test account. Each
resource is a name you choose; its lock is one JSON file, `<lock dir>/<name>.lock`.

  acquire    take the lock atomically, or exit 1 with the holder's details (STOP, do not proceed)
  renew      stamp renewed_at, only if you still own the lock; written atomically
  heartbeat  renew on an interval; exits non-zero the moment the lock is lost or stolen
  release    remove the lock, only if you own it (or with --force)
  status     list the locks in the dir; optionally scan for peer processes and port listeners

A lock is taken over only when BOTH its heartbeat is older than STALE_SECONDS AND its holder pid is
gone. A stale heartbeat with a live pid is a STALL (a wedged run), not an abandoned lock: taking it
over would corrupt the run that is still holding the resource.

The lock dir is $SHARED_LOCK_DIR, else $XDG_STATE_HOME/shared-resource-lock, else
~/.local/state/shared-resource-lock.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

STALE_SECONDS = 600
RESOURCE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
SELF_NAME = Path(__file__).name


def lock_dir() -> Path:
    explicit = os.environ.get("SHARED_LOCK_DIR")
    if explicit:
        return Path(explicit)
    state_home = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state_home) / "shared-resource-lock"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def _pid_start(pid: int) -> str:
    """Process start time, recorded so a recycled pid is not mistaken for the holder."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except Exception:
        return ""


def _alive(pid: int, recorded_start: str) -> bool:
    """True only if the pid is live AND is the same process that was recorded."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except Exception:
        return False
    if recorded_start:
        current = _pid_start(pid)
        if current and current != recorded_start:
            return False
    return True


def _resource_path(name: str) -> Path:
    if not RESOURCE_NAME_RE.match(name):
        sys.exit(
            f"FATAL: invalid resource name {name!r}. Use lowercase letters, digits, '.', '_' or '-', "
            "starting with a letter or digit."
        )
    return lock_dir() / f"{name}.lock"


def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, ValueError):
        return {"_corrupt": True}


def _write_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def _staleness(holder: dict):
    """Return (is_stale, reason). Takeover needs a stale heartbeat AND a dead holder pid."""
    renewed = holder.get("renewed_at") or holder.get("acquired_at")
    if not renewed:
        return False, "no renewed_at/acquired_at to judge"
    try:
        age = time.time() - _parse(renewed)
    except Exception:
        return False, "unparseable renewed_at"
    pid = int(holder.get("pid") or 0)
    alive = _alive(pid, holder.get("pid_start", ""))
    if age <= STALE_SECONDS:
        return False, f"heartbeat fresh ({int(age)}s old)"
    if alive:
        return False, (
            f"STALL: heartbeat {int(age)}s stale but pid {pid} is ALIVE. "
            "This is not an abandoned lock — do not take it over."
        )
    return True, f"abandoned: heartbeat {int(age)}s stale and pid {pid} is gone"


def _describe(holder: dict) -> str:
    return (
        f"plan={holder.get('plan')} phase={holder.get('phase')} "
        f"pid={holder.get('pid')} host={holder.get('host')} "
        f"acquired={holder.get('acquired_at')} renewed={holder.get('renewed_at')} "
        f"what={holder.get('what')!r}"
    )


def _is_lock_helper(pid: str) -> bool:
    try:
        out = subprocess.run(["ps", "-o", "command=", "-p", pid], capture_output=True, text=True, timeout=5)
    except Exception:
        return False
    return any(Path(token).name == SELF_NAME for token in out.stdout.split())


def scan_peers(pattern: str) -> list:
    """Report processes whose command line matches pattern, with their working directory.

    Processes running this script are excluded: a waiter started with the pattern in its own
    arguments (for example in --what) would otherwise be reported as a peer of every other waiter.
    """
    peers = []
    try:
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=10)
        pids = [p for p in out.stdout.split() if p.isdigit()]
    except Exception:
        return peers
    me = os.getpid()
    for pid in pids:
        if int(pid) == me or _is_lock_helper(pid):
            continue
        try:
            lsof = subprocess.run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], capture_output=True, text=True, timeout=10)
            cwd = next((line[1:] for line in lsof.stdout.splitlines() if line.startswith("n")), "")
            peers.append({"pid": int(pid), "cwd": cwd})
        except Exception:
            peers.append({"pid": int(pid), "cwd": "<unreadable>"})
    return peers


def scan_ports(lo: int, hi: int) -> list:
    """Report TCP listeners on ports lo..hi. Reports only; never kills."""
    found = []
    for port in range(lo, hi + 1):
        try:
            out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpn"], capture_output=True, text=True, timeout=10)
        except Exception:
            continue
        pid = None
        for line in out.stdout.splitlines():
            if line.startswith("p"):
                pid = int(line[1:])
        if pid:
            found.append({"port": port, "pid": pid})
    return found


def _port_range(text: str):
    match = re.match(r"^(\d+)-(\d+)$", text)
    if not match or int(match.group(1)) > int(match.group(2)):
        raise argparse.ArgumentTypeError("expected LO-HI, for example 9000-9010")
    return int(match.group(1)), int(match.group(2))


def cmd_acquire(args) -> int:
    path = _resource_path(args.resource)
    path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    deadline = time.time() + args.wait

    while True:
        holder = _read(path)
        if holder is not None:
            if holder.get("_corrupt"):
                # A truncated lock names no owner, so it can never be judged stale.
                if not args.force:
                    print(
                        f"BLOCKED: {path} is CORRUPT (unparseable). Cannot identify a holder. "
                        "Inspect it, then re-run with --force to clear.",
                        file=sys.stderr,
                    )
                    return 1
            else:
                stale, reason = _staleness(holder)
                if not (stale or args.force):
                    if time.time() < deadline:
                        time.sleep(args.poll)
                        continue
                    print(
                        f"BLOCKED: {args.resource} is held.\n"
                        f"  holder: {_describe(holder)}\n"
                        f"  status: {reason}\n"
                        f"  lock:   {path}\n"
                        "STOP. Do not proceed without the lock — a run that shares the resource "
                        "produces confident results from corrupted data.",
                        file=sys.stderr,
                    )
                    return 1
                if stale:
                    print(f"note: taking over stale lock ({reason})", file=sys.stderr)
            try:
                path.unlink()
            except FileNotFoundError:
                pass

        holder_pid = args.pid or os.getpid()
        record = {
            "token": token,
            "plan": args.plan,
            "phase": args.phase,
            "pid": holder_pid,
            "pid_start": _pid_start(holder_pid),
            "host": socket.gethostname(),
            "acquired_at": _now(),
            "renewed_at": _now(),
            "resource": args.resource,
            "what": args.what or f"{args.plan} {args.phase}".strip(),
        }
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except OSError as e:
            if e.errno == errno.EEXIST:
                if time.time() < deadline:
                    time.sleep(args.poll)
                    continue
                print(f"BLOCKED: lost the acquire race on {args.resource}.", file=sys.stderr)
                return 1
            raise
        with os.fdopen(fd, "w") as fh:
            json.dump(record, fh, indent=2)

        if args.token_file:
            Path(args.token_file).write_text(token)
        print(token)
        return 0


def cmd_renew(args) -> int:
    path = _resource_path(args.resource)
    holder = _read(path)
    if holder is None:
        print(
            f"FAILED: {args.resource} lock is GONE ({path}). Your run is no longer protected — "
            "stop and investigate.",
            file=sys.stderr,
        )
        return 1
    if holder.get("_corrupt"):
        print(f"FAILED: {path} is corrupt; cannot verify ownership.", file=sys.stderr)
        return 1
    if holder.get("token") != args.token:
        print(
            f"FAILED: {args.resource} is held by someone else now — refusing to renew a foreign lock.\n"
            f"  holder: {_describe(holder)}",
            file=sys.stderr,
        )
        return 1
    holder["renewed_at"] = _now()
    _write_atomic(path, holder)
    return 0


def cmd_release(args) -> int:
    path = _resource_path(args.resource)
    holder = _read(path)
    if holder is None:
        print(f"note: {args.resource} was already released", file=sys.stderr)
        return 0
    if not holder.get("_corrupt") and holder.get("token") != args.token and not args.force:
        print(
            f"REFUSED: {args.resource} is held by someone else — not releasing.\n"
            f"  holder: {_describe(holder)}",
            file=sys.stderr,
        )
        return 1
    path.unlink(missing_ok=True)
    return 0


def cmd_status(args) -> int:
    if args.resource:
        paths = {args.resource: _resource_path(args.resource)}
    else:
        base = lock_dir()
        paths = {p.name[: -len(".lock")]: p for p in sorted(base.glob("*.lock"))} if base.is_dir() else {}
    payload = {"resources": {}, "peers": [], "ports": []}
    for name, path in paths.items():
        holder = _read(path)
        if holder is None:
            payload["resources"][name] = {"held": False, "path": str(path)}
        elif holder.get("_corrupt"):
            payload["resources"][name] = {"held": True, "corrupt": True, "path": str(path)}
        else:
            stale, reason = _staleness(holder)
            payload["resources"][name] = {"held": True, "path": str(path), "stale": stale, "status": reason, "holder": holder}
    if args.peers:
        payload["peers"] = scan_peers(args.peers)
    if args.ports:
        payload["ports"] = scan_ports(*args.ports)

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    if not payload["resources"]:
        print(f"no locks in {lock_dir()}")
    for name, info in payload["resources"].items():
        if not info["held"]:
            print(f"{name:14} FREE")
        elif info.get("corrupt"):
            print(f"{name:14} CORRUPT  {info['path']}")
        else:
            print(f"{name:14} HELD     {_describe(info['holder'])}")
            print(f"{'':14}          {info['status']}")
    if args.peers:
        print(f"\nprocesses matching {args.peers!r}: {len(payload['peers'])}")
        for p in payload["peers"]:
            print(f"  pid {p['pid']}  cwd={p['cwd']}")
    if args.ports:
        print(f"listeners on {args.ports[0]}-{args.ports[1]}: {len(payload['ports'])}")
        for p in payload["ports"]:
            print(f"  :{p['port']}  pid {p['pid']}")
    return 0


def cmd_heartbeat(args) -> int:
    while True:
        rc = cmd_renew(args)
        if rc != 0:
            print("heartbeat: STOPPING — lock lost or stolen", file=sys.stderr)
            return rc
        time.sleep(args.interval)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def resource(sp, required=True):
        sp.add_argument("--resource", required=required, help="lock name, e.g. test-db")

    a = sub.add_parser("acquire", help="atomically take the lock or STOP")
    resource(a)
    a.add_argument("--plan", default="", help="plan or job name recorded with the lock")
    a.add_argument("--phase", default="", help="phase or step id recorded with the lock")
    a.add_argument("--what", default="", help="human description of the work")
    a.add_argument("--wait", type=float, default=0, help="seconds to keep retrying (default: fail fast)")
    a.add_argument("--poll", type=float, default=15, help="retry interval while waiting")
    a.add_argument("--pid", type=int, default=0, help="pid to record as holder (default: this process)")
    a.add_argument("--token-file", default="", help="also write the token here")
    a.add_argument("--force", action="store_true", help="deliberate override; takes a held lock")
    a.set_defaults(func=cmd_acquire)

    r = sub.add_parser("renew", help="stamp renewed_at (ownership-checked, atomic)")
    resource(r)
    r.add_argument("--token", required=True)
    r.set_defaults(func=cmd_renew)

    h = sub.add_parser("heartbeat", help="renew on an interval until the lock is lost")
    resource(h)
    h.add_argument("--token", required=True)
    h.add_argument("--interval", type=float, default=30)
    h.set_defaults(func=cmd_heartbeat)

    rel = sub.add_parser("release", help="release the lock (ownership-checked)")
    resource(rel)
    rel.add_argument("--token", required=True)
    rel.add_argument("--force", action="store_true")
    rel.set_defaults(func=cmd_release)

    s = sub.add_parser("status", help="show holders; optionally peer processes and port listeners")
    resource(s, required=False)
    s.add_argument("--json", action="store_true")
    s.add_argument("--peers", default="", metavar="PATTERN", help="report processes whose command line matches PATTERN (pgrep -f)")
    s.add_argument("--ports", type=_port_range, metavar="LO-HI", help="report TCP listeners in this port range")
    s.set_defaults(func=cmd_status)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
