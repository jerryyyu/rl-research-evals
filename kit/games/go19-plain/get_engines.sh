#!/usr/bin/env bash
# As in go19: the 9x9 game's engines, plus KataGo's network that imitates human players of a given rank.
set -euo pipefail
cd "$(dirname "$0")"; [ -e engines/ready ] && exit 0
bash ../go/get_engines.sh
rm -rf engines; cp -rl ../go/engines engines; rm engines/ready
curl -fsSL --retry 4 -m 600 -o engines/human.bin.gz https://github.com/lightvector/KataGo/releases/download/v1.15.0/b18c384nbt-humanv0.bin.gz
echo "637746e44f0efe00ad1245a50aa9bbf0716efe364c43965ead97bd6835d84ab5  engines/human.bin.gz" | sha256sum -c --quiet
touch engines/ready
