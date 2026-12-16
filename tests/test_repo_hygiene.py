"""Tests for the repo-hygiene plugin's scripts.

hygiene.py and render_audit.py run against a contract stub of the public cleanup_scan CLI
(tests/fixtures/stub_engine), so the suite needs no checkout of the engine. The worktree-links
scripts run on throwaway git repos in temp dirs.

Run from the repo root: python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugins" / "repo-hygiene"
HYGIENE = PLUGIN / "scripts" / "hygiene.py"
RENDER = PLUGIN / "scripts" / "render_audit.py"
LINKER = PLUGIN / "scripts" / "link_worktree_ignored.sh"
NEW_WORKTREE = PLUGIN / "scripts" / "new_worktree.sh"
STUB_ENGINE = Path(__file__).resolve().parent / "fixtures" / "stub_engine"
PUBLIC_ADDRESS = "github.com/Stak-Technologies/cleanup-dashboard"

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def tempdir(testcase):
    path = Path(tempfile.mkdtemp(prefix="repo-hygiene-test-")).resolve()
    testcase.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ("CLEANUP_SCAN_PATH", "PYTHONPATH")}
    env.update(GIT_ENV)
    env.update(extra)
    return env


def run(argv, env=None, cwd=None, stdin=None):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True, env=env or base_env(), cwd=cwd,
                          input=stdin)


def hygiene(*args, env=None, cwd=None):
    return run([sys.executable, HYGIENE, *args], env=env or base_env(CLEANUP_SCAN_PATH=str(STUB_ENGINE)), cwd=cwd)


def stub_calls(out):
    return [json.loads(line) for line in (Path(out) / "stub-calls.jsonl").read_text().splitlines()]


def git(cwd, *args):
    done = run(["git", "-C", cwd, *args])
    if done.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


class EngineResolution(unittest.TestCase):
    def test_env_var_pointing_at_the_package_parent_is_used(self):
        done = hygiene("where")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["engine"], str(STUB_ENGINE))

    def test_env_var_pointing_at_a_clone_root_finds_its_scanners_dir(self):
        clone = tempdir(self)
        shutil.copytree(STUB_ENGINE, clone / "scanners")
        done = hygiene("where", env=base_env(CLEANUP_SCAN_PATH=str(clone)))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["engine"], str(clone / "scanners"))

    def test_env_var_pointing_at_nothing_fails_naming_the_path_and_where_to_get_it(self):
        missing = tempdir(self) / "nope"
        done = hygiene("where", env=base_env(CLEANUP_SCAN_PATH=str(missing)))
        self.assertEqual(done.returncode, 2)
        self.assertIn(str(missing), done.stderr)
        self.assertIn(PUBLIC_ADDRESS, done.stderr)

    def test_importable_package_on_pythonpath_is_used(self):
        done = hygiene("where", env=base_env(PYTHONPATH=str(STUB_ENGINE)))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["engine"], str(STUB_ENGINE))

    def test_engine_under_home_is_not_found_without_the_setting(self):
        for parent in ((), ("src",), ("code",), ("Projects",), ("Documents",)):
            with self.subTest(parent=parent):
                home = tempdir(self)
                shutil.copytree(STUB_ENGINE, home.joinpath(*parent) / "cleanup-dashboard" / "scanners")
                done = hygiene("where", env=base_env(HOME=str(home)))
                self.assertEqual(done.returncode, 2, done.stdout)
                self.assertIn("CLEANUP_SCAN_PATH", done.stderr)
                self.assertIn(PUBLIC_ADDRESS, done.stderr)

    def test_scan_commands_fail_the_same_way_without_an_engine(self):
        for args in (["worktrees", "--repo", "."], ["tmux"]):
            with self.subTest(args=args):
                done = hygiene(*args, env=base_env())
                self.assertEqual(done.returncode, 2)
                self.assertIn(PUBLIC_ADDRESS, done.stderr)


class WorktreeScan(unittest.TestCase):
    def scan(self, *extra, env=None):
        out = tempdir(self) / "out"
        repo = tempdir(self) / "app"
        repo.mkdir()
        done = hygiene("worktrees", "--repo", repo, "--out", out, *extra, env=env)
        return done, out, repo

    def test_config_names_the_repo_and_turns_engine_summaries_off(self):
        done, out, repo = self.scan("--integration-branch", "develop", "--integration-branch", "main")
        self.assertEqual(done.returncode, 0, done.stderr)
        call = stub_calls(out)[0]
        self.assertEqual(call["argv"][:3], ["scan", "--category", "worktrees"])
        self.assertEqual(call["config"]["repos"], [str(repo)])
        self.assertEqual(call["config"]["integration_branches"], ["develop", "main"])
        self.assertEqual(call["config"]["summary_command"], ["false"])
        self.assertEqual(json.loads((out / "config.json").read_text()), call["config"])

    def test_summaries_flag_keeps_the_engine_default(self):
        done, out, _ = self.scan("--summaries")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("summary_command", stub_calls(out)[0]["config"])

    def test_prune_needs_the_strict_proof_too(self):
        done, out, _ = self.scan()
        self.assertEqual(done.returncode, 0, done.stderr)
        audit = {i["name"]: i for i in json.loads((out / "audit.json").read_text())["items"]}
        self.assertEqual(audit["app-done"]["audit_verdict"], "prune")
        self.assertEqual(audit["app-squashed"]["audit_verdict"], "flag")
        self.assertIn("commit not on origin/main", audit["app-squashed"]["audit_evidence"])
        self.assertEqual(audit["app-wip"]["audit_verdict"], "keep")
        summary = json.loads(done.stdout)
        self.assertEqual(summary["counts"], {"prune": 1, "flag": 1, "keep": 1})
        self.assertEqual(summary["audit"], str(out / "audit.json"))

    def test_engine_failure_is_reported_not_swallowed(self):
        done, _, _ = self.scan(env=base_env(CLEANUP_SCAN_PATH=str(STUB_ENGINE), STUB_FAIL="1"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("stub failure", done.stderr)

    def test_unknown_engine_output_version_is_refused(self):
        done, out, _ = self.scan(env=base_env(CLEANUP_SCAN_PATH=str(STUB_ENGINE), STUB_VERSION="2"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("version", done.stderr)
        self.assertFalse((out / "audit.json").exists())

    def test_repo_is_required(self):
        done = hygiene("worktrees", "--out", tempdir(self))
        self.assertNotEqual(done.returncode, 0)


class TmuxScan(unittest.TestCase):
    def test_lane_inputs_are_passed_only_when_given(self):
        out = tempdir(self)
        done = hygiene("tmux", "--out", out, "--sample", "2")
        self.assertEqual(done.returncode, 0, done.stderr)
        tmux = stub_calls(out)[0]["config"]["tmux"]
        self.assertEqual(tmux, {"infra": {}, "sample_secs": 2, "idle_min": 120})

        out2 = tempdir(self)
        state, ckpt = tempdir(self), tempdir(self)
        lane_sh = state / "lane.sh"
        lane_sh.write_text("#!/bin/sh\n")
        done = hygiene("tmux", "--out", out2, "--infra", "devsrv=shared dev server", "--lane-state-dir", state,
                       "--lane-sh", lane_sh, "--checkpoint-dir", ckpt)
        self.assertEqual(done.returncode, 0, done.stderr)
        tmux = stub_calls(out2)[0]["config"]["tmux"]
        self.assertEqual(tmux["infra"], {"devsrv": "shared dev server"})
        self.assertEqual((tmux["lane_state_dir"], tmux["lane_sh"], tmux["checkpoint_dir"]),
                         (str(state), str(lane_sh), str(ckpt)))

    def test_report_prints_kill_commands_in_order_and_runs_none(self):
        out = tempdir(self)
        done = hygiene("tmux", "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        kills = [line for line in done.stdout.splitlines() if line.startswith("tmux kill-session")]
        self.assertEqual(kills, ['tmux kill-session -t "=ghost-mon"', 'tmux kill-session -t "=lane1-dog"',
                                 'tmux kill-session -t "=lane1-mon"', 'tmux kill-session -t "=lane1"'])
        self.assertIn("NOT run", done.stdout)
        self.assertNotIn("lane2", "\n".join(kills))
        self.assertEqual([c["argv"][0] for c in stub_calls(out)], ["scan"])

    def test_json_output(self):
        done = hygiene("tmux", "--out", tempdir(self), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([r["name"] for r in json.loads(done.stdout)], ["ghost-mon", "lane1", "lane2", "devsrv"])

    def test_bad_infra_spec_is_refused(self):
        done = hygiene("tmux", "--out", tempdir(self), "--infra", "no-equals-sign")
        self.assertNotEqual(done.returncode, 0)


class Remove(unittest.TestCase):
    def scanned(self):
        out = tempdir(self) / "out"
        repo = tempdir(self) / "app"
        repo.mkdir()
        done = hygiene("worktrees", "--repo", repo, "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        items = {i["name"]: i for i in json.loads((out / "audit.json").read_text())["items"]}
        return out, items

    def test_passes_only_the_named_prune_rows_to_the_engine_remove(self):
        out, items = self.scanned()
        cwd = tempdir(self)
        done = hygiene("remove", "--out", out, "--id", items["app-done"]["id"], cwd=cwd)
        self.assertEqual(done.returncode, 0, done.stderr)
        call = stub_calls(out)[-1]
        self.assertEqual(call["argv"][0], "remove")
        self.assertEqual(call["argv"][call["argv"].index("--config") + 1], str(out / "config.json"))
        self.assertEqual(call["argv"][call["argv"].index("--session-cwd") + 1], str(cwd))
        self.assertEqual([i["id"] for i in call["items"]], [items["app-done"]["id"]])
        self.assertIn("REMOVED", done.stdout)

    def test_refuses_a_row_that_is_not_prune(self):
        out, items = self.scanned()
        before = len(stub_calls(out))
        done = hygiene("remove", "--out", out, "--id", items["app-squashed"]["id"])
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("not prune", done.stderr)
        self.assertEqual(len(stub_calls(out)), before)

    def test_refuses_an_unknown_id(self):
        out, _ = self.scanned()
        before = len(stub_calls(out))
        done = hygiene("remove", "--out", out, "--id", "/no/such/worktree")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(len(stub_calls(out)), before)


class RenderAudit(unittest.TestCase):
    def audit(self):
        out = tempdir(self) / "out"
        repo = tempdir(self) / "app"
        repo.mkdir()
        self.assertEqual(hygiene("worktrees", "--repo", repo, "--out", out).returncode, 0)
        return out / "audit.json"

    def render(self, audit, *extra):
        html = audit.parent / "audit.html"
        done = run([sys.executable, RENDER, audit, html, "--date", "2026-01-02", *extra])
        return done, html

    def test_rows_counts_and_removal_commands(self):
        done, html = self.render(self.audit())
        self.assertEqual(done.returncode, 0, done.stderr)
        text = html.read_text()
        for placeholder in ("REPO_A", "N_PRUNE", "N_FLAG", "N_KEEP", "N_GB", "EXAMPLE ROW", "DATE", "TRUNK"):
            self.assertNotIn(placeholder, text)
        self.assertIn("2026-01-02", text)
        self.assertEqual(text.count("data-cmd="), 1)
        self.assertIn("git worktree remove", text)
        self.assertIn("git branch -d feature/done", text)
        self.assertNotIn("branch -D", text)
        self.assertNotIn("--force", text)
        for rid in ("app/done", "app/wip", "app/squashed"):
            self.assertEqual(text.count('data-id="%s"' % rid), 2, rid)
        self.assertEqual(json.loads(done.stdout)["counts"], {"prune": 1, "flag": 1, "keep": 1})

    def test_override_sets_work_text_and_can_demote_but_never_promote(self):
        audit = self.audit()
        overrides = audit.parent / "overrides.json"
        overrides.write_text(json.dumps({"app-done": {"verdict": "flag", "work": "Built the A feature."}}))
        done, html = self.render(audit, "--overrides", overrides)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Built the A feature.", html.read_text())
        self.assertEqual(json.loads(done.stdout)["counts"], {"prune": 0, "flag": 2, "keep": 1})

        overrides.write_text(json.dumps({"app-squashed": {"verdict": "prune"}}))
        done, _ = self.render(audit, "--overrides", overrides)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("cannot promote", done.stderr)

    def test_small_sizes_are_shown_in_kb_not_rounded_to_zero(self):
        audit = self.audit()
        data = json.loads(audit.read_text())
        for item in data["items"]:
            item["size_kb"] = 12
        audit.write_text(json.dumps(data))
        done, html = self.render(audit)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["reclaimable"], "12 KB")
        self.assertIn("kb < 1024", html.read_text())

    def test_text_is_escaped(self):
        audit = self.audit()
        data = json.loads(audit.read_text())
        data["items"][0]["facts"]["last_commit"] = "<script>alert(1)</script>"
        audit.write_text(json.dumps(data))
        done, html = self.render(audit)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("<script>alert(1)</script>", html.read_text())


class WorktreeLinks(unittest.TestCase):
    def setUp(self):
        root = tempdir(self)
        self.canon = root / "app"
        self.canon.mkdir()
        git(self.canon, "init", "-q", "-b", "main")
        (self.canon / ".gitignore").write_text(".env\ndocs/handoff/\n.claude/settings.local.json\n.worktree-links\n")
        (self.canon / "README.md").write_text("hi\n")
        git(self.canon, "add", ".")
        git(self.canon, "commit", "-qm", "init")
        (self.canon / ".worktree-links").write_text(
            "# shared ignored data\n.env envfile\ndocs/handoff dir\n.claude/settings.local.json jsonperms\n")
        (self.canon / ".env").write_text("A=1\n")
        (self.canon / "docs" / "handoff").mkdir(parents=True)
        (self.canon / "docs" / "handoff" / "shared.md").write_text("canonical\n")
        (self.canon / ".claude").mkdir()
        (self.canon / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}))
        self.wt = root / "app-feature"
        git(self.canon, "worktree", "add", "-q", "-b", "feature", str(self.wt))
        (self.wt / ".env").write_text("A=9\nB=2\n")
        (self.wt / "docs" / "handoff").mkdir(parents=True)
        (self.wt / "docs" / "handoff" / "shared.md").write_text("worktree edit\n")
        (self.wt / "docs" / "handoff" / "only-here.md").write_text("unique\n")
        (self.wt / ".claude").mkdir()
        (self.wt / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": ["Bash(pwd)"]}}))
        self.backups = root / "backups"

    def link(self, *extra):
        return run(["bash", LINKER, self.wt, "--backup-dir", self.backups, *extra])

    def test_real_data_is_merged_into_canonical_backed_up_and_replaced_by_links(self):
        done = self.link()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for rel in (".env", "docs/handoff", ".claude/settings.local.json"):
            self.assertTrue((self.wt / rel).is_symlink(), rel)
            self.assertEqual(os.path.realpath(self.wt / rel), os.path.realpath(self.canon / rel))
        self.assertEqual((self.canon / ".env").read_text(), "A=1\nB=2\n")
        self.assertEqual((self.canon / "docs/handoff/shared.md").read_text(), "canonical\n")
        self.assertEqual((self.canon / "docs/handoff/only-here.md").read_text(), "unique\n")
        allow = json.loads((self.canon / ".claude/settings.local.json").read_text())["permissions"]["allow"]
        self.assertEqual(allow, ["Bash(ls)", "Bash(pwd)"])
        backed_up = {p.relative_to(self.backups).as_posix() for p in self.backups.rglob("*") if p.is_file()}
        self.assertIn("app-feature/.env", {"/".join(b.split("/")[-2:]) for b in backed_up})
        self.assertTrue(any(b.endswith("app-feature/docs/handoff/shared.md") for b in backed_up), backed_up)
        self.assertTrue(any(b.endswith("worktree edit\n") for b in
                            [(self.backups / b).read_text() for b in backed_up if b.endswith("shared.md")]))

    def test_second_run_is_a_no_op(self):
        self.assertEqual(self.link().returncode, 0)
        done = self.link()
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.count("already linked"), 3, done.stdout)

    def test_dry_run_changes_nothing(self):
        done = self.link("--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.wt / ".env").is_symlink())
        self.assertEqual((self.canon / ".env").read_text(), "A=1\n")
        self.assertEqual((self.wt / ".env").read_text(), "A=9\nB=2\n")
        self.assertFalse((self.canon / "docs/handoff/only-here.md").exists())
        self.assertFalse(self.backups.exists())

    def test_missing_manifest_is_an_error(self):
        (self.canon / ".worktree-links").unlink()
        done = self.link()
        self.assertEqual(done.returncode, 2)
        self.assertIn(".worktree-links", done.stderr)

    def test_canonical_checkout_itself_is_a_no_op(self):
        done = run(["bash", LINKER, self.canon, "--backup-dir", self.backups])
        self.assertEqual(done.returncode, 0)
        self.assertIn("noop", done.stdout)
        self.assertFalse((self.canon / ".env").is_symlink())

    def test_new_worktree_creates_the_branch_and_links(self):
        target = self.canon.parent / "app-new"
        done = run(["bash", NEW_WORKTREE, self.canon, target, "topic/new", "main"])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(git(target, "rev-parse", "--abbrev-ref", "HEAD"), "topic/new")
        self.assertTrue((target / ".env").is_symlink())
        self.assertEqual(os.path.realpath(target / ".env"), os.path.realpath(self.canon / ".env"))

    def test_new_worktree_refuses_an_existing_target(self):
        done = run(["bash", NEW_WORKTREE, self.canon, self.wt, "other"])
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
