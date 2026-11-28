#!/usr/bin/env bash
# Browse past meetings without starting the Discord bot (macOS/Linux). start.sh also opens the dashboard.
cd "$(dirname "$0")"
exec .venv/bin/python -m bananas dashboard "$@"
