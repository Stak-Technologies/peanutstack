"""Contract stub of the public cleanup-dashboard `cleanup_scan` CLI, for repo-hygiene's wrapper tests.

The item shapes follow the engine's `scan` output for a repo with one merged and one unmerged worktree;
every value is invented. Every call is appended to `<out>/stub-calls.jsonl` with the config
it was given, so a test can see exactly what the wrapper asked for.
"""
import argparse
import json
import os
import sys
from pathlib import Path


def worktree_items(config):
    items = []
    for repo_cfg in config.get("repos", []):
        repo = repo_cfg if isinstance(repo_cfg, str) else repo_cfg["path"]
        trunk = "origin/" + (config.get("integration_branches") or ["main"])[0]
        for name, branch, verdict, proof_verdict, evidence in (
            ("app-done", "feature/done", "prune", "prune", "Tip is an ancestor of %s; clean; no unique ignored files." % trunk),
            ("app-wip", "feature/wip", "keep", "flag", "Not on trunk: 1 commits ahead of trunk; local-only, never pushed."),
            ("app-squashed", "feature/squashed", "prune", "flag", "Every commit has an identical patch already on %s." % trunk),
        ):
            path = str(Path(repo).parent / name)
            unproven = [] if proof_verdict == "prune" else [
                {"check": "A", "sha": "d" * 40, "subject": "Start b", "files": ["b.txt"], "reason": "commit not on %s" % trunk}]
            items.append({
                "id": path, "category": "worktrees", "repo": repo, "name": name, "path": path, "branch": branch,
                "head": "f" * 40, "size_kb": 2048, "mtime": 1700000000.0, "verdict": verdict, "evidence": evidence,
                "facts": {"last_commit": "Add " + name, "ancestor_of_trunk": verdict == "prune", "dirty": [],
                          "unique_ignored": [], "depended_on_by": [], "merged_pr": None, "open_pr": None,
                          "trunk": trunk, "missing": False, "work_summary": None,
                          "proof": {"verdict": proof_verdict, "proofs": [], "unproven": unproven,
                                    "unproven_count": len(unproven)}},
            })
    return {"repos": [{"repo": (r if isinstance(r, str) else r["path"]), "trunk": "origin/main", "gh_error": None}
                      for r in config.get("repos", [])], "items": items}


def tmux_items(config):
    infra = config.get("tmux", {}).get("infra", {})
    rows = [("ghost-mon", "orphan", "mon of a lane that no longer exists", ["ghost-mon"]),
            ("lane1", "prune", "PAUSED abc1234, checkpoint 300m old, idle", ["lane1-dog", "lane1-mon", "lane1"]),
            ("lane2", "flag", "idle, no checkpoint/PAUSED evidence: confirm with its owner", []),
            ("devsrv", "keep", infra.get("devsrv", "working (cpu +3.0s/2s)"), [])]
    return {"items": [{"id": n, "category": "tmux", "name": n, "size_kb": 512 * 1024, "verdict": v, "evidence": why,
                       "facts": {"cwd": "~/code/app", "rss_mb": 512, "cpu_delta": 0.0, "log_age": None,
                                 "attached": 0, "kill_order": order}} for n, v, why, order in rows]}


def main():
    ap = argparse.ArgumentParser(prog="cleanup_scan")
    ap.add_argument("action")
    ap.add_argument("--category")
    ap.add_argument("--config")
    ap.add_argument("--out")
    ap.add_argument("--root", action="append", default=[])
    ap.add_argument("--items")
    ap.add_argument("--state")
    ap.add_argument("--session-cwd")
    a = ap.parse_args()
    config = json.loads(Path(a.config).read_text()) if a.config else {}
    log_dir = Path(a.out or os.environ["STUB_LOG_DIR"])
    log_dir.mkdir(parents=True, exist_ok=True)
    items_in = json.loads(sys.stdin.read()) if a.items == "-" else None
    with open(log_dir / "stub-calls.jsonl", "a") as log:
        log.write(json.dumps({"argv": sys.argv[1:], "config": config, "items": items_in}) + "\n")
    if a.action == "remove":
        print(json.dumps({"results": [{"id": i["id"], "category": i["category"], "status": "REMOVED", "reason": ""}
                                      for i in items_in]}))
        return 0
    if a.action == "find-repos":
        print(json.dumps([{"path": r, "worktrees": 2} for r in a.root]))
        return 0
    if os.environ.get("STUB_FAIL"):
        (log_dir / (a.category + ".done")).write_text(json.dumps({"exit": 1, "tail": "stub failure"}))
        print(json.dumps({"exit": 1, "tail": "stub failure"}))
        return 1
    body = worktree_items(config) if a.category == "worktrees" else tmux_items(config)
    version = int(os.environ.get("STUB_VERSION", "1"))
    (log_dir / (a.category + ".json")).write_text(json.dumps({"version": version, "category": a.category, **body}))
    done = {"exit": 0, "tail": "%d items" % len(body["items"])}
    (log_dir / (a.category + ".done")).write_text(json.dumps(done))
    print(json.dumps(done))
    return 0


sys.exit(main())
