#!/bin/bash
# pause.sh --name NAME --match REGEX [--match ...] [--docker-match REGEX] [--mode stop|freeze]
#          [--agents-json F] [--cron-json F] [--notes TEXT] [--record-only] [--dry-run]
exec python3 "$(dirname "$0")/pause_work.py" "$@"
