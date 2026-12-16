"""atm.py, the two-signal lane monitor. The state rule is tested as a pure function, then the real
monitor process runs against a private tmux pane and transcript files that grow on disk."""
import json
import os
import subprocess
import sys
import time
import unittest

from agent_lanes_support import ATM, PERMISSION_SCREEN, LaneSandbox, lines_of, screen, wait_for, write_notifier

sys.path.insert(0, str(ATM.parent))
import atm  # noqa: E402


class DecideState(unittest.TestCase):
    def decide(self, **kw):
        base = dict(paused="", prompt=False, advanced=[], independent=0, idle_secs=0, stall_secs=300)
        base.update(kw)
        return atm.decide_state(**base)

    def test_log_frozen_artifacts_growing_is_bursty(self):
        self.assertEqual(self.decide(advanced=["builder+4"], independent=1), "BURSTY")

    def test_pane_redraw_alone_is_bursty_not_progress(self):
        self.assertEqual(self.decide(advanced=["pane"], independent=0), "BURSTY")

    def test_two_independent_signals_is_progress(self):
        self.assertEqual(self.decide(advanced=["orchestrator+3", "log+200B"], independent=2), "PROGRESS")

    def test_everything_frozen_past_the_threshold_is_stall(self):
        self.assertEqual(self.decide(idle_secs=301), "STALL")

    def test_everything_frozen_under_the_threshold_is_quiet(self):
        self.assertEqual(self.decide(idle_secs=299), "QUIET")

    def test_log_growing_is_never_stall(self):
        self.assertNotEqual(self.decide(advanced=["log+10B"], independent=1, idle_secs=10_000), "STALL")

    def test_prompt_with_nothing_moving_is_blocked(self):
        self.assertEqual(self.decide(prompt=True, idle_secs=5), "BLOCKED")

    def test_pause_sentinel_wins(self):
        self.assertEqual(self.decide(paused="PAUSE", prompt=True, idle_secs=10_000), "PAUSED")


class SessionAlive(unittest.TestCase):
    def test_whole_name_match(self):
        listing = "lane-mon\nlane-dog\nlaneb\nother\n"
        self.assertFalse(atm.session_alive("lane", listing))
        self.assertTrue(atm.session_alive("lane", "lane\nlane-mon\n"))
        self.assertFalse(atm.session_alive("lane", ""))


class PromptPatterns(unittest.TestCase):
    def test_prompts_and_idle(self):
        self.assertTrue(atm.PROMPT_RE.search(PERMISSION_SCREEN))
        self.assertTrue(atm.PROMPT_RE.search("Yes, I trust this folder"))
        for mode in ("AUTO", "MANUAL", "PLAN"):
            self.assertFalse(atm.PROMPT_RE.search(screen(mode=mode)), mode)


class MonitorProcess(unittest.TestCase):
    """The real monitor loop: one-second ticks against a private tmux pane."""

    def setUp(self):
        self.box = LaneSandbox()
        self.work = self.box.root / "work"
        self.work.mkdir()
        self.log = self.box.root / "lane.log"
        self.log.write_text("start\n")
        self.rid = "aaaaaaaa-0000-4000-8000-000000000001"
        self.proj = self.box.cli / "projects" / atm.project_slug(str(self.work))
        self.proc = None

    def tearDown(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        self.assertEqual(self.box.close(), [])

    def start(self, notifier=None, *extra):
        env = dict(self.box.env)
        if notifier:
            env["NOTIFY_COMMAND"] = str(notifier)
        self.out = self.box.root / "atm.out"
        self.out_file = open(self.out, "w")
        self.addCleanup(self.out_file.close)
        self.proc = subprocess.Popen([sys.executable, str(ATM), "--tmux", "lane", "--cwd", str(self.work),
                                      "--runtime-id", self.rid, "--log", str(self.log), "--interval", "1",
                                      "--stall-secs", "3", *extra],
                                     stdout=self.out_file, stderr=subprocess.STDOUT, env=env)

    def output(self):
        return self.out.read_text() if self.out.exists() else ""

    def test_permission_prompt_notifies_once_per_episode(self):
        self.box.new_session("lane")
        self.box.seed("lane", PERMISSION_SCREEN)
        notifier, calls = write_notifier(self.box)
        self.start(notifier)
        self.assertTrue(wait_for(lambda: self.output().count("BLOCKED") >= 2, 20), self.output())
        self.assertEqual(len(lines_of(calls)), 1)
        self.assertIn("lane is waiting on a permission prompt", lines_of(calls)[0])
        notes = (self.box.home / "notifications.log").read_text()
        self.assertIn("lane is waiting on a permission prompt", notes)

    def test_failing_notifier_never_kills_the_monitor(self):
        self.box.new_session("lane")
        self.box.seed("lane", PERMISSION_SCREEN)
        notifier, calls = write_notifier(self.box, fail=True)
        self.start(notifier)
        self.assertTrue(wait_for(lambda: self.output().count("BLOCKED") >= 3, 20), self.output())
        self.assertIsNone(self.proc.poll())
        self.assertEqual(len(lines_of(calls)), 1)
        self.assertIn("NOTIFY-FAILED", (self.box.home / "notifications.log").read_text())

    def test_transcript_growth_then_stall_and_gone(self):
        self.box.new_session("lane")
        self.box.seed("lane", screen())
        self.proj.mkdir(parents=True)
        transcript = self.proj / ("%s.jsonl" % self.rid)
        transcript.write_text("{}\n")
        sub = self.proj / self.rid / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x.meta.json").write_text(json.dumps({"name": "builder"}))
        agent = sub / "agent-x.jsonl"
        agent.write_text("{}\n")
        self.start(None)
        wait_for(lambda: "START" in self.output(), 10)
        for _ in range(3):
            with transcript.open("a") as t:
                t.write("{}\n")
            with self.log.open("a") as f:
                f.write("more\n")
            time.sleep(1)
        self.assertTrue(wait_for(lambda: "PROGRESS" in self.output(), 10), self.output())
        self.assertTrue(wait_for(lambda: "QUIET" in self.output(), 10), self.output())
        with agent.open("a") as a:
            a.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "built it"}]}}) + "\n")
        self.assertTrue(wait_for(lambda: "BURSTY" in self.output(), 10), self.output())
        self.assertTrue(wait_for(lambda: "STALL" in self.output(), 15), self.output())
        self.box.tmux("kill-session", "-t", "=lane")
        self.assertEqual(self.proc.wait(timeout=15), 0)
        self.assertIn("GONE", self.output())
        self.assertIn("AGENT-UP", self.output())

    def test_pause_sentinel_beside_the_log(self):
        self.box.new_session("lane")
        self.box.seed("lane", PERMISSION_SCREEN)
        (self.log.parent / "lane.paused").write_text("")
        notifier, calls = write_notifier(self.box)
        self.start(notifier)
        self.assertTrue(wait_for(lambda: "PAUSED" in self.output(), 10), self.output())
        time.sleep(2)
        self.assertEqual(lines_of(calls), [])
        self.assertNotIn("BLOCKED", self.output())


class ProjectSlug(unittest.TestCase):
    def test_every_non_alphanumeric_becomes_a_dash(self):
        self.assertEqual(atm.project_slug("/private/tmp/a_b.c/d e"), "-private-tmp-a-b-c-d-e")


if __name__ == "__main__":
    unittest.main()
