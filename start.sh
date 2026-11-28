#!/usr/bin/env bash
# Start Bananas on macOS or Linux (not tested on a Mac yet). Ctrl+C stops it.
cd "$(dirname "$0")"
exec .venv/bin/python -m bananas "$@"
