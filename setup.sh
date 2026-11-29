#!/usr/bin/env bash
# Bananas setup for macOS and Linux. NOT TESTED YET on a Mac: Windows is the supported platform for now.
# Needs Python 3.12, Node.js 20+ and Claude Code already installed (e.g. brew install python@3.12 node).
set -euo pipefail
cd "$(dirname "$0")"

PY=${PYTHON:-python3.12}
command -v "$PY" >/dev/null || { echo "Python 3.12 not found (brew install python@3.12)"; exit 1; }
command -v node >/dev/null || { echo "Node.js 20+ not found (brew install node)"; exit 1; }
command -v claude >/dev/null || npm install -g @anthropic-ai/claude-code
echo "If you haven't logged in to Claude Code on this computer yet, run 'claude' once and log in."

[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt
if command -v nvidia-smi >/dev/null; then .venv/bin/python -m pip install -r requirements-gpu.txt; fi
(cd bridge && npm ci --no-audit --no-fund)

[ -f config.toml ] || cp config.example.toml config.toml
if ! grep -qE '^DISCORD_TOKEN=\S+' .env 2>/dev/null; then
  echo "Paste your Discord bot token (see README). It stays in .env on this computer:"
  read -rs TOKEN
  umask 077
  printf '# Private: never commit or share this file.\nDISCORD_TOKEN=%s\n# Discord server IDs allowed to use Bananas (comma-separated). If empty, Bananas only answers\n# while it is in exactly one server.\nBANANAS_SERVERS=\n' "$TOKEN" > .env
fi
chmod 600 .env 2>/dev/null || true
[ -f brain/CLAUDE.md ] || cp -R brain-template brain

.venv/bin/python -m bananas download || echo "Some models didn't download; they'll download on first start."
if command -v ollama >/dev/null; then
  ollama pull qwen3-embedding:0.6b || echo "Couldn't pull the embedding model. Start Ollama, then: ollama pull qwen3-embedding:0.6b"
else
  echo "Optional: install Ollama (ollama.com) and run 'ollama pull qwen3-embedding:0.6b' for smarter knowledge search."
fi
.venv/bin/python -m bananas doctor || true
echo "Done. Start Bananas with ./start.sh"
