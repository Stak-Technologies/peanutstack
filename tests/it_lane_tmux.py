"""One lane's whole life on a real, private tmux server with a stub `claude` (no model is called).

launch with monitors -> monitors watch it -> pause (checkpoint, sentinel, monitors go quiet) -> resume
in place -> lane dies -> resume relaunches it with --resume -> teardown leaves no process behind.

Not collected by `unittest discover` (heavier, needs tmux and ps). Run it by name:
    cd tests && python3 -B -m unittest it_lane_tmux
"""
import json
import re
import time
import unittest

from agent_lanes_support import LANE_SH, PAUSE, RESUME, LaneSandbox, lines_of, wait_for, write_notifier, write_stub_claude

FAST = {"LANE_MODE_TIMEOUT": "15", "LANE_POST_BRIEF_SECS": "2", "LANE_ATM_INTERVAL": "1", "LANE_ATM_STALL_SECS": "600",
        "LANE_WATCHDOG_INTERVAL": "1", "LANE_STALL_SECS": "600", "LANE_PAUSE_POLL_SECS": "1"}


class LaneLifecycle(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()
        self.work = self.box.root / "work"
        self.work.mkdir()
        self.stub, self.control = write_stub_claude(self.box)
        self.notifier, self.calls = write_notifier(self.box)
        self.env = dict(FAST, LANE_CLAUDE_BIN=str(self.stub), NOTIFY_COMMAND=str(self.notifier))

    def tearDown(self):
        self.assertEqual(self.box.close(), [], "processes survived the test")

    def run_script(self, argv, timeout=120):
        out = self.box.run(argv, timeout=timeout, extra_env=self.env)
        print("\n$ %s -> exit %d\n%s%s" % (" ".join(str(a) for a in argv[:2]), out.returncode, out.stdout, out.stderr))
        return out

    def lane_processes(self):
        """Processes started for this test, other than the tmux server itself."""
        return [p for p in self.box.leftover_processes(str(self.box.root)) if not re.match(r"^\d+\s+tmux\b", p)]

    def stop_lane(self, name):
        for target in (name + "-dog", name + "-mon", name):
            self.box.tmux("kill-session", "-t", "=" + target)

    def test_launch_pause_resume_relaunch(self):
        brief = self.box.root / "brief.md"
        brief.write_text("Start the task.\n")
        logs = self.box.home / "logs"

        out = self.run_script([LANE_SH, "--session", "cycle1", "--worktree", str(self.work), "--prompt-file", str(brief),
                               "--monitors"])
        self.assertEqual(out.returncode, 0)
        self.assertTrue({"cycle1", "cycle1-mon", "cycle1-dog"} <= set(self.box.sessions()))
        state = json.loads((self.box.home / "state" / "cycle1.json").read_text())
        self.assertEqual((state["account"], state["monitors"]), ("default", True))
        sid = state["runtime_id"]
        self.assertTrue(wait_for(lambda: "Start the task." in "".join(lines_of(self.control / ("received-%s.txt" % sid))), 10))
        self.assertTrue(wait_for(lambda: any("PROGRESS" in ln or "BURSTY" in ln for ln in lines_of(logs / "cycle1.atm.log")), 15),
                        lines_of(logs / "cycle1.atm.log"))
        self.assertTrue(wait_for(lambda: any("] ok: " in ln for ln in lines_of(logs / "cycle1.dog.log")), 15),
                        lines_of(logs / "cycle1.dog.log"))

        out = self.run_script(["bash", PAUSE, "--wait", "30"])
        self.assertEqual(out.returncode, 0)
        self.assertIn("SENT cycle1", out.stdout)
        self.assertIn("ALL PAUSED", out.stdout)
        manifest = re.search(r"Manifest: (\S+)", out.stdout).group(1)
        self.assertTrue((self.box.home / "checkpoints" / "cycle1.md").exists())
        self.assertTrue((logs / "cycle1.paused").exists())
        self.assertTrue(wait_for(lambda: "PAUSED cycle1" in self.box.capture("cycle1"), 10))
        self.assertTrue(wait_for(lambda: any("PAUSED" in ln for ln in lines_of(logs / "cycle1.atm.log")), 10))
        self.assertTrue(wait_for(lambda: any("PAUSED (" in ln for ln in lines_of(logs / "cycle1.dog.log")), 10))

        out = self.run_script(["bash", RESUME, "--manifest", manifest])
        self.assertEqual(out.returncode, 0)
        self.assertIn("LIVE cycle1: resume order sent", out.stdout)
        self.assertTrue(wait_for(lambda: "RESUMED cycle1" in self.box.capture("cycle1"), 10))
        self.assertFalse((logs / "cycle1.paused").exists())

        self.stop_lane("cycle1")
        self.assertTrue(wait_for(lambda: self.lane_processes() == [], 10), self.lane_processes())
        self.assertFalse(list((self.box.cli / "sessions").glob("*.json")), "the stub left a registry record")

        out = self.run_script(["bash", RESUME, "--manifest", manifest])
        self.assertEqual(out.returncode, 0)
        self.assertIn("RELAUNCH cycle1 via lane.sh", out.stdout)
        self.assertIn("--resume %s" % sid, out.stdout)
        self.assertTrue({"cycle1", "cycle1-mon", "cycle1-dog"} <= set(self.box.sessions()))
        relaunch = json.loads((self.control / ("launch-%s.json" % sid)).read_text())
        self.assertEqual(relaunch["argv"][relaunch["argv"].index("--resume") + 1], sid)
        self.assertTrue(wait_for(lambda: "RESUME" in "".join(lines_of(self.control / ("received-%s.txt" % sid))[-1:]), 10))

        self.stop_lane("cycle1")
        self.assertTrue(wait_for(lambda: self.lane_processes() == [], 10), self.lane_processes())
        self.assertEqual(lines_of(self.calls), [], "nothing in this run needed a person")
        time.sleep(0)


if __name__ == "__main__":
    unittest.main()
