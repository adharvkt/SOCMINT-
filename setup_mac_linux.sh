#!/usr/bin/env bash
# One-time setup on macOS / Linux. Needs Python 3.10+.
set -e
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
[ -f config.env ] || cp config.env.example config.env
echo
echo "Setup done. Edit config.env and paste your keys/cookies."
echo "Then start the tool with:  ./run_mac_linux.sh"
