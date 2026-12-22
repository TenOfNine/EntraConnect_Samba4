#!/bin/sh
# Called by entra-sync@.service with the instance name; maps it to run_sync.py options.
set -eu

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

case "${1:-}" in
    timer)   exec "$PROJECT_DIR/run_sync.sh" --trigger timer ;;
    delta)   exec "$PROJECT_DIR/run_sync.sh" --trigger manual ;;
    full)    exec "$PROJECT_DIR/run_sync.sh" --force --trigger manual ;;
    preview) exec "$PROJECT_DIR/run_sync.sh" --dryrun --trigger manual ;;
    *) echo "unknown instance: ${1:-}" >&2; exit 64 ;;
esac
