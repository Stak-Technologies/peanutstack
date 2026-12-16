"""lane.sh launcher: argument checks, dry run, prerequisites, and real launches of a stub `claude` in a
private tmux server (startup states, brief delivery, provenance, monitors, the account resolver hook and
the in-lane token validation against a local HTTP stub). No real model is called."""
import http.server
import json
import os
import re
import shutil
import threading
import unittest
from pathlib import Path

from agent_lanes_support import LANE_SH, LaneSandbox, fp, lines_of, wait_for, write_stub_claude

FAST = {"LANE_MODE_TIMEOUT": "10", "LANE_STATUS_TIMEOUT": "10", "LANE_POST_BRIEF_SECS": "2"}
SWEEP = 'for v in $(compgen -e); do case "$v" in CLAUDE*|ANTHROPIC*) unset "$v";; esac; done; unset v'
FAKE_TOKEN_VALUE = "not-a-real-token-" + "0123456789abcdef" * 4


class LaneBase(unittest.TestCase):
    def setUp(self):
        self.box = LaneSandbox()
        self.work = self.box.root / "work dir"
        self.work.mkdir()

    def tearDown(self):
        self.assertEqual(self.box.close(), [], "processes survived the test")

    def lane(self, *args, env=None, timeout=90):
        return self.box.run([LANE_SH, *args], extra_env=env, timeout=timeout)

    def stub_env(self, control=None, **extra):
        stub, self.control = write_stub_claude(self.box, control)
        return dict(FAST, LANE_CLAUDE_BIN=str(stub), **extra)

    def resolver(self, body):
        path = self.box.root / "resolver.sh"
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path

    def launch_record(self, session_id=None):
        files = sorted(self.control.glob("launch-*.json"))
        if session_id:
            files = [f for f in files if f.name == "launch-%s.json" % session_id]
        return json.loads(files[-1].read_text()) if files else None


class Arguments(LaneBase):
    def test_required_and_invalid_values_refused_before_tmux(self):
        cases = [
            ([], "--session is required"),
            (["--session", "a"], "--worktree is required"),
            (["--session", "a b", "--worktree", "."], "INVALID-SESSION"),
            (["--session", "x" * 61, "--worktree", "."], "INVALID-SESSION"),
            (["--session", "a", "--worktree", ".", "--account", ".."], "INVALID-ACCOUNT"),
            (["--session", "a", "--worktree", ".", "--account", ""], "empty label"),
            (["--session", "a", "--worktree", ".", "--model", "m;rm"], "INVALID-MODEL"),
            (["--session", "a", "--worktree", ".", "--effort", "huge"], "INVALID-EFFORT"),
            (["--session", "a", "--worktree", ".", "--resume", "../x"], "INVALID-RESUME"),
            (["--session", "a", "--worktree", "/nonexistent-dir-xyz"], "INVALID-WORKTREE"),
            (["--session", "a", "--worktree", ".", "--prompt-file", "/nonexistent"], "INVALID-PROMPT"),
            (["--session", "a", "--worktree", ".", "--bogus"], "unknown argument"),
        ]
        for args, needle in cases:
            with self.subTest(args=args):
                out = self.lane(*args)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn(needle, out.stderr)
        self.assertEqual(self.box.sessions(), set())

    def test_help_prints_usage_and_exits_zero(self):
        out = self.lane("--help")
        self.assertEqual(out.returncode, 0)
        self.assertIn("lane.sh --session <slug> --worktree <path>", out.stdout)

    def test_account_without_resolver_is_refused(self):
        out = self.lane("--session", "acct", "--worktree", str(self.work), "--account", "work")
        self.assertEqual(out.returncode, 6, out.stderr)
        self.assertIn("LANE_ACCOUNT_RESOLVER", out.stderr)

    def test_tmux_absent_is_its_own_message(self):
        bin_dir = self.box.root / "bin"
        bin_dir.mkdir()
        for tool in ("jq", "shasum", "perl", "uuidgen", "tr", "cut", "sed", "dirname", "mkdir", "chmod", "date",
                     "cat", "python3", "readlink", "basename"):
            found = shutil.which(tool)
            if found:
                (bin_dir / tool).symlink_to(found)
        out = self.lane("--session", "notmux", "--worktree", str(self.work), env={"PATH": str(bin_dir)})
        self.assertEqual(out.returncode, 4, out.stderr)
        self.assertIn("NO-TMUX", out.stderr)


class DryRun(LaneBase):
    def test_dry_run_starts_no_tmux_and_prints_the_lane_script(self):
        out = self.lane("--session", "dry1", "--worktree", str(self.work), "--model", "opus", "--effort", "high",
                        "--dry-run", env=self.stub_env())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("DRY-RUN", out.stdout)
        self.assertIn(SWEEP, out.stdout)
        self.assertIn("--permission-mode auto", out.stdout)
        self.assertIn("--model opus", out.stdout)
        self.assertIn("--effort high", out.stdout)
        self.assertIn("--session-id", out.stdout)
        self.assertNotIn("OAUTH_TOKEN_FILE_DESCRIPTOR=3", out.stdout)
        self.assertEqual(self.box.sessions(), set())
        self.assertFalse((self.box.home / "state" / "dry1.json").exists())

    def test_dry_run_shows_the_brief_and_keeps_path_out_of_the_monitor_lines(self):
        brief = self.box.root / "brief.md"
        brief.write_text("Split cart.py.\nKeep behaviour.\n")
        out = self.lane("--session", "dry2", "--worktree", str(self.work), "--prompt-file", str(brief), "--monitors",
                        "--dry-run", env=self.stub_env(PATH=os.environ["PATH"] + ":/private/demo/bin"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Split cart.py. Keep behaviour.", out.stdout)
        self.assertNotIn("/private/demo/bin", out.stdout)
        self.assertIn("PATH=<your PATH>", out.stdout)

    def test_dry_run_with_account_names_the_resolver_never_a_token(self):
        res = self.resolver("echo %s" % FAKE_TOKEN_VALUE)
        out = self.lane("--session", "dry2", "--worktree", str(self.work), "--account", "work", "--dry-run",
                        env=self.stub_env(LANE_ACCOUNT_RESOLVER=str(res), LANE_VALIDATE_URL="http://127.0.0.1:9/v"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(str(res), out.stdout)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR=3 exec", out.stdout)
        self.assertNotIn(FAKE_TOKEN_VALUE, out.stdout + out.stderr)
        script = out.stdout.split("lane script (bash -c):", 1)[1]
        self.assertLess(script.index("count-tokens"), script.index('echo "OK '))

    def test_validate_url_override_only_for_loopback_or_test_net(self):
        res = self.resolver("echo %s" % FAKE_TOKEN_VALUE)
        for url, ok in (("http://127.0.0.1:8080/x", True), ("http://192.0.2.7/x", True),
                        ("https://example.com/x", False), ("http://10.0.0.1/x", False)):
            with self.subTest(url=url):
                out = self.lane("--session", "dry3", "--worktree", str(self.work), "--account", "work", "--dry-run",
                                env=self.stub_env(LANE_ACCOUNT_RESOLVER=str(res), LANE_VALIDATE_URL=url))
                self.assertEqual(out.returncode == 0, ok, out.stderr)

    def test_overrides_are_announced(self):
        out = self.lane("--session", "dry4", "--worktree", str(self.work), "--dry-run",
                        env=self.stub_env(LANE_MODE_TIMEOUT="7"))
        self.assertIn("overrides active:", out.stdout)
        self.assertIn("LANE_MODE_TIMEOUT=7", out.stdout)


class Launch(LaneBase):
    def test_fresh_lane_comes_up_in_auto_with_provenance(self):
        out = self.lane("--session", "up1", "--worktree", str(self.work), env=self.stub_env())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MODE-OK: auto", out.stdout)
        self.assertIn("up1", self.box.sessions())
        state = json.loads((self.box.home / "state" / "up1.json").read_text())
        self.assertEqual(state["account"], "default")
        self.assertEqual(state["token_fp"], "none")
        self.assertEqual(state["worktree"], os.path.realpath(self.work))
        log = Path(state["log"])
        self.assertEqual(log, self.box.home / "logs" / "up1.log")
        self.assertTrue(any(re.match(r"^\[lane\] account=default token_fp=none auth=cli-default validated=none "
                                     r"asserted=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", ln) for ln in lines_of(log)))
        record = self.launch_record()
        self.assertIn("--session-id", record["argv"])
        self.assertEqual(record["argv"][record["argv"].index("--session-id") + 1], state["runtime_id"])
        self.assertEqual(record["inherited"], ["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"])
        self.assertEqual(record["cwd"], os.path.realpath(self.work))
        self.assertFalse(list((self.box.home / "state").glob("*.status")))

    def test_existing_session_is_left_alone(self):
        self.box.new_session("busy", "sleep 300")
        out = self.lane("--session", "busy", "--worktree", str(self.work), env=self.stub_env())
        self.assertEqual(out.returncode, 0)
        self.assertIn("already running", out.stdout)
        self.assertIsNone(self.launch_record())

    def test_resume_passes_the_id_and_no_new_session_id(self):
        rid = "0b1e2c3d-0000-4000-8000-000000000001"
        out = self.lane("--session", "res1", "--worktree", str(self.work), "--resume", rid, env=self.stub_env())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        argv = self.launch_record(rid)["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], rid)
        self.assertNotIn("--session-id", argv)

    def test_brief_is_sent_after_mode_ok(self):
        brief = self.box.root / "brief.md"
        brief.write_text("Do the task.\nThen report.\n")
        out = self.lane("--session", "brief1", "--worktree", str(self.work), "--prompt-file", str(brief),
                        env=self.stub_env())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        sid = json.loads((self.box.home / "state" / "brief1.json").read_text())["runtime_id"]
        received = wait_for(lambda: lines_of(self.control / ("received-%s.txt" % sid)))
        self.assertEqual(received, ["Do the task. Then report."])
        self.assertLess(out.stdout.index("MODE-OK"), out.stdout.index("brief sent"))

    def test_trust_gate_fails_and_kills_the_session(self):
        out = self.lane("--session", "trust1", "--worktree", str(self.work), env=self.stub_env({"start": "trust"}))
        self.assertEqual(out.returncode, 20, out.stdout + out.stderr)
        self.assertIn("TRUST-GATE", out.stderr)
        self.assertNotIn("trust1", self.box.sessions())

    def test_usage_limit_at_startup(self):
        out = self.lane("--session", "lim1", "--worktree", str(self.work), env=self.stub_env({"start": "usage"}))
        self.assertEqual(out.returncode, 23, out.stdout + out.stderr)
        self.assertNotIn("lim1", self.box.sessions())

    def test_replayed_limit_on_resume_is_history(self):
        out = self.lane("--session", "lim2", "--worktree", str(self.work), "--resume", "0b1e2c3d-0000-4000-8000-000000000002",
                        env=self.stub_env({"start": "usage"}))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("REPLAYED HISTORY", out.stdout)

    def test_live_warning_on_resume_is_not_history(self):
        out = self.lane("--session", "auth1", "--worktree", str(self.work), "--resume", "0b1e2c3d-0000-4000-8000-000000000003",
                        env=self.stub_env({"start": "auth"}))
        self.assertEqual(out.returncode, 22, out.stdout + out.stderr)

    def test_lane_not_in_auto_is_mode_fail(self):
        stub_env = self.stub_env()
        manual = self.box.root / "manual-claude"
        manual.write_text('#!/bin/sh\nexec %s "$@" --permission-mode manual\n' % stub_env["LANE_CLAUDE_BIN"])
        manual.chmod(0o755)
        stub_env["LANE_CLAUDE_BIN"] = str(manual)
        out = self.lane("--session", "man1", "--worktree", str(self.work), env=stub_env)
        self.assertEqual(out.returncode, 21, out.stdout + out.stderr)
        self.assertIn("MANUAL", out.stderr)
        self.assertNotIn("man1", self.box.sessions())

    def test_monitors_start_and_a_later_failure_takes_them_down_first(self):
        brief = self.box.root / "brief.md"
        brief.write_text("go")
        out = self.lane("--session", "mon1", "--worktree", str(self.work), "--monitors", "--prompt-file", str(brief),
                        env=self.stub_env({"after_brief": "auth"}))
        self.assertEqual(out.returncode, 22, out.stdout + out.stderr)
        self.assertIn("monitors up", out.stdout)
        self.assertIn("monitors 'mon1-dog' and 'mon1-mon' stopped", out.stderr)
        self.assertIn("the brief HAD been sent", out.stderr)
        self.assertEqual(self.box.sessions() & {"mon1", "mon1-mon", "mon1-dog"}, set())

    def test_monitors_run_with_the_launchers_settings(self):
        out = self.lane("--session", "mon2", "--worktree", str(self.work), "--monitors",
                        env=self.stub_env(NOTIFY_COMMAND="/bin/echo hi"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue({"mon2", "mon2-mon", "mon2-dog"} <= self.box.sessions())
        atm_log = self.box.home / "logs" / "mon2.atm.log"
        self.assertTrue(wait_for(lambda: "START" in atm_log.read_text() if atm_log.exists() else False, 15))
        ps = self.box.tmux("list-panes", "-a", "-F", "#{session_name} #{pane_start_command}").stdout
        self.assertIn("NOTIFY_COMMAND=", ps)
        self.assertIn("LANES_HOME=", ps)


class ValidationStub(http.server.BaseHTTPRequestHandler):
    code = 200
    seen = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        ValidationStub.seen.append({"auth": self.headers.get("Authorization", ""), "body": self.rfile.read(length)})
        body = {401: b'{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}',
                403: b'{"type":"error","error":{"type":"permission_error","message":"no"}}'}.get(self.code, b'{"input_tokens":1}')
        self.send_response(self.code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Account(LaneBase):
    def setUp(self):
        super().setUp()
        ValidationStub.seen = []
        self.server = http.server.HTTPServer(("127.0.0.1", 0), ValidationStub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/v1/messages/count_tokens" % self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        super().tearDown()

    def account_env(self, resolver_body, code=200, **extra):
        ValidationStub.code = code
        return self.stub_env(LANE_ACCOUNT_RESOLVER=str(self.resolver(resolver_body)), LANE_VALIDATE_URL=self.url, **extra)

    def assert_no_token_anywhere(self, out):
        texts = [out.stdout, out.stderr]
        for path in list((self.box.home).rglob("*")) + list(self.control.glob("*")):
            if path.is_file():
                texts.append(path.read_text(errors="replace"))
        for text in texts:
            self.assertNotIn(FAKE_TOKEN_VALUE, text)

    def test_valid_token_reaches_claude_on_fd_3_only(self):
        out = self.lane("--session", "acc1", "--worktree", str(self.work), "--account", "work",
                        env=self.account_env('[ "$1" = work ] && echo %s' % FAKE_TOKEN_VALUE))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        record = self.launch_record()
        self.assertEqual(record["token_fp"], fp(FAKE_TOKEN_VALUE))
        self.assertEqual(record["inherited"], ["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS",
                                               "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"])
        self.assertNotIn(FAKE_TOKEN_VALUE, " ".join(record["argv"]))
        state = json.loads((self.box.home / "state" / "acc1.json").read_text())
        self.assertEqual((state["account"], state["token_fp"], state["validated"]), ("work", fp(FAKE_TOKEN_VALUE), "count-tokens:200"))
        self.assertEqual(ValidationStub.seen[0]["auth"], "Bearer " + FAKE_TOKEN_VALUE)
        self.assertNotIn(FAKE_TOKEN_VALUE, self.box.capture("acc1"))
        self.assert_no_token_anywhere(out)

    def test_rejected_token_never_starts_claude(self):
        out = self.lane("--session", "acc2", "--worktree", str(self.work), "--account", "work",
                        env=self.account_env("echo %s" % FAKE_TOKEN_VALUE, code=401))
        self.assertEqual(out.returncode, 22, out.stdout + out.stderr)
        self.assertIsNone(self.launch_record())
        self.assertIn("len=%d" % len(FAKE_TOKEN_VALUE), out.stderr)
        self.assert_no_token_anywhere(out)

    def test_forbidden_token(self):
        out = self.lane("--session", "acc3", "--worktree", str(self.work), "--account", "work",
                        env=self.account_env("echo %s" % FAKE_TOKEN_VALUE, code=403))
        self.assertEqual(out.returncode, 24, out.stdout + out.stderr)
        self.assertIsNone(self.launch_record())

    def test_no_verdict_warns_and_launches_unless_required(self):
        env = self.account_env("echo %s" % FAKE_TOKEN_VALUE, code=503)
        out = self.lane("--session", "acc4", "--worktree", str(self.work), "--account", "work", env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("NOT validated", out.stdout)
        self.assertEqual(json.loads((self.box.home / "state" / "acc4.json").read_text())["validated"], "unreachable")
        env["LANE_REQUIRE_VALIDATED"] = "1"
        out = self.lane("--session", "acc5", "--worktree", str(self.work), "--account", "work", env=env)
        self.assertEqual(out.returncode, 25, out.stdout + out.stderr)

    def test_resolver_failure_and_empty_token(self):
        out = self.lane("--session", "acc6", "--worktree", str(self.work), "--account", "work",
                        env=self.account_env("exit 3"))
        self.assertEqual(out.returncode, 11, out.stdout + out.stderr)
        out = self.lane("--session", "acc7", "--worktree", str(self.work), "--account", "work",
                        env=self.account_env("printf ''"))
        self.assertEqual(out.returncode, 12, out.stdout + out.stderr)
        self.assertIsNone(self.launch_record())
        self.assertEqual(ValidationStub.seen, [])

    def curl_spy_path(self):
        """A PATH whose first `curl` records each call, then runs the real curl."""
        bin_dir = self.box.root / "spy-bin"
        bin_dir.mkdir(exist_ok=True)
        self.curl_calls = self.box.root / "curl-calls"
        spy = bin_dir / "curl"
        spy.write_text('#!/bin/sh\necho called >> "%s"\nexec "%s" "$@"\n' % (self.curl_calls, shutil.which("curl")))
        spy.chmod(0o755)
        return str(bin_dir) + os.pathsep + os.environ["PATH"]

    def test_default_launch_makes_no_token_request_and_records_skipped(self):
        ValidationStub.code = 200
        env = self.stub_env(LANE_ACCOUNT_RESOLVER=str(self.resolver("echo %s" % FAKE_TOKEN_VALUE)),
                            PATH=self.curl_spy_path())
        dry = self.lane("--session", "acc9", "--worktree", str(self.work), "--account", "work", "--dry-run", env=env)
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        script = dry.stdout.split("lane script (bash -c):", 1)[1]
        self.assertNotIn("count-tokens", script)
        self.assertNotIn("curl", script)
        self.assertIn("vr=skipped", script)
        out = self.lane("--session", "acc9", "--worktree", str(self.work), "--account", "work", env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("token check with the server is off", out.stdout)
        self.assertTrue(any(re.match(r"^\[lane\] account=work token_fp=%s auth=oauth_token validated=skipped asserted=" % fp(FAKE_TOKEN_VALUE), ln)
                            for ln in out.stdout.splitlines()), out.stdout)
        self.assertEqual(json.loads((self.box.home / "state" / "acc9.json").read_text())["validated"], "skipped")
        self.assertEqual(self.launch_record()["token_fp"], fp(FAKE_TOKEN_VALUE))
        self.assertEqual(ValidationStub.seen, [])
        self.assertFalse(self.curl_calls.exists(), "curl was run although the token check is off")
        self.assert_no_token_anywhere(out)

    def test_validate_token_opt_in_checks_through_the_seam(self):
        env = self.account_env("echo %s" % FAKE_TOKEN_VALUE, LANE_VALIDATE_TOKEN="1", PATH=self.curl_spy_path())
        out = self.lane("--session", "acc10", "--worktree", str(self.work), "--account", "work", env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("LANE_VALIDATE_TOKEN=1", out.stdout)
        self.assertEqual(json.loads((self.box.home / "state" / "acc10.json").read_text())["validated"], "count-tokens:200")
        self.assertEqual(len(ValidationStub.seen), 1)
        self.assertTrue(self.curl_calls.exists())

    def test_require_validated_without_opt_in_is_refused(self):
        env = self.stub_env(LANE_ACCOUNT_RESOLVER=str(self.resolver("echo %s" % FAKE_TOKEN_VALUE)),
                            LANE_REQUIRE_VALIDATED="1")
        out = self.lane("--session", "acc11", "--worktree", str(self.work), "--account", "work", env=env)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("INVALID-OVERRIDE", out.stderr)
        self.assertIn("LANE_VALIDATE_TOKEN=1", out.stderr)
        self.assertIsNone(self.launch_record())
        self.assertEqual(self.box.sessions(), set())
        self.assertEqual(ValidationStub.seen, [])

    def test_bad_validate_token_value_is_refused(self):
        res = str(self.resolver("echo %s" % FAKE_TOKEN_VALUE))
        for value in ("yes", "2", "true"):
            with self.subTest(value=value):
                out = self.lane("--session", "acc12", "--worktree", str(self.work), "--account", "work",
                                env=self.stub_env(LANE_ACCOUNT_RESOLVER=res, LANE_VALIDATE_TOKEN=value))
                self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
                self.assertIn("LANE_VALIDATE_TOKEN must be 1 or 0", out.stderr)
        self.assertEqual(self.box.sessions(), set())
        self.assertEqual(ValidationStub.seen, [])

    def test_xtrace_prints_no_token(self):
        env = self.account_env("echo %s" % FAKE_TOKEN_VALUE)
        out = self.box.run(["bash", "-x", LANE_SH, "--session", "acc8", "--worktree", str(self.work),
                            "--account", "work"], extra_env=env, timeout=90)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assert_no_token_anywhere(out)


class ShippedScript(unittest.TestCase):
    def test_never_enables_xtrace(self):
        text = LANE_SH.read_text()
        self.assertIn("set +x", text)
        self.assertNotRegex(text, r"(?m)^\s*set -[a-wyz]*x|set -o xtrace")


if __name__ == "__main__":
    unittest.main()
