#!/usr/bin/env bash
# Periscope installer — Linux / macOS.
#
# Creates a .venv next to the script, installs periscope in editable
# mode, and runs `periscope init`. Does not touch your shell rc or
# system Python. Re-running is safe (idempotent).

set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$here"

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "error: $PYTHON not found on PATH. Install Python 3.10+ first." >&2
    exit 1
fi

VENV=".venv"
if [ ! -d "$VENV" ]; then
    echo "==> creating virtualenv at $here/$VENV"
    "$PYTHON" -m venv "$VENV"
fi

# shellcheck disable=SC1091
. "$VENV/bin/activate"

echo "==> installing periscope"
pip install --quiet --upgrade pip
pip install --quiet -e .

echo "==> running periscope init"
periscope init

cat <<EOF

Installed. To use it:

    . "$here/$VENV/bin/activate"
    export ANTHROPIC_API_KEY=sk-ant-...   # or edit config.toml for Ollama
    periscope chat

To fire reminders at their scheduled time, run in another shell (or
under systemd --user — see README):

    periscope schedule-runner
EOF
