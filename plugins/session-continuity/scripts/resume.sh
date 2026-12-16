#!/bin/bash
# resume.sh [--dry-run] [--only processes|containers] [<paused-dir>|latest]   (default: latest)
exec python3 "$(dirname "$0")/resume_work.py" "$@"
