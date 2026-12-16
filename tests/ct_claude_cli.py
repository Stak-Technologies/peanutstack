"""Contract tests against the installed `claude` CLI. Not collected by `unittest discover`: they need the
real CLI, start it, and leave the side effects any CLI start leaves (a session registry entry while it
runs, a project folder for the directory). No input is ever typed, so no model turn runs.

Flags    every flag lane.sh passes to claude exists in `claude --help`, with the values lane.sh uses.
Screens  start screens captured fresh from the installed CLI classify as lane.sh expects, and the README
         names the CLI version this was last verified on.

    cd tests && CLI_TRUSTED_DIR=<a folder the CLI already trusts> python3 -B -m unittest ct_claude_cli
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from agent_lanes_support import LANE_SH, PLUGIN

CLAUDE = shutil.which("claude")


def lane_flags():
    """The flags lane.sh puts on the claude command line, read from lane.sh itself."""
    text = Path(LANE_SH).read_text()
    return sorted(set(re.findall(r"claude_args(?:=\(|\+=\()(--[a-zA-Z-]+)", text)))


class FlagContract(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(CLAUDE, "the claude CLI is not on PATH")
        self.help = subprocess.run([CLAUDE, "--help"], capture_output=True, text=True, timeout=60).stdout

    def test_every_flag_lane_sh_passes_exists(self):
        flags = lane_flags()
        self.assertTrue({"--permission-mode", "--model", "--effort", "--resume", "--session-id", "--allowedTools"} <= set(flags), flags)
        for flag in flags:
            with self.subTest(flag=flag):
                self.assertRegex(self.help, r"(?m)^\s+(?:-\w, )?%s\b" % re.escape(flag))

    def test_flag_values_lane_sh_uses_are_accepted(self):
        mode_help = self.help[self.help.index("--permission-mode"):][:400]
        for mode in ("auto", "acceptEdits", "plan", "manual"):
            self.assertIn(mode, mode_help)
        effort_help = self.help[self.help.index("--effort"):][:300]
        for level in ("low", "medium", "high", "xhigh", "max"):
            self.assertIn(level, effort_help)

    def test_token_file_descriptor_variable_is_known_to_the_cli(self):
        # lane.sh hands --account tokens over on fd 3 through this variable. Its name is not in --help, so
        # check the installed CLI's own bundle mentions it.
        real = os.path.realpath(CLAUDE)
        found = subprocess.run(["grep", "-c", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR", real], capture_output=True, text=True)
        self.assertGreater(int(found.stdout.strip() or 0), 0, "variable not found in %s" % real)


class ScreenContract(unittest.TestCase):
    CASES = [("trust", None, "TRUST-GATE"), ("auto", "auto", "AUTO"), ("edits", "acceptEdits", "ACCEPT-EDITS"),
             ("plan", "plan", "PLAN"), ("manual", "manual", "MANUAL")]

    def setUp(self):
        self.assertIsNotNone(CLAUDE, "the claude CLI is not on PATH")
        self.trusted = os.environ.get("CLI_TRUSTED_DIR")
        self.assertTrue(self.trusted and os.path.isdir(self.trusted),
                        "set CLI_TRUSTED_DIR to a folder the CLI already trusts (run claude there once)")
        self.root = tempfile.mkdtemp(prefix="ct-", dir="/tmp")
        self.untrusted = os.path.join(self.root, "untrusted")
        os.mkdir(self.untrusted)
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env["TMUX_TMPDIR"] = self.root
        self.names = []

    def tmux(self, *args):
        return subprocess.run(["tmux", *args], capture_output=True, text=True, env=self.env)

    def tearDown(self):
        for name in self.names:
            self.tmux("kill-session", "-t", "=" + name)
        self.tmux("kill-server")
        time.sleep(1)
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
        left = [ln for ln in out.splitlines() if self.root in ln and "ps -axo" not in ln]
        shutil.rmtree(self.root, ignore_errors=True)
        self.assertEqual(left, [])

    def classify(self, name):
        pane = self.tmux("capture-pane", "-p", "-t", "=%s:" % name).stdout
        return subprocess.run([LANE_SH, "classify"], input=pane, capture_output=True, text=True).stdout.strip(), pane

    def test_start_screens_classify_as_expected(self):
        for name, mode, _ in self.CASES:
            cwd = self.untrusted if mode is None else self.trusted
            argv = [CLAUDE] + (["--permission-mode", mode] if mode else [])
            self.assertEqual(self.tmux("new-session", "-d", "-s", "ct-" + name, "-x", "220", "-y", "60", "-c", cwd,
                                       *argv).returncode, 0)
            self.names.append("ct-" + name)
        deadline = time.time() + 60
        got = {}
        while time.time() < deadline and len(got) < len(self.CASES):
            for name, _, expected in self.CASES:
                state, pane = self.classify("ct-" + name)
                if state == expected:
                    got[name] = state
            time.sleep(2)
        for name, _, expected in self.CASES:
            with self.subTest(screen=name):
                self.assertEqual(got.get(name), expected, self.classify("ct-" + name)[1][-1500:])

    def test_readme_names_the_installed_version(self):
        version = subprocess.run([CLAUDE, "--version"], capture_output=True, text=True).stdout.split()[0]
        readme = (Path(PLUGIN) / "README.md").read_text()
        self.assertTrue("Tested with Claude Code CLI **%s**" % version in readme,
                        "re-run these contract tests on CLI %s, then update the README" % version)


if __name__ == "__main__":
    unittest.main()
