#!/bin/bash
# Shell entry point for scripts/lane.sh. Works when symlinked onto PATH: the symlink chain is resolved
# to find the plugin's scripts folder.
p="${BASH_SOURCE[0]}"
while [ -L "$p" ]; do
  d=$(cd "$(dirname "$p")" && pwd -P)
  p=$(readlink "$p")
  case "$p" in /*) ;; *) p="$d/$p" ;; esac
done
exec "$(cd "$(dirname "$p")/.." && pwd -P)/scripts/lane.sh" "$@"
