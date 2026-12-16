"""session-continuity auto_checkpoint.py, the PreCompact/SessionEnd hook."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "session-continuity"
HOOK = PLUGIN / "scripts" / "auto_checkpoint.py"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)


class AutoCheckpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.env = {k: v for k, v in os.environ.items() if k != "TMUX"}
        self.env["SESSION_CONTINUITY_DIR"] = str(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def fire(self, cwd, payload=None, label="precompact", env=None):
        stdin = json.dumps(payload) if payload is not None else ""
        return subprocess.run([sys.executable, "-B", str(HOOK), label], input=stdin, capture_output=True,
                              text=True, cwd=str(cwd), env=env or self.env, timeout=60)

    def breadcrumbs(self, name):
        d = self.state / "auto" / name
        return sorted(d.glob("*.md")) if d.is_dir() else []

    def make_repo(self):
        repo = self.root / "demo-repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "feature-x")
        (repo / "a.txt").write_text("one\n")
        git(repo, "add", "a.txt")
        git(repo, "commit", "-q", "-m", "first commit")
        (repo / "b.txt").write_text("two\n")
        git(repo, "add", "b.txt")
        git(repo, "commit", "-q", "-m", "second commit")
        return repo

    def test_dirty_repo_breadcrumb_lists_branch_head_and_dirty_count(self):
        repo = self.make_repo()
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        (repo / "a.txt").write_text("changed\n")
        (repo / "new.txt").write_text("untracked\n")
        payload = {"hook_event_name": "PreCompact", "trigger": "auto", "cwd": str(repo),
                   "session_id": "abc-123", "transcript_path": "/tmp/t.jsonl"}
        r = self.fire(self.root, payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        [crumb] = self.breadcrumbs("demo-repo")
        self.assertTrue(crumb.name.startswith("PreCompact-auto-"))
        text = crumb.read_text()
        self.assertIn("Git branch: feature-x", text)
        self.assertIn("HEAD: %s second commit" % head, text)
        self.assertIn("Dirty files: 2", text)
        self.assertIn("a.txt", text)
        self.assertIn("new.txt", text)
        self.assertIn("first commit", text)
        self.assertIn("Session ID: abc-123", text)
        self.assertIn("Directory: %s" % repo, text)
        self.assertEqual(os.stat(crumb).st_mode & 0o777, 0o600)

    def test_clean_repo_reports_zero_dirty(self):
        repo = self.make_repo()
        r = self.fire(repo, {"hook_event_name": "SessionEnd", "cwd": str(repo)})
        self.assertEqual(r.returncode, 0, r.stderr)
        [crumb] = self.breadcrumbs("demo-repo")
        self.assertIn("Dirty files: 0", crumb.read_text())

    def test_outside_a_repo_exits_zero_with_a_note(self):
        plain = self.root / "plain-dir"
        plain.mkdir()
        r = self.fire(plain, {"hook_event_name": "SessionEnd", "cwd": str(plain)})
        self.assertEqual(r.returncode, 0, r.stderr)
        [crumb] = self.breadcrumbs("plain-dir")
        text = crumb.read_text()
        self.assertIn("not a git repository", text)
        self.assertNotIn("Git branch:", text)

    def test_no_payload_uses_working_dir_and_label(self):
        repo = self.make_repo()
        r = self.fire(repo, None, label="manual")
        self.assertEqual(r.returncode, 0, r.stderr)
        [crumb] = self.breadcrumbs("demo-repo")
        self.assertTrue(crumb.name.startswith("manual-"))

    def test_garbage_payload_does_not_fail_the_hook(self):
        repo = self.make_repo()
        r = subprocess.run([sys.executable, "-B", str(HOOK), "precompact"], input="{not json", capture_output=True,
                           text=True, cwd=str(repo), env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.breadcrumbs("demo-repo")), 1)

    def test_keeps_only_the_newest_twenty_per_name(self):
        repo = self.make_repo()
        d = self.state / "auto" / "demo-repo"
        d.mkdir(parents=True)
        for i in range(22):
            old = d / ("SessionEnd-20200101-0000%02d.md" % i)
            old.write_text("old")
            os.utime(old, (1_600_000_000 + i, 1_600_000_000 + i))
        r = self.fire(repo, {"hook_event_name": "SessionEnd", "cwd": str(repo)})
        self.assertEqual(r.returncode, 0, r.stderr)
        left = self.breadcrumbs("demo-repo")
        self.assertEqual(len(left), 20)
        self.assertFalse((d / "SessionEnd-20200101-000000.md").exists())
        self.assertTrue(any("old" != p.read_text() for p in left), "the new breadcrumb must survive the prune")

    def test_does_not_touch_curated_checkpoints(self):
        repo = self.make_repo()
        self.state.mkdir()
        curated = self.state / "demo-repo.md"
        curated.write_text("curated notes")
        self.fire(repo, {"hook_event_name": "PreCompact", "trigger": "manual", "cwd": str(repo)})
        self.assertEqual(curated.read_text(), "curated notes")

    def test_opt_out_env_writes_nothing(self):
        repo = self.make_repo()
        env = dict(self.env, SESSION_CONTINUITY_AUTO="0")
        r = self.fire(repo, {"hook_event_name": "SessionEnd", "cwd": str(repo)}, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.breadcrumbs("demo-repo"), [])


class HooksConfig(unittest.TestCase):
    def test_hooks_json_runs_the_script_for_precompact_and_session_end(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
        for event in ("PreCompact", "SessionEnd"):
            commands = [h["command"] for group in hooks[event] for h in group["hooks"]]
            self.assertTrue(any("${CLAUDE_PLUGIN_ROOT}/scripts/auto_checkpoint.py" in c for c in commands), event)


if __name__ == "__main__":
    unittest.main()
