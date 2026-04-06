#!/usr/bin/env bash
set -euo pipefail

HERMES_HOME="/home/terexitarius/.hermes"
LOCK_FILE="$HERMES_HOME/cron/hermes_repo_learn.lock"
LOG_FILE="$HERMES_HOME/logs/hermes_repo_learn.log"

mkdir -p "$HERMES_HOME/cron" "$HERMES_HOME/logs"

echo "[$(date -u '+%Y-%m-%d %H:%M:%S UTC')] starting run" >> "$LOG_FILE"

flock -n "$LOCK_FILE" \
  /usr/bin/env bash -lc "\
    /usr/bin/env python3 $HERMES_HOME/cron/hermes_repo_learn.py >> $LOG_FILE 2>&1\
  "
