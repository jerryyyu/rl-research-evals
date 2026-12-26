#!/usr/bin/env bash
# Install the chess rules and download Stockfish into engines/ beside this file.
set -euo pipefail
cd "$(dirname "$0")"
python3 -m pip install -q chess==2.1.0
[ -e engines/ready ] && exit 0
rm -rf engines; mkdir engines; tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
curl -fsSL --retry 4 -m 300 -o "$tmp/sf.tar" https://github.com/official-stockfish/Stockfish/releases/download/sf_17.1/stockfish-ubuntu-x86-64-avx2.tar
echo "09e953222dbe80aaea5c33dab265413b295cb8376418445c877708c61e31987d  $tmp/sf.tar" | sha256sum -c --quiet
tar xf "$tmp/sf.tar" -C "$tmp"
cp "$tmp/stockfish/stockfish-ubuntu-x86-64-avx2" engines/stockfish; chmod +x engines/stockfish; touch engines/ready
