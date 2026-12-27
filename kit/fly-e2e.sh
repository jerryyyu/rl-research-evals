#!/usr/bin/env bash
# Run an RL research task on one Fly machine. Usage: ./fly-e2e.sh COMMAND (see README.md)
set -euo pipefail
cd "$(dirname "$0")"
APP=${APP:-rl-evals5-$(id -un | tr -cd 'a-z0-9' | cut -c1-12)}
SIZE=${SIZE:-performance-16x}; MEMORY=${MEMORY:-32768}; REGION=${REGION:-iad}
EFFORT=${EFFORT:-medium}     # how hard the model thinks: low, medium, high, xhigh or max
MAX_HOURS=${MAX_HOURS:-12}   # the machine turns itself off after this long, whatever happens
FLY=$(command -v fly || command -v flyctl) || { echo "Install flyctl first: https://fly.io/docs/flyctl/install/"; exit 1; }
mkdir -p results

machine() { "$FLY" machine list -a "$APP" -q | head -1 | tr -d '[:space:]'; }
on() { "$FLY" ssh console -a "$APP" --machine "$(machine)" -q --pty=false -C "$*"; }
put() { on rm -f "$2"; "$FLY" ssh sftp put -a "$APP" --machine "$(machine)" -q -m "${3:-0644}" "$1" "$2"; }
box() { on /usr/local/bin/python3 /opt/kit/box/box.py "$@"; }
# seed GAME: one seed for the whole round, so every model is graded on the same games. Agents never see it.
# A seed-GAME.txt in results/ is used for that game instead.
seed() {
  local f=results/round-seed.txt t
  if [ -s "results/seed-$1.txt" ]; then cat "results/seed-$1.txt"; return; fi
  if [ ! -s "$f" ]; then
    t=$(mktemp results/.seed.XXXXXX); python3 -c 'import secrets; print(secrets.randbelow(10**9) + 10**9)' > "$t"
    ln "$t" "$f" 2>/dev/null || true; rm -f "$t"   # ln keeps the first one if two grades start together
  fi
  cat "$f"
}

case "${1:-help}" in
up)       # up [GAME...]   the machine, ready for these games only; without a name, for all of them, which takes longer
  if [ -z "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}${CODEX_ONLY:-}" ]; then
    echo "Set ANTHROPIC_API_KEY, or CLAUDE_CODE_OAUTH_TOKEN from 'claude setup-token'."
    echo "For a machine that only runs gpt- models, set CODEX_ONLY=1 and run login afterwards."; exit 1; fi
  # A private network of its own, so this box cannot reach your other Fly apps.
  "$FLY" apps create "$APP" --network "$APP-net" ${ORG:+--org "$ORG"} -y
  "$FLY" machine run python:3.13-bookworm sleep $((MAX_HOURS * 3600)) -a "$APP" --region "$REGION" \
    --vm-size "$SIZE" --vm-memory "$MEMORY" --rootfs-size 20 --restart no --autostart=false
  echo "Waiting for the machine to accept connections..."
  for _ in $(seq 30); do on true >/dev/null 2>&1 && break; sleep 5; done
  on true
  auth=$(mktemp); trap 'rm -f "$auth"' EXIT; chmod 600 "$auth"
  if [ -n "${CODEX_ONLY:-}" ]; then :   # no Claude key on this machine, even if one is set here
  elif [ -n "${ANTHROPIC_API_KEY:-}" ]; then echo "ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY" > "$auth"
  elif [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then echo "CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE_CODE_OAUTH_TOKEN" > "$auth"; fi
  put "$auth" /root/auth.env 0600
  kit=$(mktemp); COPYFILE_DISABLE=1 tar czf "$kit" --exclude anchors --exclude engines --exclude __pycache__ box games $([ -d private ] && echo private) -C .. rleval; put "$kit" /root/kit.tar.gz; rm -f "$kit"
  on sh -c "'mkdir -p /opt/kit && tar xzf /root/kit.tar.gz -C /opt/kit'"
  box setup "${@:2}"
  echo "Ready. The machine is billing now and stops itself in $MAX_HOURS hours." ;;
login)    # login [key]   installs Codex and logs it in, for gpt- models: your ChatGPT plan, or OPENAI_API_KEY with key
  case "${2:-}" in
    "") ;;
    key) [ -n "${OPENAI_API_KEY:-}" ] || { echo "Set OPENAI_API_KEY first."; exit 1; } ;;
    *) echo "login, or login key"; exit 1 ;;
  esac
  box codex-setup
  on install -d -m 0700 /root/codex
  codex="env HOME=/root CODEX_HOME=/root/codex codex login -c cli_auth_credentials_store=file"
  if [ "${2:-}" = key ]; then
    auth=$(mktemp); trap 'rm -f "$auth"' EXIT; chmod 600 "$auth"; echo "$OPENAI_API_KEY" > "$auth"
    put "$auth" /root/openai.key 0600
    on sh -c "'$codex --with-api-key < /root/openai.key; code=\$?; rm -f /root/openai.key; exit \$code'"
  else on "$codex --device-auth"; fi
  on test -s /root/codex/auth.json && echo "Codex is logged in." ;;
standard) # standard MODEL GAME/TASK [papers]   a run under the shared rules in box/standard.json
  [ $# -ge 3 ] || { echo "standard MODEL GAME/TASK [papers], e.g. standard opus go/scratch"; exit 1; }
  box standard "${@:2}" ;;
run)      # run MODEL HOURS MAX_USD GAME/TASK [papers]
  [ $# -ge 5 ] || { echo "run MODEL HOURS MAX_USD GAME/TASK [papers], e.g. run opus 2 20 go/scratch"; exit 1; }
  box run "${@:2:4}" "$EFFORT" "${@:6}" ;;
status)   box status ;;
grade)    # grade RUN_NAME [DEALS]   without DEALS, the standard number
  [ $# -ge 2 ] || { echo "grade RUN_NAME [DEALS] (names are in status)"; exit 1; }
  n=${3:-standard}; s=$(seed "${2%%-*}"); echo "$(date -u +%FT%TZ) $2 seed=$s deals=$n" >> results/seeds.txt
  box grade "$2" "$s" "$n" ;;
anchor)   # anchor GAME/TASK DEALS
  [ $# -eq 3 ] || { echo "anchor GAME/TASK DEALS, e.g. anchor shengji/improve 3920"; exit 1; }
  s=$(seed "${2%%/*}"); echo "$(date -u +%FT%TZ) anchor $2 seed=$s deals=$3" >> results/seeds.txt
  put "private/anchors/${2/\//-}.tar.gz" /root/anchor.tar.gz 0600
  box anchor "$2" "$s" "$3" ;;
pull)
  on sh -c "'tar czf /root/out.tar.gz -C /srv out'"
  d="results/$APP"; mkdir -p "$d"; t="$d/out-$(date +%Y%m%d-%H%M%S).tar.gz"   # a folder per app, so machines don't mix
  "$FLY" ssh sftp get -a "$APP" --machine "$(machine)" -q /root/out.tar.gz "$t"
  on rm -f /root/out.tar.gz   # or it takes the disk space that grading needs
  tar xzf "$t" -C "$d" && echo "Saved to $d/out"
  for f in "$d"/out/*/score.json; do [ -f "$f" ] && { echo "== $f"; cat "$f"; echo; }; done; true ;;
down)     # deletes the app, its machine and everything on it
  echo "This deletes the Fly app '$APP' and everything on it. Pull results first."
  "$FLY" apps destroy "$APP" ;;
*) sed -n 's/^\([a-z]*\)) *\(# .*\)\{0,1\}$/  \1 \2/p' "$0" ;;
esac
