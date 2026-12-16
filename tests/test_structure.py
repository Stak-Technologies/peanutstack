"""Structure checks for every plugin under plugins/ and for the marketplace manifest.

Each check is a function that returns a list of problems. The checks run on every real plugin
dir, and a self-test runs each one on fixture plugins built in a temp dir, so the suite proves
the checks still catch what they guard even while plugins/ is empty.

Run from the repo root: python3 -m unittest discover -s tests
"""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

PLAN_TO_PROD = "plan-to-prod"
BUNDLE = "peanutstack"
# Names shipped by plan-to-prod 0.2.0.
PLAN_TO_PROD_SKILLS = {"dev-plan", "plan-red-team", "release-gate", "grill-me"}
PLAN_TO_PROD_AGENTS = {"prior-art"}
BUILTIN_AGENTS = {"general-purpose", "explore", "plan", "claude-code-guide", "statusline-setup"}

ALLOWED_USER_CONFIG = {"settings.json", "settings.local.json", "CLAUDE.md", "keybindings.json"}

SKIP_DIRS = {"__pycache__", "node_modules", ".pytest_cache", ".git"}
SKIP_FILES = {".DS_Store"}
SCRIPT_EXT = r"(?:sh|bash|zsh|py|js|mjs|cjs|ts|rb|pl)"
ROOT_VAR_RE = re.compile(r"^\$\{?CLAUDE_PLUGIN_ROOT\}?/")

MD_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
NAMED_SKILL_RE = re.compile(r"`([a-z][a-z0-9-]+)` (skill|agent)\b")
PLUGIN_SKILL_RE = re.compile(r"`([a-z][a-z0-9-]*):([a-z][a-z0-9-]*)`")
HOME_PREFIX = r"(?:~|\$\{?HOME\}?)"
CLAUDE_DIR_RE = re.compile(HOME_PREFIX + r"/\.claude(?:/([^\s/`'\")\]]+))?")
PRIVATE_DIR_RE = re.compile(HOME_PREFIX + r"/(?:Projects|Documents|Desktop|Downloads)(?![\w-])")
MACHINE_PATH_RE = re.compile(r"/(?:Users|home)/")
INVOCATION_RE = re.compile(
    r"(?:\b(?:python3?|bash|sh|zsh|node|ruby|perl|exec)\s+((?:-[A-Za-z]+\s+)*)|(?<![\w/.$}-])(?=\./))"
    r"[\"']?([^\s\"'`|;&)<>]*" + r"(?:<[^>]*>)?" + r"[^\s\"'`|;&)<>]*)"
)
SCRIPT_TOKEN_RE = re.compile(r"[^\s\"'`|;&()]*\." + SCRIPT_EXT + r"(?![\w.])")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def shipped_files(root):
    for path in sorted(root.rglob("*")):
        rel_parts = path.relative_to(root).parts
        if path.is_file() and not SKIP_DIRS & set(rel_parts) and path.name not in SKIP_FILES:
            yield path


def read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def text_files(root):
    for path in shipped_files(root):
        text = read_text(path)
        if text is not None:
            yield path, text


def line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def where(path, base, text=None, offset=None):
    rel = path.relative_to(base)
    return "%s:%d" % (rel, line_of(text, offset)) if text is not None else str(rel)


class Marketplace:
    """The repo's marketplace manifest plus the plugin dirs under plugins/."""

    def __init__(self, repo):
        self.repo = repo
        self.manifest = read_json(repo / ".claude-plugin" / "marketplace.json") or {}
        self.entries = {e.get("name"): e for e in self.manifest.get("plugins", []) if isinstance(e, dict)}
        plugins_dir = repo / "plugins"
        self.plugin_dirs = sorted(p for p in plugins_dir.iterdir() if p.is_dir()) if plugins_dir.is_dir() else []

    def plugin_dir(self, name):
        path = self.repo / "plugins" / name
        return path if path.is_dir() else None


def plugin_manifest(plugin):
    return read_json(plugin / ".claude-plugin" / "plugin.json")


def dependency_names(plugin):
    manifest = plugin_manifest(plugin) or {}
    names = set()
    for dep in manifest.get("dependencies") or []:
        if isinstance(dep, str):
            names.add(dep.split("@", 1)[0])
        elif isinstance(dep, dict) and isinstance(dep.get("name"), str):
            names.add(dep["name"])
    return names


def skill_root(path, plugin):
    skills = plugin / "skills"
    if skills in path.parents:
        return skills / path.relative_to(skills).parts[0]
    return None


def check_private_paths(plugin, market=None):
    """Case 1 and 3: no private or machine path in any shipped file, except documented config files."""
    problems = []
    for path, text in text_files(plugin):
        for match in CLAUDE_DIR_RE.finditer(text):
            if (match.group(1) or "").rstrip(".,;:") not in ALLOWED_USER_CONFIG:
                problems.append("%s: private ~/.claude path" % where(path, plugin, text, match.start()))
        for regex, label in ((PRIVATE_DIR_RE, "personal home folder"), (MACHINE_PATH_RE, "machine path")):
            for match in regex.finditer(text):
                problems.append("%s: %s" % (where(path, plugin, text, match.start()), label))
    return problems


def resolves(name, kind, plugin, market):
    def shipped_in(root):
        target = root / "skills" / name / "SKILL.md" if kind == "skill" else root / "agents" / ("%s.md" % name)
        return target.is_file()

    if shipped_in(plugin):
        return True
    for dep in dependency_names(plugin):
        dep_dir = market.plugin_dir(dep)
        if dep_dir is not None and shipped_in(dep_dir):
            return True
    if name in (PLAN_TO_PROD_SKILLS if kind == "skill" else PLAN_TO_PROD_AGENTS):
        return True
    return kind == "agent" and name in BUILTIN_AGENTS


def check_named_references(plugin, market):
    """Case 2: every backticked skill, agent or plugin:skill name resolves."""
    problems = []
    deps = dependency_names(plugin)
    for path, text in text_files(plugin):
        if path.suffix != ".md":
            continue
        for match in NAMED_SKILL_RE.finditer(text):
            name, kind = match.groups()
            if not resolves(name, kind, plugin, market):
                problems.append("%s: `%s` %s is not shipped" % (where(path, plugin, text, match.start()), name, kind))
        for match in PLUGIN_SKILL_RE.finditer(text):
            owner, name = match.groups()
            if owner == plugin.name:
                found = (plugin / "skills" / name / "SKILL.md").is_file()
            elif owner == PLAN_TO_PROD:
                found = name in PLAN_TO_PROD_SKILLS
            elif owner in deps and market.plugin_dir(owner) is not None:
                found = (market.plugin_dir(owner) / "skills" / name / "SKILL.md").is_file()
            else:
                found = False
            if not found:
                problems.append("%s: `%s:%s` does not resolve" % (where(path, plugin, text, match.start()), owner, name))
    return problems


def json_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from json_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from json_strings(item)


def config_files(plugin):
    candidates = [plugin / ".claude-plugin" / "plugin.json", plugin / ".mcp.json"]
    hooks = plugin / "hooks"
    if hooks.is_dir():
        candidates += sorted(hooks.rglob("*.json"))
    return [p for p in candidates if p.is_file()]


def script_target(token, plugin, base):
    """Return the file a script token points at, or None when it is not inside the plugin."""
    if ROOT_VAR_RE.match(token):
        target = plugin / ROOT_VAR_RE.sub("", token)
    elif base is None or re.match(r"^(?:/|~|\$)", token):
        return None
    else:
        target = base / re.sub(r"^<[^>]*>/", "", token)
    target = target.resolve()
    if plugin.resolve() not in target.parents or not target.is_file():
        return None
    return target


def check_script_paths(plugin, market=None):
    """Case 4: every script a plugin runs lives inside it; configs spell it ${CLAUDE_PLUGIN_ROOT}/..."""
    problems = []
    for path in config_files(plugin):
        data = read_json(path)
        if data is None:
            problems.append("%s: unreadable JSON" % where(path, plugin))
            continue
        for value in json_strings(data):
            for token in SCRIPT_TOKEN_RE.findall(value):
                token = token.strip("\"'")
                if script_target(token, plugin, None) is None:
                    problems.append("%s: script %s is not ${CLAUDE_PLUGIN_ROOT}/<file in plugin>" % (where(path, plugin), token))
    for sub in ("skills", "commands", "agents"):
        root = plugin / sub
        if not root.is_dir():
            continue
        for path, text in text_files(root):
            if path.suffix != ".md":
                continue
            base = skill_root(path, plugin)
            for match in INVOCATION_RE.finditer(text):
                options, token = match.group(1) or "", match.group(2)
                if re.search(r"-[A-Za-z]*[cm]\b", options) or not re.search(r"\." + SCRIPT_EXT + r"$", token):
                    continue
                if script_target(token, plugin, base) is None:
                    problems.append("%s: script %s is outside the plugin or missing" % (where(path, plugin, text, match.start()), token))
    return problems


def check_manifest(plugin, market):
    """Case 5: semver version, manifest name = dir name = marketplace entry pointing at this dir."""
    manifest = plugin_manifest(plugin)
    if not isinstance(manifest, dict):
        return ["%s: missing or unreadable .claude-plugin/plugin.json" % plugin.name]
    problems = []
    if manifest.get("name") != plugin.name:
        problems.append("%s: plugin.json name differs from its dir name" % plugin.name)
    if not SEMVER_RE.match(str(manifest.get("version", ""))):
        problems.append("%s: plugin.json version is not semver" % plugin.name)
    entry = market.entries.get(plugin.name)
    if entry is None:
        problems.append("%s: no marketplace entry" % plugin.name)
    elif str(entry.get("source", "")).rstrip("/") != "./plugins/%s" % plugin.name:
        problems.append("%s: marketplace source is not ./plugins/%s" % (plugin.name, plugin.name))
    return problems


def check_links(plugin, market=None):
    """Case 6: relative Markdown links resolve inside the plugin."""
    problems = []
    root = plugin.resolve()
    for path, text in text_files(plugin):
        if path.suffix != ".md":
            continue
        for match in MD_LINK_RE.finditer(text):
            target = match.group(1)
            if re.match(r"(?:[a-z][a-z0-9+.-]*:|#)", target):
                continue
            resolved = (path.parent / target.split("#")[0]).resolve()
            if not resolved.exists() or (resolved != root and root not in resolved.parents):
                problems.append("%s: link %s does not resolve inside the plugin" % (where(path, plugin, text, match.start()), target))
    return problems


def check_marketplace(market):
    """Every local marketplace entry has a plugin dir and every plugin dir is listed."""
    problems = []
    if not market.manifest:
        return ["marketplace.json missing or unreadable"]
    listed = set()
    for name, entry in market.entries.items():
        source = entry.get("source")
        if isinstance(source, str) and source.startswith("./"):
            listed.add(name)
            if not (market.repo / source).is_dir():
                problems.append("marketplace entry %s: source dir missing" % name)
    for plugin in market.plugin_dirs:
        if plugin.name not in listed:
            problems.append("plugins/%s: not listed in marketplace.json" % plugin.name)
    return problems


PLUGIN_CHECKS = (check_private_paths, check_named_references, check_script_paths, check_manifest, check_links)


class RealPlugins(unittest.TestCase):
    def test_marketplace_lists_exactly_the_plugin_dirs(self):
        self.assertEqual(check_marketplace(Marketplace(REPO)), [])

    def test_every_plugin_passes_every_check(self):
        market = Marketplace(REPO)
        for plugin in market.plugin_dirs:
            for check in PLUGIN_CHECKS:
                with self.subTest(plugin=plugin.name, check=check.__name__):
                    self.assertEqual(check(plugin, market), [])

    def test_repo_docs_links_and_paths(self):
        for name in ("README.md", "CONTRIBUTING.md", "SECURITY.md"):
            text = (REPO / name).read_text(encoding="utf-8")
            for target in MD_LINK_RE.findall(text):
                if not re.match(r"(?:[a-z][a-z0-9+.-]*:|#)", target):
                    with self.subTest(doc=name, link=target):
                        self.assertTrue((REPO / target.split("#")[0]).exists())
            with self.subTest(doc=name):
                self.assertIsNone(CLAUDE_DIR_RE.search(text))
                self.assertIsNone(PRIVATE_DIR_RE.search(text))
                self.assertIsNone(MACHINE_PATH_RE.search(text))

    def test_bundle_depends_on_every_other_entry(self):
        market = Marketplace(REPO)
        others = set(market.entries) - {BUNDLE}
        self.assertEqual(dependency_names(REPO / "plugins" / BUNDLE), others)

    def test_ci_checks_out_the_pinned_plan_to_prod(self):
        source = Marketplace(REPO).entries[PLAN_TO_PROD]["source"]
        self.assertRegex(source.get("sha", ""), r"^[0-9a-f]{40}$")
        workflow = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        self.assertIn("PLAN_TO_PROD_SHA: %s" % source["sha"], workflow)


def j(*parts):
    return "".join(parts)


HOME_TILDE = "~"
GOOD_PLUGINS = {
    "demo": {
        ".claude-plugin/plugin.json": json.dumps(
            {"name": "demo", "version": "0.1.0", "description": "d", "dependencies": ["helper@peanutstack"]}
        ),
        "README.md": "Demo. See [the skill](skills/greet/SKILL.md) and [notes](skills/greet/notes.md#top).\n",
        "skills/greet/SKILL.md": (
            "---\nname: greet\ndescription: says hello\n---\n"
            "Use the `greet` skill, then the `helper-skill` skill, `demo:greet`, `helper:helper-skill`,\n"
            "`plan-to-prod:dev-plan`, the `dev-plan` skill, the `prior-art` agent and the `general-purpose` agent.\n"
            "Run `python3 scripts/tool.py`, `sh <path to this skill>/scripts/tool.py`, `python3 -m unittest`,\n"
            "or `python3 ${CLAUDE_PLUGIN_ROOT}/skills/greet/scripts/tool.py`.\n"
            "Keep state in `sessions/` and set a hook in " + HOME_TILDE + "/.claude/settings.json.\n"
        ),
        "skills/greet/notes.md": "Back to [the skill](SKILL.md).\n",
        "skills/greet/scripts/tool.py": "print('hi')\n",
        "commands/hello.md": "Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/hook.sh`.\n",
        "agents/helper-bot.md": "---\nname: helper-bot\ndescription: d\ntools: Read\n---\nBe brief.\n",
        "hooks/hooks.json": json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "${CLAUDE_PLUGIN_ROOT}/scripts/hook.sh"}]}]}}
        ),
        "scripts/hook.sh": "#!/bin/sh\nexit 0\n",
    },
    "helper": {
        ".claude-plugin/plugin.json": json.dumps({"name": "helper", "version": "1.2.3-rc.1"}),
        "skills/helper-skill/SKILL.md": "---\nname: helper-skill\ndescription: d\n---\nHelps.\n",
    },
}
GOOD_MARKET = {
    "name": "peanutstack",
    "owner": {"name": "x"},
    "plugins": [
        {"name": "demo", "source": "./plugins/demo"},
        {"name": "helper", "source": "./plugins/helper"},
        {"name": PLAN_TO_PROD, "source": {"source": "github", "repo": "org/plan-to-prod"}},
    ],
}


class FixtureRepo:
    def __init__(self, testcase):
        self.repo = Path(tempfile.mkdtemp(prefix="structure-"))
        testcase.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        for plugin, files in GOOD_PLUGINS.items():
            for rel, content in files.items():
                self.write("plugins/%s/%s" % (plugin, rel), content)
        self.write(".claude-plugin/marketplace.json", json.dumps(GOOD_MARKET))

    def write(self, rel, content):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def append(self, rel, content):
        path = self.repo / rel
        path.write_text(path.read_text(encoding="utf-8") + content, encoding="utf-8")

    def problems(self, check, plugin="demo"):
        market = Marketplace(self.repo)
        return check(self.repo / "plugins" / plugin, market)


class CheckerSelfTest(unittest.TestCase):
    """Each check passes on a good fixture plugin and fails on a deliberately bad one."""

    def test_good_fixture_passes_every_check(self):
        fx = FixtureRepo(self)
        self.assertEqual(check_marketplace(Marketplace(fx.repo)), [])
        for plugin in GOOD_PLUGINS:
            for check in PLUGIN_CHECKS:
                with self.subTest(plugin=plugin, check=check.__name__):
                    self.assertEqual(fx.problems(check, plugin), [])

    def assertCaught(self, check, rel, bad_line, plugin="demo"):
        fx = FixtureRepo(self)
        fx.append("plugins/%s/%s" % (plugin, rel), bad_line + "\n")
        self.assertNotEqual(fx.problems(check, plugin), [], bad_line)

    def test_case1_private_and_machine_paths_fail(self):
        bad = [
            j(HOME_TILDE, "/.claude/skills/x/SKILL.md"),
            j("$HOME", "/.claude/agents/a.md"),
            j("${HOME}", "/.claude/commands/run.md"),
            j(HOME_TILDE, "/.claude"),
            j(HOME_TILDE, "/Projects/app"),
            j(HOME_TILDE, "/Documents/x"),
            j(HOME_TILDE, "/Desktop/x"),
            j(HOME_TILDE, "/Downloads/x"),
            j("/Us", "ers/someone/app"),
            j("/ho", "me/someone/app"),
        ]
        for line in bad:
            for rel in ("skills/greet/SKILL.md", "scripts/hook.sh"):
                with self.subTest(line=line, file=rel):
                    self.assertCaught(check_private_paths, rel, "see " + line)

    def test_case1_allowlisted_user_config_passes(self):
        fx = FixtureRepo(self)
        for name in sorted(ALLOWED_USER_CONFIG):
            fx.append("plugins/demo/README.md", j("Edit ", HOME_TILDE, "/.claude/", name, ".\n"))
        self.assertEqual(fx.problems(check_private_paths), [])

    def test_case2_unresolved_names_fail(self):
        bad = [
            "Use the `ghost` skill.",
            "Ask the `ghost-agent` agent.",
            "Call `nobody:thing`.",
            "Call `helper:missing-skill`.",
            "Call `plan-to-prod:ghost`.",
            "Call `demo:ghost`.",
        ]
        for line in bad:
            with self.subTest(line=line):
                self.assertCaught(check_named_references, "skills/greet/SKILL.md", line)

    def test_case2_sibling_without_dependency_fails(self):
        fx = FixtureRepo(self)
        fx.write("plugins/demo/.claude-plugin/plugin.json", json.dumps({"name": "demo", "version": "0.1.0"}))
        self.assertNotEqual(fx.problems(check_named_references), [])

    def test_case3_relative_sessions_path_passes_but_a_home_claude_path_fails(self):
        fx = FixtureRepo(self)
        fx.append("plugins/demo/README.md", "Files go to `sessions/` and `./sessions/today.md`.\n")
        self.assertEqual(fx.problems(check_private_paths), [])
        self.assertCaught(check_private_paths, "README.md", j("Read ", HOME_TILDE, "/.claude/sessions/1234.json"))

    def test_case4_script_outside_plugin_root_fails(self):
        cases = [
            ("commands/hello.md", "Run `python3 tools/x.py`."),
            ("commands/hello.md", "Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/missing.sh`."),
            ("commands/hello.md", "Run `./scripts/hook.sh`."),
            ("skills/greet/SKILL.md", "Run `python3 ../../../other/tool.py`."),
            ("skills/greet/SKILL.md", "Run `python3 scripts/missing.py`."),
            ("skills/greet/SKILL.md", "Run `node $TOOLS/build.js`."),
            ("agents/helper-bot.md", "Run `sh scripts/hook.sh`."),
        ]
        for rel, line in cases:
            with self.subTest(line=line):
                self.assertCaught(check_script_paths, rel, line)

    def test_case4_good_fixture_script_references_are_all_checked(self):
        fx = FixtureRepo(self)
        (fx.repo / "plugins/demo/skills/greet/scripts/tool.py").unlink()
        (fx.repo / "plugins/demo/scripts/hook.sh").unlink()
        self.assertEqual(len(fx.problems(check_script_paths)), 5)

    def test_case4_hook_command_without_plugin_root_fails(self):
        for command in ("scripts/hook.sh", "bash scripts/hook.sh", "${CLAUDE_PLUGIN_ROOT}/../outside.sh"):
            with self.subTest(command=command):
                fx = FixtureRepo(self)
                fx.write(
                    "plugins/demo/hooks/hooks.json",
                    json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}]}]}}),
                )
                self.assertNotEqual(fx.problems(check_script_paths), [])

    def test_case5_manifest_problems_fail(self):
        manifests = [
            {"name": "demo", "version": "1.0"},
            {"name": "demo"},
            {"name": "other", "version": "0.1.0"},
        ]
        for manifest in manifests:
            with self.subTest(manifest=manifest):
                fx = FixtureRepo(self)
                fx.write("plugins/demo/.claude-plugin/plugin.json", json.dumps(manifest))
                self.assertNotEqual(fx.problems(check_manifest), [])
        fx = FixtureRepo(self)
        (fx.repo / "plugins/demo/.claude-plugin/plugin.json").unlink()
        self.assertNotEqual(fx.problems(check_manifest), [])

    def test_case5_marketplace_mismatch_fails(self):
        markets = [
            dict(GOOD_MARKET, plugins=GOOD_MARKET["plugins"][1:]),
            dict(GOOD_MARKET, plugins=[{"name": "demo", "source": "./plugins/elsewhere"}] + GOOD_MARKET["plugins"][1:]),
        ]
        for manifest in markets:
            with self.subTest(manifest=manifest["plugins"][0]):
                fx = FixtureRepo(self)
                fx.write(".claude-plugin/marketplace.json", json.dumps(manifest))
                self.assertNotEqual(fx.problems(check_manifest), [])
                self.assertNotEqual(check_marketplace(Marketplace(fx.repo)), [])

    def test_case6_broken_or_escaping_links_fail(self):
        for line in ("See [gone](missing.md).", "See [root](../../README.md).", "See [x](skills/greet/nope.md#a)."):
            with self.subTest(line=line):
                fx = FixtureRepo(self)
                fx.write("README.md", "repo readme\n")
                fx.append("plugins/demo/README.md", line + "\n")
                self.assertNotEqual(fx.problems(check_links), [])


if __name__ == "__main__":
    unittest.main()
