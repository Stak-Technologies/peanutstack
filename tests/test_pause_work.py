"""session-continuity pause_work.py / resume_work.py.

The process-list cases feed a fixture `ps` listing through --ps-file, so nothing real is signalled.
The stop-and-relaunch case runs a real throwaway process end to end.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "session-continuity" / "scripts"
PAUSE = SCRIPTS / "pause_work.py"
RESUME = SCRIPTS / "resume_work.py"

FIXTURE_PS = """\
    1     0     1 Mon Jan 12 09:00:00 2026     /sbin/init
91001     1 91001 Mon Jan 12 10:00:00 2026     bash -c npx jest --watchAll=false
91002 91001 91001 Mon Jan 12 10:00:01 2026     node /work/demo/node_modules/.bin/jest --watchAll=false
91003 91002 91001 Mon Jan 12 10:00:02 2026     node /work/demo/node_modules/jest-worker/child.js
91010     1 91010 Mon Jan 12 10:05:00 2026     python3 -m http.server 9999
91020     1 91020 Mon Jan 12 10:06:00 2026     /Applications/Claude.app/Contents/MacOS/Claude --jest
"""

SECRET_PS_ROW = (
    "91030     1 91030 Mon Jan 12 10:07:00 2026     "
    "python3 serve.py --api-token=s3cr3t-value --db postgres://user:dummy-hunter2@localhost/db\n")

MORE_SECRET_NAMES_PS_ROW = (
    "91040     1 91040 Mon Jan 12 10:08:00 2026     "
    "python3 job.py --pass dummy-pw1 --db-pwd=dummy-pw2 MYSQL_PWD=dummy-pw3 --cookie dummy-ck4 "
    "--dsn dummy-dsn5 --passphrase dummy-pp6 --signature=dummy-sg7\n")
LOOKALIKE_NAMES_PS_ROW = (
    "91041     1 91041 Mon Jan 12 10:09:00 2026     "
    "npx jest --passWithNoTests --bypass-cache on --passthrough yes\n")

FAKE_DOCKER = """#!/bin/sh
case "$1" in
  ps) printf 'abc123\\n' ;;
  inspect) printf '%s\\n' '[{"Name": "/demo-db", "Config": {"Image": "postgres:16", "Cmd": ["postgres"], "Entrypoint": null,
    "Env": ["DATABASE_URL=postgres://u:dummy-hunter2@h/db", "PATH=/usr/bin"]}, "Mounts": [],
    "NetworkSettings": {"Ports": {}}, "State": {"StartedAt": "2026-01-12T10:00:00Z"}}]' ;;
esac
"""


def run(script, *args, env=None):
    return subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True, text=True, env=env, timeout=120)


class PauseWorkBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.env = dict(os.environ, SESSION_CONTINUITY_DIR=str(self.state))
        self.ps_file = self.root / "ps.txt"
        self.ps_file.write_text(FIXTURE_PS)

    def tearDown(self):
        self.tmp.cleanup()

    def paused_dirs(self):
        base = self.state / "paused"
        return sorted(p for p in base.iterdir() if p.is_dir() and not p.is_symlink()) if base.is_dir() else []


class FixtureProcessList(PauseWorkBase):
    def test_dry_run_lists_matched_processes_and_roots(self):
        r = run(PAUSE, "--name", "demo", "--match", "jest", "--ps-file", str(self.ps_file), "--dry-run", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3 process(es) (1 root)", r.stdout)
        self.assertIn("pid 91001 ROOT", r.stdout)
        self.assertRegex(r.stdout, r"pid 91003 node")
        self.assertNotIn("91010", r.stdout)
        self.assertNotIn("91020", r.stdout, "the Claude app must never be matched")
        self.assertIn("dry run", r.stdout)
        self.assertEqual(self.paused_dirs(), [])

    def test_record_only_writes_manifest_of_matched_processes(self):
        agents = self.root / "agents.json"
        agents.write_text(json.dumps([{"id": "worker-1", "state": "running", "resume_message": "carry on"}]))
        cron = self.root / "cron.json"
        cron.write_text(json.dumps([{"cron": "*/30 * * * *", "prompt": "check the build", "recurring": True}]))
        r = run(PAUSE, "--name", "demo", "--match", "jest", "--ps-file", str(self.ps_file), "--record-only",
                "--agents-json", str(agents), "--cron-json", str(cron), "--notes", "tests half done", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        manifest = json.loads((pdir / "manifest.json").read_text())
        self.assertEqual(sorted(p["pid"] for p in manifest["processes"]), [91001, 91002, 91003])
        self.assertEqual([p["pid"] for p in manifest["processes"] if p["root"]], [91001])
        self.assertEqual({p["pid"]: p["depth"] for p in manifest["processes"]}, {91001: 0, 91002: 1, 91003: 2})
        self.assertEqual(manifest["agents"][0]["id"], "worker-1")
        self.assertEqual(manifest["cron"][0]["prompt"], "check the build")
        self.assertEqual(manifest["notes"], "tests half done")
        self.assertEqual(manifest["mode"], "stop")
        self.assertEqual(os.stat(pdir / "manifest.json").st_mode & 0o777, 0o600)
        self.assertTrue(os.access(pdir / "resume.sh", os.X_OK))
        self.assertEqual((self.state / "paused" / "latest").resolve(), pdir.resolve())

    def test_fixture_list_without_dry_run_or_record_only_is_refused(self):
        r = run(PAUSE, "--name", "demo", "--match", "jest", "--ps-file", str(self.ps_file), env=self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--ps-file", r.stderr)
        self.assertEqual(self.paused_dirs(), [])

    def test_name_cannot_escape_the_paused_dir(self):
        r = run(PAUSE, "--name", "../../evil", "--match", "jest", "--ps-file", str(self.ps_file), "--record-only", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        self.assertEqual(pdir.parent, self.state / "paused")
        self.assertFalse((self.root / "evil").exists())

    def test_container_env_is_never_recorded(self):
        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        docker = fake_bin / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(0o755)
        r = run(PAUSE, "--name", "demo", "--match", "nothing-matches-this", "--docker-match", "demo-db",
                "--ps-file", str(self.ps_file), "--record-only", env=dict(self.env, PATH=str(fake_bin)))
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        text = (pdir / "manifest.json").read_text()
        [container] = json.loads(text)["containers"]
        self.assertEqual(container["name"], "demo-db")
        self.assertNotIn("env", container)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("hunter2", r.stdout)

    def test_secret_looking_arguments_are_masked_in_output_and_manifest(self):
        self.ps_file.write_text(FIXTURE_PS + SECRET_PS_ROW)
        dry = run(PAUSE, "--name", "demo", "--match", r"serve\.py", "--ps-file", str(self.ps_file), "--dry-run",
                  env=self.env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("pid 91030 ROOT", dry.stdout)
        self.assertIn("relaunch by hand", dry.stdout)
        r = run(PAUSE, "--name", "demo", "--match", r"serve\.py", "--ps-file", str(self.ps_file), "--record-only",
                env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        text = (pdir / "manifest.json").read_text()
        for secret in ("s3cr3t-value", "hunter2"):
            self.assertNotIn(secret, dry.stdout)
            self.assertNotIn(secret, r.stdout)
            self.assertNotIn(secret, text)
        [proc] = json.loads(text)["processes"]
        self.assertIs(proc["redacted"], True)
        self.assertIsNone(proc["argv"])

    def test_password_cookie_and_dsn_names_are_masked(self):
        self.ps_file.write_text(FIXTURE_PS + MORE_SECRET_NAMES_PS_ROW)
        r = run(PAUSE, "--name", "demo", "--match", r"job\.py", "--ps-file", str(self.ps_file), "--record-only",
                env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        text = (pdir / "manifest.json").read_text()
        for secret in ("dummy-pw1", "dummy-pw2", "dummy-pw3", "dummy-ck4", "dummy-dsn5", "dummy-pp6", "dummy-sg7"):
            self.assertNotIn(secret, r.stdout)
            self.assertNotIn(secret, text)
        [proc] = json.loads(text)["processes"]
        self.assertIs(proc["redacted"], True)
        self.assertIsNone(proc["argv"])

    def test_lookalike_argument_names_are_not_masked(self):
        self.ps_file.write_text(FIXTURE_PS + LOOKALIKE_NAMES_PS_ROW)
        r = run(PAUSE, "--name", "demo", "--match", "passWithNoTests", "--ps-file", str(self.ps_file), "--record-only",
                env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        [proc] = json.loads((pdir / "manifest.json").read_text())["processes"]
        self.assertEqual(proc["cmd"], "npx jest --passWithNoTests --bypass-cache on --passthrough yes")
        self.assertFalse(proc.get("redacted", False))

    def test_plain_command_lines_are_recorded_verbatim(self):
        r = run(PAUSE, "--name", "demo", "--match", "jest", "--ps-file", str(self.ps_file), "--record-only", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        [pdir] = self.paused_dirs()
        procs = json.loads((pdir / "manifest.json").read_text())["processes"]
        self.assertEqual({p["pid"]: p["cmd"] for p in procs}[91001], "bash -c npx jest --watchAll=false")
        self.assertFalse(any(p.get("redacted") for p in procs))

    def test_no_match_means_nothing_listed(self):
        r = run(PAUSE, "--name", "demo", "--match", "nothing-matches-this", "--ps-file", str(self.ps_file), "--dry-run", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 process(es) (0 root)", r.stdout)


class ProcessListUnavailable(PauseWorkBase):
    def no_ps_env(self):
        empty_bin = self.root / "empty-bin"
        empty_bin.mkdir()
        return dict(self.env, PATH=str(empty_bin))

    def test_pause_fails_loudly_when_ps_cannot_run(self):
        r = run(PAUSE, "--name", "demo", "--match", "jest", "--dry-run", env=self.no_ps_env())
        self.assertEqual(r.returncode, 3)
        self.assertIn("could not read the process list", r.stderr)
        self.assertNotIn("0 process(es)", r.stdout)

    def test_resume_refuses_to_relaunch_when_ps_cannot_run(self):
        pdir = self.state / "paused" / "demo-1"
        pdir.mkdir(parents=True)
        (pdir / "manifest.json").write_text(json.dumps(dict(
            name="demo", paused_at="1", mode="stop", notes="", processes=[dict(
                pid=1, ppid=0, pgid=1, lstart="x", cmd="sleep 1", cwd="/", argv=["sleep", "1"], root=True, depth=0)],
            containers=[], agents=[], cron=[])))
        r = run(RESUME, "--dry-run", str(pdir), env=self.no_ps_env())
        self.assertEqual(r.returncode, 3)
        self.assertIn("could not read the process list", r.stderr)
        self.assertNotIn("RELAUNCH", r.stdout)


class ReplayManifest(PauseWorkBase):
    def write_manifest(self, mode, processes):
        pdir = self.state / "paused" / "demo-20260112-100000"
        pdir.mkdir(parents=True)
        man = dict(name="demo", paused_at="20260112-100000", mode=mode, notes="n", match=["x"], docker_match=[],
                   processes=processes, containers=[], agents=[{"id": "worker-1", "state": "idle", "resume_message": "go on"}],
                   cron=[{"cron": "0 * * * *", "prompt": "hourly check", "recurring": True}])
        (pdir / "manifest.json").write_text(json.dumps(man))
        return pdir

    def dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def test_freeze_replay_with_dead_pid_is_reported_not_crashed(self):
        pid = self.dead_pid()
        pdir = self.write_manifest("freeze", [dict(pid=pid, ppid=1, pgid=pid, lstart="Mon Jan 12 10:00:00 2026",
                                                   cmd="sleep 999", cwd="/", argv=["sleep", "999"], root=True, depth=0)])
        r = run(RESUME, str(pdir), env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("GONE or reused pid", r.stdout)
        self.assertIn("SendMessage(to='worker-1'", r.stdout)
        self.assertIn("CronCreate(cron='0 * * * *'", r.stdout)

    def test_latest_is_the_default_target(self):
        pdir = self.write_manifest("freeze", [])
        (self.state / "paused" / "latest").symlink_to(pdir)
        r = run(RESUME, "--dry-run", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("== resume demo paused 20260112-100000 mode=freeze (DRY RUN)", r.stdout)

    def test_redacted_root_is_listed_for_manual_relaunch(self):
        pdir = self.write_manifest("stop", [dict(pid=self.dead_pid(), ppid=1, pgid=1, lstart="Mon Jan 12 10:00:00 2026",
                                                 cmd="python3 serve.py --api-token=<redacted>", cwd=str(self.root),
                                                 argv=None, root=True, depth=0, redacted=True)])
        for args in (["--dry-run"], []):
            r = run(RESUME, *args, str(pdir), env=self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("MANUAL", r.stdout)
            self.assertNotIn("RELAUNCH:", r.stdout)

    def test_missing_manifest_is_a_clear_error(self):
        r = run(RESUME, str(self.root / "nope"), env=self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no manifest", r.stderr)


def pids_with(marker):
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True).stdout
    return [int(ln.split()[0]) for ln in out.splitlines() if marker in ln and "ps -axww" not in ln]


def wait_for(predicate, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.2)
    return predicate()


class StopAndRelaunchRealProcess(PauseWorkBase):
    def setUp(self):
        super().setUp()
        self.marker = "sc-pause-%s" % uuid.uuid4().hex[:10]
        # Started through a backgrounding shell so the process is reparented away from this test
        # and does not linger as an unreaped zombie once stopped.
        subprocess.run(["sh", "-c", 'nohup "$0" -c "import time; time.sleep(600)" "$1" >/dev/null 2>&1 &',
                        sys.executable, self.marker], check=True)

    def tearDown(self):
        for pid in pids_with(self.marker):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        super().tearDown()

    def test_stop_kills_matched_process_and_resume_relaunches_it(self):
        self.assertTrue(wait_for(lambda: len(pids_with(self.marker)) >= 1))
        before = set(pids_with(self.marker))
        r = run(PAUSE, "--name", "real", "--match", re.escape(self.marker), "--grace", "3", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(wait_for(lambda: not set(pids_with(self.marker)) & before), "matched processes must be stopped")
        [pdir] = self.paused_dirs()
        manifest = json.loads((pdir / "manifest.json").read_text())
        roots = [p for p in manifest["processes"] if p["root"]]
        self.assertTrue(roots)
        self.assertTrue(all(self.marker in p["cmd"] for p in manifest["processes"]))

        dry = run(RESUME, "--dry-run", str(pdir), env=self.env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("RELAUNCH:", dry.stdout)
        time.sleep(0.5)
        self.assertEqual(pids_with(self.marker), [], "a dry run must relaunch nothing")

        r = run(RESUME, str(pdir), env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: len(pids_with(self.marker)) >= len(roots)), "resume must relaunch every root")

        again = run(RESUME, "--dry-run", str(pdir), env=self.env)
        self.assertIn("SKIP (already running", again.stdout)


if __name__ == "__main__":
    unittest.main()
