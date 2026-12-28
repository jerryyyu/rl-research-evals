#!/bin/sh
# The machine's main program: it stays on while this runs, then stops, which wipes its disk but not /keep.
# Usage: keeper.sh HOURS. Ends after HOURS at the latest, or once the time in /srv/stop-at has passed and nothing is busy.
STOP_AT=${STOP_AT:-/srv/stop-at}; LOAD=${LOAD:-/proc/loadavg}; WAIT=${WAIT:-60}
end=$(( $(date +%s) + $1 * 3600 ))
while [ "$(date +%s)" -lt "$end" ]; do
  at=$(cat "$STOP_AT" 2>/dev/null)
  read -r _ _ load _ < "$LOAD"   # the 15-minute average
  if [ -n "$at" ] && [ "$(date +%s)" -ge "$at" ] && [ "${load%%.*}" -eq 0 ]; then exit 0; fi
  sleep "$WAIT"
done
