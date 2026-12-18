#!/usr/bin/env bash
# Runs the real build-prepper-box.sh (the project is mounted read-only at /src)
# and then keeps kiwix-serve in the foreground.
set -euo pipefail
SRC=/src
WORK=/opt/prepper-box            # writable copy, like a download on a real Pi
RUN=$WORK/build-prepper-box.sh
[[ -f $SRC/build-prepper-box.sh && -f $SRC/VERSION && -d $SRC/admin ]] || { echo "sim: mount the project at $SRC" >&2; exit 1; }
rm -rf "$WORK"; mkdir -p "$WORK"; cp -R "$SRC/build-prepper-box.sh" "$SRC/VERSION" "$SRC/admin" "$WORK/"; chmod +x "$RUN"

# The script's ZIMS list totals well over 100 GB. Unless SIM_FULL_CONTENT=1,
# swap in a few tiny titles so the download/update/cleanup code still runs.
# This edits only the copy inside the container, never your real script.
if [[ -z "${SIM_FULL_CONTENT:-}" ]]; then
  SIM_ZIMS="${SIM_ZIMS:-wikipedia/wikipedia_en_ray-charles_maxi wikipedia/wikipedia_en_knots_maxi stack_exchange/communitybuilding.stackexchange.com_en_all}"
  list=""; for z in $SIM_ZIMS; do list+="  \"$z\"\n"; done
  { sed '/^ZIMS=(/,$d' "$RUN"; echo "ZIMS=("; printf '%b' "$list"; sed '1,/^ZIMS=(/d' "$RUN" | sed '1,/^)/{/^)/!d}'; } > "$RUN.new"
  mv "$RUN.new" "$RUN"; chmod +x "$RUN"
  echo "sim: using small test ZIM list: $SIM_ZIMS"
fi

echo "sim: running build-prepper-box.sh (pass ${SIM_PASS:-1})"
"$RUN"

echo
echo "================ simulation report ================"
echo "-- kiwix.service unit written by the script:";      sed 's/^/   /' /etc/systemd/system/kiwix.service
echo "-- hostname alias (dnsmasq-shared.d/prepper.conf):"; sed 's/^/   /' /etc/NetworkManager/dnsmasq-shared.d/prepper.conf
echo "-- NetworkManager calls the script made:";           sed 's/^/   /' /var/log/sim/nmcli.log
echo "-- hotspot profile 'prepper-ap' as stored (password hidden):"; nmcli con show prepper-ap | sed 's/^/   /'
echo "-- ZIM library:";                                     du -h "${ZIM_DIR:-/srv/zim}"/* | sed 's/^/   /'
echo "-- kiwix-serve: $(systemctl is-active || true), running as $(ps -o user= -p "$(cat /run/kiwix-sim.pid)" 2>/dev/null || echo '?')"
echo "===================================================="
echo "-- update status (prepperbox status):";               prepperbox status | sed 's/^/   /'
echo "===================================================="
echo "sim: open http://localhost:${SIM_HOST_PORT:-8480} on your computer"
echo "sim: update page: http://localhost:${SIM_ADMIN_PORT:-8481}  (admin password: ${ADMIN_PASS:-see above})"

# Stay alive for as long as the container is wanted. Services may be stopped
# and started on purpose (re-runs, the failure tests), so this does not exit
# when kiwix-serve does; the Docker healthcheck reports whether the box answers.
trap 'systemctl stop kiwix.service; systemctl stop prepperbox-admin.service; exit 0' TERM INT
while sleep 2; do :; done
