# Contributing

Issues and pull requests are welcome. Keep changes small and say what problem they solve.

## Layout

Each plugin lives in `plugins/<name>/` with `.claude-plugin/plugin.json`, a `README.md`, and its
skills, commands, agents, hooks and scripts. Every plugin is listed in `.claude-plugin/marketplace.json`
with `source: "./plugins/<name>"`. Scripts are referenced as `${CLAUDE_PLUGIN_ROOT}/...`, never by an
absolute path.

## Tests

```
python3 -m pip install pytest pyyaml
git clone https://github.com/Stak-Technologies/plan-to-prod ../plan-to-prod   # at the commit marketplace.json pins
PLAN_TO_PROD_DIR=../plan-to-prod python3 -B -m unittest discover -s tests

npm i --prefix /tmp/jsdom jsdom
NODE_PATH=/tmp/jsdom/node_modules node plugins/review-artifacts/tests/run-all.js

claude plugin validate .            # and claude plugin validate plugins/<name>
```

Some Python tests drive a private tmux server, so `tmux`, `jq`, `perl` and `uuidgen` must be on PATH.
`tests/test_structure.py` checks every plugin: no machine-specific or private paths, every skill or
agent a document names by its backticked name is shipped by that plugin or a declared dependency,
scripts live inside the plugin, versions are semver and match the marketplace, and relative links
resolve. Tests fail rather than skip when something they need is missing.

## Versions

Bump a plugin's version in its `plugin.json` in the same commit as the change: patch for fixes and
wording, minor for a new skill, command, agent, script or option, major for anything removed or
renamed. Plugins whose files did not change keep their version.

## Keeping machine-specific details out

These plugins are meant to work on anyone's machine. A pull request must not depend on yours: use
settings or `${CLAUDE_PLUGIN_ROOT}` instead of absolute paths, and leave out personal names, host
names, account names and project names. `tests/test_structure.py` rejects machine-specific paths.
