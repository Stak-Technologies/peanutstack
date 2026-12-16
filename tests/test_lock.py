"""The shared-resource advisory lock in plugins/batch-fix/scripts/shared-resource-lock/lock.py.

Every case runs the real script in a subprocess against a temp lock dir (SHARED_LOCK_DIR).
The two cases that matter most:
  * STALL: a stale heartbeat with a LIVE pid must not be taken over, because taking it over
    corrupts a run that is merely wedged.
  * FOREIGN RENEW: renewing a lock you no longer own must fail and must not touch the lock.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "plugins" / "batch-fix" / "scripts" / "shared-resource-lock" / "lock.py"


def iso(seconds_ago):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def pid_start(pid):
    return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


class LockTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def run_lock(self, *args, timeout=60):
        env = dict(os.environ, SHARED_LOCK_DIR=str(self.dir))
        return subprocess.run([sys.executable, str(LOCK), *args], capture_output=True, text=True, env=env, timeout=timeout)

    def acquire(self, resource="test-db", *extra):
        result = self.run_lock("acquire", "--resource", resource, "--plan", "plan-a", "--phase", "P1", *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def lock_path(self, resource="test-db"):
        return self.dir / ("%s.lock" % resource)

    def plant_holder(self, resource="test-db", **override):
        record = {
            "token": "foreigntoken", "plan": "other-plan", "phase": "P9",
            "pid": os.getpid(), "pid_start": "", "host": "testhost",
            "acquired_at": iso(0), "renewed_at": iso(0),
            "resource": resource, "what": "a peer run",
        }
        record.update(override)
        self.lock_path(resource).write_text(json.dumps(record, indent=2))
        return record

    def read_lock(self, resource="test-db"):
        return json.loads(self.lock_path(resource).read_text())


class AcquireRelease(LockTestCase):
    def test_acquire_free_lock_prints_token_and_records_holder(self):
        token = self.acquire()
        self.assertRegex(token, r"^[0-9a-f]{32}$")
        body = self.read_lock()
        self.assertEqual((body["plan"], body["phase"], body["token"]), ("plan-a", "P1", token))
        self.assertIn("pid_start", body)
        self.assertEqual(body["resource"], "test-db")

    def test_acquire_held_lock_is_blocked_and_names_holder(self):
        self.acquire()
        result = self.run_lock("acquire", "--resource", "test-db", "--plan", "plan-b", "--phase", "P0")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("plan-a", result.stderr)
        self.assertIn("STOP", result.stderr)

    def test_release_by_owner_removes_lock(self):
        token = self.acquire()
        result = self.run_lock("release", "--resource", "test-db", "--token", token)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.lock_path().exists())

    def test_release_by_non_owner_is_refused_and_lock_survives(self):
        self.acquire()
        result = self.run_lock("release", "--resource", "test-db", "--token", "wrongtoken")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("REFUSED", result.stderr)
        self.assertTrue(self.lock_path().exists())

    def test_force_release_by_non_owner_removes_lock(self):
        self.acquire()
        result = self.run_lock("release", "--resource", "test-db", "--token", "wrongtoken", "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.lock_path().exists())

    def test_release_of_absent_lock_is_a_noted_success(self):
        result = self.run_lock("release", "--resource", "test-db", "--token", "anything")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already released", result.stderr)

    def test_plan_and_phase_are_optional(self):
        result = self.run_lock("acquire", "--resource", "test-db", "--what", "nightly e2e")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_lock()["what"], "nightly e2e")

    def test_token_file_receives_the_token(self):
        token_file = self.dir / "token.txt"
        token = self.acquire("test-db", "--token-file", str(token_file))
        self.assertEqual(token_file.read_text(), token)

    def test_wait_acquires_once_the_holder_releases(self):
        token = self.acquire()
        env = dict(os.environ, SHARED_LOCK_DIR=str(self.dir))
        waiter = subprocess.Popen(
            [sys.executable, str(LOCK), "acquire", "--resource", "test-db", "--wait", "20", "--poll", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        time.sleep(1)
        self.assertIsNone(waiter.poll(), "waiter should still be waiting while the lock is held")
        self.run_lock("release", "--resource", "test-db", "--token", token)
        out, err = waiter.communicate(timeout=30)
        self.assertEqual(waiter.returncode, 0, err)
        self.assertEqual(self.read_lock()["token"], out.strip())

    def test_wait_gives_up_when_the_lock_stays_held(self):
        self.acquire()
        start = time.time()
        result = self.run_lock("acquire", "--resource", "test-db", "--wait", "1", "--poll", "0.2")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertGreaterEqual(time.time() - start, 1)


class Renew(LockTestCase):
    def test_renew_by_owner_advances_renewed_at(self):
        token = self.acquire()
        before = self.read_lock()["renewed_at"]
        time.sleep(1.1)
        result = self.run_lock("renew", "--resource", "test-db", "--token", token)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.read_lock()["renewed_at"], before)

    def test_renew_by_other_is_refused_and_does_not_stamp(self):
        self.acquire()
        before = self.read_lock()["renewed_at"]
        # renewed_at has one-second granularity: without this sleep a wrongly accepted renew in the
        # same second would leave the value unchanged and the assertion below would pass vacuously.
        time.sleep(1.1)
        result = self.run_lock("renew", "--resource", "test-db", "--token", "wrongtoken")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("foreign", result.stderr.lower())
        self.assertEqual(self.read_lock()["renewed_at"], before)

    def test_renew_of_vanished_lock_fails(self):
        token = self.acquire()
        self.run_lock("release", "--resource", "test-db", "--token", token)
        result = self.run_lock("renew", "--resource", "test-db", "--token", token)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("GONE", result.stderr)

    def test_renew_of_corrupt_lock_fails(self):
        self.lock_path().write_text('{"token": "trunc')
        result = self.run_lock("renew", "--resource", "test-db", "--token", "x")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("corrupt", result.stderr)

    def test_renew_leaves_no_temp_files(self):
        token = self.acquire()
        self.run_lock("renew", "--resource", "test-db", "--token", token)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["test-db.lock"])

    def test_heartbeat_stops_with_failure_when_lock_is_stolen(self):
        token = self.acquire()
        env = dict(os.environ, SHARED_LOCK_DIR=str(self.dir))
        beat = subprocess.Popen(
            [sys.executable, str(LOCK), "heartbeat", "--resource", "test-db", "--token", token, "--interval", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        time.sleep(0.6)
        self.assertIsNone(beat.poll(), "heartbeat should keep running while it owns the lock")
        self.plant_holder(token="thief")
        _, err = beat.communicate(timeout=20)
        self.assertEqual(beat.returncode, 1)
        self.assertIn("STOPPING", err)


class StaleTakeover(LockTestCase):
    def test_stale_heartbeat_and_dead_pid_is_taken_over(self):
        self.plant_holder(pid=dead_pid(), renewed_at=iso(1200))
        result = self.run_lock("acquire", "--resource", "test-db")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("stale", result.stderr.lower())
        self.assertEqual(self.read_lock()["token"], result.stdout.strip())

    def test_stall_stale_heartbeat_with_live_pid_is_not_taken_over(self):
        self.plant_holder(pid=os.getpid(), renewed_at=iso(1200), pid_start=pid_start(os.getpid()))
        result = self.run_lock("acquire", "--resource", "test-db")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("STALL", result.stderr)
        self.assertEqual(self.read_lock()["token"], "foreigntoken")

    def test_live_pid_reused_by_another_process_counts_as_gone(self):
        self.plant_holder(pid=os.getpid(), renewed_at=iso(1200), pid_start="Thu Jan  1 00:00:00 1970")
        result = self.run_lock("acquire", "--resource", "test-db")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_fresh_heartbeat_is_not_taken_over_even_if_pid_is_dead(self):
        self.plant_holder(pid=dead_pid(), renewed_at=iso(5))
        result = self.run_lock("acquire", "--resource", "test-db")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("fresh", result.stderr)

    def test_force_takes_a_held_lock(self):
        self.plant_holder(renewed_at=iso(5))
        result = self.run_lock("acquire", "--resource", "test-db", "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_lock()["token"], result.stdout.strip())


class CorruptLock(LockTestCase):
    def test_corrupt_lock_blocks_acquire(self):
        self.lock_path().write_text('{"token": "trunc')
        result = self.run_lock("acquire", "--resource", "test-db")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("CORRUPT", result.stderr)

    def test_force_clears_corrupt_lock(self):
        self.lock_path().write_text('{"token": "trunc')
        result = self.run_lock("acquire", "--resource", "test-db", "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_lock()["token"], result.stdout.strip())


class Resources(LockTestCase):
    def test_resources_are_independent(self):
        first = self.acquire("test-db")
        second = self.acquire("staging-env")
        self.assertTrue(self.lock_path("test-db").exists() and self.lock_path("staging-env").exists())
        self.run_lock("release", "--resource", "test-db", "--token", first)
        self.assertTrue(self.lock_path("staging-env").exists())
        self.run_lock("release", "--resource", "staging-env", "--token", second)

    def test_resource_names_that_could_escape_the_lock_dir_are_rejected(self):
        for name in ("../escape", "a/b", ".hidden", "", "UPPER"):
            with self.subTest(name=name):
                result = self.run_lock("acquire", "--resource", name)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("resource name", result.stderr)
        self.assertEqual(list(self.dir.iterdir()), [])
        self.assertFalse((self.dir.parent / "escape.lock").exists())

    def test_resource_is_required(self):
        result = self.run_lock("acquire", "--plan", "x", "--phase", "P1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_lock_dir_is_created_when_missing(self):
        nested = self.dir / "a" / "b"
        env = dict(os.environ, SHARED_LOCK_DIR=str(nested))
        result = subprocess.run([sys.executable, str(LOCK), "acquire", "--resource", "test-db"],
                                capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((nested / "test-db.lock").is_file())


class Status(LockTestCase):
    def status_json(self, *extra):
        result = self.run_lock("status", "--json", *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_status_reports_every_lock_in_the_dir(self):
        self.acquire("test-db")
        self.plant_holder("staging-env", pid=dead_pid(), renewed_at=iso(1200))
        self.lock_path("broken").write_text("{")
        resources = self.status_json()["resources"]
        self.assertEqual(sorted(resources), ["broken", "staging-env", "test-db"])
        self.assertTrue(resources["test-db"]["held"])
        self.assertFalse(resources["test-db"]["stale"])
        self.assertTrue(resources["staging-env"]["stale"])
        self.assertTrue(resources["broken"]["corrupt"])

    def test_status_for_named_free_resource(self):
        resources = self.status_json("--resource", "test-db")["resources"]
        self.assertEqual(resources["test-db"]["held"], False)

    def test_status_text_output(self):
        self.acquire("test-db")
        result = self.run_lock("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"test-db\s+HELD")

    def test_status_with_empty_dir_reports_nothing_held(self):
        self.assertEqual(self.status_json()["resources"], {})

    def test_status_peers_finds_matching_process_but_not_lock_helpers(self):
        marker = "peer-marker-%d" % os.getpid()
        peer = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", marker])
        self.addCleanup(peer.kill)
        env = dict(os.environ, SHARED_LOCK_DIR=str(self.dir))
        helper = subprocess.Popen(
            [sys.executable, str(LOCK), "acquire", "--resource", "test-db", "--what", marker, "--wait", "60", "--poll", "0.5"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        self.addCleanup(helper.kill)
        self.plant_holder(renewed_at=iso(0))
        time.sleep(0.5)
        peers = self.status_json("--peers", marker)["peers"]
        pids = [p["pid"] for p in peers]
        self.assertIn(peer.pid, pids)
        self.assertNotIn(helper.pid, pids)
        self.assertEqual(len(pids), 1, peers)

    def test_status_ports_reports_a_listener(self):
        sock = socket.socket()
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        ports = self.status_json("--ports", "%d-%d" % (port, port))["ports"]
        self.assertEqual(ports, [{"port": port, "pid": os.getpid()}])

    def test_status_skips_scans_unless_asked(self):
        payload = self.status_json()
        self.assertEqual((payload["peers"], payload["ports"]), ([], []))

    def test_status_rejects_a_bad_port_range(self):
        result = self.run_lock("status", "--ports", "9000")
        self.assertNotEqual(result.returncode, 0)


class AcquireExamplesRecordALiveHolder(unittest.TestCase):
    PLUGIN = LOCK.parent.parent.parent

    def test_every_documented_acquire_example_passes_pid(self):
        docs = [self.PLUGIN / "README.md", self.PLUGIN / "skills" / "max-rigor-fix-batch" / "SKILL.md"]
        for doc in docs:
            text = doc.read_text()
            self.assertIn("lock.py acquire" if "SKILL" in doc.name else "$LOCK acquire", text, doc)
            for line in text.splitlines():
                if "lock.py acquire" in line or "$LOCK acquire" in line:
                    self.assertIn("--pid", line, f"{doc.name}: {line}")


if __name__ == "__main__":
    unittest.main()
