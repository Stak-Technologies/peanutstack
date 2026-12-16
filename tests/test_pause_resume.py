"""pause_lanes.sh and resume_lanes.sh against a private tmux server. Lanes here are panes running `cat`
(so typed text shows on screen) registered in a fake CLI registry; relaunches are checked with --dry-run."""
import json
import re
import unittest

from agent_lanes_support import PAUSE, RESUME, LaneSandbox, lines_of, wait_for

SID = "11111111-2222-3333-4444-555555555555"


class Base(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()
        (self.box.home / "state").mkdir(parents=True)
        (self.box.home / "logs").mkdir(parents=True)

    def tearDown(self):
        self.assertEqual(self.box.close(), [])

    def add_lane(self, name, account=None, cwd=None):
        cwd = cwd or self.box.root
        pid = self.box.new_session(name, "cat", cwd=cwd)
        self.box.register(name, pid, cwd=cwd)
        log = self.box.home / "logs" / ("%s.log" % name)
        log.write_text("")
        if account:
            (self.box.home / "state" / ("%s.json" % name)).write_text(json.dumps(
                {"session": name, "account": account, "log": str(log), "asserted": "2099-01-01T00:00:00Z",
                 "monitors": False}))
        return log

    def pause(self, *args):
        return self.box.run(["bash", PAUSE, *args], timeout=120)

    def resume(self, *args):
        return self.box.run(["bash", RESUME, *args], timeout=120)

    def manifest(self, out):
        match = re.search(r"Manifest: (\S+)", out.stdout)
        self.assertIsNotNone(match, out.stdout + out.stderr)
        with open(match.group(1)) as f:
            return json.load(f), match.group(1)

    def write_manifest(self, lanes):
        path = self.box.home / "pause" / "PAUSE-test.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"paused_at": "x", "filter": "", "lanes": lanes}))
        return path


class Pause(Base):
    def test_no_lanes(self):
        out = self.pause()
        self.assertEqual(out.returncode, 0, "nothing to pause is not a failure")
        self.assertIn("No live tmux lanes found", out.stdout)

    def test_dry_run_sends_nothing_and_writes_no_manifest(self):
        self.add_lane("p-one", account="default")
        out = self.pause("--dry-run")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("DRY  p-one", out.stdout)
        self.assertFalse((self.box.home / "pause").exists() and list((self.box.home / "pause").glob("*.json")))
        self.assertNotIn("PAUSE NOW", self.box.capture("p-one"))

    def test_pause_delivers_records_and_silences_monitors(self):
        log = self.add_lane("p-two", account="work")
        out = self.pause()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("SENT p-two", out.stdout)
        self.assertTrue(wait_for(lambda: "PAUSE NOW" in self.box.capture("p-two"), 5))
        checkpoint = self.box.home / "checkpoints" / "p-two.md"
        self.assertIn("checkpoint to %s" % checkpoint, self.box.capture("p-two").replace("\n", ""))
        data, _ = self.manifest(out)
        row = data["lanes"][0]
        self.assertEqual((row["name"], row["sessionId"], row["account"], row["log"]), ("p-two", SID, "work", str(log)))
        self.assertTrue((log.parent / "p-two.paused").exists())

    def test_filter_limits_the_lanes(self):
        self.add_lane("f-a")
        self.add_lane("g-b")
        out = self.pause("--filter", "f-")
        data, _ = self.manifest(out)
        self.assertEqual([r["name"] for r in data["lanes"]], ["f-a"])
        self.assertNotIn("PAUSE NOW", self.box.capture("g-b"))

    def test_typed_text_in_the_input_box_is_skipped_unless_forced(self):
        self.add_lane("h-typed")
        self.box.seed("h-typed", "❯ half-written human message")
        self.box.register("h-typed", self.box.pane_pid("h-typed"), cwd=self.box.root)
        out = self.pause()
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("SKIP h-typed", out.stdout)
        data, _ = self.manifest(out)
        self.assertIs(data["lanes"][0]["delivered"], False)

    def test_dimmed_suggestion_is_not_human_text(self):
        self.add_lane("h-dim")
        self.box.seed("h-dim", "❯ \x1b[2mTry \"refactor <filepath>\"\x1b[22m")
        self.box.register("h-dim", self.box.pane_pid("h-dim"), cwd=self.box.root)
        out = self.pause("--dry-run")
        self.assertIn("DRY  h-dim", out.stdout)

    def test_wait_finishes_when_each_lane_checkpointed_and_idle(self):
        self.add_lane("w-one")
        out = self.box.run(["bash", "-c", 'export LANE_PAUSE_POLL_SECS=1; ( sleep 3; mkdir -p "$LANES_HOME/checkpoints"; '
                            'echo done > "$LANES_HOME/checkpoints/w-one.md" ) & exec bash "$0" --wait 30', str(PAUSE)],
                           timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("ALL PAUSED", out.stdout)


class Resume(Base):
    def test_missing_or_bad_manifest(self):
        out = self.resume()
        self.assertEqual(out.returncode, 1)
        self.assertIn("No pause manifest found", out.stdout)
        bad = self.box.home / "pause" / "PAUSE-bad.json"
        bad.parent.mkdir(parents=True)
        bad.write_text('{"lanes": [')
        out = self.resume("--manifest", bad)
        self.assertEqual(out.returncode, 1)
        self.assertIn("is not valid", out.stderr)

    def test_live_lane_gets_the_resume_order_and_its_sentinel_removed(self):
        log = self.add_lane("r-live", account="default")
        (log.parent / "r-live.paused").write_text("")
        man = self.write_manifest([{"name": "r-live", "sessionId": SID, "cwd": str(self.box.root), "log": str(log)}])
        out = self.resume("--manifest", man)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("LIVE r-live: resume order sent", out.stdout)
        self.assertTrue(wait_for(lambda: "RESUME" in self.box.capture("r-live"), 5))
        self.assertFalse((log.parent / "r-live.paused").exists())

    def test_undelivered_lane_is_skipped(self):
        self.add_lane("r-skip")
        man = self.write_manifest([{"name": "r-skip", "sessionId": SID, "cwd": str(self.box.root), "delivered": False}])
        out = self.resume("--manifest", man)
        self.assertIn("SKIP r-skip", out.stdout)
        self.assertNotIn("RESUME", self.box.capture("r-skip"))

    def relaunch_args(self, row, *flags):
        man = self.write_manifest([dict({"name": "r-gone", "sessionId": SID, "cwd": str(self.box.root)}, **row)])
        out = self.resume("--manifest", man, "--dry-run", *flags)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        line = next(ln for ln in out.stdout.splitlines() if ln.startswith("RELAUNCH r-gone via lane.sh"))
        return line, out.stdout

    def test_gone_lane_relaunches_with_resume_and_its_recorded_options(self):
        line, _ = self.relaunch_args({"model": "opus", "log": "/x/l.log", "monitors": True})
        self.assertIn("--resume %s" % SID, line)
        self.assertIn("--model opus", line)
        self.assertIn("--log /x/l.log", line)
        self.assertIn("--monitors", line)
        self.assertIn("--prompt-file", line)

    def test_account_precedence(self):
        cases = [({"account": "work"}, (), "--account work"),
                 ({"account": "default"}, (), None),
                 ({}, (), None),
                 ({"account": "work"}, ("--account", "other"), "--account other"),
                 ({"account": "work"}, ("--account", "default"), None)]
        for row, flags, expected in cases:
            with self.subTest(row=row, flags=flags):
                line, text = self.relaunch_args(row, *flags)
                if expected:
                    self.assertIn(expected, line)
                else:
                    self.assertNotIn("--account", line)
                    self.assertIn("CLI's default login", text)

    def test_empty_session_id_starts_fresh(self):
        line, text = self.relaunch_args({"sessionId": ""})
        self.assertNotIn("--resume", line)
        self.assertIn("starting a FRESH session", text)


if __name__ == "__main__":
    unittest.main()
