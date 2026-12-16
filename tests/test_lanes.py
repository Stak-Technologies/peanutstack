"""lanes.py lists live tmux lanes from the CLI's own session registry and finds each lane's account."""
import calendar
import json
import os
import subprocess
import sys
import time
import unittest

from agent_lanes_support import LANES_PY, LaneSandbox

sys.path.insert(0, str(LANES_PY.parent))


class Registry(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()

    def tearDown(self):
        self.assertEqual(self.box.close(), [])

    def lanes(self, *args):
        out = self.box.run([sys.executable, LANES_PY, *args])
        self.assertEqual(out.returncode, 0, out.stderr)
        return [json.loads(ln) for ln in out.stdout.splitlines()], out.stderr

    def test_empty_registry_lists_nothing(self):
        self.assertEqual(self.lanes(), ([], ""))

    def test_live_lane_with_tmux_key(self):
        pid = self.box.new_session("alpha", "sleep 300")
        self.box.register("alpha", pid, cwd="/work/a")
        rows, _ = self.lanes()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["name"], rows[0]["pid"], rows[0]["cwd"]), ("alpha", pid, "/work/a"))
        self.assertIsNone(rows[0]["account"])

    def test_lane_without_tmux_key_is_matched_by_pane_pid(self):
        pid = self.box.new_session("beta", "sleep 300")
        self.box.register("beta", pid, with_tmux_key=False)
        rows, _ = self.lanes()
        self.assertEqual([r["name"] for r in rows], ["beta"])

    def test_dead_pid_and_missing_session_are_skipped(self):
        pid = self.box.new_session("gamma", "sleep 300")
        self.box.register("gone-session", os.getpid())
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.box.register("gamma", dead.pid)
        self.assertEqual(self.lanes()[0], [])
        self.box.register("gamma", pid)
        self.assertEqual([r["name"] for r in self.lanes()[0]], ["gamma"])

    def test_filter_is_a_name_prefix(self):
        for name in ("p1-a", "p1-b", "q1"):
            self.box.register(name, self.box.new_session(name, "sleep 300"))
        self.assertEqual(sorted(r["name"] for r in self.lanes("--filter", "p1-")[0]), ["p1-a", "p1-b"])

    def test_malformed_registry_file_is_reported_and_skipped(self):
        self.box.register("delta", self.box.new_session("delta", "sleep 300"))
        (self.box.cli / "sessions" / "999999.json").write_text("{not json")
        rows, err = self.lanes()
        self.assertEqual([r["name"] for r in rows], ["delta"])
        self.assertIn("999999.json", err)
        self.assertIn("not valid JSON", err)


class Provenance(unittest.TestCase):
    """lane_provenance(): the state record first (unless older than the process), else the newest
    provenance line in the lane log, else nothing."""

    def setUp(self):
        self.box = LaneSandbox()
        (self.box.home / "state").mkdir(parents=True)
        (self.box.home / "logs").mkdir(parents=True)
        self.old = dict(os.environ)
        os.environ.update(LANES_HOME=str(self.box.home))
        import lanes
        self.mod = lanes

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        self.box.close()

    def state(self, name, **record):
        (self.box.home / "state" / ("%s.json" % name)).write_text(json.dumps(dict(session=name, **record)))

    def log(self, name, *lines):
        path = self.box.home / "logs" / ("%s.log" % name)
        path.write_text("\n".join(lines) + "\n")
        return path

    @staticmethod
    def line(account, asserted):
        return "[lane] account=%s token_fp=none auth=cli-default validated=none asserted=%s" % (account, asserted)

    def test_state_record_wins(self):
        self.state("s1", account="work", log="/x/s1.log", asserted="2026-01-02T03:04:05Z")
        self.log("s1", self.line("other", "2026-01-03T00:00:00Z"))
        self.assertEqual(self.mod.lane_provenance("s1"), {"account": "work", "account_source": "state", "log": "/x/s1.log"})

    def test_log_line_when_no_state(self):
        path = self.log("s2", "noise", self.line("old", "2026-01-01T00:00:00Z"), self.line("new", "2026-01-02T00:00:00Z"))
        self.assertEqual(self.mod.lane_provenance("s2"), {"account": "new", "account_source": "log", "log": str(path)})

    def test_quoted_copy_of_the_line_is_ignored(self):
        self.log("s3", "⏺ the log said " + self.line("fake", "2026-01-02T00:00:00Z"))
        self.assertEqual(self.mod.lane_provenance("s3")["account"], None)

    def test_nothing_recorded(self):
        self.assertEqual(self.mod.lane_provenance("s4"), {"account": None, "account_source": None, "log": None})

    def test_state_older_than_the_process_falls_back_to_the_log(self):
        self.state("s5", account="stale", log="/x", asserted="2026-01-01T00:00:00Z")
        self.log("s5", self.line("fresh", "2026-01-05T00:00:00Z"))
        since = time.mktime(time.strptime("2026-01-03", "%Y-%m-%d"))
        self.assertEqual(self.mod.lane_provenance("s5", since=since)["account"], "fresh")
        self.assertEqual(self.mod.lane_provenance("s5")["account"], "stale")

    def test_state_asserted_in_the_same_second_the_process_started_is_current(self):
        self.state("s6", account="work", log="/x", asserted="2026-01-02T03:04:05Z")
        started = calendar.timegm(time.strptime("2026-01-02T03:04:05", "%Y-%m-%dT%H:%M:%S")) + 0.7
        self.assertEqual(self.mod.lane_provenance("s6", since=started)["account_source"], "state")

    def test_process_start_from_registry(self):
        self.assertEqual(self.mod.process_start_epoch({"startedAt": 1700000000000}), 1700000000.0)
        self.assertIsNone(self.mod.process_start_epoch({}))


if __name__ == "__main__":
    unittest.main()
