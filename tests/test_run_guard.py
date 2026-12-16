"""Test-run-guard (plugins/batch-fix/scripts/test-run-guard/run.zsh) must not report a green it did not earn.

The guard is sourced into a real shell and runs real pytest on fixture files in a temp dir. Each
case runs under every shell in SHELLS that is installed (the guard is written for zsh and bash).
pytest must be importable by one of: $TEST_RUN_GUARD_PYTHON, this interpreter, python3 or python on PATH.

run_jest is driven through a stub `npx` on PATH because jest needs a Node project and a network
install; the stub only answers the two command shapes the guard sends.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parent.parent / "plugins" / "batch-fix" / "scripts" / "test-run-guard" / "run.zsh"
SHELLS = [s for s in ("zsh", "bash") if shutil.which(s)]

PASSING = "def test_one():\n    assert True\n\ndef test_two():\n    assert True\n"
FAILING = "def test_ok():\n    assert True\n\ndef test_bad():\n    assert False\n"
SINGLE = "def test_only():\n    assert True\n"
NO_TESTS = "VALUE = 1\n"
BROKEN_IMPORT = "import module_that_does_not_exist\n\ndef test_x():\n    assert True\n"

STUB_NPX = textwrap.dedent("""\
    #!/bin/sh
    # Stub npx for run_jest tests. STUB_LIST: how many paths --listTests prints; STUB_FAIL=1: jest fails.
    [ "$1" = jest ] || exit 9
    shift
    if [ "$1" = --listTests ]; then
      shift
      n=0
      for f in "$@"; do
        [ "$n" -lt "${STUB_LIST:-$#}" ] && echo "$PWD/$f"
        n=$((n + 1))
      done
      exit 0
    fi
    if [ "${STUB_FAIL:-0}" = 1 ]; then
      echo "Test Suites: 1 failed, 1 total"; echo "Tests:       1 failed, 1 total"; exit 1
    fi
    echo "Test Suites: $# passed, $# total"; echo "Tests:       $# passed, $# total"; exit 0
""")


def python_with_pytest():
    candidates = [os.environ.get("TEST_RUN_GUARD_PYTHON"), sys.executable, shutil.which("python3"), shutil.which("python")]
    for candidate in filter(None, candidates):
        probe = subprocess.run([candidate, "-c", "import pytest"], capture_output=True)
        if probe.returncode == 0:
            return candidate
    return None


PYTHON = python_with_pytest()


class GuardTestCase(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SHELLS, "test_run_guard needs zsh or bash on PATH")
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name, content):
        path = self.dir / name
        path.write_text(content)
        return name

    def guard(self, shell, function, *args, env=None):
        full_env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
        full_env.update(env or {})
        script = 'source "$GUARD_FILE"; %s "$@"' % function
        full_env["GUARD_FILE"] = str(GUARD)
        return subprocess.run([shell, "-c", script, "guard-test", *args], cwd=self.dir,
                              capture_output=True, text=True, env=full_env, timeout=180)


class PytestGuard(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.assertIsNotNone(PYTHON, "test_run_guard needs pytest; set TEST_RUN_GUARD_PYTHON to an interpreter that has it")

    def run_guard(self, shell, *args):
        return self.guard(shell, "run", *args, env={"TEST_RUN_GUARD_PYTHON": PYTHON})

    def test_real_pass_exits_zero_with_collected_before_passed(self):
        name = self.write("test_pass.py", PASSING)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", name)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, r"^adjacent \| files=1 \| collected=2 \| 2 passed")

    def test_real_fail_exits_non_zero(self):
        name = self.write("test_fail.py", FAILING)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", name)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertRegex(result.stdout, r"collected=2 \| 1 failed, 1 passed")

    def test_zero_tests_collected_exits_non_zero(self):
        name = self.write("test_empty.py", NO_TESTS)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", name)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("ZERO COLLECTED", result.stdout)
                self.assertNotIn("passed", result.stdout)

    def test_missing_path_exits_non_zero_before_running_anything(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", "tests/typo_dir")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("MISSING tests/typo_dir", result.stdout)

    def test_space_joined_paths_are_one_missing_path(self):
        first = self.write("test_a.py", PASSING)
        second = self.write("test_b.py", PASSING)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", "%s %s" % (first, second))
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("MISSING", result.stdout)

    def test_separate_paths_are_counted(self):
        first = self.write("test_a.py", PASSING)
        second = self.write("test_b.py", SINGLE)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", first, second)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, r"files=2 \| collected=3 \| 3 passed")

    def test_single_test_is_counted_not_reported_as_zero(self):
        name = self.write("test_single.py", SINGLE)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", name)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, r"collected=1 \| 1 passed")

    def test_collection_error_exits_non_zero(self):
        good = self.write("test_good.py", PASSING)
        broken = self.write("test_broken.py", BROKEN_IMPORT)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_guard(shell, "adjacent", good, broken)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_missing_interpreter_exits_non_zero(self):
        name = self.write("test_pass.py", PASSING)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.guard(shell, "run", "adjacent", name,
                                    env={"TEST_RUN_GUARD_PYTHON": str(self.dir / "no-such-python")})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("passed", result.stdout)


class JestGuard(GuardTestCase):
    def setUp(self):
        super().setUp()
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        npx = bin_dir / "npx"
        npx.write_text(STUB_NPX)
        npx.chmod(0o755)
        self.path = "%s%s%s" % (bin_dir, os.pathsep, os.environ.get("PATH", ""))
        self.first = self.write("a.test.ts", "")
        self.second = self.write("b.test.ts", "")

    def run_jest(self, shell, *args, **env):
        return self.guard(shell, "run_jest", *args, env=dict(env, PATH=self.path))

    def test_jest_pass_exits_zero_with_matched_count(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_jest(shell, "jest", self.first, self.second)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, r"^jest \| files=2 \| matched=2 \| Test Suites: 2 passed.* Tests: +2 passed")

    def test_jest_fail_exits_non_zero(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_jest(shell, "jest", self.first, STUB_FAIL="1")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("1 failed", result.stdout)

    def test_jest_zero_matched_exits_non_zero(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_jest(shell, "jest", self.first, STUB_LIST="0")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("ZERO MATCHED", result.stdout)

    def test_jest_partial_match_exits_non_zero(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_jest(shell, "jest", self.first, self.second, STUB_LIST="1")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("MATCHED 1 but DECLARED 2", result.stdout)

    def test_jest_missing_path_exits_non_zero(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                result = self.run_jest(shell, "jest", "nope.test.ts")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("MISSING nope.test.ts", result.stdout)


if __name__ == "__main__":
    unittest.main()
