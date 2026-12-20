#!/usr/bin/env bash
# Runs the real build-prepper-box.sh (the project is mounted read-only at /src)
# and then keeps the container alive while the services run.
set -euo pipefail
SRC=/src
WORK=/opt/prepper-box            # writable copy, like a download on a real Pi
RUN=$WORK/build-prepper-box.sh
[[ -f $SRC/build-prepper-box.sh && -f $SRC/VERSION && -d $SRC/admin && -d $SRC/ask ]] || { echo "sim: mount the project at $SRC" >&2; exit 1; }
rm -rf "$WORK"; mkdir -p "$WORK"; cp -R "$SRC/build-prepper-box.sh" "$SRC/VERSION" "$SRC/admin" "$SRC/ask" "$WORK/"; chmod +x "$RUN"

# The installer's own default is the small sample set. SIM_FULL_CONTENT asks for the
# full set (well over 100 GB); SIM_ZIMS names the titles to use instead.
if [[ -n "${SIM_FULL_CONTENT:-}" && -z "${CONTENT:-}" ]]; then export CONTENT=full; fi
if [[ -n "${SIM_ZIMS:-}" ]]; then export CONTENT_LIST="$SIM_ZIMS"; fi
echo "sim: content mode: ${CONTENT:-sample}${CONTENT_LIST:+ (list: $CONTENT_LIST)}"

# A restart must not depend on the internet or re-download anything: if content is
# already here, only (re)configure the services. Updates are started on purpose.
if [[ -z "${SKIP_DOWNLOAD:-}" && -s "${ZIM_DIR:-/srv/zim}/library.xml" ]]; then
  export SKIP_DOWNLOAD=1
  echo "sim: content already present; starting without downloading (update from the console or with: prepperbox update)"
fi

echo "sim: running build-prepper-box.sh (pass ${SIM_PASS:-1})"
"$RUN"

# What prepperbox-resume.service does when a real machine starts: if this container was
# stopped in the middle of an update, carry on with it. (A paused update stays paused.)
box_status="$(prepperbox status 2>&1 || true)"      # read it all first: a search that stops early would end the command mid-line
if grep -q '^State: *interrupted' <<< "$box_status"; then
  echo "sim: an update was interrupted; continuing it"
  prepperbox resume || true
fi

echo
echo "================ report ================"
echo "-- settings saved by the installer:";                 sed 's/^/   /' /etc/prepperbox.conf
echo "-- front door (proxy) configuration:";                sed 's/^/   /' /etc/prepperbox/Caddyfile
if grep -qx 'HOTSPOT=1' /etc/prepperbox.conf; then
  echo "-- hotspot profile 'prepper-ap' as stored (password hidden):"; nmcli con show prepper-ap | sed 's/^/   /'
fi
echo "-- status:";                                          prepperbox status | sed 's/^/   /'
echo "========================================"
echo "Open  http://localhost:${SIM_HOST_PORT:-8480}   or   https://localhost:${SIM_HTTPS_PORT:-8444}"
echo "Console: https://localhost:${SIM_HTTPS_PORT:-8444}/admin/   (admin password: ${ADMIN_PASS:-see above})"
echo "Trust the certificate: http://localhost:${SIM_HOST_PORT:-8480}/trust"

# Stay alive for as long as the container is wanted. Services may be stopped
# and started on purpose (re-runs, the failure tests), so this does not exit
# when kiwix-serve does; the Docker healthcheck reports whether the box answers.
trap 'systemctl stop prepperbox-ask.service; systemctl stop prepperbox-proxy.service; systemctl stop kiwix.service; systemctl stop prepperbox-admin.service; exit 0' TERM INT
while sleep 2; do :; done
