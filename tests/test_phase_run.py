"""phase-run skill (agent-lanes): what it names exists in this plugin, it reads only schema-1 plan fields,
its own plan example passes plan-to-prod's real plan_lint.py, and its lane commands work against a stub
`claude` in a private tmux server (no model is called).

PLAN_TO_PROD_DIR: path to a checkout of the public plan-to-prod plugin (the folder holding
skills/dev-plan/). Default: a `plan-to-prod` folder beside this repo. The plan-to-prod tests FAIL, never
skip, when it is missing, and plan_lint.py itself needs PyYAML (it exits 2 without it, which fails too).
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from agent_lanes_support import LaneSandbox, lines_of, wait_for, write_notifier, write_stub_claude

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugins" / "agent-lanes"
SKILL_DIR = PLUGIN / "skills" / "phase-run"
SKILL = SKILL_DIR / "SKILL.md"
LANE_DOC = SKILL_DIR / "lane-runtime.md"
PLAN_TO_PROD = Path(os.environ.get("PLAN_TO_PROD_DIR") or REPO.parent / "plan-to-prod")
DEV_PLAN = PLAN_TO_PROD / "skills" / "dev-plan"
PLAN_LINT = DEV_PLAN / "scripts" / "plan_lint.py"

SCRIPT_NAME_RE = re.compile(r"[\w./${}-]*?([\w-]+\.(?:sh|py))\b")
PLUGIN_ROOT_PATH_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\s`'\")]+)")
EXTERNAL_SCRIPTS = {"plan_lint.py"}
PLAN_FILES = {
    "00-context.md", "01-inventory.md", "02-test-strategy.md", "PLAN.md", "prior-art.md", "verify.md",
    "execution-log.md", "decisions.md", "NEEDS-HUMAN.md", "red_team.yaml", "README.md", "SKILL.md",
}
PLAN_TO_PROD_FILES = {"executing.md"}
PLAN_TO_PROD_SKILL_NAMES = ("dev-plan", "plan-red-team", "release-gate", "grill-me", "prior-art")


def skill_docs():
    return sorted(SKILL_DIR.glob("*.md"))


def all_text():
    return "\n".join(p.read_text(encoding="utf-8") for p in skill_docs())


def paragraphs(text):
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


def section(text, heading):
    match = re.search(r"^## %s[^\n]*\n(.*?)(?=^## |\Z)" % re.escape(heading), text, re.DOTALL | re.MULTILINE)
    return match.group(1) if match else None


def fenced(text, lang):
    return re.findall(r"```%s\n(.*?)```" % lang, text, re.DOTALL)


def require_plan_to_prod(testcase):
    if not PLAN_LINT.is_file():
        testcase.fail("plan-to-prod not found at %s: set PLAN_TO_PROD_DIR to a checkout of the public "
                      "plan-to-prod plugin (the folder holding skills/dev-plan/)" % PLAN_TO_PROD)


def plan_lint_literals():
    """Every string constant in plan_lint.py, plus its named tuples and dicts, by AST (never imported)."""
    tree = ast.parse(PLAN_LINT.read_text(encoding="utf-8"))
    strings, named = set(), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            strings.add(node.value)
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                named[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return strings, named


def yaml_keys(value, under=None):
    keys = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if under != "phase_models":
                keys.add(str(key))
            keys |= yaml_keys(item, key)
    return keys


def template_vocabulary():
    words = set()
    for name in ("00-context.md", "PLAN-lite.md"):
        text = (DEV_PLAN / "templates" / name).read_text(encoding="utf-8")
        front = yaml.safe_load(text.split("---\n")[1])
        words |= set(front)
        for body in fenced(text, "yaml"):
            words |= yaml_keys(yaml.safe_load(body))
    return words


class SkillReferences(unittest.TestCase):
    def test_skill_has_front_matter_named_phase_run(self):
        text = SKILL.read_text(encoding="utf-8")
        front = yaml.safe_load(text.split("---\n")[1])
        self.assertEqual(front["name"], "phase-run")
        self.assertTrue(front["description"].strip())

    def test_every_plugin_root_path_resolves_inside_the_plugin(self):
        found = set()
        for doc in skill_docs():
            for rel in PLUGIN_ROOT_PATH_RE.findall(doc.read_text(encoding="utf-8")):
                target = (PLUGIN / rel).resolve()
                with self.subTest(doc=doc.name, path=rel):
                    self.assertIn(PLUGIN.resolve(), target.parents)
                    self.assertTrue(target.is_file())
                found.add(rel)
        self.assertTrue({"scripts/lane.sh", "scripts/lanes_common.py"} <= found, found)

    def test_every_script_named_is_shipped_or_the_guarded_plan_lint(self):
        shipped = {p.name for p in PLUGIN.rglob("*") if p.is_file() and p.suffix in (".sh", ".py")}
        text = all_text()
        for match in SCRIPT_NAME_RE.finditer(text):
            name, token = match.group(1), match.group(0)
            with self.subTest(token=token):
                if name in EXTERNAL_SCRIPTS:
                    continue
                self.assertIn(name, shipped)
                if "/" in token:
                    self.assertTrue(token.startswith("${CLAUDE_PLUGIN_ROOT}/"), token)

    def test_plan_lint_and_executing_md_appear_only_where_plan_to_prod_is_named(self):
        for doc in skill_docs():
            for para in paragraphs(doc.read_text(encoding="utf-8")):
                if "plan_lint.py" in para or "executing.md" in para:
                    with self.subTest(doc=doc.name, para=para[:60]):
                        self.assertIn("plan-to-prod", para)

    def test_plan_to_prod_is_guarded_and_never_named_as_a_declared_skill(self):
        text = all_text()
        self.assertIn("if plan-to-prod is installed", text)
        for para in paragraphs(text):
            if "plan-to-prod" in para:
                with self.subTest(para=para[:60]):
                    self.assertIn("installed", para)
        for name in PLAN_TO_PROD_SKILL_NAMES:
            self.assertNotRegex(text, r"`%s` (?:skill|agent)" % re.escape(name))
        self.assertNotIn("`plan-to-prod:", text)

    def test_markdown_files_named_are_the_skill_docs_plan_files_or_guarded_plan_to_prod_docs(self):
        own = {p.name for p in skill_docs()}
        for doc in skill_docs():
            for name in re.findall(r"(?<![\w$<>.-])[\w$<>.-]+\.(?:md|yaml)\b", doc.read_text(encoding="utf-8")):
                if "<" in name or "$" in name:
                    continue
                with self.subTest(doc=doc.name, name=name):
                    self.assertIn(name, own | PLAN_FILES | PLAN_TO_PROD_FILES)

    def test_optional_client_tools_are_guarded(self):
        for para in paragraphs(all_text()):
            for tool in ("Monitor tool", "background option", "usage tool"):
                if tool in para:
                    with self.subTest(tool=tool, para=para[:60]):
                        self.assertRegex(para, r"if (?:your client has|available|it has)")

    def test_every_lane_class_is_handled(self):
        header = (PLUGIN / "scripts" / "lane.sh").read_text(encoding="utf-8").split("lane.sh classify ", 1)[1]
        classes = set(re.findall(r"\b[A-Z][A-Z]+(?:-[A-Z]+)*\b", "\n".join(header.splitlines()[:2])))
        self.assertIn("USAGE-LIMIT", classes)
        table = section(LANE_DOC.read_text(encoding="utf-8"), "When a lane does not hand off")
        self.assertIsNotNone(table)
        for name in classes:
            with self.subTest(lane_class=name):
                self.assertIn("`%s`" % name, table)


class SchemaOneContract(unittest.TestCase):
    def setUp(self):
        require_plan_to_prod(self)
        self.literals, self.named = plan_lint_literals()
        self.skill = SKILL.read_text(encoding="utf-8")

    def test_vocabulary_check_rejects_an_unknown_key(self):
        self.assertNotIn("not_a_plan_field", self.literals | template_vocabulary())

    def test_fields_the_skill_reads_are_plan_lint_or_template_fields(self):
        reads = section(self.skill, "What it reads from the plan")
        self.assertIsNotNone(reads)
        vocabulary = self.literals | template_vocabulary()
        tokens = re.findall(r"`([^`\n]+)`", reads)
        self.assertGreater(len(tokens), 10)
        for token in tokens:
            if " " in token or "/" in token or token.endswith((".md", ".yaml")):
                continue
            for part in token.split("."):
                if part.startswith("<"):
                    continue
                with self.subTest(token=token, part=part):
                    self.assertIn(part, vocabulary)

    def test_phase_spec_headings_it_reads_exist_in_the_templates(self):
        reads = section(self.skill, "What it reads from the plan")
        templates = "".join((DEV_PLAN / "templates" / n).read_text(encoding="utf-8")
                            for n in ("phase-spec.md", "PLAN-lite.md"))
        headings = [t for t in re.findall(r"`([^`\n]+)`", reads) if " " in t and not t.startswith("<")]
        self.assertTrue(headings)
        for heading in headings:
            with self.subTest(heading=heading):
                self.assertIn(heading, templates)

    def test_role_tiers_defaults_and_merge_depths_match_plan_lint(self):
        for tier in self.named["ROLE_TIERS"]:
            self.assertIn("`%s`" % tier, self.skill)
        for tier, model in self.named["DEFAULT_MODELS"].items():
            self.assertIn("%s=%s" % (tier, model), self.skill)
        named_depths = set(re.findall(r"`((?:feature|to)-[a-z-]+)`", self.skill))
        self.assertEqual(named_depths, set(self.named["MERGE_DEPTHS"]))

    def test_handoff_path_and_state_field_follow_executing_md(self):
        executing = (DEV_PLAN / "executing.md").read_text(encoding="utf-8")
        self.assertIn("sessions/<phase>-<stage>-handoff.md", executing)
        self.assertIn("**State:**", executing)
        self.assertIn("sessions/<phase>-<stage>-handoff.md", self.skill)
        self.assertIn("**State:**", self.skill)


class SamplePlanPassesRealLinter(unittest.TestCase):
    """The skill's own execution and merge_policy examples, dropped into tiny schema-1 plans, pass the linter."""

    def setUp(self):
        require_plan_to_prod(self)
        blocks = fenced(SKILL.read_text(encoding="utf-8"), "yaml")
        self.execution = next(b for b in blocks if b.startswith("execution:"))
        self.merge = next(b for b in blocks if b.startswith("merge_policy:"))
        phases = yaml.safe_load(self.execution)["execution"]["phase_models"]
        self.assertEqual(sorted(phases), ["P1", "P2"])
        self.root = Path(tempfile.mkdtemp(prefix="phase-run-plan-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def lint(self, plan, gate="draft"):
        out = subprocess.run([sys.executable, str(PLAN_LINT), str(plan), "--gate", gate],
                             capture_output=True, text=True, timeout=60)
        return out.returncode, (out.stdout + out.stderr).strip()

    def context(self, tier, status, extra=""):
        return (
            "---\nplan: sample\nschema: 1\ntier: %s\nstatus: %s\nrepos: [sample-repo]\ncreated: 2026-01-01\n---\n\n"
            "# Sample plan\n\n## Purpose\nAdd a greeting and a farewell to a tiny tool.\n\n"
            "## Charter\n- **Goal:** the tool prints a greeting and a farewell.\n"
            "- **Non-goals:** no configuration file.\n- **Boundaries:** only `tool.py` and `tests/` change.\n"
            "- **Invariants:** existing output lines stay the same.\n"
            "- **Done when:** both tests pass and the tool prints both lines.\n\n"
            "%s"
            "## Merge policy\n\n```yaml\n%s```\n\n## Execution\n\nintake: defaults-taken\n\n```yaml\n%s```\n"
            % (tier, status, extra, self.merge, self.execution)
        )

    def standard_plan(self, status="draft"):
        plan = self.root / "standard"
        plan.mkdir()
        files = {
            "00-context.md": self.context("standard", status) + (
                "\n## Phases\n\n| Phase | Goal | Complexity | Spec |\n| --- | --- | --- | --- |\n"
                "| P1 | greeting | low | `03-greeting.md` |\n| P2 | farewell | low | `04-farewell.md` |\n"),
            "prior-art.md": "NONE: the tool has no output helpers yet.\n",
            "01-inventory.md": "# Inventory\n\nP1 and P2 change `tool.py` and add one test each.\n",
            "02-test-strategy.md": (
                "# Test strategy\n\n| Id | Target | Why unit | Cases | Test file | Phase |\n"
                "| --- | --- | --- | --- | --- | --- |\n"
                "| UT-01 | tool.py:greet | pure | name -> greeting | tests/test_tool.py | P1 |\n"
                "| UT-02 | tool.py:farewell | pure | name -> farewell | tests/test_tool.py | P2 |\n"),
            "03-greeting.md": ("# P1 greeting\n\n- **Blocked by:** nothing\n\n## Exit tests\nUT-01\n\n"
                               "## Out of bounds for this phase\nfarewell code.\n"),
            "04-farewell.md": ("# P2 farewell\n\n- **Blocked by:** P1\n\n## Exit tests\nUT-02\n\n"
                               "## Out of bounds for this phase\ngreeting code.\n"),
            "05-documentation.md": "None needed: the tool has no docs.\n",
        }
        for name, text in files.items():
            (plan / name).write_text(text, encoding="utf-8")
        return plan

    def lite_plan(self):
        plan = self.root / "lite"
        plan.mkdir()
        extra = (
            "## Prior art\nNONE: the tool has no output helpers yet.\n\n"
            "## Scope\n| Phase | Goal | Files touched | Exit tests |\n| --- | --- | --- | --- |\n"
            "| P1 | greeting | `tool.py` | UT-01 |\n| P2 | farewell | `tool.py` | UT-02 |\n\n"
            "## Tests\n| Id | Type | Target (file + symbol) | Cases: input → expected | Test file |\n"
            "| --- | --- | --- | --- | --- |\n| UT-01 | unit | `tool.py:greet` | name → greeting | `tests/test_tool.py` |\n"
            "| UT-02 | unit | `tool.py:farewell` | name → farewell | `tests/test_tool.py` |\n\n"
            "## Rollout\nOn by default.\n\n## Documentation\nNone needed: no docs.\n\n"
        )
        (plan / "PLAN.md").write_text(self.context("lite", "draft", extra), encoding="utf-8")
        return plan

    def reconcile(self, plan, main):
        (plan / "red_team.yaml").write_text(
            "status: reconciled\nverdict: pass_with_changes\nopen_criticals: 0\nreviewed: 2026-01-01\n"
            "reviewer: strong/medium\nred_team_review:\n  critical: []\nreconciliation:\n  accepted: []\n",
            encoding="utf-8")
        path = plan / main
        path.write_text(path.read_text(encoding="utf-8").replace("status: draft", "status: reconciled"),
                        encoding="utf-8")

    def assertPasses(self, plan, gate):
        code, out = self.lint(plan, gate)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.splitlines()[-1].startswith("plan-lint: PASS gate=%s" % gate), out)

    def test_standard_two_phase_plan_passes_draft_and_execute_gates(self):
        plan = self.standard_plan()
        self.assertPasses(plan, "draft")
        self.reconcile(plan, "00-context.md")
        self.assertPasses(plan, "execute")

    def test_lite_two_phase_plan_passes_draft_and_execute_gates(self):
        plan = self.lite_plan()
        self.assertPasses(plan, "draft")
        self.reconcile(plan, "PLAN.md")
        self.assertPasses(plan, "execute")

    def test_the_linter_really_checks_the_sample(self):
        plan = self.standard_plan()
        context = plan / "00-context.md"
        depth = yaml.safe_load(self.merge)["merge_policy"]["depth"]
        context.write_text(context.read_text(encoding="utf-8").replace("depth: %s" % depth, "depth: anywhere"),
                           encoding="utf-8")
        code, out = self.lint(plan)
        self.assertEqual(code, 1, out)
        self.assertIn("E-MERGE", out)


def lane_block():
    """The launch block of lane-runtime.md: the bash fence that runs lane.sh --session."""
    return next(b for b in fenced(LANE_DOC.read_text(encoding="utf-8"), "bash") if "lane.sh --session" in b)


def wait_function():
    text = LANE_DOC.read_text(encoding="utf-8")
    match = re.search(r"^wait_stage\(\) \{.*?^\}$", text, re.DOTALL | re.MULTILINE)
    assert match, "lane-runtime.md has no wait_stage function"
    return match.group(0)


def stop_line():
    text = LANE_DOC.read_text(encoding="utf-8")
    return next(ln for ln in text.splitlines() if ln.startswith("for s in ") and "kill-session" in ln)


class LaneCommands(unittest.TestCase):
    """The commands lane-runtime.md tells a runner to type, run as written against a stub `claude`."""

    def setUp(self):
        self.box = LaneSandbox()
        self.work = self.box.root / "work"
        (self.work / "plan" / "sessions").mkdir(parents=True)
        self.stub, self.control = write_stub_claude(self.box)
        self.env = {"CLAUDE_PLUGIN_ROOT": str(PLUGIN), "LANE_CLAUDE_BIN": str(self.stub), "LANE_MODE_TIMEOUT": "10",
                    "LANE_POST_BRIEF_SECS": "2", "STAGE_POLL_SECS": "1"}

    def tearDown(self):
        self.assertEqual(self.box.close(), [], "processes survived the test")

    def bash(self, script, timeout=90):
        return self.box.run(["bash", "-c", script], extra_env=self.env, timeout=timeout)

    def launch_script(self, dry_run):
        block = lane_block()
        values = {"<plan-dir>": "'%s'" % (self.work / "plan"), "<worktree>": "'%s'" % self.work,
                  "<plan-slug>": "sample", "<model>": "opus", "<effort>": "high"}
        for key, value in values.items():
            block = block.replace(key, value)
        self.assertNotRegex(block, r"<[a-z-]+>")
        return block.rstrip() + (" --dry-run\n" if dry_run else "\n")

    def test_launch_block_dry_run(self):
        out = self.bash(self.launch_script(dry_run=True))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("--model opus", out.stdout)
        self.assertIn("--effort high", out.stdout)
        self.assertIn("P1-build-brief.md", out.stdout)
        self.assertEqual(self.box.sessions(), set())

    def test_stage_launch_wait_collect_and_stop(self):
        out = self.bash(self.launch_script(dry_run=False))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        lane = "sample-P1-build"
        self.assertTrue({lane, lane + "-mon", lane + "-dog"} <= self.box.sessions(), self.box.sessions())
        received = wait_for(lambda: [p for p in self.control.glob("received-*.txt") if lines_of(p)])
        self.assertTrue(received)
        self.assertIn("P1-build-brief.md", lines_of(received[0])[0])
        handoff = self.work / "plan" / "sessions" / "P1-build-handoff.md"
        handoff.write_text("# P1 build handoff\n- **State:** done\n")
        waited = self.bash("%s\nwait_stage %s %s 30" % (wait_function(), lane, handoff))
        self.assertEqual((waited.returncode, waited.stdout.strip()), (0, "HANDOFF"), waited.stderr)
        stopped = self.bash(stop_line().replace("$lane", lane))
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(self.box.sessions(), set())

    def test_wait_reports_a_gone_lane(self):
        missing = self.work / "plan" / "sessions" / "P1-build-handoff.md"
        out = self.bash("%s\nwait_stage nolane %s 30" % (wait_function(), missing))
        self.assertEqual((out.returncode, out.stdout.strip()), (3, "GONE"))

    def test_wait_reports_the_deadline(self):
        self.box.new_session("slow", "sleep 300")
        missing = self.work / "plan" / "sessions" / "P1-build-handoff.md"
        out = self.bash("%s\nwait_stage slow %s 2" % (wait_function(), missing))
        self.assertEqual((out.returncode, out.stdout.strip()), (4, "DEADLINE"))

    def test_notify_line_reaches_the_log_and_notify_command(self):
        line = next(ln for ln in SKILL.read_text(encoding="utf-8").splitlines() if "lanes_common.py notify" in ln)
        command = line.strip().strip("`").replace("<plan-slug>", "sample")
        command = re.sub(r'"<[^>]+>"', '"P1 needs you: see NEEDS-HUMAN.md"', command)
        self.assertNotIn("<", command)
        notifier, calls = write_notifier(self.box)
        self.env["NOTIFY_COMMAND"] = str(notifier)
        out = self.bash(command)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(lines_of(calls), ["P1 needs you: see NEEDS-HUMAN.md"])
        self.assertTrue(any("phase-run" in ln for ln in lines_of(self.box.home / "notifications.log")))


if __name__ == "__main__":
    unittest.main()
