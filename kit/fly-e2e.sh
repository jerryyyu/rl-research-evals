#!/usr/bin/env bash
# Run an RL research task on one Fly machine. Usage: ./fly-e2e.sh COMMAND (see README.md)
set -euo pipefail
cd "$(dirname "$0")"
APP=${APP:-rl-evals5-$(id -un | tr -cd 'a-z0-9' | cut -c1-12)}
SIZE=${SIZE:-performance-16x}; MEMORY=${MEMORY:-32768}; REGION=${REGION:-iad}
MAX_HOURS=${MAX_HOURS:-12}   # the machine turns itself off after this long, whatever happens
FLY=$(command -v fly || command -v flyctl) || { echo "Install flyctl first: https://fly.io/docs/flyctl/install/"; exit 1; }
mkdir -p results

machine() { "$FLY" machine list -a "$APP" -q | head -1 | tr -d '[:space:]'; }
on() { "$FLY" ssh console -a "$APP" --machine "$(machine)" -q --pty=false -C "$*"; }
put() { on rm -f "$2"; "$FLY" ssh sftp put -a "$APP" --machine "$(machine)" -q -m "${3:-0644}" "$1" "$2"; }
box() { on /usr/local/bin/python3 /opt/kit/box/box.py "$@"; }
seed() { python3 -c 'import secrets; print(secrets.randbelow(10**9) + 10**9)'; }

case "${1:-help}" in
up)
  if [ -z "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    echo "Set ANTHROPIC_API_KEY, or CLAUDE_CODE_OAUTH_TOKEN from 'claude setup-token'."; exit 1; fi
  # A private network of its own, so this box cannot reach your other Fly apps.
  "$FLY" apps create "$APP" --network "$APP-net" ${ORG:+--org "$ORG"} -y
  "$FLY" machine run python:3.13-bookworm sleep $((MAX_HOURS * 3600)) -a "$APP" --region "$REGION" \
    --vm-size "$SIZE" --vm-memory "$MEMORY" --rootfs-size 20 --restart no --autostart=false
  echo "Waiting for the machine to accept connections..."
  for _ in $(seq 30); do on true >/dev/null 2>&1 && break; sleep 5; done
  on true
  auth=$(mktemp); trap 'rm -f "$auth"' EXIT; chmod 600 "$auth"
  if [ -n "${ANTHROPIC_API_KEY:-}" ]; then echo "ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY" > "$auth"
  else echo "CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE_CODE_OAUTH_TOKEN" > "$auth"; fi
  put "$auth" /root/auth.env 0600
  kit=$(mktemp); COPYFILE_DISABLE=1 tar czf "$kit" --exclude r46.tar.gz --exclude engines --exclude __pycache__ box go $([ -d private ] && echo private) -C .. rleval; put "$kit" /root/kit.tar.gz; rm -f "$kit"
  on sh -c "'mkdir -p /opt/kit && tar xzf /root/kit.tar.gz -C /opt/kit'"
  box setup
  echo "Ready. The machine is billing now and stops itself in $MAX_HOURS hours." ;;
run)      # run MODEL HOURS MAX_USD [TASK]
  case "${5:-improve}" in improve|scratch|catan|catan-improve|catan-value|go) ;; *) echo "The task is go, improve, scratch, catan, catan-improve or catan-value"; exit 1 ;; esac
  [ $# -ge 4 ] || { echo "run MODEL HOURS MAX_USD [TASK], e.g. run opus 2 20 scratch"; exit 1; }
  box run "$2" "$3" "$4" "${5:-improve}" ;;
status)   box status ;;
grade)    # grade RUN_NAME DEALS
  [ $# -eq 3 ] || { echo "grade RUN_NAME DEALS (names are in status)"; exit 1; }
  s=$(seed); echo "$(date -u +%FT%TZ) $2 seed=$s deals=$3" >> results/seeds.txt
  box grade "$2" "$s" "$3" ;;
anchor)   # anchor DEALS
  s=$(seed); echo "$(date -u +%FT%TZ) anchor seed=$s deals=${2:-3920}" >> results/seeds.txt
  put private/r46.tar.gz /root/r46.tar.gz 0600
  box anchor "$s" "${2:-3920}" ;;
pull)
  on sh -c "'tar czf /root/out.tar.gz -C /srv out'"
  t="results/out-$(date +%Y%m%d-%H%M%S).tar.gz"
  "$FLY" ssh sftp get -a "$APP" --machine "$(machine)" -q /root/out.tar.gz "$t"
  tar xzf "$t" -C results && echo "Saved to results/out"
  for f in results/out/*/score.json; do [ -f "$f" ] && { echo "== $f"; cat "$f"; echo; }; done; true ;;
down)     # deletes the app, its machine and everything on it
  echo "This deletes the Fly app '$APP' and everything on it. Pull results first."
  "$FLY" apps destroy "$APP" ;;
*) sed -n 's/^\([a-z]*\)) *\(# .*\)\{0,1\}$/  \1 \2/p' "$0" ;;
esac
