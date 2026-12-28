#!/usr/bin/env bash
# Install the chess rules, then build the starting bot.
set -euo pipefail
python3 -m pip install -q chess==2.1.0
bash "$(dirname "$0")/trees/build.sh"
