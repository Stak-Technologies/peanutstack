#!/usr/bin/env python3
"""pause_work.py: pause a session's background work and write a manifest that resume_work.py replays.

What it covers
  * host processes    matched by command line OR working directory against --match regexes
                      (children are stopped first; roots are recorded for relaunch)
  * docker containers matched by name/image/command/mount source against --docker-match regexes
  * subagents and scheduled jobs live in the Claude session, not in `ps`; the caller passes them in with
    --agents-json / --cron-json and this script records them with their resume messages.
Modes
  stop   (default) SIGTERM -> grace -> SIGKILL, children first; docker stop. Resume RELAUNCHES each root.
         Use for anything with wall-clock deadlines (test runs, builds, `timeout N` wrappers): a frozen
         process wakes up with every deadline already blown.
  freeze SIGSTOP / docker pause. Resume = SIGCONT / unpause after verifying pid + start time. Pure services only.
--record-only writes the manifest and resume script but signals nothing (work keeps running).
--ps-file reads the process list from a file in `ps -axww -o pid=,ppid=,pgid=,lstart=,command=` format
instead of running ps; it is accepted only with --dry-run or --record-only, so a fixture can never send signals.
Never touches: this script's own ancestors, Claude app/helper processes, and anything not matched.
Never records environment variables; a secret-looking argument is masked in the output and the manifest, and that
process is left for manual relaunch.
Manifests go to <checkpoint dir>/paused/<name>-<timestamp>/ (see checkpoint_dir.py). Stdlib only.
"""
import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import time

from checkpoint_dir import checkpoint_dir, safe_name

HERE = os.path.dirname(os.path.abspath(__file__))
# PASS, PWD and DSN count only as whole words, so --bypass or --passWithNoTests stay unmasked.
SECRET = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|AUTH|COOKIE|SIGNATURE"
                    r"|(?<![A-Za-z])(?:PASS|PWD|DSN)(?![A-Za-z]))", re.I)
NEVER = re.compile(r"(Claude\.app|claude-code/|Claude Helper|disclaimer --pgroup|/Applications/|coreauth|pause_work\.py|resume_work\.py)")
PS_ROW = re.compile(r"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\w{3} \w{3}\s+\d+ [\d:]+ \d{4})\s+(.*)$")
REDACTED = "<redacted>"
URL_PASSWORD = re.compile(r"([A-Za-z][\w+.-]*://[^\s/:@]+):([^\s/@]+)@")
NAME_EQUALS_VALUE = re.compile(r"([\w.-]+)=([^\s&]+)")
FLAG_THEN_VALUE = re.compile(r"(?<!\S)(-{1,2}[\w.-]+)(\s+)(?!-)(\S+)")
HEADER_VALUE = re.compile(r"(?<![\w-])([\w-]+):(\s*)(?!//)((?:(?:Bearer|Basic)\s+)?\S+)", re.I)
BEARER_VALUE = re.compile(r"\b(Bearer|Basic)(\s+)(\S+)", re.I)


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


def parse_ps(text):
    rows = {}
    for ln in text.splitlines():
        m = PS_ROW.match(ln)
        if m:
            pid, ppid, pgid, lstart, cmd = m.groups()
            rows[int(pid)] = dict(pid=int(pid), ppid=int(ppid), pgid=int(pgid), lstart=lstart, cmd=cmd)
    return rows


def ps_table(ps_file=None):
    if ps_file:
        with open(os.path.expanduser(ps_file)) as f:
            return parse_ps(f.read())
    rows = parse_ps(sh(["ps", "-axww", "-o", "pid=,ppid=,pgid=,lstart=,command="]))
    if not rows:
        # An empty table would read as "nothing to pause" and let a verification dry run pass falsely.
        print("pause_work: could not read the process list with `ps` (missing, or blocked by a sandbox); nothing paused",
              file=sys.stderr)
        sys.exit(3)
    return rows


def cwds(pids):
    res = {}
    if not pids:
        return res
    out = sh(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, pids))])
    cur = None
    for ln in out.splitlines():
        if ln.startswith("p"):
            cur = int(ln[1:])
        elif ln.startswith("n") and cur:
            res[cur] = ln[1:]
    if not out and os.path.isdir("/proc"):
        for pid in pids:
            try:
                res[pid] = os.readlink("/proc/%d/cwd" % pid)
            except OSError:
                pass
    return res


def argv_of(pid):
    """Exact argv with quote boundaries preserved, or None. macOS: sysctl KERN_PROCARGS2; Linux: /proc."""
    if os.path.exists("/proc/%d/cmdline" % pid):
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                parts = f.read().split(b"\0")
            return [x.decode("utf-8", "replace") for x in parts[:-1]] or None
        except OSError:
            return None
    try:
        import ctypes
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        mib = (ctypes.c_int * 3)(1, 49, pid)
        size = ctypes.c_size_t(0)
        if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            return None
        b = buf.raw[: size.value]
        argc = int.from_bytes(b[:4], "little")
        rest = b[4:]
        i = rest.index(b"\0")
        while i < len(rest) and rest[i] == 0:
            i += 1
        parts = rest[i:].split(b"\0")
        out = [x.decode("utf-8", "replace") for x in parts[:argc]]
        return out if len(out) == argc else None
    except Exception:
        return None


def ancestors(rows, pid):
    s = set()
    while pid in rows and pid not in s:
        s.add(pid)
        pid = rows[pid]["ppid"]
    return s


def select(rows, matches, exclude):
    me = ancestors(rows, os.getpid())
    cw = cwds(list(rows))
    sel = {}
    for pid, r in rows.items():
        if pid in me or pid in exclude or NEVER.search(r["cmd"]):
            continue
        c = cw.get(pid, "")
        if any(m.search(r["cmd"]) or (c and m.search(c)) for m in matches):
            sel[pid] = dict(r, cwd=c, argv=argv_of(pid))
    return sel


def mask_secrets(text):
    """Return (text with secret-looking values replaced by <redacted>, whether anything changed)."""
    def if_secret_name(m, keep):
        return keep(m) if SECRET.search(m.group(1)) else m.group(0)

    masked = URL_PASSWORD.sub(lambda m: f"{m.group(1)}:{REDACTED}@", text)
    masked = NAME_EQUALS_VALUE.sub(lambda m: if_secret_name(m, lambda m: f"{m.group(1)}={REDACTED}"), masked)
    masked = FLAG_THEN_VALUE.sub(lambda m: if_secret_name(m, lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}"), masked)
    masked = HEADER_VALUE.sub(lambda m: if_secret_name(m, lambda m: f"{m.group(1)}:{m.group(2)}{REDACTED}"), masked)
    masked = BEARER_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", masked)
    return masked, masked != text


def mask_selected(sel):
    """Mask secret-looking arguments of selected processes in place; a masked one loses argv and is flagged."""
    for r in sel.values():
        cmd, cmd_changed = mask_secrets(r["cmd"])
        argv_changed = bool(r.get("argv")) and mask_secrets(" ".join(r["argv"]))[1]
        if cmd_changed or argv_changed:
            r.update(cmd=cmd, argv=None, redacted=True)


def masked_words(words):
    return mask_secrets(" ".join(words))[0] if words else None


def depth(sel, pid):
    d = 0
    while pid in sel and sel[pid]["ppid"] in sel:
        pid = sel[pid]["ppid"]
        d += 1
    return d


def alive(pid, lstart):
    out = sh(["ps", "-o", "lstart=", "-p", str(pid)]).strip()
    return bool(out) and re.sub(r"\s+", " ", out) == re.sub(r"\s+", " ", lstart)


def docker_select(patterns):
    if not patterns:
        return []
    res = []
    for cid in sh(["docker", "ps", "--format", "{{.ID}}"]).split():
        j = json.loads(sh(["docker", "inspect", cid]) or "[]")
        if not j:
            continue
        c = j[0]
        blob = " ".join([c["Name"], c["Config"]["Image"], " ".join(c["Config"].get("Cmd") or []),
                         " ".join(m.get("Source", "") for m in c.get("Mounts", []))])
        if any(p.search(blob) for p in patterns):
            res.append(dict(id=cid, name=c["Name"].lstrip("/"), image=c["Config"]["Image"],
                            cmd=masked_words(c["Config"].get("Cmd")),
                            entrypoint=masked_words(c["Config"].get("Entrypoint")),
                            mounts=[(m.get("Source"), m.get("Destination"), m.get("RW")) for m in c.get("Mounts", [])],
                            ports=c["NetworkSettings"].get("Ports"), started=c["State"].get("StartedAt")))
    return res


def stop_all(sel, containers, mode, grace):
    order = sorted(sel, key=lambda p: -depth(sel, p))
    if mode == "freeze":
        for c in containers:
            sh(["docker", "pause", c["id"]])
        for p in order:
            try:
                os.kill(p, signal.SIGSTOP)
            except ProcessLookupError:
                pass
        return []
    for c in containers:
        sh(["docker", "stop", "-t", str(grace), c["id"]])
    for p in order:
        try:
            os.kill(p, signal.SIGTERM)
        except ProcessLookupError:
            pass
    end = time.time() + grace
    while time.time() < end and any(alive(p, sel[p]["lstart"]) for p in order):
        time.sleep(0.5)
    for p in order:
        if alive(p, sel[p]["lstart"]):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
    time.sleep(0.5)
    return [p for p in sel if alive(p, sel[p]["lstart"])]


def write_manifest(paused_root, pdir, man):
    os.makedirs(pdir, mode=0o700, exist_ok=True)
    mp = os.path.join(pdir, "manifest.json")
    fd = os.open(mp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(man, f, indent=2)
    os.chmod(mp, 0o600)
    res = os.path.join(pdir, "resume.sh")
    with open(res, "w") as f:
        f.write('#!/bin/bash\nexec python3 "%s" "$@" "%s"\n' % (os.path.join(HERE, "resume_work.py"), pdir))
    os.chmod(res, 0o755)
    latest = os.path.join(paused_root, "latest")
    try:
        if os.path.islink(latest):
            os.remove(latest)
        os.symlink(pdir, latest)
    except OSError:
        pass
    return mp, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--match", action="append", default=[], help="regex on command line or cwd (repeatable)")
    ap.add_argument("--docker-match", action="append", default=[], help="regex on container name/image/cmd/mount (repeatable)")
    ap.add_argument("--scope-file", help="file with one 'match:REGEX' / 'docker:REGEX' per line")
    ap.add_argument("--exclude-pid", action="append", type=int, default=[])
    ap.add_argument("--mode", choices=["stop", "freeze"], default="stop")
    ap.add_argument("--grace", type=int, default=10)
    ap.add_argument("--agents-json", help="JSON list: [{id, state, resume_message}]")
    ap.add_argument("--cron-json", help="JSON list: [{cron, prompt, recurring}]")
    ap.add_argument("--notes", default="")
    ap.add_argument("--ps-file", help="read the process list from this file (only with --dry-run or --record-only)")
    ap.add_argument("--record-only", action="store_true", help="write the manifest, stop nothing")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.ps_file and not (a.dry_run or a.record_only):
        ap.error("--ps-file needs --dry-run or --record-only: a fixture list must never be signalled")
    matches = list(a.match)
    dmatches = list(a.docker_match)
    if a.scope_file:
        for ln in open(os.path.expanduser(a.scope_file)):
            ln = ln.strip()
            if ln.startswith("match:"):
                matches.append(ln[6:])
            elif ln.startswith("docker:"):
                dmatches.append(ln[7:])
    mre = [re.compile(m) for m in matches]
    dre = [re.compile(m) for m in dmatches]
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    paused_root = str(checkpoint_dir() / "paused")
    pdir = os.path.join(paused_root, f"{safe_name(a.name)}-{ts}")
    rows = ps_table(a.ps_file)
    sel = select(rows, mre, set(a.exclude_pid))
    mask_selected(sel)
    containers = docker_select(dre)
    roots = sorted([p for p, r in sel.items() if r["ppid"] not in sel], key=lambda p: sel[p]["lstart"])
    man = dict(name=a.name, paused_at=ts, mode=a.mode, notes=a.notes, match=matches, docker_match=dmatches,
               processes=[dict(sel[p], root=(p in roots), depth=depth(sel, p)) for p in sorted(sel)],
               containers=containers, agents=[], cron=[], record_only=a.record_only)
    if a.agents_json:
        man["agents"] = json.load(open(os.path.expanduser(a.agents_json)))
    if a.cron_json:
        man["cron"] = json.load(open(os.path.expanduser(a.cron_json)))
    say(f"pause_work[{a.mode}] {a.name}: {len(sel)} process(es) ({len(roots)} root), {len(containers)} container(s), "
        f"{len(man['agents'])} agent(s), {len(man['cron'])} cron job(s)")
    for p in sorted(sel):
        manual = "  [secret-looking argument masked: relaunch by hand]" if p in roots and sel[p].get("redacted") else ""
        say(f"  pid {p}{' ROOT' if p in roots else ''} {sel[p]['cmd'][:110]}{manual}")
    for c in containers:
        say(f"  container {c['name']} ({c['image']})")
    if a.dry_run:
        say("(dry run: nothing stopped, nothing written)")
        return 0
    mp, res = write_manifest(paused_root, pdir, man)
    left = [] if a.record_only else stop_all(sel, containers, a.mode, a.grace)
    if a.record_only:
        say("(record only: nothing stopped)")
    say(f"manifest: {mp}\nresume:   {res}   (or: resume.sh latest)")
    if left:
        say("WARNING still alive after SIGKILL:", left)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
