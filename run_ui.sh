#!/bin/sh
# Starts the desktop interface. Use the same Python as run_sync.sh.
set -eu

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$PROJECT_DIR${PYTHONPATH:+:$PYTHONPATH}"

if [ -x "$PROJECT_DIR/.venv/bin/python3" ]; then
    exec "$PROJECT_DIR/.venv/bin/python3" -m ui "$@"
fi

exec /usr/bin/python3 -m ui "$@"
