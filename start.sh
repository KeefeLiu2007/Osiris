#!/bin/bash
# Start Osiris. Run it with:  bash start.sh
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Please run  bash setup.sh  first."
  exit 1
fi
exec .venv/bin/python osiris.py
