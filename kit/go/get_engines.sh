#!/usr/bin/env bash
# Download the Go engines the ladder uses into engines/ beside this file. Needs curl, dpkg-deb and python3.
# KataGo is built for Ubuntu 20.04, so it brings the older libraries it needs.
set -euo pipefail
cd "$(dirname "$0")"; [ -e engines/ready ] && exit 0
rm -rf engines; mkdir -p engines/lib; tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
get() { curl -fsSL --retry 4 -m 300 -o "$tmp/$1" "$3"; echo "$2  $tmp/$1" | sha256sum -c --quiet; }
KATA=https://github.com/lightvector/KataGo/releases/download/v1.15.3/katago-v1.15.3-eigenavx2-linux-x64.zip
NETS=https://raw.githubusercontent.com/lightvector/KataGo/v1.15.3/cpp/tests/models
UBUNTU=http://archive.ubuntu.com/ubuntu/pool
B6=g170-b6c96-s175395328-d26788732.bin.gz B10=g170e-b10c128-s1141046784-d204142634.bin.gz
get kata.zip cdfe8bab20bf9389340976f2818042624c74a702c84344ad0f875e0c81507e1d $KATA
get $B6 f5d32604e3675c480c7c8f6aa579a1ea857135628a0afccc8fa56330fbacd38d $NETS/$B6
get $B10 1a8e05a4ea3fca20dab79410cbb566c760767fcdd2fa0b701cfe259a84cc8b04 $NETS/$B10
get gnugo.deb 11a869d8c24b18d4a8d274073c04fff76e0acdcb76a2aa15ee760a71543e0933 $UBUNTU/universe/g/gnugo/gnugo_3.8-9build3_amd64.deb
get ssl.deb 7cf39d70a639017d1dd7c8d36daa2258063608688e449fddf40ffdd46f992a78 $UBUNTU/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2.24_amd64.deb
get zip.deb cfe2a62399352e04289f0608e2e6e105a714005e2466690a854d07e2efb6f905 $UBUNTU/universe/libz/libzip/libzip5_1.5.1-0ubuntu1_amd64.deb
for d in gnugo ssl zip; do dpkg-deb -x "$tmp/$d.deb" "$tmp/x"; done
find "$tmp/x" \( -name libzip.so.5 -o -name libssl.so.1.1 -o -name libcrypto.so.1.1 \) -exec cp -L {} engines/lib/ \;
cp "$tmp/x/usr/games/gnugo" engines/; cp "$tmp/$B6" "$tmp/$B10" engines/
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract("katago", "engines")' "$tmp/kata.zip"
chmod +x engines/katago engines/gnugo; touch engines/ready
