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

# Send the kit to a machine that is on, and prepare the named games, or all of them.
prepare() {
  echo "Waiting for the machine to accept connections..."
  for _ in $(seq 30); do on true >/dev/null 2>&1 && break; sleep 5; done
  on true
  auth=$(mktemp); trap 'rm -f "$auth"' EXIT; chmod 600 "$auth"
  if [ -n "${CODEX_ONLY:-}${GEMINI_ONLY:-}" ]; then :   # no Claude key on this machine, even if one is set here
  elif [ -n "${ANTHROPIC_API_KEY:-}" ]; then echo "ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY" > "$auth"
  elif [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then echo "CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE_CODE_OAUTH_TOKEN" > "$auth"; fi
  put "$auth" /root/auth.env 0600
  kit=$(mktemp); COPYFILE_DISABLE=1 tar czf "$kit" --exclude anchors --exclude engines --exclude __pycache__ box games $([ -d private ] && echo private) -C .. rleval; put "$kit" /root/kit.tar.gz; rm -f "$kit"
  on sh -c "'mkdir -p /opt/kit && tar xzf /root/kit.tar.gz -C /opt/kit'"
  box setup "$@"
  echo "Ready. The machine is billing now. It stops itself an hour after its last job, or $MAX_HOURS hours after it started."
}

case "${1:-help}" in
up)       # up [GAME...]   the machine, ready for these games only; without a name, for all of them, which takes longer
  if [ -z "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}${CODEX_ONLY:-}${GEMINI_ONLY:-}" ]; then
    echo "Set ANTHROPIC_API_KEY, or CLAUDE_CODE_OAUTH_TOKEN from 'claude setup-token'."
    echo "For a machine that only runs gpt- models, set CODEX_ONLY=1 and run login afterwards."
    echo "For one that only runs gemini- models, set GEMINI_ONLY=1 and run login gemini afterwards."; exit 1; fi
  # A private network of its own, so this box cannot reach your other Fly apps.
  "$FLY" apps create "$APP" --network "$APP-net" ${ORG:+--org "$ORG"} -y
  "$FLY" volumes create keep -a "$APP" --region "$REGION" --size 5 --yes   # finished runs are copied here
  "$FLY" machine run python:3.13-bookworm sh /keeper.sh "$MAX_HOURS" --file-local /keeper.sh=box/keeper.sh --volume keep:/keep -a "$APP" --region "$REGION" \
    --vm-size "$SIZE" --vm-memory "$MEMORY" --rootfs-size 20 --restart no --autostart=false
  prepare "${@:2}" ;;
wake)     # wake [GAME...]   turns a stopped machine on again. Its disk was wiped; saved runs are still in /keep
  "$FLY" machine start "$(machine)" -a "$APP"
  prepare "${@:2}" ;;
login)    # login [key|gemini|gemini plan]   Codex with ChatGPT plan (or key for OPENAI_API_KEY); Antigravity with GEMINI_API_KEY (or gemini plan for your Google plan)
  case "${2:-}" in
    "") ;;
    key) [ -n "${OPENAI_API_KEY:-}" ] || { echo "Set OPENAI_API_KEY first."; exit 1; } ;;
    gemini)
      case "${3:-}" in
        "")
          [ -n "${GEMINI_API_KEY:-}" ] || { echo "Set GEMINI_API_KEY first."; exit 1; }
          auth=$(mktemp); trap 'rm -f "$auth"' EXIT; chmod 600 "$auth"; echo "$GEMINI_API_KEY" > "$auth"
          put "$auth" /root/gemini.key.new 0600
          box agy-setup /root/gemini.key.new
          on mv -f /root/gemini.key.new /root/gemini.key
          on rm -rf /root/agy
          echo "Antigravity is ready."; exit ;;
        plan)
          box agy-setup plan
          on install -d -m 0700 /root/agy
          agy="env HOME=/root/agy AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 AGY_CLI_DISABLE_AUTO_UPDATE=true agy"
          on "$agy login --no-browser"
          on "$agy login --status"
          on test -s /root/agy/.gemini/antigravity-cli/antigravity-oauth-token-unified
          on rm -f /root/gemini.key
          echo "Antigravity is logged in."; exit ;;
        *) echo "login, login key, login gemini or login gemini plan"; exit 1 ;;
      esac ;;
    *) echo "login, login key, login gemini or login gemini plan"; exit 1 ;;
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
standard) # standard MODEL GAME/TASK [papers]   a run under the shared rules in box/standard.json, then its grading
  [ $# -ge 3 ] || { echo "standard MODEL GAME/TASK [papers], e.g. standard opus go/scratch"; exit 1; }
  g=${3%%/*}; s=$(seed "$g"); f=$(mktemp); chmod 600 "$f"; echo "$s" > "$f"
  echo "$(date -u +%FT%TZ) standard $2 $3 seed=$s deals=standard" >> results/seeds.txt
  on install -d -m 0700 /root/seeds; put "$f" "/root/seeds/$g" 0600; rm -f "$f"   # only root can read it
  box standard "${@:2}" ;;
run)      # run MODEL HOURS MAX_USD GAME/TASK [papers]   TEAM=5 for five agents together, TARGET=1 to go on until the task's target is reached
  [ $# -ge 5 ] || { echo "run MODEL HOURS MAX_USD GAME/TASK [papers], e.g. run opus 2 20 go/scratch"; exit 1; }
  box run "${@:2:4}" "$EFFORT" "${@:6}" ${TEAM:+"team=$TEAM"} ${TARGET:+target} ;;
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
restore)  # restore FOLDER   puts a pulled run (results/APP/out/RUN_NAME) back on a machine, to grade it
  [ -f "${2:-}/bot.tar.gz" ] || { echo "restore FOLDER, which holds the run's bot.tar.gz and run.json"; exit 1; }
  d=$(cd "$2" && pwd); t=$(mktemp); COPYFILE_DISABLE=1 tar czf "$t" -C "$(dirname "$d")" "$(basename "$d")"
  put "$t" /root/restore.tar.gz 0600; rm -f "$t"
  box restore "$(basename "$d")" ;;
pull)     # pull   also works after the machine has stopped: it is turned on for this, and stops within about an hour
  if ! on true >/dev/null 2>&1; then
    "$FLY" machine start "$(machine)" -a "$APP" || true
    for _ in $(seq 30); do on true >/dev/null 2>&1 && break; sleep 5; done
  fi
  # A machine about to stop gets another hour. One that was wiped still has the runs in /keep.
  on sh -c "'if [ ! -d /srv/out ] || [ -f /srv/stop-at ]; then echo \$((\$(date +%s) + 3600)) > /srv/stop-at; fi; d=/srv; [ -d /srv/out ] || d=/keep; tar czf /root/out.tar.gz -C \$d out'"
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
