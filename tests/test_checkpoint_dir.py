"""session-continuity checkpoint_dir.py: directory, name resolution and the inventory fields."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "session-continuity" / "scripts" / "checkpoint_dir.py"


class CheckpointDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.env = {k: v for k, v in os.environ.items() if k != "TMUX"}
        self.env["SESSION_CONTINUITY_DIR"] = str(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def resolve(self, *args, cwd=None, env=None):
        r = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True,
                           cwd=str(cwd or self.root), env=env or self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_env_dir_and_argument_name(self):
        info = self.resolve("--name", "my work/../x", "--ensure")
        self.assertEqual(info["dir"], str(self.state))
        self.assertEqual(info["name"], "my-work-..-x")
        self.assertEqual(info["name_source"], "argument")
        self.assertEqual(Path(info["file"]).parent, self.state)
        self.assertTrue(self.state.is_dir())
        self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o700)

    def test_default_dir_is_under_home(self):
        env = {k: v for k, v in self.env.items() if k != "SESSION_CONTINUITY_DIR"}
        env["HOME"] = str(self.root / "home")
        info = self.resolve(env=env)
        self.assertEqual(info["dir"], str(self.root / "home" / ".claude" / "checkpoints"))

    def test_git_repo_name_then_directory_name(self):
        repo = self.root / "proj-a"
        sub = repo / "src"
        sub.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self.assertEqual(self.resolve(cwd=sub)["name"], "proj-a")
        plain = self.root / "plain"
        plain.mkdir()
        info = self.resolve(cwd=plain)
        self.assertEqual((info["name"], info["name_source"]), ("plain", "directory name"))

    def test_inventory_fields(self):
        info = self.resolve("--name", "alpha")
        self.assertEqual((info["file_exists"], info["checkpoints"], info["latest_auto"], info["latest_paused"]),
                         (False, [], None, None))
        (self.state / "auto" / "alpha").mkdir(parents=True)
        (self.state / "alpha.md").write_text("x")
        (self.state / "beta.md").write_text("y")
        os.utime(self.state / "alpha.md", (1_600_000_000, 1_600_000_000))
        crumb = self.state / "auto" / "alpha" / "SessionEnd-1.md"
        crumb.write_text("z")
        paused = self.state / "paused" / "alpha-1"
        paused.mkdir(parents=True)
        (paused / "manifest.json").write_text("{}")
        (self.state / "paused" / "latest").symlink_to(paused)
        info = self.resolve("--name", "alpha")
        self.assertTrue(info["file_exists"])
        self.assertEqual(info["checkpoints"], ["beta", "alpha"])
        self.assertEqual(info["latest_auto"], str(crumb))
        self.assertEqual(Path(info["latest_paused"]), paused.resolve())


if __name__ == "__main__":
    unittest.main()
