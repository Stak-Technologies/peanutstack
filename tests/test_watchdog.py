"""lane_watchdog.sh, the independent backup monitor: the real script runs with one-second ticks against
a private tmux pane seeded with synthesized screens; notifications go to a recording NOTIFY_COMMAND."""
import subprocess
import time
import unittest

from agent_lanes_support import (PERMISSION_SCREEN, WATCHDOG, LaneSandbox, lines_of, screen, wait_for,
                                 write_notifier)

AUTH = "⏺ Please run /login · API Error: 401 OAuth access token is invalid."
FAST = {"LANE_WATCHDOG_INTERVAL": "1", "LANE_STALL_SECS": "99999", "LANE_CRED_IDLE_SECS": "300",
        "LANE_NUDGE_PAUSE_SECS": "0"}


class PromptGuard(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()

    def tearDown(self):
        self.assertEqual(self.box.close(), [])

    def prompt(self, name):
        return self.box.run(["bash", WATCHDOG, "--check-prompt", name]).returncode == 0

    def test_prompt_guard(self):
        self.box.new_session("lane")
        self.box.new_session("lane-mon")
        self.box.seed("lane", screen())
        self.assertFalse(self.prompt("lane"), "an idle pane was read as a prompt")
        self.box.seed("lane-mon", PERMISSION_SCREEN)
        self.assertFalse(self.prompt("lane"), "a prompt on the -mon session was read as the lane's")
        self.box.seed("lane", PERMISSION_SCREEN)
        self.assertTrue(self.prompt("lane"))
        self.assertTrue(self.prompt("lan"), "an unreadable pane (no session named exactly 'lan') counts as a prompt")


class WatchdogProcess(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()
        self.lane_log = self.box.root / "lane.log"
        self.lane_log.write_text("static\n")
        self.atm_log = self.box.root / "lane.atm.log"
        self.atm_log.write_text("static\n")
        self.box.new_session("lane")
        self.proc = None

    def tearDown(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        self.assertEqual(self.box.close(), [])

    def start(self, fail=False, **env):
        self.notifier, self.calls = write_notifier(self.box, fail=fail)
        full = dict(self.box.env, NOTIFY_COMMAND=str(self.notifier), **dict(FAST, **env))
        self.out = self.box.root / "dog.out"
        self.out_file = open(self.out, "w")
        self.addCleanup(self.out_file.close)
        self.proc = subprocess.Popen(["bash", str(WATCHDOG), "lane", str(self.lane_log), str(self.atm_log)],
                                     stdout=self.out_file, stderr=subprocess.STDOUT, env=full)

    def output(self):
        return self.out.read_text() if self.out.exists() else ""

    def ticks(self):
        return self.output().count("] ok: ")

    def test_auth_fail_notifies_once_per_episode(self):
        self.box.seed("lane", screen(["⏺ working", AUTH]))
        self.start()
        self.assertTrue(wait_for(lambda: self.ticks() >= 3, 20), self.output())
        self.assertEqual(len([c for c in lines_of(self.calls) if "AUTH-FAIL" in c]), 1, self.output())
        self.assertIn("AUTH-FAIL still", self.output())
        self.assertTrue((self.box.home / "watchdog" / "lane" / "auth-episode").exists())

    def test_new_auth_episode_after_recovery_notifies_again(self):
        self.box.seed("lane", screen([AUTH]))
        self.start(LANE_NOTIFY_COOLDOWN="0")
        self.assertTrue(wait_for(lambda: len(lines_of(self.calls)) == 1, 15), self.output())
        self.box.seed("lane", screen(["⏺ recovered"]))
        self.assertTrue(wait_for(lambda: "AUTH-FAIL episode over" in self.output(), 15), self.output())
        self.box.seed("lane", screen([AUTH]))
        self.assertTrue(wait_for(lambda: len(lines_of(self.calls)) == 2, 15), self.output())

    def test_stale_401_superseded_by_a_newer_block_never_notifies(self):
        self.box.seed("lane", screen([AUTH, "⏺ Retried and it worked."]))
        self.start()
        self.assertTrue(wait_for(lambda: self.ticks() >= 3, 20), self.output())
        self.assertEqual(lines_of(self.calls), [])
        self.assertIn("cred=HISTORY-AUTH-FAIL", self.output())

    def test_tool_output_mentioning_401_never_notifies(self):
        self.box.seed("lane", screen(["⏺ Bash(grep 401 notes.md)", "  ⎿  " + AUTH]))
        self.start()
        self.assertTrue(wait_for(lambda: self.ticks() >= 3, 20), self.output())
        self.assertEqual(lines_of(self.calls), [])

    def test_usage_limit_is_logged_not_notified_and_not_nudged(self):
        self.box.seed("lane", screen(["⏺ Teammate @b failed: You've hit your session limit · resets 3pm"]))
        self.start(LANE_STALL_SECS="1")
        self.assertTrue(wait_for(lambda: self.ticks() >= 4, 20), self.output())
        self.assertEqual(lines_of(self.calls), [])
        self.assertIn("NOT-NOTIFIED(usage)", self.output())
        self.assertNotIn("NUDGE", self.output())

    def test_prompt_on_pane_is_never_nudged(self):
        self.box.seed("lane", PERMISSION_SCREEN)
        self.start(LANE_STALL_SECS="1")
        self.assertTrue(wait_for(lambda: "NOT-NUDGED(prompt)" in self.output(), 15), self.output())
        self.assertNotIn("NUDGE 1", self.output())
        self.assertNotIn("Continue", self.box.capture("lane"))

    def test_idle_lane_is_nudged_then_notified_once_when_nudges_run_out(self):
        self.box.seed("lane", screen())
        self.start(LANE_STALL_SECS="1", LANE_NUDGE_MAX="1", LANE_NUDGE_TEXT="Continue please")
        self.assertTrue(wait_for(lambda: "NUDGE 1/1" in self.output(), 15), self.output())
        self.assertTrue(wait_for(lambda: "Continue please" in self.box.capture("lane"), 10))
        self.assertTrue(wait_for(lambda: len(lines_of(self.calls)) == 1, 15), self.output())
        self.assertIn("stalled", lines_of(self.calls)[0])
        n = self.ticks()
        self.assertTrue(wait_for(lambda: self.ticks() >= n + 3, 15))
        self.assertEqual(len(lines_of(self.calls)), 1)

    def test_failing_notifier_never_stops_the_watchdog(self):
        self.box.seed("lane", screen([AUTH]))
        self.start(fail=True)
        self.assertTrue(wait_for(lambda: self.ticks() >= 3, 20), self.output())
        self.assertIsNone(self.proc.poll())
        self.assertIn("NOTIFY-FAILED", (self.box.home / "notifications.log").read_text())

    def test_pause_sentinel_silences_everything(self):
        (self.box.root / "lane.paused").write_text("")
        self.box.seed("lane", screen([AUTH]))
        self.start(LANE_STALL_SECS="1")
        self.assertTrue(wait_for(lambda: "PAUSED" in self.output(), 10), self.output())
        time.sleep(3)
        self.assertEqual(lines_of(self.calls), [])
        self.assertNotIn("NUDGE", self.output())

    def test_lane_gone_exits(self):
        self.box.seed("lane", screen())
        self.start()
        self.assertTrue(wait_for(lambda: self.ticks() >= 1, 10), self.output())
        self.box.tmux("kill-session", "-t", "=lane")
        self.assertEqual(self.proc.wait(timeout=15), 0)
        self.assertIn("LANE GONE", self.output())

    def test_missing_monitor_is_reported(self):
        self.box.seed("lane", screen())
        self.start()
        self.assertTrue(wait_for(lambda: "MONITOR DEAD" in self.output(), 10), self.output())


if __name__ == "__main__":
    unittest.main()
