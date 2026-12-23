#!/usr/bin/env bash
# The whole failure suite (tests/sim-failures.sh) on four fresh simulators side by side:
#   tests/sim-suite.sh [folder for the logs]
# Builds this checkout, runs every section once, and removes the simulators again. Passes only
# when every section ran to its end with no failure. Needs the internet and about 2 GB of memory; about five minutes on a Raspberry Pi 5.
# It can run beside the product itself: it uses its own ports, networks and volumes.
set -euo pipefail
cd "$(dirname "$0")/.."
export COMPOSE_FILE=docker-compose.sim.yml SIM_IMAGE=faredge-suite-box
export SIM_ZIMS="wikipedia/wikipedia_en_ray-charles_maxi wikipedia/wikipedia_en_knots_maxi"
LOGS="${1:-$(mktemp -d)}"; mkdir -p "$LOGS"

# Which sections share a simulator, in the order they run there. 16 takes the installation apart, so it is last.
GROUPS_OF=("1 2 3 4 5 6" "7 8 9 14" "10 11 15" "12 13 13b 16")
# A section is counted by its heading, so one that has no "if want", or is in no group, stops the run here.
headings="$(sed -n 's/^ *echo "\([0-9][0-9a-z]*\)\. .*/\1/p' tests/sim-failures.sh | sort)"
wanted="$(sed -n 's/^ *if want \([^;]*\);.*/\1/p' tests/sim-failures.sh | sort)"
[[ -n "$headings" && "$headings" == "$wanted" && "$headings" == "$(tr ' ' '\n' <<< "${GROUPS_OF[*]}" | sort)" ]] \
  || { echo "Every section of tests/sim-failures.sh needs its own 'if want' and a place in exactly one group here."; exit 1; }

# One run at a time on a machine: a second one would take over the first one's simulators, and its results.
LOCK=/tmp/faredge-sim-suite.lock
mkdir "$LOCK" 2>/dev/null || { echo "Another run is in progress. If it is not, remove $LOCK."; exit 1; }
trap 'wait; rmdir "$LOCK"' EXIT      # a run that is stopped keeps it until its groups have ended

group() {   # $1 = number, $2 = its sections
  export COMPOSE_PROJECT_NAME="faredge-suite-$1" SIM_NET="10.42.$1$1" SIM_HOST_PORT="86$1""0" SIM_HTTPS_PORT="86$1""1" SIM_ADMIN_PORT="86$1""2"
  docker compose down -v >/dev/null 2>&1 || true
  # shellcheck disable=SC2086  # the sections are separate words
  if docker compose up -d --no-build && tests/sim-failures.sh $2; then echo "GROUP DONE"; fi
  docker compose down -v >/dev/null 2>&1 || true
}

echo "Commit $(git rev-parse --short HEAD 2>/dev/null || echo unknown)$([[ -z "$(git status --porcelain 2>/dev/null)" ]] || echo ', with changes that are not committed'); logs in $LOGS"
docker compose build -q box
for i in "${!GROUPS_OF[@]}"; do group "$((i + 1))" "${GROUPS_OF[$i]}" > "$LOGS/group-$((i + 1)).log" 2>&1 & done
wait

failed=0
for i in "${!GROUPS_OF[@]}"; do
  log="$LOGS/group-$((i + 1)).log"
  grep -a 'FAIL.*\[0m' "$log" && failed=1
  grep -qx 'GROUP DONE' "$log" || { echo "Group $((i + 1)) (sections ${GROUPS_OF[$i]}) did not finish cleanly: see $log"; failed=1; }
done
echo "$(cat "$LOGS"/group-*.log | grep -ac 'PASS.*\[0m') checks passed in $SECONDS seconds."
exit "$failed"
