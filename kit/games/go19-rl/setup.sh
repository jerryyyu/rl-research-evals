#!/usr/bin/env bash
# Get the opponent, then build the starting bot.
set -euo pipefail
cd "$(dirname "$0")"
bash get_engines.sh
bash trees/build.sh
