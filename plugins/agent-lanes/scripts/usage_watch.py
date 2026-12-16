#!/usr/bin/env python3
"""usage_watch.py: notify when an account's subscription usage crosses a threshold (default 90%).

Reads the per-session records statusline_record.sh writes (it runs as the CLI's statusLine command), keeps
the sessions that run in a lane.sh lane whose provenance record names --account (lanes launched without
--account are recorded as "default"), and notifies once per 5-hour window when five_hour_pct >= threshold
and once per 7-day window when seven_day_pct >= threshold.

The reading is the highest value across the account's feeders within the current reset window: an idle
session re-emits its last snapshot with a fresh write time, so a lower value in the same window is stale,
not a drop. With no fresh record for --blind-secs while one of the account's lanes is alive, it logs
BLIND once per episode and does not notify.

  usage_watch.py --account LABEL [--threshold 90] [--interval 60] [--once] [--log FILE] [--dry-notify]
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lanes_common import lanes_home, notify  # noqa: E402


def tmux_session_of(pane):
    if not pane:
        return None
    r = subprocess.run(["tmux", "display-message", "-p", "-t", pane, "#S"], capture_output=True, text=True)
    return (r.stdout.strip() or None) if r.returncode == 0 else None


def lane_accounts(state_dir):
    out = {}
    for path in glob.glob(os.path.join(state_dir, "*.json")):
        try:
            with open(path) as f:
                record = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("session") and record.get("account"):
            out[record["session"]] = record["account"]
    return out


def live_tmux_sessions():
    r = subprocess.run(["tmux", "list-sessions", "-F", "#S"], capture_output=True, text=True)
    return set(r.stdout.split()) if r.returncode == 0 else set()


def window_high(recs, pct_key, reset_key, now, carry=None):
    """(pct, resets_at, record) of the highest reading in the account's current window, or None.

    Usage never falls within one window, so every record whose window has not reset yet belongs to the
    current window and the max over those is the reading, however old the record. A record whose
    resets_at has passed is ignored. `carry` is the best reading from earlier ticks, so a feeder whose
    record goes away cannot lower the reading either."""
    cands = [(r[pct_key], r[reset_key], r) for r in recs
             if r.get(pct_key) is not None and r.get(reset_key) and r[reset_key] > now]
    if carry and carry[1] > now:
        cands.append(carry)
    return max(cands, key=lambda c: (c[0], c[2].get("ts", 0))) if cands else None


def sample(record_dir, state_dir, account, fresh_secs, now, carry5=None, carry7=None):
    """(five_hour, seven_day, fresh, lanes_alive) for `account`."""
    accounts = lane_accounts(state_dir)
    lanes_alive = any(s in live_tmux_sessions() for s, a in accounts.items() if a == account)
    recs, fresh = [], False
    for path in glob.glob(os.path.join(record_dir, "*.json")):
        try:
            with open(path) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        session = tmux_session_of(rec.get("tmux_pane"))
        if accounts.get(session) != account:
            continue
        rec["lane"] = session
        recs.append(rec)
        if now - rec.get("ts", 0) <= fresh_secs and rec.get("five_hour_pct") is not None:
            fresh = True
    return (window_high(recs, "five_hour_pct", "five_hour_resets_at", now, carry5),
            window_high(recs, "seven_day_pct", "seven_day_resets_at", now, carry7),
            fresh, lanes_alive)


class Watcher:
    """One account's watch state across ticks: the windows already notified for, and the carried highs."""

    def __init__(self, account, threshold, fresh_secs, blind_secs, record_dir, state_dir, notify, out):
        self.account, self.threshold = account, threshold
        self.fresh_secs, self.blind_secs = fresh_secs, blind_secs
        self.record_dir, self.state_dir = record_dir, state_dir
        self.notify, self.out = notify, out
        self.alerted_window = self.alerted_week = None
        self.carry5 = self.carry7 = None
        self.last_seen = time.time()
        self.blind_said = False

    def say(self, text):
        print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), text), file=self.out, flush=True)

    def tick(self, now):
        five, seven, fresh, lanes_alive = sample(self.record_dir, self.state_dir, self.account, self.fresh_secs,
                                                 now, self.carry5, self.carry7)
        self.carry5, self.carry7 = five or self.carry5, seven or self.carry7
        name = self.account
        if fresh and not five:
            self.last_seen, self.blind_said = now, False
            self.say("%s 5h window reset; no reading in the new window yet" % name)
        elif fresh:
            self.last_seen, self.blind_said = now, False
            pct, reset, rec = five
            reset_s = datetime.fromtimestamp(reset).strftime("%H:%M")
            self.say("%s 5h=%.0f%% resets=%s 7d=%s via=%s age=%.0fs"
                     % (name, pct, reset_s, seven[0] if seven else None, rec["lane"], now - rec["ts"]))
            if pct >= self.threshold and reset != self.alerted_window:
                self.notify("%s 5-hour limit at %.0f%% (resets %s). Lanes stop at 100%%; pause them or wait for the reset." % (name, pct, reset_s))
                self.alerted_window = reset
            if seven and seven[0] >= self.threshold and seven[1] != self.alerted_week:
                week_s = datetime.fromtimestamp(seven[1]).strftime("%a %H:%M")
                self.notify("%s weekly limit at %.0f%% (resets %s). Lanes stop at 100%%." % (name, seven[0], week_s))
                self.alerted_week = seven[1]
        else:
            self.say("%s no fresh record (lanes_alive=%s, last seen %.0fs ago)" % (name, lanes_alive, now - self.last_seen))
            if lanes_alive and now - self.last_seen > self.blind_secs and not self.blind_said:
                self.say("BLIND (not notified): no usage reading for %s for %.0f min while its lanes run"
                         % (name, (now - self.last_seen) / 60))
                self.blind_said = True


def main(argv=None):
    home = lanes_home()
    ap = argparse.ArgumentParser(description="Notify when an account's usage crosses a threshold.")
    ap.add_argument("--account", required=True, help="the label lane.sh recorded; 'default' for lanes without --account")
    ap.add_argument("--threshold", type=float, default=90.0)
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--fresh-secs", type=int, default=600)
    ap.add_argument("--blind-secs", type=int, default=1200)
    ap.add_argument("--record-dir", default=os.environ.get("LANES_USAGE_DIR") or os.path.join(home, "usage"))
    ap.add_argument("--state-dir", default=os.path.join(home, "state"))
    ap.add_argument("--log", help="append samples here instead of stdout")
    ap.add_argument("--once", action="store_true", help="one sample, then exit")
    ap.add_argument("--dry-notify", action="store_true", help="print notifications instead of sending them")
    a = ap.parse_args(argv)
    out = open(a.log, "a") if a.log else sys.stdout

    def send(message):
        if a.dry_notify:
            print("NOTIFY(dry): %s" % message, file=out, flush=True)
        else:
            notify(message, "usage-watch", a.account)

    watcher = Watcher(a.account, a.threshold, a.fresh_secs, a.blind_secs, a.record_dir, a.state_dir, send, out)
    while True:
        watcher.tick(time.time())
        if a.once:
            return 0
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
