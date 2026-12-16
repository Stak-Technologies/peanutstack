#!/usr/bin/env python3
"""Thin, read-only front end to the cleanup_scan engine of the public cleanup-dashboard project.

  hygiene.py where
  hygiene.py worktrees --repo PATH [--repo PATH ...] [--integration-branch B ...] [--out DIR] [--summaries]
  hygiene.py tmux [--infra NAME=WHY ...] [--lane-state-dir DIR] [--lane-sh FILE] [--checkpoint-dir DIR]
                  [--sample SECS] [--idle-min MIN] [--out DIR] [--json]
  hygiene.py remove --out DIR --id ID [--id ID ...] [--state DIR]
  hygiene.py find-repos --root DIR [--root DIR ...]

All scanning and every delete proof is the engine's. This script only writes the engine's config,
runs it, and reads its output. `worktrees`, `tmux` and `find-repos` change nothing. `remove` hands the
named prune rows to the engine's own `remove`, which proves each one again before deleting it.

Engine lookup: CLEANUP_SCAN_PATH (the clone's `scanners` folder, or the clone itself), else a
`cleanup_scan` package already importable (for example through PYTHONPATH). There is no default path.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PUBLIC_ADDRESS = "https://github.com/Stak-Technologies/cleanup-dashboard"
OUTPUT_VERSION = 1
HOW_TO_GET = (
    "Get the engine: git clone %s, then set CLEANUP_SCAN_PATH to the clone's scanners folder "
    "(export CLEANUP_SCAN_PATH=/path/to/cleanup-dashboard/scanners)." % PUBLIC_ADDRESS
)


class EngineMissing(Exception):
    pass


def has_package(folder):
    return (Path(folder) / "cleanup_scan" / "__init__.py").is_file()


def find_engine():
    """The folder that holds the `cleanup_scan` package."""
    configured = os.environ.get("CLEANUP_SCAN_PATH")
    if configured:
        folder = Path(configured).expanduser().resolve()
        for candidate in (folder, folder / "scanners"):
            if has_package(candidate):
                return candidate
        raise EngineMissing("CLEANUP_SCAN_PATH is %s, but no cleanup_scan package is there. %s" % (folder, HOW_TO_GET))
    spec = importlib.util.find_spec("cleanup_scan")
    if spec and spec.origin:
        return Path(spec.origin).resolve().parent.parent
    raise EngineMissing("cleanup_scan engine not found: CLEANUP_SCAN_PATH is not set and the package is not "
                        "importable. %s" % HOW_TO_GET)


def run_engine(engine, args, stdin=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(engine)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return subprocess.run([sys.executable, "-m", "cleanup_scan", *args], capture_output=True, text=True,
                          env=env, input=stdin)


def out_dir(given):
    if given:
        path = Path(given).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path
    return Path(tempfile.mkdtemp(prefix="repo-hygiene-")).resolve()


def scan(engine, category, config, out):
    """Write config.json into `out`, run one engine scan there, return its parsed output."""
    config_path = out / "config.json"
    config_path.write_text(json.dumps(config, indent=1))
    done = run_engine(engine, ["scan", "--category", category, "--config", str(config_path), "--out", str(out)])
    if done.returncode != 0:
        detail = (done.stdout + done.stderr).strip()
        sys.exit("engine %s scan failed (exit %d): %s" % (category, done.returncode, detail[-1500:]))
    result = json.loads((out / ("%s.json" % category)).read_text())
    if result.get("version") != OUTPUT_VERSION:
        sys.exit("engine output version %r, this plugin reads version %d; update one of them"
                 % (result.get("version"), OUTPUT_VERSION))
    return result


def audit_verdict(item):
    """The engine's verdict, except that prune also needs the engine's strict delete proof to pass."""
    verdict, evidence = item.get("verdict"), item.get("evidence") or ""
    proof = (item.get("facts") or {}).get("proof")
    if verdict == "prune":
        if not proof:
            return "flag", evidence + " No strict proof in the engine output (engine too old?)."
        if proof.get("verdict") != "prune":
            reasons = "; ".join(u.get("reason", "") for u in proof.get("unproven", [])[:3])
            return "flag", evidence + " Strict proof did not pass: " + reasons + "."
    return verdict, evidence


def cmd_where(_args):
    print(json.dumps({"engine": str(find_engine())}))


def cmd_worktrees(args):
    engine = find_engine()
    out = out_dir(args.out)
    config = {"repos": [str(Path(r).expanduser().resolve()) for r in args.repo]}
    if args.integration_branch:
        config["integration_branches"] = args.integration_branch
    if not args.summaries:
        config["summary_command"] = ["false"]
    result = scan(engine, "worktrees", config, out)
    counts = {"prune": 0, "flag": 0, "keep": 0}
    for item in result["items"]:
        item["audit_verdict"], item["audit_evidence"] = audit_verdict(item)
        counts[item["audit_verdict"]] = counts.get(item["audit_verdict"], 0) + 1
    audit_path = out / "audit.json"
    audit_path.write_text(json.dumps(result, indent=1))
    problems = [{"repo": r["repo"], "error": r.get("error"), "gh_error": r.get("gh_error")}
                for r in result.get("repos", []) if r.get("error") or r.get("gh_error")]
    print(json.dumps({"out": str(out), "audit": str(audit_path), "counts": counts, "repo_problems": problems},
                     indent=1))


def parse_infra(specs):
    infra = {}
    for spec in specs:
        name, sep, why = spec.partition("=")
        if not sep or not name:
            sys.exit("--infra takes NAME=WHY, got %r" % spec)
        infra[name] = why
    return infra


def cmd_tmux(args):
    engine = find_engine()
    out = out_dir(args.out)
    tmux = {"infra": parse_infra(args.infra), "sample_secs": args.sample, "idle_min": args.idle_min}
    for key, value in (("lane_state_dir", args.lane_state_dir), ("lane_sh", args.lane_sh),
                       ("checkpoint_dir", args.checkpoint_dir)):
        if value:
            tmux[key] = str(Path(value).expanduser().resolve())
    result = scan(engine, "tmux", {"tmux": tmux}, out)
    if result.get("error"):
        print("tmux audit: %s; nothing to audit." % result["error"])
        return
    items = result["items"]
    if args.json:
        print(json.dumps(items, indent=1))
        return
    print("%-24s %-7s %7s %7s %6s  %s" % ("session", "verdict", "mem", "cpu+", "log", "why"))
    for item in items:
        facts = item.get("facts") or {}
        log_age = facts.get("log_age")
        print("%-24s %-7s %6dM %7s %6s  %s" % (item["name"], item["verdict"], facts.get("rss_mb") or 0,
                                               facts.get("cpu_delta"), "-" if log_age is None else "%dm" % log_age,
                                               item.get("evidence", "")))
    prunable = [i for i in items if i["verdict"] in ("orphan", "prune")]
    freed = sum((i.get("facts") or {}).get("rss_mb") or 0 for i in prunable)
    print("\n%d prunable (%d MB). Kill commands, NOT run (watchdog, then monitor, then lane):" % (len(prunable), freed))
    for item in prunable:
        for session in (item.get("facts") or {}).get("kill_order") or []:
            print('tmux kill-session -t "=%s"' % session)
    print("# Afterwards, check that no process is still running in each killed session's folder.")


def cmd_remove(args):
    engine = find_engine()
    out = Path(args.out).expanduser().resolve()
    audit = json.loads((out / "audit.json").read_text())
    by_id = {item["id"]: item for item in audit["items"]}
    chosen = []
    for item_id in args.id:
        item = by_id.get(item_id)
        if item is None:
            sys.exit("%s is not a row of %s" % (item_id, out / "audit.json"))
        if item.get("audit_verdict") != "prune":
            sys.exit("%s is %s, not prune; resolve it by hand" % (item_id, item.get("audit_verdict")))
        chosen.append({k: item.get(k) for k in ("id", "category", "repo", "path", "branch", "name")})
    argv = ["remove", "--config", str(out / "config.json"), "--items", "-", "--out", str(out),
            "--session-cwd", os.getcwd()]
    if args.state:
        argv += ["--state", str(Path(args.state).expanduser().resolve())]
    done = run_engine(engine, argv, stdin=json.dumps(chosen))
    if done.returncode != 0:
        sys.exit("engine remove failed (exit %d): %s" % (done.returncode, (done.stdout + done.stderr)[-1500:]))
    results = json.loads(done.stdout)["results"]
    for r in results:
        print("%s\t%s\t%s" % (r.get("status"), r.get("id"), r.get("reason") or ""))
    if any(r.get("status") != "REMOVED" for r in results):
        sys.exit(1)


def cmd_find_repos(args):
    engine = find_engine()
    done = run_engine(engine, ["find-repos"] + [x for root in args.root for x in ("--root", root)])
    if done.returncode != 0:
        sys.exit("engine find-repos failed: %s" % (done.stdout + done.stderr)[-1500:])
    print(done.stdout.strip())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("where", help="print the engine folder in use").set_defaults(func=cmd_where)

    wt = sub.add_parser("worktrees", help="scan the worktrees of one or more repos (read-only)")
    wt.add_argument("--repo", action="append", required=True, help="a repo's main checkout; repeatable")
    wt.add_argument("--integration-branch", action="append", default=[],
                    help="branch whose origin/ copy counts as upstream; repeatable (default: the engine's own list)")
    wt.add_argument("--out", help="folder for the engine config, cache and output (default: a new temp folder)")
    wt.add_argument("--summaries", action="store_true",
                    help="let the engine write a one-sentence work summary per worktree (uses model tokens)")
    wt.set_defaults(func=cmd_worktrees)

    tm = sub.add_parser("tmux", help="audit tmux sessions (read-only; prints kill commands, runs none)")
    tm.add_argument("--infra", action="append", default=[], help="NAME=WHY: a session that always stays")
    tm.add_argument("--lane-state-dir", help="agent-lanes state folder, if that plugin is installed")
    tm.add_argument("--lane-sh", help="agent-lanes lane script, if that plugin is installed")
    tm.add_argument("--checkpoint-dir", help="folder of session checkpoints named <session>.md")
    tm.add_argument("--sample", type=int, default=20, help="seconds between the two CPU samples")
    tm.add_argument("--idle-min", type=int, default=120, help="minutes without log output before a lane is idle")
    tm.add_argument("--out", help="folder for the engine config and output (default: a new temp folder)")
    tm.add_argument("--json", action="store_true")
    tm.set_defaults(func=cmd_tmux)

    rm = sub.add_parser("remove", help="delete named prune rows through the engine, which proves each again")
    rm.add_argument("--out", required=True, help="the --out folder of the worktrees scan")
    rm.add_argument("--id", action="append", required=True, help="a row id (the worktree path); repeatable")
    rm.add_argument("--state", help="folder for the engine's recovery log and backups")
    rm.set_defaults(func=cmd_remove)

    fr = sub.add_parser("find-repos", help="list repos with two or more worktrees under the given roots")
    fr.add_argument("--root", action="append", required=True)
    fr.set_defaults(func=cmd_find_repos)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except EngineMissing as err:
        print(str(err), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
