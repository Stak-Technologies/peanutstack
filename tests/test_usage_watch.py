"""usage_watch.py and statusline_record.sh. Real scripts, real tmux panes on a private server,
records in temp dirs. Multi-tick cases drive one Watcher in process with explicit clock values."""
import json
import os
import subprocess
import sys
import time
import unittest

from agent_lanes_support import STATUSLINE, USAGE_WATCH, LaneSandbox, lines_of, write_notifier

sys.path.insert(0, str(USAGE_WATCH.parent))
import usage_watch as uw  # noqa: E402


def rl(pct, reset=None, seven=40, seven_reset=None):
    now = int(time.time())
    return {"five_hour": {"used_percentage": pct, "resets_at": reset or now + 3600},
            "seven_day": {"used_percentage": seven, "resets_at": seven_reset or now + 86400}}


class Base(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()
        self.rec = self.box.root / "rec"
        self.state = self.box.root / "state"
        self.state.mkdir()

    def tearDown(self):
        self.assertEqual(self.box.close(), [])

    def record(self, payload, pane="", rec=None):
        env = {"LANES_USAGE_DIR": str(rec or self.rec), "TMUX_PANE": pane}
        return self.box.run(["bash", STATUSLINE], input=json.dumps(payload), extra_env=env)

    def lane(self, name, account="acctA"):
        self.box.new_session(name, "sleep 300")
        pane = self.box.tmux("display-message", "-p", "-t", "=%s:" % name, "#{pane_id}", check=True).stdout.strip()
        (self.state / ("%s.json" % name)).write_text(json.dumps({"session": name, "account": account}))
        return pane

    def watch(self, account="acctA", *extra):
        return self.box.run([sys.executable, USAGE_WATCH, "--account", account, "--once", "--dry-notify",
                             "--record-dir", self.rec, "--state-dir", self.state, *extra]).stdout

    def age(self, sid, secs):
        f = self.rec / ("%s.json" % sid)
        d = json.loads(f.read_text())
        d["ts"] -= secs
        f.write_text(json.dumps(d))


class StatuslineRecord(Base):
    def test_writes_a_record_and_prints_nothing(self):
        out = self.record({"session_id": "s1", "cwd": "/x", "rate_limits": rl(42)}, "%9")
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        d = json.loads((self.rec / "s1.json").read_text())
        self.assertEqual((d["five_hour_pct"], d["tmux_pane"], d["seven_day_pct"]), (42, "%9", 40))
        self.assertNotIn("cwd", d)

    def test_skips_without_rate_limits(self):
        out = self.record({"session_id": "s2", "cwd": "/x"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertFalse((self.rec / "s2.json").exists())

    def test_rejects_a_path_like_session_id(self):
        self.record({"session_id": "../evil", "rate_limits": rl(1)})
        self.assertFalse(self.rec.exists() and list(self.rec.iterdir()))

    def test_default_dir_is_under_lanes_home(self):
        out = self.box.run(["bash", STATUSLINE], input=json.dumps({"session_id": "s3", "rate_limits": rl(5)}))
        self.assertEqual(out.returncode, 0)
        self.assertTrue((self.box.home / "usage" / "s3.json").exists())


class OneShot(Base):
    def test_notify_at_threshold_for_the_matching_account(self):
        pane = self.lane("uw-a")
        self.record({"session_id": "a", "rate_limits": rl(96)}, pane)
        out = self.watch()
        self.assertIn("5h=96%", out)
        self.assertIn("NOTIFY(dry): acctA 5-hour limit at 96%", out)
        self.assertRegex(out, r"(?m)^NOTIFY\(dry\): acctA 5-hour limit at 96% \(resets \d\d:\d\d\)\. "
                              r"Lanes stop at 100%; pause them or wait for the reset\.$")

    def test_below_threshold_and_default_threshold(self):
        pane = self.lane("uw-b")
        self.record({"session_id": "a", "rate_limits": rl(89)}, pane)
        self.assertNotIn("NOTIFY", self.watch())
        self.record({"session_id": "a", "rate_limits": rl(90)}, pane)
        self.assertIn("NOTIFY(dry): acctA 5-hour limit at 90%", self.watch())

    def test_other_account_is_ignored(self):
        pane = self.lane("uw-c")
        self.record({"session_id": "a", "rate_limits": rl(99)}, pane)
        out = self.watch("acctB")
        self.assertIn("no fresh record", out)
        self.assertNotIn("NOTIFY", out)

    def test_blind_is_logged_never_notified(self):
        self.lane("uw-d")
        self.rec.mkdir()
        out = self.watch("acctA", "--blind-secs", "-1")
        self.assertIn("BLIND (not notified)", out)
        self.assertNotIn("NOTIFY(", out)

    def test_weekly_limit(self):
        pane = self.lane("uw-e")
        self.record({"session_id": "a", "rate_limits": rl(20, seven=91)}, pane)
        out = self.watch()
        self.assertIn("NOTIFY(dry): acctA weekly limit at 91%", out)
        self.assertNotIn("5-hour limit", out)
        self.assertRegex(out, r"(?m)^NOTIFY\(dry\): acctA weekly limit at 91% \(resets \S+ \d\d:\d\d\)\. "
                              r"Lanes stop at 100%\.$")

    def test_stale_record_is_not_used(self):
        pane = self.lane("uw-f")
        self.record({"session_id": "a", "rate_limits": rl(99)}, pane)
        self.age("a", 3600)
        self.assertIn("no fresh record", self.watch())

    def test_stale_lower_reemission_cannot_mask_a_higher_reading(self):
        hot, idle = self.lane("uw-hot"), self.lane("uw-idle")
        reset = int(time.time()) + 3600
        self.record({"session_id": "hot", "rate_limits": rl(97, reset)}, hot)
        self.age("hot", 900)
        self.record({"session_id": "idle", "rate_limits": rl(20, reset)}, idle)
        out = self.watch()
        self.assertIn("5h=97%", out)
        self.assertIn("NOTIFY(dry): acctA 5-hour limit at 97%", out)

    def test_genuine_drop_after_reset(self):
        old, new = self.lane("uw-old"), self.lane("uw-new")
        now = int(time.time())
        self.record({"session_id": "old", "rate_limits": rl(96, now - 60)}, old)
        self.record({"session_id": "new", "rate_limits": rl(5, now + 5 * 3600)}, new)
        out = self.watch()
        self.assertIn("5h=5%", out)
        self.assertIn("via=uw-new", out)
        self.assertNotIn("NOTIFY", out)

    def test_max_per_limit_across_feeders_of_one_account(self):
        p1, p2, p3 = self.lane("uw-f1"), self.lane("uw-f2"), self.lane("uw-f3")
        other = self.lane("uw-x", account="acctB")
        reset = int(time.time()) + 3600
        self.record({"session_id": "f1", "rate_limits": rl(30, reset, seven=12)}, p1)
        self.record({"session_id": "f2", "rate_limits": rl(55, reset, seven=10)}, p2)
        self.record({"session_id": "f3", "rate_limits": rl(41, reset, seven=15)}, p3)
        self.record({"session_id": "x", "rate_limits": rl(99, reset, seven=99)}, other)
        out = self.watch()
        self.assertIn("5h=55%", out)
        self.assertIn("7d=15 ", out)
        self.assertNotIn("NOTIFY", out)


class Windows(Base):
    """The notify-once-per-window rule over several ticks of one Watcher."""

    def setUp(self):
        super().setUp()
        self.pane = self.lane("uw-w")
        self.sent = []
        self.saved_env = dict(os.environ)
        os.environ["TMUX_TMPDIR"] = self.box.env["TMUX_TMPDIR"]
        os.environ.pop("TMUX", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        super().tearDown()

    def watcher(self, threshold=90.0):
        return uw.Watcher("acctA", threshold=threshold, fresh_secs=600, blind_secs=1200, record_dir=str(self.rec),
                          state_dir=str(self.state), notify=self.sent.append, out=open(os.devnull, "w"))

    def put(self, pct, reset, seven=10, seven_reset=None, ts=None):
        self.record({"session_id": "w", "rate_limits": rl(pct, reset, seven, seven_reset)}, self.pane)
        if ts is not None:
            f = self.rec / "w.json"
            d = json.loads(f.read_text())
            d["ts"] = ts
            f.write_text(json.dumps(d))

    def test_five_hour_window_rearms_after_reset(self):
        w = self.watcher()
        t0 = int(time.time())
        r1 = t0 + 3600
        self.put(80, r1, ts=t0)
        w.tick(t0)
        self.assertEqual(self.sent, [], "below threshold")
        self.put(92, r1, ts=t0 + 60)
        w.tick(t0 + 60)
        self.assertEqual(len(self.sent), 1, "crossing notifies once")
        self.put(97, r1, ts=t0 + 120)
        w.tick(t0 + 120)
        self.assertEqual(len(self.sent), 1, "staying above does not repeat")
        r2 = r1 + 5 * 3600
        self.put(3, r2, ts=r1 + 10)
        w.tick(r1 + 10)
        self.assertEqual(len(self.sent), 1, "new window starts low")
        self.put(95, r2, ts=r1 + 100)
        w.tick(r1 + 100)
        self.assertEqual(len(self.sent), 2, "re-armed: the new window notifies again")
        self.assertIn("5-hour limit at 95%", self.sent[-1])

    def test_seven_day_window_is_tracked_separately(self):
        w = self.watcher()
        t0 = int(time.time())
        week = t0 + 3 * 86400
        self.put(10, t0 + 3600, seven=91, seven_reset=week, ts=t0)
        w.tick(t0)
        self.put(95, t0 + 3600, seven=93, seven_reset=week, ts=t0 + 60)
        w.tick(t0 + 60)
        kinds = [("weekly" in m, "5-hour" in m) for m in self.sent]
        self.assertEqual(kinds, [(True, False), (False, True)])
        self.put(96, t0 + 3600, seven=99, seven_reset=week, ts=t0 + 120)
        w.tick(t0 + 120)
        self.assertEqual(len(self.sent), 2)

    def test_window_high_carries_until_reset(self):
        now = 1_000_000
        keys = ("five_hour_pct", "five_hour_resets_at")
        low = {"ts": now, "five_hour_pct": 18, "five_hour_resets_at": now + 600}
        carry = (36, now + 600, {"ts": now - 700, "five_hour_pct": 36})
        self.assertEqual(uw.window_high([low], *keys, now, carry)[0], 36)
        self.assertIsNone(uw.window_high([low], *keys, now + 601, carry))
        fresh = {"ts": now + 601, "five_hour_pct": 2, "five_hour_resets_at": now + 601 + 18000}
        self.assertEqual(uw.window_high([low, fresh], *keys, now + 601, carry)[0], 2)


class Notifier(Base):
    def test_notifier_failure_is_logged_not_raised(self):
        pane = self.lane("uw-n")
        self.record({"session_id": "a", "rate_limits": rl(99)}, pane)
        notifier, calls = write_notifier(self.box, fail=True)
        out = self.box.run([sys.executable, USAGE_WATCH, "--account", "acctA", "--once", "--record-dir", self.rec,
                            "--state-dir", self.state], extra_env={"NOTIFY_COMMAND": str(notifier)})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(lines_of(calls)), 1)
        log = (self.box.home / "notifications.log").read_text()
        self.assertIn("acctA 5-hour limit at 99%", log)
        self.assertIn("NOTIFY-FAILED", log)

    def test_missing_notifier_binary_is_logged_not_raised(self):
        pane = self.lane("uw-m")
        self.record({"session_id": "a", "rate_limits": rl(99)}, pane)
        out = self.box.run([sys.executable, USAGE_WATCH, "--account", "acctA", "--once", "--record-dir", self.rec,
                            "--state-dir", self.state], extra_env={"NOTIFY_COMMAND": "/nonexistent/notifier --flag"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("NOTIFY-FAILED", (self.box.home / "notifications.log").read_text())

    def test_default_notifier_only_appends_to_the_log(self):
        pane = self.lane("uw-o")
        self.record({"session_id": "a", "rate_limits": rl(99)}, pane)
        out = self.box.run([sys.executable, USAGE_WATCH, "--account", "acctA", "--once", "--record-dir", self.rec,
                            "--state-dir", self.state])
        self.assertEqual(out.returncode, 0, out.stderr)
        log = (self.box.home / "notifications.log").read_text()
        self.assertIn("usage-watch", log)
        self.assertNotIn("NOTIFY-FAILED", log)


if __name__ == "__main__":
    unittest.main()
