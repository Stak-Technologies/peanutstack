"""The pane-state classifier in lane.sh (classify, classify-live, classify-last-block,
classify-recent-blocks) and the fingerprint helper. Screens are synthesized in agent_lanes_support."""
import subprocess
import unittest

from agent_lanes_support import (FOOTERS, KEYCHAIN_SCREEN, LANE_SH, PERMISSION_SCREEN, TRUST_SCREEN, screen)

ENV = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "LANG": "en_US.UTF-8"}


def lane(cmd, text, *extra):
    data = text.encode() if isinstance(text, str) else text
    out = subprocess.run([str(LANE_SH), cmd, *extra], input=data, capture_output=True, env=ENV, timeout=30)
    assert out.returncode == 0, out.stderr.decode()
    return out.stdout.decode().strip()


def classify(text):
    return lane("classify", text)


def to_raw(text):
    """The same screen as raw pipe-pane bytes: colour escapes, CR + cursor-down line breaks, an OSC title."""
    out = "\x1b]0;claude\x07"
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip(" "))
        body = line.lstrip(" ")
        body = body.replace("⏵⏵", "\x1b[38;5;211m⏵⏵\x1b[39m").replace("❯", "\x1b[2m❯\x1b[22m")
        out += ("\r\x1b[%dC" % indent if indent else "\r") + body + "\x1b[1B"
    return out.encode()


AUTH_LINES = [
    "⏺ Please run /login · API Error: 401 OAuth access token is invalid.",
    "Failed to authenticate. API Error: 401 OAuth access token is invalid.",
    "⚠ Remote managed settings failed to load (authentication rejected (401)) · no remote policy applied",
    "API Error: 401 Invalid API key · Please run /login",
    "OAuth token revoked · Please run /login",
    "Login expired · Please run /login",
    "Not logged in · Please run /login",
    "  ⎿  OAuth token has expired",
]
USAGE_LINES = [
    "You've hit your weekly limit · resets Jan 1, 12am",
    "You've hit your session limit · resets 3pm",
    "  ⎿  You've hit your session limit · resets 3pm",
    "Usage limit reached · continuing automatically when it resets · esc to cancel",
    "Goal paused · usage limit reached · send a message after it resets to continue",
    "⏺ Teammate @builder failed: You've hit your session limit · resets 3pm",
    "⏺ Teamm t @builder fail d: You've hit your session limit · resets 3pm",
]
# Text that only mentions a state, with a healthy auto footer: must stay AUTO.
MENTIONS = [
    "> Handle the session limit case",
    "❯ Note: authentication_error is the JSON type",
    "❯ Please run /login later",
    '⏺ The guide says to search the log for "usage limit reached" and "API Error: 401".',
    "⏺ Resumed: the earlier turn covered what happens when you hit your session limit.",
    "⏺ Updated the table: Please run /login now maps to exit 22",
    "⏺ Summary · API Error: 401 handling is done",
    "  ⎿  notes.md:12: - after a prompt: `⏺ Please run /login · ...`",
    "    You've used 50% of your weekly limit · resets Jan 1 at 12am · /usage-credits to keep going",
    "Approaching your 5-hour usage limit",
    "You've hit your fast limit · fast mode is off",
]


class Classify(unittest.TestCase):
    def test_each_mode_footer(self):
        for cls in FOOTERS:
            with self.subTest(cls=cls):
                self.assertEqual(classify(screen(mode=cls)), cls)
                self.assertEqual(classify(to_raw(screen(mode=cls))), cls)

    def test_redraw_with_dropped_letters_is_still_manual(self):
        text = screen(mode="AUTO").replace(FOOTERS["AUTO"], "⏸ manul mode on")
        self.assertEqual(classify(text), "MANUAL")

    def test_last_mode_line_wins(self):
        self.assertEqual(classify(screen(mode="PLAN") + "\n" + screen(mode="AUTO")), "AUTO")

    def test_trust_gate(self):
        self.assertEqual(classify(TRUST_SCREEN), "TRUST-GATE")
        self.assertEqual(classify(to_raw(TRUST_SCREEN)), "TRUST-GATE")

    def test_trust_gate_outranks_auth_usage_and_mode(self):
        self.assertEqual(classify(TRUST_SCREEN + screen([USAGE_LINES[0], AUTH_LINES[0]])), "TRUST-GATE")

    def test_keychain_prompt_outranks_everything(self):
        self.assertEqual(classify(KEYCHAIN_SCREEN + TRUST_SCREEN + screen()), "KEYCHAIN-PROMPT")
        self.assertEqual(classify("Enter the password to unlock the keychain"), "KEYCHAIN-PROMPT")

    def test_auth_fail_lines(self):
        for line in AUTH_LINES:
            with self.subTest(line=line):
                self.assertEqual(classify(line), "AUTH-FAIL")
                self.assertEqual(classify(screen([line])), "AUTH-FAIL")

    def test_usage_limit_lines(self):
        for line in USAGE_LINES:
            with self.subTest(line=line):
                self.assertEqual(classify(line), "USAGE-LIMIT")
                self.assertEqual(classify(screen([line])), "USAGE-LIMIT")

    def test_raw_auth_fail_with_escapes(self):
        self.assertEqual(classify(to_raw(screen([AUTH_LINES[0]]))), "AUTH-FAIL")

    def test_auth_outranks_usage(self):
        self.assertEqual(classify(screen([USAGE_LINES[0], AUTH_LINES[0]])), "AUTH-FAIL")

    def test_mentions_are_not_states(self):
        for line in MENTIONS:
            with self.subTest(line=line):
                self.assertEqual(classify(screen([line])), "AUTO")

    def test_permission_prompt_has_no_mode_line(self):
        self.assertEqual(classify(PERMISSION_SCREEN), "UNKNOWN")

    def test_unknown(self):
        for text in ("", "Claude Code\n❯ \n", "\x00\x01 garbage \x1b[31m red", "random words only"):
            with self.subTest(text=text):
                self.assertEqual(classify(text), "UNKNOWN")


class ClassifyLive(unittest.TestCase):
    def test_startup_401_with_no_input_box_is_live(self):
        self.assertEqual(lane("classify-live", AUTH_LINES[2] + "\n"), "AUTH-FAIL")

    def test_replayed_history_above_healthy_footer_is_the_footer(self):
        self.assertEqual(lane("classify-live", screen(["  ⎿  You've hit your session limit · resets 3pm"])), "AUTO")
        self.assertEqual(lane("classify-live", screen([AUTH_LINES[0], "⏺ ok, continuing"])), "AUTO")

    def test_column_zero_warning_counts_as_live(self):
        text = screen(["⚠ Usage limit reached · continuing automatically when it resets"])
        self.assertEqual(lane("classify-live", text), "USAGE-LIMIT")

    def test_indented_warning_above_the_input_box_is_not_live(self):
        text = screen(["    ⚠ Usage limit reached · continuing automatically when it resets"])
        self.assertEqual(lane("classify-live", text), "AUTO")

    def test_warning_below_the_last_input_box_counts_as_live(self):
        text = screen() + "\n  ⚠ Usage limit reached · continuing automatically when it resets\n"
        self.assertEqual(lane("classify-live", text), "USAGE-LIMIT")

    def test_limit_in_the_last_lines_is_live(self):
        text = screen() + "\n" + USAGE_LINES[1] + "\n"
        self.assertEqual(lane("classify-live", text), "USAGE-LIMIT")


class LastBlocks(unittest.TestCase):
    def test_401_as_the_last_block(self):
        self.assertEqual(lane("classify-last-block", screen(["⏺ working", AUTH_LINES[0]])), "AUTH-FAIL")

    def test_stale_401_superseded_by_a_newer_block(self):
        self.assertEqual(lane("classify-last-block", screen([AUTH_LINES[0], "⏺ Retried and it worked."])), "UNKNOWN")

    def test_teammate_limit_line(self):
        self.assertEqual(lane("classify-last-block", screen([USAGE_LINES[5]])), "USAGE-LIMIT")

    def test_no_block_at_all(self):
        self.assertEqual(lane("classify-last-block", screen(["plain text"])), "UNKNOWN")

    def test_indented_block_counts(self):
        self.assertEqual(lane("classify-last-block", screen(["  " + AUTH_LINES[0]])), "AUTH-FAIL")

    def test_tool_output_mentioning_401_is_not_the_lanes_words(self):
        body = ["⏺ Bash(grep -r 401 notes.md)", "  ⎿  ⏺ Please run /login · API Error: 401 OAuth access token is invalid."]
        self.assertEqual(lane("classify-last-block", screen(body)), "UNKNOWN")

    def test_tool_call_after_the_error_supersedes_it(self):
        body = [AUTH_LINES[0], "⏺ Read(notes.md)", "  ⎿  Read 3 lines"]
        self.assertEqual(lane("classify-last-block", screen(body)), "UNKNOWN")

    def test_recent_blocks_window(self):
        body = [AUTH_LINES[0], "⏺ one", "⏺ two", "⏺ three"]
        self.assertEqual(lane("classify-recent-blocks", screen(body), "3"), "UNKNOWN")
        self.assertEqual(lane("classify-recent-blocks", screen(body), "4"), "AUTH-FAIL")
        self.assertEqual(lane("classify-recent-blocks", screen(body[:3])), "AUTH-FAIL")


class Fingerprint(unittest.TestCase):
    def test_vectors(self):
        cases = {"abc": "ba7816bf8f01cfea", "abc\n": "ba7816bf8f01cfea", "abc\r\n": "ba7816bf8f01cfea",
                 "": "e3b0c44298fc1c14"}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(lane("fingerprint", value), expected)


if __name__ == "__main__":
    unittest.main()
