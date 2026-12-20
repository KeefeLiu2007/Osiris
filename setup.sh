#!/bin/bash
# One-time setup for Osiris. Run it with:  bash setup.sh
cd "$(dirname "$0")"

echo "== Setting up Osiris =="

# 1. Find a Python 3.10+ that can draw windows (has tkinter).
PY=""
# The python.org installer is preferred (newest first); conda/Homebrew Python is only a fallback.
for candidate in $(ls -d /Library/Frameworks/Python.framework/Versions/3.1*/bin/python3 2>/dev/null | sort -t. -k2 -n -r) python3; do
  if command -v "$candidate" >/dev/null 2>&1 && \
     "$candidate" -c 'import sys, tkinter; assert sys.version_info >= (3, 11); assert tkinter.TkVersion >= 8.6' >/dev/null 2>&1; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo
  echo "I couldn't find a suitable Python."
  echo "(Osiris needs Python 3.11 or newer.)"
  echo "Please install the latest Python from https://www.python.org/downloads/macos/"
  echo "(click the big yellow Download button, open the file, and click through the installer),"
  echo "then run:  bash setup.sh  again."
  exit 1
fi
echo "Using Python: $("$PY" --version)"

# 2. Make a private box (a "virtual environment") for Osiris's add-ons and install them.
"$PY" -m venv .venv || exit 1
.venv/bin/python -m pip install --quiet --upgrade pip
echo "Installing add-ons (this can take a minute)…"
.venv/bin/python -m pip install --quiet -r requirements.txt || { echo "Install failed, see the message above."; exit 1; }
echo "Installing Whisper, the accurate speech recognizer (this can take a few minutes)…"
.venv/bin/python -m pip install --quiet faster-whisper \
  || echo "Couldn't install Whisper on this Mac. Osiris will use the basic recognizer instead."
if [ "$(.venv/bin/python -c 'import platform; print(platform.machine())')" = "arm64" ]; then
  echo "Installing the Apple Silicon version of Whisper (better with accents, and quick)…"
  .venv/bin/python -m pip install --quiet mlx-whisper \
    || echo "Couldn't install it. Osiris will use the standard Whisper instead."
fi

# 3. Ask for the Claude API key (optional).
if [ ! -f .env ]; then
  echo
  echo "Paste your Claude API key (it starts with sk-ant-) and press Enter."
  echo "No key yet? Just press Enter. Osiris will still do simple things, and you can run this again later."
  read -r -s -p "API key: " KEY
  echo
  if [ -n "$KEY" ]; then
    echo "ANTHROPIC_API_KEY=$KEY" > .env
    chmod 600 .env
    echo "Saved your key in the .env file (it stays on your Mac)."
  fi
fi

echo
echo "All done! Start Osiris with:  bash start.sh"
echo "Or, to have Osiris start by itself every time you log in:  bash autostart.sh on"
echo "To make Osiris your own (name, look, AI, your own commands), see CUSTOMISING.md"
