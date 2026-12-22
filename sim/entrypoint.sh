#!/usr/bin/env bash
# Runs the real install.sh (the project is mounted read-only at /src)
# and then keeps the container alive while the services run.
set -euo pipefail
SRC=/src
WORK=/opt/far-edge-os            # writable copy, like a download on a real Pi
RUN=$WORK/install.sh
[[ -f $SRC/install.sh && -f $SRC/VERSION && -d $SRC/admin && -d $SRC/ask && -d $SRC/files && -d $SRC/maps && -d $SRC/reader && -d $SRC/brand ]] || { echo "sim: mount the project at $SRC" >&2; exit 1; }
rm -rf "$WORK"; mkdir -p "$WORK"; cp -R "$SRC/install.sh" "$SRC/VERSION" "$SRC/admin" "$SRC/ask" "$SRC/files" "$SRC/maps" "$SRC/reader" "$SRC/brand" "$WORK/"; chmod +x "$RUN"

# The installer's own default is the small sample set. SIM_FULL_CONTENT asks for the
# full set (well over 100 GB); SIM_ZIMS names the titles to use instead.
if [[ -n "${SIM_FULL_CONTENT:-}" && -z "${CONTENT:-}" ]]; then export CONTENT=full; fi
if [[ -n "${SIM_ZIMS:-}" ]]; then export CONTENT_LIST="$SIM_ZIMS"; fi
echo "sim: content mode: ${CONTENT:-sample}${CONTENT_LIST:+ (list: $CONTENT_LIST)}"
# The Ask page answers from collections stored on the box, and proxy mode stores none.
if [[ "${CONTENT:-}" == proxy && "${ASK:-0}" == 1 ]]; then
  echo "sim: CONTENT=proxy stores nothing for the Ask page to read, so the Ask page is left off"
  export ASK=0
fi

# A restart must not depend on the internet or re-download anything: if content is
# already here, only (re)configure the services. Updates are started on purpose.
if [[ -z "${SKIP_DOWNLOAD:-}" && -s "${ZIM_DIR:-/srv/zim}/library.xml" ]]; then
  export SKIP_DOWNLOAD=1
  echo "sim: content already present; starting without downloading (update from the console or with: faredge update)"
fi

echo "sim: running install.sh (pass ${SIM_PASS:-1})"
"$RUN"

# What faredge-resume.service does when a real machine starts: if this container was
# stopped in the middle of an update, carry on with it. (A paused update stays paused.)
box_status="$(faredge status 2>&1 || true)"      # read it all first: a search that stops early would end the command mid-line
if grep -q '^State: *interrupted' <<< "$box_status"; then
  echo "sim: an update was interrupted; continuing it"
  faredge resume || true
fi

echo
echo "================ report ================"
echo "-- settings saved by the installer:";                 sed 's/^/   /' /etc/faredge.conf
echo "-- front door (proxy) configuration:";                sed 's/^/   /' /etc/faredge/Caddyfile
if grep -qx 'HOTSPOT=1' /etc/faredge.conf; then
  echo "-- hotspot profile 'faredge-ap' as stored (password hidden):"; nmcli con show faredge-ap | sed 's/^/   /'
fi
echo "-- status:";                                          faredge status | sed 's/^/   /'
echo "========================================"
echo "Open  http://localhost:${SIM_HOST_PORT:-8480}   or   https://localhost:${SIM_HTTPS_PORT:-8444}"
echo "Home:    http://localhost:${SIM_HOST_PORT:-8480}/   (no passwords: anyone who can reach it can use it)"
echo "Trust the certificate: http://localhost:${SIM_HOST_PORT:-8480}/trust"

# Stay alive for as long as the container is wanted. Services may be stopped
# and started on purpose (re-runs, the failure tests), so this does not exit
# when kiwix-serve does; the Docker healthcheck reports whether the box answers.
trap 'systemctl stop faredge-ask.service; systemctl stop faredge-proxy.service; systemctl stop faredge-library.service; systemctl stop faredge-console.service; exit 0' TERM INT
while sleep 2; do :; done
