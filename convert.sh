#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Do NOT cd into SCRIPT_DIR: a relative path passed on the command line
# (./convert.sh ~/Music, or a drag-and-dropped folder) must stay valid.

# Prefer the virtualenv created by setup.sh
if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/.venv/bin/python"
else
    PYTHON=""
    for cmd in python3 python; do
        if command -v "$cmd" &>/dev/null; then
            PYTHON="$cmd"
            break
        fi
    done
fi

if [ -z "$PYTHON" ]; then
    echo " [!] Python not found! Run setup.sh first."
    exit 1
fi

# Check ffmpeg
if ! command -v ffmpeg &>/dev/null; then
    echo " [!] ffmpeg not found! Run setup.sh first."
    exit 1
fi

# Run with optional drag-and-drop directory
"$PYTHON" "$SCRIPT_DIR/hiyo-convert.py" "$@"

echo ""
echo " Press Enter to close..."
read -r
