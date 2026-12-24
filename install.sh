#!/usr/bin/env bash
# install.sh — Far Edge OS: turn a Raspberry Pi or any Debian machine into an
#   offline library server, with an optional Wi-Fi hotspot.
#
# Install (on the Pi, Raspberry Pi OS Lite 64-bit, Bookworm or later), from the
# project folder (this script needs the admin/ folder that sits beside it):
#   sudo SSID=FarEdge WIFI_PASS='something-long' bash ./install.sh
#
# Run it again any time to change a setting; anything you do not pass keeps its
# current value, including the Wi-Fi password.
#
# The installer also installs itself as the `faredge` command:
#   sudo faredge update     start a content update in the background
#   faredge status          what is updating now, progress, and update history
#   sudo faredge pause      stop the update, keeping the partial download
#   sudo faredge resume     carry on from where it stopped
#   faredge log             full update history with dates and times
#   faredge doctor          health check: services, ports, library, hotspot
#   sudo faredge wifi       show the hotspot name and password
# The same controls are on a web page served by the box, the console: https://<box>/admin/
#
# Env overrides:
#   SSID                 hotspot name (default FarEdge)
#   WIFI_PASS            hotspot password, 8-63 characters. If unset: kept as it
#                        is on a re-run, generated and shown once on a first install
#   ZIM_DIR              where content lives (mount your SSD here first)
#   ALIAS                hostname clients can type (default box.lan)
#   WIFI_COUNTRY         regulatory domain (default US)
#   ADMIN_PORT           port of the update page (default 8080)
#   SKIP_DOWNLOAD=1      only (re)configure services, no downloads
#   SKIP_VERIFY=1        do not check downloads against the published checksums (this run only)
#   KIWIX_BASE           download from a mirror (https only; remembered for later updates)
#   FORCE=1              proceed despite a failed safety check (SSH over wlan0, unknown OS, no wlan0)

set -Eeuo pipefail    # -E: the error reporter below also sees failures inside functions
(( BASH_VERSINFO[0] >= 4 )) || { echo "bash 4 or newer is required (this is $BASH_VERSION)." >&2; exit 1; }

CONF=/etc/faredge.conf          # settings saved by the installer
STATE_DIR=/var/lib/faredge      # what the updater is doing right now
umask 022                          # status files are read by the (unprivileged) update page
HISTORY=/var/log/faredge-updates.log
SELF=/usr/local/sbin/faredge
LOCK_FILE=/run/faredge.flock    # locked (flock) by an install or a background update while it runs
LOCK_INFO=/run/faredge.flock.info   # "<pid> <install|update>" of whoever holds it
LIST_LOCK=/run/faredge-list.flock   # held briefly while the content list is changed
INSTALL_LOG=""                     # set by the installer; log/warn/die also append here
LIB_DIR=/usr/local/lib/faredge  # installed copy of this script and admin/
SELF_FILE="$(readlink -f "${BASH_SOURCE[0]}")"   # this script, whatever it is called
SRC_DIR="$(dirname "$SELF_FILE")"                # admin/ is expected next to it
VERSION="$(head -n1 "$SRC_DIR/VERSION" 2>/dev/null || true)"; VERSION="${VERSION//[[:space:]]/}"; VERSION="${VERSION:-unknown}"   # the release this copy came from

# Before 0.5.0 everything was named after the project's working title. This is the one
# place that name is written; carry_over (below) moves an old installation to the new names.
OLD=prepperbox
# Saved settings fill in anything not given on the command line.
if [[ ! -r $CONF && -r /etc/$OLD.conf ]]; then CONF_READ=/etc/$OLD.conf; else CONF_READ=$CONF; fi
if [[ -r $CONF_READ ]]; then
  while IFS='=' read -r key value; do
    [[ $key =~ ^(SSID|ZIM_DIR|ALIAS|WIFI_COUNTRY|ADMIN_PORT|KIWIX_BASE|HOTSPOT|CONTENT|CONTENT_LIST|UPSTREAM|TLS|TLS_NAMES|TLS_DEFAULT|PUBLIC_HTTPS_PORT|ASK|ASK_SERVER|ASK_MODEL|MAPS_DEFAULT|DRIVES_DIR)$ && -z "${!key:-}" ]] && printf -v "$key" '%s' "$value"
  done < "$CONF_READ"
fi

SSID="${SSID:-FarEdge}"
WIFI_PASS="${WIFI_PASS:-}"         # empty = keep the current one, or generate one on a first install
ZIM_DIR="${ZIM_DIR:-/srv/zim}"
ALIAS="${ALIAS:-box.lan}"
WIFI_COUNTRY="${WIFI_COUNTRY:-US}"
ADMIN_PORT="${ADMIN_PORT:-8080}"
AP_IP="10.42.0.1"   # NetworkManager's default for ipv4.method=shared
KIWIX_BASE="${KIWIX_BASE:-https://download.kiwix.org/zim}"   # override to use a mirror
[[ "$KIWIX_BASE" =~ ^https://[A-Za-z0-9._:/-]+$ ]] || { echo "KIWIX_BASE must be an https:// address." >&2; exit 1; }

# How the box is reached and what it serves. See README "Ways to run it".
HOTSPOT="${HOTSPOT:-auto}"         # 1 = be a Wi-Fi hotspot, 0 = only serve the network it is on, auto = hotspot if wlan0 exists
CONTENT="${CONTENT:-sample}"       # sample | full | proxy   (CONTENT_LIST overrides the list for sample and full)
                                   # sample is the default so that nothing large downloads unless it is asked for
CONTENT_LIST="${CONTENT_LIST:-}"   # your own list: space-separated "<directory>/<filename prefix>" entries
# One entry is "<folder>/<file name without its date>" on the download server, for
# example wikipedia/wikipedia_en_all_mini. Nothing else is accepted, wherever the list
# comes from, because an entry becomes part of a web address and of a file name.
ENTRY_RE='^[A-Za-z0-9_-]+/[A-Za-z0-9][A-Za-z0-9._-]*$'
MAX_ENTRIES=200
valid_list() {    # $1 = entries separated by spaces: true if every one is a plain entry and there are not too many
  local e words=()
  read -r -a words <<< "$1"          # split on spaces without expanding wildcards
  for e in "${words[@]}"; do
    [[ "$e" =~ $ENTRY_RE ]] || return 1
  done
  (( ${#words[@]} <= MAX_ENTRIES ))
}
# A list chosen in the console is also kept beside the content itself, so it survives a
# re-created container and travels with the drive. A list given here, or saved in the
# settings, comes first. The file is only used if it holds plain entries and nothing else.
LIST_FILE="$ZIM_DIR/content-list"
if [[ -z "$CONTENT_LIST" && -f "$LIST_FILE" && ! -L "$LIST_FILE" ]]; then
  kept_list="$(head -c 20000 "$LIST_FILE" | tr -s '\n' ' ')"; kept_list="${kept_list% }"
  if [[ "$kept_list" =~ ^[A-Za-z0-9._/\ -]+$ ]] && valid_list "$kept_list"; then CONTENT_LIST="$kept_list"; fi
fi
UPSTREAM="${UPSTREAM:-https://browse.library.kiwix.org}"   # proxy mode: the library that is fetched from on demand
TLS="${TLS:-internal}"             # internal = the box's own certificate authority, custom = TLS_CERT + TLS_KEY, off = plain HTTP only
TLS_NAMES="${TLS_NAMES:-}"         # extra names or addresses the box answers to and the certificate covers, space-separated
TLS_DEFAULT="${TLS_DEFAULT:-}"       # which of those names to answer as when a client connects by an address this machine
                                   # does not itself hold (behind Docker port mapping or NAT). One name or address.
PUBLIC_HTTPS_PORT="${PUBLIC_HTTPS_PORT:-443}"   # the HTTPS port as clients see it (differs behind Docker port mapping)
ASK="${ASK:-0}"                     # 1 = add the "Ask" page: a local language model answers from the stored collections
ASK_SERVER="${ASK_SERVER:-http://127.0.0.1:11434}"   # an Ollama-compatible model server; this installer does not install one
ASK_MODEL="${ASK_MODEL:-lfm3}"      # the model the Ask page uses by default; fetched by the model server if it is missing
ASK_ADDR=127.0.0.1:8083
FILES_ADDR=127.0.0.1:8084         # the Files page: documents in $ZIM_DIR/files, and the catalogue of everything stored
KIWIX_ADDR=127.0.0.1:8081          # kiwix-serve and the update page listen only on this machine;
ADMIN_ADDR=127.0.0.1:8082          # the proxy in front of them is what the network talks to
PUBLIC_DIR="$STATE_DIR/public"     # files anyone may fetch: the CA certificate and the page explaining it

# Offline maps. Map data is cut from Protomaps' daily world map (OpenStreetMap data, ODbL)
# with the pmtiles tool and shown in the browser with MapLibre. Every piece is pinned to a
# version and checked against the checksum recorded here before it is used.
MAPS_DIR="$ZIM_DIR/maps"           # downloaded areas: <name>.pmtiles, beside the collections
MAPS_LIST="$MAPS_DIR/areas"        # one area per line: <name> <west,south,east,north> <max zoom>
MAPS_DEFAULT="${MAPS_DEFAULT:-world}"   # world = a 45 MB map of the whole world to start with; none = no map
MAPS_BUILDS=https://build-metadata.protomaps.dev/builds.json   # the list of daily world maps
MAPS_SOURCE_BASE=https://build.protomaps.com
# Place names for the map page's search: GeoNames' towns of 15,000 people or more (CC BY 4.0).
GEONAMES_BASE="${GEONAMES_BASE:-https://download.geonames.org/export/dump}"
PMTILES_VERSION=1.31.2
# shellcheck disable=SC2034  # read through ${!sha_var} in install_maps, by processor type
PMTILES_SHA_arm64=f8bd47e7ea866863489cad588fbaf2f31f42e5821f7a03f009b3769f05801cb1
# shellcheck disable=SC2034
PMTILES_SHA_x86_64=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f
MAPLIBRE_VERSION=5.24.2; MAPLIBRE_SHA=9acd4870b0f816917054f45f2a8bf9525712a04bd3c1f75ed1c48a8ec0d1c00b
PMTILES_JS_VERSION=4.5.0; PMTILES_JS_SHA=23ae7c575578ad24cd579377d69c46550631da219e6f179997ec2cf3b8c937e5
BASEMAPS_VERSION=5.7.2; BASEMAPS_SHA=2d5d41b29cdd2364f7092ad439bd9d170b4f38cbec8858cefbe84d0f98125ce6
# The PDF reader: PDF.js, the build Mozilla makes for older browsers too.
PDFJS_VERSION=6.5.438; PDFJS_SHA=55138aa33b5f1f6f68809895338b947f395f344eb6381d424b2420d6daa6a844
MAP_ASSETS_COMMIT=028c18f713baecad011301ff7a69acc39bcc2ae7; MAP_ASSETS_SHA=57e40e8c512bd8042d0a3a251f19d0d1c8523ad963c666c3c6643bada4dc92d0
PMTILES_BIN="$LIB_DIR/bin/pmtiles"
MAP_NAME_RE='^[a-z0-9][a-z0-9-]{0,39}$'
MAP_BBOX_RE='^-?[0-9]{1,3}(\.[0-9]{1,6})?,-?[0-9]{1,2}(\.[0-9]{1,6})?,-?[0-9]{1,3}(\.[0-9]{1,6})?,-?[0-9]{1,2}(\.[0-9]{1,6})?$'
DRIVES_DIR="${DRIVES_DIR:-}"       # drives mounted below this folder can be copied from and to on the Manage page (for Docker, see README.md)
[[ -z "$DRIVES_DIR" || "$DRIVES_DIR" =~ ^(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$ ]] || { echo "DRIVES_DIR must be a full path of plain letters, digits, dots and dashes." >&2; exit 1; }
[[ "$MAPS_DEFAULT" =~ ^(world|none)$ ]] || { echo "MAPS_DEFAULT must be world or none." >&2; exit 1; }
PROXY_CONF=/etc/faredge/Caddyfile
CA_ROOT=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
[[ "$HOTSPOT" =~ ^(0|1|auto)$ ]] || { echo "HOTSPOT must be 1, 0 or auto." >&2; exit 1; }
[[ "$CONTENT" =~ ^(full|sample|proxy)$ ]] || { echo "CONTENT must be full, sample or proxy." >&2; exit 1; }
[[ "$TLS" =~ ^(internal|custom|off)$ ]] || { echo "TLS must be internal, custom or off." >&2; exit 1; }
[[ "$UPSTREAM" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$ ]] || { echo "UPSTREAM must be https://host or https://host:port, with no path." >&2; exit 1; }
UPSTREAM="${UPSTREAM%/}"
[[ "$ADMIN_PORT" =~ ^[0-9]{1,5}$ && ! "$ADMIN_PORT" =~ ^(80|443|8081|8082)$ ]] || { echo "ADMIN_PORT must be a port number other than 80, 443, 8081 and 8082." >&2; exit 1; }
[[ "$ALIAS" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || { echo "ALIAS must be a host name such as box.lan." >&2; exit 1; }
[[ "$ASK" =~ ^(0|1)$ ]] || { echo "ASK must be 1 or 0." >&2; exit 1; }
[[ "$ASK_SERVER" =~ ^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]] || { echo "ASK_SERVER must be http://host:port of an Ollama-compatible server." >&2; exit 1; }
[[ "$ASK_MODEL" =~ ^[A-Za-z0-9._:/-]+$ ]] || { echo "ASK_MODEL must be a model name such as lfm3 or qwen3.5:2b." >&2; exit 1; }
[[ "$ASK" == 0 || "$CONTENT" != proxy ]] || { echo "ASK=1 needs content stored on this box (CONTENT=sample or full): it must not send automated questions to someone else's library." >&2; exit 1; }
[[ "$PUBLIC_HTTPS_PORT" =~ ^[0-9]{1,5}$ ]] || { echo "PUBLIC_HTTPS_PORT must be a port number." >&2; exit 1; }
[[ -z "$TLS_NAMES" || "$TLS_NAMES" =~ ^[A-Za-z0-9._:\ -]+$ ]] || { echo "TLS_NAMES may contain only names and addresses separated by spaces." >&2; exit 1; }
[[ -z "$TLS_DEFAULT" || "$TLS_DEFAULT" =~ ^[A-Za-z0-9._:-]+$ ]] || { echo "TLS_DEFAULT must be a single name or address." >&2; exit 1; }
if [[ -n "$CONTENT_LIST" ]] && ! { [[ "$CONTENT_LIST" =~ ^[A-Za-z0-9._/\ -]+$ ]] && valid_list "$CONTENT_LIST"; }; then
  echo "CONTENT_LIST entries look like wikipedia/wikipedia_en_all_mini, separated by spaces (at most $MAX_ENTRIES)." >&2; exit 1
fi

# What to download: "<directory>/<filename prefix>" on download.kiwix.org. The
# newest dated file matching each prefix is fetched; anything not found is
# skipped with a warning. Choose with CONTENT, or give your own CONTENT_LIST.
ZIMS_FULL=(
  "wikipedia/wikipedia_en_all_maxi"            # full Wikipedia w/ images (large)
  "wikipedia/wikipedia_en_medicine_maxi"       # WikiMed
  "wikivoyage/wikivoyage_en_all_maxi"
  "ifixit/ifixit_en_all"
  "stack_exchange/diy.stackexchange.com_en_all"
  "stack_exchange/gardening.stackexchange.com_en_all"
  "stack_exchange/cooking.stackexchange.com_en_all"
)
ZIMS_SAMPLE=(                                  # a few megabytes each: enough to try everything
  "wikipedia/wikipedia_en_ray-charles_maxi"
  "wikipedia/wikipedia_en_knots_maxi"
  "stack_exchange/communitybuilding.stackexchange.com_en_all"
)
if [[ "$CONTENT" == proxy ]]; then ZIMS=()
elif [[ -n "$CONTENT_LIST" ]]; then read -r -a ZIMS <<< "$CONTENT_LIST"
elif [[ "$CONTENT" == sample ]]; then ZIMS=("${ZIMS_SAMPLE[@]}")
else ZIMS=("${ZIMS_FULL[@]}"); fi

note() { if [[ -n "$INSTALL_LOG" ]]; then printf '%s  %s\n' "$(date '+%F %T')" "$*" >> "$INSTALL_LOG"; fi; }
log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; note "$*"; }
warn() { printf '\033[1;33m!!\033[0m  %s\n' "$*" >&2; note "WARNING: $*"; }
die()  { printf '\033[1;31mxx\033[0m  %s\n' "$*" >&2; note "ERROR: $*"; exit 1; }
need_root() { [[ $EUID -eq 0 ]] || die "Run with sudo."; }

# Network tools with retries, so one dropped connection doesn't end a long job.
CURL=(curl -fsSL --retry 3 --retry-delay 5 --retry-connrefused --connect-timeout 20)
WGET=(wget --tries=5 --waitretry=15 --retry-connrefused --timeout=60)

# Only one install or update may run at a time. This uses the kernel's file
# locking (flock): the lock belongs to the running process and the kernel drops
# it the instant that process ends, however it ends. So there is no stale lock
# to clean up after a crash or power cut, and no process ID to mistake for
# another. Anyone, root or not, can ask "is it held?" (see acquire_lock).
lock_held() {      # true while an install or update is running
  [[ -e "$LOCK_FILE" ]] && ! flock -sn "$LOCK_FILE" true 2>/dev/null
}
lock_held_at() { [[ -e "$1" ]] && ! flock -sn "$1" true 2>/dev/null; }   # the same question about another lock file
lock_owner() { if lock_held; then cut -d' ' -f1 "$LOCK_INFO" 2>/dev/null || true; fi; }
lock_what()  { if lock_held; then cut -d' ' -f2 "$LOCK_INFO" 2>/dev/null || true; fi; }
lock_busy_message() {
  if [[ "$(lock_what)" == copy ]]; then echo "A copy to or from a drive is running (PID $(lock_owner)). Wait for it to finish, or stop it with: sudo faredge drive stop"; return; fi
  echo "A faredge $(lock_what) is already running (PID $(lock_owner)). Wait for it to finish, or stop it with: sudo faredge pause"
}

acquire_lock() {   # $1 = what is taking the lock, one word: "install", "update" or "content"
  local tries=0
  exec 9>>"$LOCK_FILE"
  # Asking "is it held?" (lock_held, the web app) takes a share of the lock for a moment. That alone must not
  # read as "already running": refuse only when somebody really holds it, and otherwise try again.
  until flock -n 9; do
    if lock_held; then die "$(lock_busy_message)"; fi
    tries=$((tries + 1))      # nobody looks for this long, unless it is stuck or means harm
    if ((tries > 250)); then die "Another program keeps $LOCK_FILE to itself, so this cannot start. Restart the box and try again."; fi
    sleep 0.02
  done
  echo "$$ $1" > "$LOCK_INFO"; HAVE_LOCK=1
}

on_exit() {        # runs however the script ends, so recorded state is always true
  if [[ -n "${MARK_FAILED:-}" && "$(get state)" == running ]]; then
    put state failed; rm -f "$STATE_DIR/phase"; history "stopped with an error${FAIL_HINT:-}"
    if [[ -n "${UNFINISHED:-}" ]]; then put only ""; fi    # a collection update was waiting too: Resume does the whole of it
    # Whatever was in hand did not finish. (A line already marked failed keeps its own reason.)
    if queue_open "${CURRENT_ENTRY:-}"; then queue_set "$CURRENT_ENTRY" failed "" "" "the update stopped with an error"; fi
  fi
  if [[ -n "${HAVE_LOCK:-}" ]]; then rm -f "$LOCK_INFO"; fi    # the lock itself is released by the kernel as we exit
  if [[ -n "${INSTALLING:-}" ]]; then
    warn "The install did not finish. Fix the problem shown above and run the same command again; it is safe to re-run. Log: $INSTALL_LOG"
  fi
}
report_error() {   # ERR trap: say where it stopped ($BASH_COMMAND is shown unexpanded, so no secrets)
  warn "Stopped at line $1 while running: $2"
}

# ---------------------------------------------------------------- content
now()     { date '+%Y-%m-%d %H:%M:%S'; }
human()   { numfmt --to=iec --suffix=B "${1:-0}" 2>/dev/null || echo "${1:-0} bytes"; }
history() { printf '%s  %s\n' "$(now)" "$*" >> "$HISTORY"; }   # dated record of every change
put()     { printf '%s\n' "$2" > "$STATE_DIR/$1"; }           # e.g. put state running
get()     { cat "$STATE_DIR/$1" 2>/dev/null || true; }

# The queue: one line per collection for the update in hand, read by the console's
# downloads page. Fields are separated by tabs: entry, state, file, size in bytes, note.
# States: queued, downloading, verifying, done, current (already up to date), paused, failed.
# Keeping this record is never allowed to stop a download: if it cannot be written (a full
# disk, say), the update goes on and the page shows less.
QUEUE="$STATE_DIR/queue"
queue_start() {  # every collection on the list starts as queued
  local e
  {
    : > "$QUEUE.new"
    if [[ "${UPDATE_ONLY:-}" != maps ]]; then
      for e in ${ZIMS[@]+"${ZIMS[@]}"}; do printf '%s\tqueued\t\t\t\n' "$e" >> "$QUEUE.new"; done
    else
      grep -v '^maps/' "$QUEUE" >> "$QUEUE.new" 2>/dev/null || true     # the collections' lines stay as they were
    fi
    # 4. A stored area is already current; only the others wait.
    read_areas | while read -r e _; do
      if area_current "$e"; then
        printf 'maps/%s\tcurrent\tmaps/%s.pmtiles\t%s\t\n' "$e" "$e" "$(stat -c %s "$MAPS_DIR/$e.pmtiles" 2>/dev/null || true)"
      else printf 'maps/%s\tqueued\t\t\t\n' "$e"; fi
    done >> "$QUEUE.new"
    mv -f "$QUEUE.new" "$QUEUE"
  } 2>/dev/null || true
}
queue_set() {    # $1 = entry, $2 = state, $3 = file, $4 = size, $5 = note (file and size are kept when not given)
  [[ -f "$QUEUE" ]] || return 0
  { Q_ENTRY="$1" Q_STATE="$2" Q_FILE="${3:-}" Q_SIZE="${4:-}" Q_NOTE="${5:-}" awk -F'\t' -v OFS='\t' '
      $1 == ENVIRON["Q_ENTRY"] { $2 = ENVIRON["Q_STATE"]; if (ENVIRON["Q_FILE"] != "") $3 = ENVIRON["Q_FILE"]
                                 if (ENVIRON["Q_SIZE"] != "") $4 = ENVIRON["Q_SIZE"]; $5 = ENVIRON["Q_NOTE"] }
      { print }' "$QUEUE" > "$QUEUE.new" && mv -f "$QUEUE.new" "$QUEUE"; } 2>/dev/null || true
}
queue_open() {   # $1 = entry: true while its line is not final yet (queued, downloading or verifying)
  [[ -n "$1" ]] && grep -qE "^${1//./\\.}"$'\t''(queued|downloading|verifying)'$'\t' "$QUEUE" 2>/dev/null
}

latest_zim() {   # $1 = "dir/prefix" -> prints newest matching filename
  local dir="${1%/*}" prefix="${1##*/}"
  local page
  local rc=0
  page="$("${CURL[@]}" "$KIWIX_BASE/$dir/")" || rc=$?
  if (( rc == 22 )); then return 0; fi        # the server answered "no such folder": nothing to print
  if (( rc )); then return 2; fi              # 2 = could not reach the server at all
  # Editions are dated, and a re-issue in the same month gets a letter: _2026-09.zim, then _2026-09b.zim.
  # Sorted byte by byte (LC_ALL=C), the letter comes after the plain date, so the last one is the newest.
  # Only whole names count: the name must start after a quote, a slash or ">" and end at a quote or "<",
  # so a longer name that ends the same way is not taken for it. Any listing format a mirror uses works.
  local name="${prefix//./\\.}_[0-9]{4}-[0-9]{2}[a-z]?\\.zim"
  { grep -oE "[\"'/>]${name}[\"'<]" <<< "$page" || true; } | { grep -oE "$name" || true; } | LC_ALL=C sort -u | tail -n1
}

remote_size() {  # $1 = URL -> size in bytes (empty if the server doesn't say)
  "${CURL[@]}" -I "$1" | tr -d '\r' | awk 'tolower($1)=="content-length:"{n=$2} END{print n}'
}

free_bytes() { df --output=avail -B1 "$ZIM_DIR" | tail -n1 | tr -d ' '; }

# $1 = file, $2 = its URL -> 0 matches, 1 does not match,
#   2 = the server has no checksum for this file, 3 = could not fetch or read the checksum
# The checksum comes from the same server as the file, so this catches corrupt
# or truncated downloads. It is not protection against a malicious server.
verify_zim() {
  local body code want got
  body="$(mktemp)"
  code="$(curl -sSL --retry 3 --retry-delay 5 --retry-connrefused --connect-timeout 20 \
            -o "$body" -w '%{http_code}' "$2.sha256" 2>/dev/null)" || code=000
  want="$(awk '{print tolower($1); exit}' "$body")"; rm -f "$body"
  if [[ "$code" == 404 ]]; then return 2; fi
  if [[ "$code" != 200 || ! "$want" =~ ^[0-9a-f]{64}$ ]]; then return 3; fi
  got="$(sha256sum "$1" | cut -d' ' -f1)" || return 3     # could not read the file: do not call that a mismatch
  [[ "$got" =~ ^[0-9a-f]{64}$ ]] || return 3
  [[ "$got" == "$want" ]]
}

rebuild_library() {
  shopt -s nullglob
  local zims=("$ZIM_DIR"/*.zim) z new="$ZIM_DIR/library.xml.new"
  (( ${#zims[@]} )) || die "No ZIM files in $ZIM_DIR."
  log "Rebuilding Kiwix library (${#zims[@]} files)"
  # Build beside the live catalogue and swap it in, so the server never reads a half-written one.
  rm -f "$new"
  for z in "${zims[@]}"; do
    if [[ " ${SUPERSEDED:-} " == *" $(basename "$z") "* ]]; then continue; fi      # about to be removed
    if [[ -f "$z.part" ]]; then warn "Skipping incomplete $(basename "$z")"; continue; fi
    if [[ -L "$z" || ! -f "$z" ]]; then warn "Skipping $(basename "$z"): it is not an ordinary file"; continue; fi
    kiwix-manage "$new" add "$z"
  done
  [[ -s "$new" ]] || die "No complete ZIM files in $ZIM_DIR."
  mv -f "$new" "$ZIM_DIR/library.xml"
  secure_library
}

# Root owns the library; the web-facing kiwix user can only read it, so it cannot
# tamper with files that root-run updates write. Run BEFORE anything is written,
# because a box installed by an older version has a kiwix-owned folder.
secure_library() {
  # The folder first: once it is root's, nobody else can add, rename or replace entries.
  if ! { chown root:root "$ZIM_DIR" && chmod 755 "$ZIM_DIR"; } 2>/dev/null; then
    warn "Could not set the owner of $ZIM_DIR (filesystems such as exFAT fix it at mount time). Mount the drive so that root owns its files."
    return 0
  fi
  # A symbolic link here could point anywhere on the system. Removing one deletes only the link.
  local link
  while IFS= read -r -d '' link; do
    warn "Removed symbolic link $(basename "$link") from $ZIM_DIR (links are not followed)."
    history "removed symbolic link $(basename "$link")"
    rm -f "$link"
  done < <(find "$ZIM_DIR" -maxdepth 1 -type l -print0)
  # Only the library's own files: anything else on the same drive is left alone.
  find "$ZIM_DIR" -maxdepth 1 -type f \( -name '*.zim' -o -name '*.zim.part' -o -name 'library.xml*' \) \
    -exec chown root:root {} + -exec chmod 644 {} + 2>/dev/null || true
}

pick_up_additions() {   # collections added to the saved list since this update read it join the end of it
  local saved e have known words=()
  saved="$(saved_list)"
  [[ -n "$saved" ]] || return 0
  read -r -a words <<< "$saved"
  for e in "${words[@]}"; do
    known=0
    for have in ${ZIMS[@]+"${ZIMS[@]}"}; do if [[ "$have" == "$e" ]]; then known=1; break; fi; done
    if (( ! known )); then
      ZIMS+=("$e")
      printf '%s\tqueued\t\t\t\n' "$e" >> "$QUEUE" 2>/dev/null || true
      history "picked up $e, added while this update was running"
    fi
  done
  return 0
}

update_content() {   # download newer editions, drop old ones, rebuild the library
  local entry dir prefix file url old rc total have need free unverified progress=-q
  secure_library
  local problems=0 reached=0
  [[ -t 1 ]] && progress="-q --show-progress"
  mkdir -p "$STATE_DIR"
  # A maps-only run leaves an unfinished collection update (failed, paused or cut off) as it was, so
  # its Resume is still offered and the record of what is left to do is kept.
  UNFINISHED=""
  if [[ "${UPDATE_ONLY:-}" == maps && "$(get state)" =~ ^(failed|paused|running)$ ]]; then UNFINISHED="$(get state)"; fi
  [[ -L "$MAPS_DIR" ]] || clear_map_work        # left by a run that was cut off
  put state running; put started "$(now)"; rm -f "$STATE_DIR"/{current,total,phase}
  MARK_FAILED=1
  if [[ "${UPDATE_ONLY:-}" == maps ]]; then history "map update started"; else history "update started"; fi
  queue_start

  # The list is looked at again before each collection, so one added while this update is
  # running joins the end of it and nobody has to start a second update. "accepting" tells
  # `faredge content add` that additions are still being picked up (see the end of the loop).
  # A maps-only update ("faredge update maps", started when an area is saved) skips the
  # collections and takes only map areas as additions ("accepting maps").
  local next=0
  if [[ "${UPDATE_ONLY:-}" == maps ]]; then next=${#ZIMS[@]}; put accepting maps; else put accepting yes; fi
  while :; do
  while [[ "${UPDATE_ONLY:-}" != maps ]] && pick_up_additions; (( next < ${#ZIMS[@]} )); do
    entry="${ZIMS[next]}"; next=$((next + 1))
    dir="${entry%/*}"; prefix="${entry##*/}"
    CURRENT_ENTRY="$entry"            # so a pause or a failure can be recorded against the right line
    rc=0; file="$(latest_zim "$entry")" || rc=$?
    if (( rc == 2 )); then
      # If nothing has answered yet, the server or the connection is down: stop now
      # instead of timing out once per title.
      if (( reached == 0 )); then
        queue_set "$entry" failed "" "" "could not reach the download server"
        CURRENT_ENTRY=""
        history "server unreachable: $KIWIX_BASE"
        die "Could not reach $KIWIX_BASE. Check the internet connection, then ${INSTALLING:+run the same command again.}${INSTALLING:-run: sudo faredge resume}"
      fi
      warn "Could not reach the download server for $entry (skipping)"
      queue_set "$entry" failed "" "" "could not reach the download server"
      history "server unreachable: $entry"; problems=$((problems + 1)); continue
    fi
    reached=1
    if [[ -z "$file" ]]; then
      warn "Not found on mirror: $entry (skipping)"; history "not found: $entry"
      queue_set "$entry" failed "" "" "not found on the download server"
      problems=$((problems + 1)); continue
    fi

    # Only ever read, serve or write an ordinary file. A link could point anywhere
    # on the system, and a pipe or device in the way would hang the download.
    if [[ -L "$ZIM_DIR/$file" || -L "$ZIM_DIR/$file.part" || ( -e "$ZIM_DIR/$file" && ! -f "$ZIM_DIR/$file" ) ]]; then
      warn "Refusing $file: something that is not an ordinary file is in the way in $ZIM_DIR. Remove it and update again."
      history "refused $file: not an ordinary file"
      queue_set "$entry" failed "$file" "" "something that is not an ordinary file is in the way"
      problems=$((problems + 1)); continue
    fi

    if [[ -f "$ZIM_DIR/$file" && ! -f "$ZIM_DIR/$file.part" ]]; then
      log "Up to date: $file"
      queue_set "$entry" current "$file" "$(stat -c %s "$ZIM_DIR/$file" 2>/dev/null || true)"
    else
      url="$KIWIX_BASE/$dir/$file"
      total="$(remote_size "$url" || true)"
      have="$(stat -c %s "$ZIM_DIR/$file" 2>/dev/null || echo 0)"
      # Refuse to start a download that cannot fit (keeps 200 MB spare). The old
      # edition stays until the new one is verified, so both must fit at once.
      free="$(free_bytes 2>/dev/null || true)"
      if [[ "$total" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]]; then
        need=$(( total - have ))
        if (( need > free - 200000000 )); then
          warn "Not enough space for $file: needs $(human "$need") more, $(human "$free") free (skipping). Free up space, or delete the older edition of this title in $ZIM_DIR to update it in place."
          history "skipped $file: needs $(human "$need") more, $(human "$free") free"
          queue_set "$entry" failed "$file" "$total" "not enough space: needs $(human "$need") more, $(human "$free") free"
          problems=$((problems + 1)); continue
        fi
      else
        warn "Could not check free space for $file (size or free space unknown); downloading anyway."
      fi
      put current "$file"; put total "$total"; put phase downloading
      queue_set "$entry" downloading "$file" "$total"
      if [[ -f "$ZIM_DIR/$file.part" ]]; then
        log "Resuming $file"
        history "resumed $file at $(human "$(stat -c %s "$ZIM_DIR/$file" 2>/dev/null || echo 0)") of $(human "$(get total)")"
      else
        log "Downloading $file"
        history "downloading $file ($(human "$(get total)"))"
      fi
      touch "$ZIM_DIR/$file.part"
      # shellcheck disable=SC2086
      if ! "${WGET[@]}" $progress -c -O "$ZIM_DIR/$file" "$url"; then
        # Keep the partial file and its marker; the next update continues it.
        warn "Download of $file did not complete; it will continue on the next update."
        history "download interrupted: $file"
        queue_set "$entry" failed "$file" "$total" "the download was interrupted; the next update continues it"
        rm -f "$STATE_DIR"/{current,total,phase}; problems=$((problems + 1)); continue
      fi

      # Check the file against the checksum Kiwix publishes before trusting it.
      # The .part marker stays until this passes, so an interruption re-checks.
      unverified="not checked against a checksum (SKIP_VERIFY was set)"
      if [[ -z "${SKIP_VERIFY:-}" ]]; then
        unverified=""
        put phase verifying; log "Verifying $file"
        queue_set "$entry" verifying "$file" "$total"
        rc=0; verify_zim "$ZIM_DIR/$file" "$url" || rc=$?
        if (( rc == 1 )); then
          rm -f "$ZIM_DIR/$file" "$ZIM_DIR/$file.part"; rm -f "$STATE_DIR"/{current,total,phase}
          warn "Checksum mismatch for $file: deleted. It will be downloaded again on the next update."
          history "checksum mismatch: deleted $file"
          queue_set "$entry" failed "$file" "$total" "the file did not match its checksum and was deleted; the next update downloads it again"
          problems=$((problems + 1)); continue      # the previous edition, if any, is kept
        elif (( rc == 3 )); then
          rm -f "$STATE_DIR"/{current,total,phase}
          warn "Could not fetch the checksum for $file. It stays marked incomplete and will be checked on the next update."
          history "checksum unavailable, not yet verified: $file"
          queue_set "$entry" failed "$file" "$total" "downloaded, but its checksum could not be fetched; the next update checks it"
          problems=$((problems + 1)); continue      # .part stays, so it is not served or trusted yet
        elif (( rc == 2 )); then
          warn "The server publishes no checksum for $file; keeping it unverified."
          history "no checksum published for $file"
          unverified="not checked: the server publishes no checksum for it"
        else
          history "verified $file"
        fi
      fi
      rm -f "$ZIM_DIR/$file.part"
      touch "$ZIM_DIR/$file"            # file date = when it was downloaded
      history "finished $file"
      queue_set "$entry" "done" "$file" "$(stat -c %s "$ZIM_DIR/$file" 2>/dev/null || true)" "$unverified"
      rm -f "$STATE_DIR"/{current,total,phase}
    fi

    # drop superseded versions of the same title
    # (only this title's dated files: a longer name that starts the same way is another collection)
    for old in "$ZIM_DIR/${prefix}"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
      if [[ -e "$old" && "$(basename "$old")" != "$file" ]]; then
        log "Removing old $(basename "$old")"; rm -f "$old" "$old.part"
        history "removed old $(basename "$old")"
      fi
    done
  done
  # Then the map areas, which are read from their own list the same way.
  update_maps
  # One last look, holding the list's lock, so nothing can be added between this look and the
  # moment this update stops taking additions. An addition after that waits for this update to
  # end and then takes its own turn (see cmd_content and cmd_maps).
  exec 8>>"$LIST_LOCK"; flock -w 30 8 || true
  if [[ "${UPDATE_ONLY:-}" != maps ]]; then pick_up_additions; fi
  if (( next >= ${#ZIMS[@]} )) && ! maps_waiting; then put accepting no; exec 8>&-; break; fi
  exec 8>&-
  done
  CURRENT_ENTRY=""

  if [[ "${UPDATE_ONLY:-}" != maps ]]; then rebuild_library; fi
  if [[ -n "$UNFINISHED" ]]; then
    put state "$UNFINISHED"; put only ""
    history "the collection update that was $UNFINISHED before is still to finish: faredge resume"
  else put state idle; fi
  put finished "$(now)"; put problems "$problems"
  if (( problems )); then history "update finished with $problems problem(s); see the lines above"
  else history "update finished"; fi
}

# ---------------------------------------------------------------- updates
updater_pid() {   # prints the PID of a live background update, if any (works without root)
  if [[ "$(lock_what)" == update ]]; then lock_owner; fi
}

cmd_update() {    # start (or resume) an update in the background; "maps" = only the map areas
  need_root
  local only="${1:-}"
  [[ -z "$only" || "$only" == maps ]] || die "Use: faredge update [maps]"
  if [[ "$CONTENT" == proxy ]]; then die "Proxy mode stores nothing, so there is nothing to update. To keep content on this box, run the installer again with CONTENT=sample or CONTENT=full."; fi
  if lock_held; then
    if [[ "$(lock_what)" == update ]]; then die "An update is already running. See: faredge status"; fi
    die "$(lock_busy_message)"
  fi
  mkdir -p "$STATE_DIR"
  local marker rc=0 reason
  marker="---- update requested $(now) ----"; echo "$marker" >> "$STATE_DIR/run.log"
  setsid "$0" _run-update ${only:+"$only"} >> "$STATE_DIR/run.log" 2>&1 < /dev/null 9>&- &
  local child=$!
  # Only say "started" once the job really holds the lock. If it ended first,
  # its exit status says whether that was a quick success or a failure.
  for _ in {1..100}; do
    if [[ "$(lock_owner)" == "$child" ]]; then
      log "Update started in the background. Watch it with: faredge status"; return 0
    fi
    kill -0 "$child" 2>/dev/null || break
    sleep 0.1
  done
  if kill -0 "$child" 2>/dev/null; then
    log "Update is starting in the background. Watch it with: faredge status"; return 0
  fi
  wait "$child" || rc=$?
  if (( rc )); then
    # Show what this attempt printed, not a line left over from an earlier run.
    reason="$(sed -n "\\|^$marker\$|,\$p" "$STATE_DIR/run.log" | tail -n +2 | tail -n 1 | sed 's/\x1b\[[0-9;]*m//g')"
    die "The update could not start: ${reason:-no message; see $STATE_DIR/run.log}"
  fi
  log "Update finished straight away. See: faredge status"
}

stop_update() {   # the update was told to stop. $1 = "pause" when a person certainly asked
  rm -f "$STATE_DIR/phase"
  # A collection update was waiting behind this maps-only run: what carries on is the whole update, which has the maps in it too.
  if [[ -n "${UNFINISHED:-}" ]]; then put only ""; fi
  if [[ "${1:-}" == pause || -f "$STATE_DIR/pause-requested" ]]; then
    rm -f "$STATE_DIR/pause-requested"
    put state paused
    # Only a line still in hand: one already marked downloaded or failed keeps what it says.
    if queue_open "${CURRENT_ENTRY:-}"; then queue_set "$CURRENT_ENTRY" paused; fi
    # A map cannot continue from part of a file: its partial copy is deleted, and it starts again.
    if [[ -n "${MAP_PART:-}" ]]; then rm -f "$MAP_PART"; clear_map_work; rm -f "$STATE_DIR"/{current,total}; fi
    history "paused"
  else
    # Nobody asked for a pause, so this is the machine shutting down or restarting. The state
    # is left saying "running": at the next start that reads as interrupted, and the update
    # carries on. A pause is a choice and is kept; a shutdown is not.
    MARK_FAILED=""
    if [[ "${UNFINISHED:-}" == paused ]]; then     # someone had paused the update behind these maps: that still holds
      put state paused
      history "stopped because the system is shutting down; the update was paused before, and waits for: faredge resume"
    else history "stopped because the system is shutting down; it continues at the next start"; fi
  fi
  exit 0
}

run_update() {    # the background job itself (started by cmd_update); $1 = "maps" for map areas only
  need_root
  UPDATE_ONLY="${1:-}"
  mkdir -p "$STATE_DIR"
  trap on_exit EXIT
  trap 'report_error "$LINENO" "$BASH_COMMAND"' ERR
  acquire_lock update
  put only "$UPDATE_ONLY"     # (once this run holds the lock) a resume carries on with the same kind of update
  FAIL_HINT=" (see $STATE_DIR/run.log)"
  rm -f "$STATE_DIR/pause-requested"
  trap 'stop_update pause' INT       # Ctrl-C on a run in the foreground: a person stopping it
  trap 'stop_update' TERM            # "faredge pause", or the system shutting down
  update_content
}

cmd_pause() {     # stop the download but keep the partial file and its .part marker
  need_root
  local pid; pid="$(updater_pid)"
  [[ "$pid" =~ ^[0-9]+$ ]] || die "No update is running."
  put pause-requested "$(now)"       # tells the update this stop is a person's choice, not a shutdown
  # The job leads its own process group (setsid), so this reaches wget too. If it
  # has just ended by itself, there is nothing to signal, which is fine.
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  # The lock is held until the job and its downloader have really gone, so once
  # this loop ends a resume can start at once.
  for _ in {1..60}; do lock_held || break; sleep 0.25; done
  if lock_held; then
    die "The update (PID $pid) has been told to stop but is still finishing its current step. Check again with: faredge status"
  fi
  log "Paused. A collection's partial download is kept and continues; a map area starts again. Continue with: sudo faredge resume"
}

cmd_boot() {      # run when the machine or container starts: carry on with an update that was cut off
  need_root
  # "running" with nothing holding the lock means power was lost, or the container was
  # stopped, in the middle of an update. A paused update stays paused: that was a choice.
  # It runs here, not in the background, so that the service which starts it keeps track of it.
  if [[ "$(get state)" == running ]] && ! lock_held && [[ "$CONTENT" != proxy ]]; then
    # The network is often not ready the moment a machine has started. Wait for the download
    # server for up to five minutes, so a slow start is not recorded as a failed update.
    for _ in {1..30}; do
      if curl -fsS -o /dev/null --head --connect-timeout 8 "$KIWIX_BASE/" 2>/dev/null; then break; fi
      sleep 10
    done
    history "continuing the update that was interrupted"
    mkdir -p "$STATE_DIR"; echo "---- update continued at start-up $(now) ----" >> "$STATE_DIR/run.log"
    run_update "$(get only)" >> "$STATE_DIR/run.log" 2>&1
  fi
}

cmd_resume() {
  need_root
  case "$(get state)" in
    paused|failed|running) cmd_update "$(get only)" ;;   # "running" with no live process = interrupted by power loss
    *) die "Nothing to resume. Start an update with: sudo faredge update" ;;
  esac
}

# ---------------------------------------------------------------- the content list
save_list() {     # $@ = the entries: remember them for updates, and publish them for the console
  local tmp
  tmp="$(mktemp "$CONF.XXXXXX")"
  { grep -v '^CONTENT_LIST=' "$CONF" || true; echo "CONTENT_LIST=$*"; } > "$tmp"
  chmod 644 "$tmp"; mv -f "$tmp" "$CONF"
  # Beside the content too (see LIST_FILE above). The library folder may be writable by
  # others on some drives, so the copy is written to a new file with a name nobody could
  # have prepared (mktemp never follows a link), then moved into place. A move replaces
  # a link that is in the way; a folder in the way is left alone.
  if [[ -L "$LIST_FILE" || ! -d "$LIST_FILE" ]]; then
    if tmp="$(mktemp "$ZIM_DIR/.content-list.XXXXXX" 2>/dev/null)"; then
      if [[ -L "$LIST_FILE" ]]; then rm -f "$LIST_FILE"; fi
      printf '%s\n' "$@" > "$tmp"; chmod 644 "$tmp"; mv -fT "$tmp" "$LIST_FILE"
    else
      warn "Could not save the list beside the content in $ZIM_DIR. It is still saved in the settings."
    fi
  fi
  publish_list "$@"
}
saved_list() {    # the list as last saved, read now: prints it, or nothing if there is none
  local saved
  saved="$(sed -n 's/^CONTENT_LIST=//p' "$CONF" 2>/dev/null | tail -n1)"
  if [[ -n "$saved" && "$saved" =~ ^[A-Za-z0-9._/\ -]+$ ]] && valid_list "$saved"; then printf '%s\n' "$saved"; fi
}
publish_list() {  # the console runs without root and cannot read settings; this file is its copy
  mkdir -p "$STATE_DIR"
  if (( $# )); then printf '%s\n' "$@" > "$STATE_DIR/content-list"; else : > "$STATE_DIR/content-list"; fi
}

# ---------------------------------------------------------------- maps
# An area is a name, a box (west,south,east,north in degrees) and how far in it can be
# zoomed (0 = the whole world on one tile, 15 = streets and buildings). The list is kept
# beside the maps, so it travels with the drive.
valid_area() {   # $1 = name, $2 = box, $3 = max zoom: true if all three are plain and the box is a real box
  [[ "$1" =~ $MAP_NAME_RE && "$2" =~ $MAP_BBOX_RE && "$3" =~ ^[0-9]{1,2}$ ]] || return 1
  (( 10#$3 <= 15 )) || return 1
  awk -F, '{ exit !($1 >= -180 && $3 <= 180 && $2 >= -85.06 && $4 <= 85.06 && $1 < $3 && $2 < $4) }' <<< "$2"
}
read_areas() {   # prints the list's valid lines: <name> <box> <max zoom>
  [[ -f "$MAPS_LIST" && ! -L "$MAPS_LIST" ]] || return 0
  local name box zoom n=0
  while read -r name box zoom _; do
    n=$((n + 1)); (( n <= 200 )) || break
    if valid_area "$name" "$box" "$zoom"; then printf '%s %s %s\n' "$name" "$box" "$zoom"; fi
  done < <(head -c 40000 "$MAPS_LIST")
}
save_areas() {   # stdin = the new list. Written to a fresh file and moved into place, like the content list.
  local tmp
  maps_dir_ready
  tmp="$(mktemp "$MAPS_DIR/.areas.XXXXXX")"
  cat > "$tmp"; chmod 644 "$tmp"; sync "$tmp"
  mv -fT "$tmp" "$MAPS_LIST"
  publish_areas
}
publish_areas() {   # the console's copy, as for the content list
  mkdir -p "$STATE_DIR"
  read_areas > "$STATE_DIR/maps-list.new" && mv -f "$STATE_DIR/maps-list.new" "$STATE_DIR/maps-list"
}
# The map tool's working files, on the maps drive (not /tmp, which is in memory on Raspberry Pi OS).
# A pause, a power cut or a kill can leave them behind, so the folder is emptied before each map,
# after it, on a pause and on a removal. Never served: Caddy serves only <name>.pmtiles.
MAPS_WORK="$MAPS_DIR/.work"
clear_map_work() { [[ -L "$MAPS_WORK" ]] && rm -f "$MAPS_WORK"; rm -rf "$MAPS_WORK"; }
maps_dir_ready() {   # the maps folder, owned by root like the library folder
  [[ -L "$MAPS_DIR" ]] && die "$MAPS_DIR is a link. Remove it and run again."
  mkdir -p "$MAPS_DIR"
  chown root:root "$MAPS_DIR" 2>/dev/null || true; chmod 755 "$MAPS_DIR" 2>/dev/null || true
  if [[ -z "$MAPS_WARNED" && "$(stat -c '%u %a' "$MAPS_DIR" 2>/dev/null)" != "0 755" ]]; then
    MAPS_WARNED=1
    warn "$MAPS_DIR could not be made owned by root and closed to others (a drive formatted exFAT or FAT does not keep owners). Maps still work; use an ext4 drive to keep them safe from other users."
  fi
}
find_map_source() {   # sets MAP_SOURCE to the newest world map, once per run (call it directly, not in $(...))
  local key
  [[ -z "${MAP_SOURCE:-}" ]] || return 0
  key="$("${CURL[@]}" "$MAPS_BUILDS" 2>/dev/null | grep -oE '"key" *: *"[0-9]{8}\.pmtiles"' | grep -oE '[0-9]{8}\.pmtiles' | sort | tail -n1)" || true
  [[ "$key" =~ ^[0-9]{8}\.pmtiles$ ]] || return 1
  MAP_SOURCE="$MAPS_SOURCE_BASE/$key"
}
area_size() {   # $1 = source, $2 = box, $3 = max zoom -> bytes the area will take, from the tool's own count; nothing if unknown
  "$PMTILES_BIN" extract "$1" /dev/null --bbox="$2" --maxzoom="$3" --dry-run 2>&1 \
    | grep -oE 'archive size of [0-9]+(\.[0-9]+)? [kKMGT]?B' | tail -n1 \
    | awk '{ n = $4; u = toupper($5); m = (u == "KB") ? 1e3 : (u == "MB") ? 1e6 : (u == "GB") ? 1e9 : (u == "TB") ? 1e12 : 1; printf "%d\n", n * m }'
}
MAP_PART=""         # the map being written right now, so a pause can delete it
MAP_SOURCE=""       # the newest world map's address, looked up once per run (never taken from the environment)
MAPS_WARNED=""      # the folder-owner warning is given once per run
MAPS_TRIED=" "      # areas this update has already tried, so a failing one is not retried in a loop
area_current() {   # $1 = name: its map is stored, and nobody has asked for a newer one
  [[ -f "$MAPS_DIR/$1.pmtiles" && ! -L "$MAPS_DIR/$1.pmtiles" && ! -e "$MAPS_DIR/$1.refresh" ]]
}
maps_waiting() {    # true if an area on the list is still to be downloaded and this update has not tried it
  local name box zoom
  [[ -x "$PMTILES_BIN" ]] || return 1
  while read -r name box zoom; do
    [[ -n "$name" && "$MAPS_TRIED" != *" $name "* ]] && ! area_current "$name" && return 0
  done < <(read_areas)
  return 1
}
update_maps() {     # downloads each area not stored yet; the list is read again after each one
  local name box zoom entry file part src size free found
  [[ -x "$PMTILES_BIN" ]] || return 0
  maps_dir_ready
  while :; do
    found=""
    while read -r name box zoom; do
      [[ -n "$name" ]] || continue
      entry="maps/$name"; file="$MAPS_DIR/$name.pmtiles"
      grep -q "^$entry"$'\t' "$QUEUE" 2>/dev/null || printf '%s\tqueued\t\t\t\n' "$entry" >> "$QUEUE" 2>/dev/null || true
      # Each area is dealt with once per update: one downloaded a moment ago keeps its line saying so.
      [[ "$MAPS_TRIED" == *" $name "* ]] && continue
      if area_current "$name"; then
        queue_set "$entry" current "maps/$name.pmtiles" "$(stat -c %s "$file" 2>/dev/null || true)"
        continue                      # not "tried": a newer one may still be asked for while this update runs
      fi
      found="$name $box $zoom"; break
    done < <(read_areas)
    [[ -n "$found" ]] || return 0
    read -r name box zoom <<< "$found"
    MAPS_TRIED+="$name "; entry="maps/$name"; file="$MAPS_DIR/$name.pmtiles"; part="$MAPS_DIR/$name.downloading.pmtiles"
    CURRENT_ENTRY="$entry"
    if ! find_map_source; then
      warn "Could not reach the map server for $name (skipping)"; history "map server unreachable: $name"
      queue_set "$entry" failed "" "" "could not reach the map server"; problems=$((problems + 1)); continue
    fi
    src="$MAP_SOURCE"
    size="$(area_size "$src" "$box" "$zoom" || true)"
    free="$(free_bytes 2>/dev/null || true)"
    if ! [[ "$size" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]]; then
      warn "Could not work out the size of the map of $name, or the free space (skipping)."
      history "skipped map $name: size or free space unknown"
      queue_set "$entry" failed "maps/$name.pmtiles" "" "its size or the free space could not be worked out; the next update tries again"
      problems=$((problems + 1)); continue
    fi
    # The map tool may keep a working copy while it assembles the file, so room for twice the size is needed.
    if (( 2 * size > free - 200000000 )); then
      warn "Not enough space for the map of $name: needs $(human "$((2 * size))") while downloading, $(human "$free") free (skipping)."
      history "skipped map $name: needs $(human "$((2 * size))") while downloading, $(human "$free") free"
      queue_set "$entry" failed "maps/$name.pmtiles" "$size" "not enough space: needs $(human "$((2 * size))") while downloading, $(human "$free") free"
      problems=$((problems + 1)); continue
    fi
    rm -f "$part"
    log "Downloading the map of $name"; history "downloading map $name ($(human "${size:-0}"))"
    put current "maps/$name.pmtiles"; put total "${size:-0}"; put phase downloading
    queue_set "$entry" downloading "maps/$name.pmtiles" "$size"
    MAP_PART="$part"
    clear_map_work; mkdir -m 700 "$MAPS_WORK"
    # Its working files go on the maps drive, not /tmp, which is in memory on Raspberry Pi OS.
    if ! TMPDIR="$MAPS_WORK" "$PMTILES_BIN" extract "$src" "$part" --bbox="$box" --maxzoom="$zoom" >> "$STATE_DIR/run.log" 2>&1; then
      MAP_PART=""; clear_map_work
      rm -f "$part"; rm -f "$STATE_DIR"/{current,total,phase}
      warn "The map of $name did not download; it is tried again on the next update."; history "map download failed: $name"
      queue_set "$entry" failed "maps/$name.pmtiles" "$size" "the download did not complete; the next update tries again"
      problems=$((problems + 1)); continue
    fi
    put phase verifying; queue_set "$entry" verifying
    if ! "$PMTILES_BIN" verify "$part" >> "$STATE_DIR/run.log" 2>&1; then
      MAP_PART=""; clear_map_work; rm -f "$part"; rm -f "$STATE_DIR"/{current,total,phase}
      warn "The map of $name was damaged and has been deleted."; history "map damaged, deleted: $name"
      queue_set "$entry" failed "maps/$name.pmtiles" "$size" "the downloaded map was damaged and was deleted; the next update tries again"
      problems=$((problems + 1)); continue
    fi
    # On the drive before it takes its final name, so a power cut never leaves a broken map counted as stored.
    chmod 644 "$part"; sync "$part"; mv -fT "$part" "$file"; rm -f "$MAPS_DIR/$name.refresh"; sync "$MAPS_DIR"; MAP_PART=""; clear_map_work
    rm -f "$STATE_DIR"/{current,total,phase}
    history "finished map $name"
    queue_set "$entry" "done" "maps/$name.pmtiles" "$(stat -c %s "$file" 2>/dev/null || true)"
    CURRENT_ENTRY=""
  done
}

fetch_pinned() {  # $1 = address, $2 = the SHA-256 it must have, $3 = where to put it. Nothing is kept unless it matches.
  local tmp got
  tmp="$(mktemp)"
  if ! "${CURL[@]}" -o "$tmp" "$1"; then rm -f "$tmp"; return 1; fi
  got="$(sha256sum "$tmp" | cut -d' ' -f1)"
  if [[ "$got" != "$2" ]]; then rm -f "$tmp"; warn "Refused $1: its checksum is $got, not the $2 this installer expects."; return 1; fi
  mv -f "$tmp" "$3"
}
install_maps() {  # the map viewer (MapLibre, PMTiles, the Protomaps style, fonts and icons) and the pmtiles tool
  local arch sha_var work dir stamp="$LIB_DIR/maps/.versions" want
  want="$PMTILES_VERSION $MAPLIBRE_VERSION $PMTILES_JS_VERSION $BASEMAPS_VERSION $MAP_ASSETS_COMMIT"
  mkdir -p "$LIB_DIR/bin"
  if [[ -x "$PMTILES_BIN" && "$(cat "$stamp" 2>/dev/null)" == "$want" ]]; then return 0; fi
  case "$(uname -m)" in
    aarch64|arm64) arch=arm64 ;;
    x86_64|amd64)  arch=x86_64 ;;
    *) warn "Offline maps are not available on $(uname -m) yet."; return 0 ;;
  esac
  sha_var="PMTILES_SHA_$arch"
  log "Installing the map viewer and the map tool"
  work="$(mktemp -d)"
  if ! { fetch_pinned "https://github.com/protomaps/go-pmtiles/releases/download/v$PMTILES_VERSION/go-pmtiles_${PMTILES_VERSION}_Linux_$arch.tar.gz" "${!sha_var}" "$work/tool.tgz" \
      && fetch_pinned "https://registry.npmjs.org/maplibre-gl/-/maplibre-gl-$MAPLIBRE_VERSION.tgz" "$MAPLIBRE_SHA" "$work/maplibre.tgz" \
      && fetch_pinned "https://registry.npmjs.org/pmtiles/-/pmtiles-$PMTILES_JS_VERSION.tgz" "$PMTILES_JS_SHA" "$work/pmtiles.tgz" \
      && fetch_pinned "https://registry.npmjs.org/@protomaps/basemaps/-/basemaps-$BASEMAPS_VERSION.tgz" "$BASEMAPS_SHA" "$work/basemaps.tgz" \
      && fetch_pinned "https://codeload.github.com/protomaps/basemaps-assets/tar.gz/$MAP_ASSETS_COMMIT" "$MAP_ASSETS_SHA" "$work/assets.tgz"; }; then
    rm -rf "$work"; warn "Could not download the map viewer, so maps are not available until the installer runs again with internet."; return 0
  fi
  tar xzf "$work/tool.tgz" -C "$work" pmtiles
  install -m 755 "$work/pmtiles" "$PMTILES_BIN"
  mkdir -p "$LIB_DIR/maps/vendor"
  tar xzf "$work/maplibre.tgz" -C "$work" package/dist/maplibre-gl.js package/dist/maplibre-gl.css
  tar xzf "$work/pmtiles.tgz" -C "$work" package/dist/pmtiles.js
  tar xzf "$work/basemaps.tgz" -C "$work" package/dist/basemaps.js
  install -m 644 "$work"/package/dist/{maplibre-gl.js,maplibre-gl.css,pmtiles.js,basemaps.js} "$LIB_DIR/maps/vendor/"
  tar xzf "$work/assets.tgz" -C "$work"
  dir="$work/basemaps-assets-$MAP_ASSETS_COMMIT"
  rm -rf "$LIB_DIR/maps/fonts" "$LIB_DIR/maps/sprites"
  cp -R "$dir/fonts" "$LIB_DIR/maps/fonts"
  mkdir -p "$LIB_DIR/maps/sprites"; cp -R "$dir/sprites/v4" "$LIB_DIR/maps/sprites/v4"
  chmod -R a+rX "$LIB_DIR/maps"
  printf '%s\n' "$want" > "$stamp"
  rm -rf "$work"
}

install_reader() {   # the page PDFs open in: PDF.js's own viewer, set up by reader/faredge.js
  local dir="$LIB_DIR/reader" work want="$PDFJS_VERSION 1"     # the second number: how its page is changed below
  mkdir -p "$dir"
  if [[ "$SRC_DIR" != "$LIB_DIR" ]]; then install -m 644 "$SRC_DIR"/reader/faredge.{js,css} "$dir/"; fi
  if [[ -s "$dir/web/viewer.html" && "$(cat "$dir/.version" 2>/dev/null)" == "$want" ]]; then return 0; fi
  log "Installing the PDF reader"
  work="$(mktemp -d)"
  if ! fetch_pinned "https://github.com/mozilla/pdf.js/releases/download/v$PDFJS_VERSION/pdfjs-$PDFJS_VERSION-legacy-dist.zip" "$PDFJS_SHA" "$work/pdfjs.zip"; then
    rm -rf "$work"
    if [[ -e "$dir/.version" ]]; then warn "Could not download the newer PDF reader, so the one on the box stays."
    else warn "Could not download the PDF reader, so PDFs open in the browser's own until the installer runs again with internet."; fi
    return 0
  fi
  mkdir "$work/new"
  python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$work/pdfjs.zip" "$work/new"
  find "$work/new" \( -name '*.map' -o -name '*.pdf' -o -name 'debugger.*' \) -delete
  # Its page gets the box's own set-up first, and may only fetch from this box.
  sed -i -e 's#<script src="../build/pdf.mjs"#<link rel="stylesheet" href="../faredge.css"><script src="../faredge.js"></script>\n&#' \
    -e "s#connect-src \*#connect-src 'self'#" "$work/new/web/viewer.html"
  if ! grep -q 'faredge.js' "$work/new/web/viewer.html"; then rm -rf "$work"; warn "The PDF reader is not laid out as expected, so it was left out."; return 0; fi
  rm -f "$dir/.version"      # written last: without it the reader is not used
  rm -rf "$dir/web" "$dir/build"
  mv "$work/new/web" "$work/new/build" "$work/new/LICENSE" "$dir/"
  chmod -R a+rX "$dir"
  printf '%s\n' "$want" > "$dir/.version"
  rm -rf "$work"
}

install_places() {   # the list of places the map page searches, built from GeoNames; refreshed when over 30 days old
  local out="$LIB_DIR/maps/places.json" work f
  if [[ -s "$out" && -z "$(find "$out" -mtime +30 2>/dev/null)" ]]; then return 0; fi
  work="$(mktemp -d)"
  for f in cities15000.zip admin1CodesASCII.txt countryInfo.txt; do
    if ! "${CURL[@]}" -o "$work/$f" "$GEONAMES_BASE/$f"; then
      rm -rf "$work"; warn "Could not download place names for the map search; searching works once the installer runs again with internet."; return 0
    fi
  done
  # The script is the project's own; the downloaded files are only read as data (python3 -I ignores the folder they are in).
  if python3 -I "$SRC_DIR/admin/places.py" "$work" "$out" >/dev/null; then log "Map search: place names installed"
  else warn "The place names did not build; the map search keeps the list it had."; fi
  rm -rf "$work"
}

cmd_maps() {      # list | add <name> <west,south,east,north> <max zoom> | refresh <name> | remove <name>
  local action="${1:-list}" name="${2:-}" box="${3:-}" zoom="${4:-}" areas joining=""
  case "$action" in
    list)   read_areas; return 0 ;;
    add)    need_root
            if [[ $# -ne 4 ]] || ! valid_area "$name" "$box" "$zoom"; then
              die "Use: faredge maps add <name> <west,south,east,north> <max zoom 0-15>, for example: faredge maps add denver -105.3,39.5,-104.6,40.0 15"
            fi ;;
    remove|refresh) need_root; [[ $# -eq 2 && "$name" =~ $MAP_NAME_RE ]] || die "Use: faredge maps $action <name>" ;;
    *)      die "Use: faredge maps list | add <name> <west,south,east,north> <max zoom> | refresh <name> | remove <name>" ;;
  esac
  [[ -r $CONF ]] || die "This box is not installed yet. Run the installer first."
  [[ "$CONTENT" != proxy ]] || die "Proxy mode stores nothing, so it keeps no maps. Run the installer again with CONTENT=sample or CONTENT=full."
  [[ -x "$PMTILES_BIN" ]] || die "The map tool is not installed. Run the installer again while the box can reach the internet."
  exec 8>>"$LIST_LOCK"
  flock -w 20 8 || die "The list is being changed by someone else. Try again in a moment."
  # The same rules as for collections: an area may join an update that is still taking
  # additions, and so may a request for a newer map; removing deletes a map, so it never runs beside an update.
  if [[ "$action" != remove && "$(lock_what)" == update && "$(get accepting)" != no ]]; then joining=1
  elif [[ "$action" != remove && "$(lock_what)" == update ]]; then
    exec 9>>"$LOCK_FILE"
    flock -w 90 9 || die "$(lock_busy_message)"
    echo "$$ content" > "$LOCK_INFO"; HAVE_LOCK=1; trap on_exit EXIT
  else acquire_lock content; trap on_exit EXIT; fi
  areas="$(read_areas)"
  if [[ "$action" == add ]]; then
    if grep -q "^$name " <<< "$areas"; then die "An area called $name is already saved. Choose another name, or remove that one first."; fi
    (( $(grep -c . <<< "$areas") < 200 )) || die "The list of map areas is full (200). Remove one first."
    { if [[ -n "$areas" ]]; then printf '%s\n' "$areas"; fi; printf '%s %s %s\n' "$name" "$box" "$zoom"; } | save_areas
    history "map area added: $name ($box, detail to zoom $zoom)"
    if [[ -n "$joining" ]]; then log "Added the map area $name. It joins the update that is running."
    else log "Added the map area $name. It is downloaded by the next update."; fi
    return 0
  fi
  grep -q "^$name " <<< "$areas" || die "No map area is called $name."
  maps_dir_ready
  if [[ "$action" == refresh ]]; then
    # A marker, not a deletion: the map on the box stays in use until the new one has arrived and been checked.
    rm -f "$MAPS_DIR/$name.refresh"; : > "$MAPS_DIR/$name.refresh"
    history "a newer map was asked for: $name"
    if [[ -z "$joining" ]]; then queue_set "maps/$name" queued; fi     # (a running update keeps that list itself)
    if [[ -f "$MAPS_DIR/$name.pmtiles" ]]; then log "The next update downloads a newer map of $name. The one on the box stays in use until then."
    else log "The map of $name is not on the box yet. The next update downloads the newest one."; fi
    return 0
  fi
  awk -v n="$name" '$1 != n' <<< "$areas" | save_areas
  rm -f "$MAPS_DIR/$name.refresh" "$MAPS_DIR/$name.pmtiles" "$MAPS_DIR/$name.downloading.pmtiles"
  clear_map_work
  if [[ -f "$QUEUE" ]]; then
    { awk -F'\t' -v e="maps/$name" '$1 != e' "$QUEUE" > "$QUEUE.new" && mv -f "$QUEUE.new" "$QUEUE"; } 2>/dev/null || true
  fi
  history "map area removed: $name"
  log "Removed the map area $name and deleted its map."
}

cmd_content() {   # list | add <entry> | remove <entry>
  local action="${1:-list}" entry="${2:-}" e prefix saved joining removed=0 shared=0 served=0 complete=0 kept=() mine=()
  case "$action" in
    list)   if (( ${#ZIMS[@]} )); then printf '%s\n' "${ZIMS[@]}"; fi; return 0 ;;
    add|remove) ;;
    *)      die "Use: faredge content list | add <entry> | remove <entry>" ;;
  esac
  need_root
  [[ $# -eq 2 && "$entry" =~ $ENTRY_RE ]] || die "Give one entry such as wikipedia/wikipedia_en_all_mini."
  [[ -r $CONF ]] || die "This box is not installed yet. Run the installer first."
  [[ "$CONTENT" != proxy ]] || die "Proxy mode stores nothing, so it has no content list. Run the installer again with CONTENT=sample or CONTENT=full."
  # Two changes to the list never overlap: each waits its turn on a lock of its own.
  exec 8>>"$LIST_LOCK"
  flock -w 20 8 || die "The list is being changed by someone else. Try again in a moment."
  # A running update only reads the list, and picks up what is added to it, so adding is
  # allowed while one runs and is still taking additions. Once it has stopped taking them, an
  # addition waits (up to 90 seconds) for it to end, so the next update is not refused.
  # Removing deletes files, so it never runs beside an update.
  joining=""
  if [[ "$action" == add && "$(lock_what)" == update && "$(get accepting)" == yes ]]; then joining=1
  elif [[ "$action" == add && "$(lock_what)" == update ]]; then
    exec 9>>"$LOCK_FILE"
    flock -w 90 9 || die "$(lock_busy_message)"
    echo "$$ content" > "$LOCK_INFO"; HAVE_LOCK=1; trap on_exit EXIT
  else acquire_lock content; trap on_exit EXIT; fi
  # The list was read when this command started. Read it again now that nothing else can
  # change it, so a change that finished in between is not lost.
  saved="$(saved_list)"
  if [[ -n "$saved" ]]; then read -r -a ZIMS <<< "$saved"; fi
  if [[ "$action" == add ]]; then
    for e in "${ZIMS[@]}"; do
      if [[ "$e" == "$entry" ]]; then log "Already on the list: $entry"; return 0; fi
    done
    (( ${#ZIMS[@]} < MAX_ENTRIES )) || die "The list is full ($MAX_ENTRIES entries). Remove one first."
    save_list "${ZIMS[@]}" "$entry"
    history "added to the list: $entry"
    if [[ -n "$joining" ]]; then log "Added $entry. It joins the update that is running."
    else log "Added $entry. It is downloaded by the next update."; fi
    return 0
  fi
  prefix="${entry##*/}"
  for e in "${ZIMS[@]}"; do
    if [[ "$e" == "$entry" ]]; then removed=1; continue; fi
    kept+=("$e")
    # The same file name listed under another folder: the files on disk are that entry's too.
    if [[ "${e##*/}" == "$prefix" ]]; then shared=1; fi
  done
  (( removed )) || die "Not on the list: $entry"
  (( ${#kept[@]} )) || die "At least one collection must stay on the list. Add another before removing this one."
  # Work out what would be left before changing anything, so the list, the files and the
  # library the server reads never disagree. Only this title's dated files are its own:
  # a longer name that merely starts the same way is another collection.
  shopt -s nullglob
  if (( ! shared )); then
    for e in "$ZIM_DIR/$prefix"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
      if [[ -L "$e" ]]; then warn "Left $(basename "$e") alone: it is a link, not a file."; continue; fi
      mine+=("$e")
      if [[ -f "$e" && ! -f "$e.part" ]]; then served=$((served + 1)); fi
    done
  fi
  for e in "$ZIM_DIR"/*.zim; do
    if [[ -f "$e" && ! -L "$e" && ! -f "$e.part" ]]; then complete=$((complete + 1)); fi
  done
  if (( served && complete == served )); then
    die "This is the only collection stored on the box, so the library would be empty. Download another first (add it, then update), then remove this one."
  fi
  save_list "${kept[@]}"
  for e in ${mine[@]+"${mine[@]}"}; do
    rm -f "$e" "$e.part"; history "deleted $(basename "$e")"
  done
  history "removed from the list: $entry"
  if (( served )); then rebuild_library; fi       # something the server was offering has gone
  if (( shared )); then log "Removed $entry from the list. Its files stay: another entry on the list uses the same file name."
  else log "Removed $entry and deleted its files."; fi
}

# ---- copying by drive ----
# A drive carries a folder "far-edge": zim/ and maps/ as they are on the box, with their two lists, and SHA256SUMS over the big files.
DRIVE_ZIM_RE='^[A-Za-z0-9][A-Za-z0-9._-]*_[0-9]{4}-[0-9]{2}[a-z]?\.zim$'
DRIVE_TMP=""        # the file being written now; removed however the command ends
drive_exit() { drive_drop; on_exit; }
drive_drop() { if [[ -n "$DRIVE_TMP" ]]; then rm -f "$DRIVE_TMP"; DRIVE_TMP=""; fi; }
plain_file() { [[ -f "$1" && ! -L "$1" ]]; }
space_at() { df --output=avail -B1 "$1" 2>/dev/null | tail -n1 | tr -d ' '; }
drive_leftovers() {   # $1 = folder: what a copy that was cut off left there
  find "${1:?}" -maxdepth 1 ! -type d -name '.copying-*' -delete 2>/dev/null || true
}
listed_sum() {   # $1 = the drive's folder, $2 = file as listed: its checksum, or nothing
  plain_file "$1/SHA256SUMS" || return 0
  awk -v f="$2" 'length($1) == 64 && $1 ~ /^[0-9a-f]+$/ && substr($0, 67) == f { s = $1 } END { if (s) print s }' "$1/SHA256SUMS"
}
drive_temp() {   # $1 = folder: a new file in it, under a name nobody could have put a link at. Sets DRIVE_TMP.
  DRIVE_TMP="$(mktemp "$1/.copying-XXXXXXXX")"
}
drive_now() {    # $1 = name, $2 = its size: what is being copied, for the Manage page
  if [[ -n "${DRIVE_JOB:-}" ]]; then printf '%s\n' "$1" "$2" "$DRIVE_TMP" > "$STATE_DIR/drive-now" 2>/dev/null || true; fi
}
copy_summed() {  # $1 = from, $2 = to: sets SUM to the checksum of what was read; fails if either side fails
  SUM="$(tee "$2" < "$1" | sha256sum | cut -d' ' -f1)" || return 1
  sync "$2" && [[ "$(stat -c %s "$1")" == "$(stat -c %s "$2")" ]]
}
zim_sound() {    # a collection ends with the MD5 of everything before it, so damage shows even without a list of checksums
  local size; size="$(stat -c %s "$1")"
  (( size > 96 )) || return 1
  [[ "$(head -c -16 "$1" | md5sum | cut -d' ' -f1)" == "$(tail -c 16 "$1" | od -An -v -tx1 | tr -d ' \n')" ]]
}
drive_ready() {  # $1 = command, $2 = folder
  need_root
  [[ -n "$2" && -d "$2" ]] || die "Use: faredge $1 <folder of the drive>, for example: faredge $1 /media/usb"
  [[ -r $CONF ]] || die "This box is not installed yet. Run the installer first."
  [[ "$CONTENT" != proxy ]] || die "Proxy mode stores nothing, so there is nothing to copy."
  case "$(readlink -f "$2")/" in "$(readlink -f "$ZIM_DIR")"/*) die "$2 is this box's own content folder. Give the drive's folder." ;; esac
}
drive_list() {   # $1 = list on the drive, $2 = where a line's subject starts: line | word | sum, $3 = the subject, $4 = its new line (empty: none)
  local tmp
  tmp="$(mktemp "$(dirname "$1")/.copying-XXXXXX")"
  if plain_file "$1"; then awk -v how="$2" -v k="$3" '(how == "sum" ? substr($0, 67) : how == "word" ? $1 : $0) != k' "$1" > "$tmp"; fi
  if [[ -n "$4" ]]; then printf '%s\n' "$4" >> "$tmp"; fi
  chmod 644 "$tmp" 2>/dev/null || true
  mv -fT "$tmp" "$1"
}

cmd_export() {   # <folder> [entry | maps/<name>]...: copy collections and maps to a drive
  local to="${1:-}" base want e f file size need=0 free kind names=() from=() lines=() i copied=0 old
  drive_ready export "$to"; shift
  to="$(readlink -f "$to")"; base="$to/far-edge"
  # Not mounted, the folder is just a place on the system drive, which would be filled.
  if [[ -z "${FORCE:-}" && "$(stat -c %d "$to")" == "$(stat -c %d /)" ]]; then
    die "No drive is mounted at $to: it is a folder on the system drive. (FORCE=1 copies there anyway.)"
  fi
  for want in "$@"; do
    if [[ "$want" == maps/* ]]; then grep -q "^${want#maps/} " <<< "$(read_areas)" || die "No map area is called ${want#maps/}."
    else [[ " ${ZIMS[*]} " == *" $want "* ]] || die "Not on this box's list: $want (see: faredge content list)"; fi
  done
  acquire_lock copy; trap drive_exit EXIT; trap 'exit 130' INT TERM
  shopt -s nullglob
  for e in ${ZIMS[@]+"${ZIMS[@]}"}; do
    if (( $# )) && [[ " $* " != *" $e "* ]]; then continue; fi
    file=""
    for f in "$ZIM_DIR/${e##*/}"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
      if plain_file "$f" && [[ ! -e "$f.part" ]]; then file="$(newer_zim "$file" "$(basename "$f")")"; fi
    done
    if [[ -z "$file" ]]; then warn "Not downloaded yet, so left out: $e"; continue; fi
    lines+=("$e"); names+=("zim/$file"); from+=("$ZIM_DIR/$file")
  done
  while read -r e f size; do
    [[ -n "$e" ]] || continue
    if (( $# )) && [[ " $* " != *" maps/$e "* ]]; then continue; fi
    if ! plain_file "$MAPS_DIR/$e.pmtiles"; then warn "Not downloaded yet, so left out: maps/$e"; continue; fi
    lines+=("$e $f $size"); names+=("maps/$e.pmtiles"); from+=("$MAPS_DIR/$e.pmtiles")
  done < <(read_areas)
  (( ${#names[@]} )) || die "There is nothing to copy yet."
  for f in "$base" "$base/zim" "$base/maps"; do
    [[ ! -L "$f" ]] || die "$f is a link. Remove it from the drive first."
    mkdir -p "$f" || die "The drive cannot be written to."
    drive_leftovers "$f"
  done
  kind="$(df --output=fstype "$to" | tail -n1)"
  for i in "${!names[@]}"; do
    size="$(stat -c %s "${from[i]}")"
    if [[ "$kind" =~ ^(vfat|msdos)$ ]] && (( size > 4294967295 )); then
      die "${names[i]} is $(human "$size"), and this drive is formatted FAT32, which holds files up to 4 GB. Format it as exFAT (or ext4) and try again."
    fi
    # Already there, as listed: a second export only adds what is new. (A map goes by its date: the drive may have a newer one.)
    if [[ -n "$(listed_sum "$base" "${names[i]}")" ]] && plain_file "$base/${names[i]}" \
        && [[ "${names[i]}" == maps/* || "$(stat -c %s "$base/${names[i]}")" == "$size" ]] \
        && (( $(stat -c %Y "${from[i]}") <= $(stat -c %Y "$base/${names[i]}") + 2 )); then      # (FAT keeps time in steps of two seconds)
      from[i]=""
      # A newer map there may be another box's, of another area with this name: its line stays with it.
      if [[ "$(stat -c %s "$base/${names[i]}")" != "$size" ]]; then lines[i]=""; fi
      continue
    fi
    need=$((need + size))
  done
  free="$(space_at "$to")"
  log "${#names[@]} files; $(human "$need") to copy, $(human "$free") free on the drive"
  (( need + 50000000 <= free )) || die "The drive is too small: $(human "$need") to copy, $(human "$free") free. Name fewer collections, or use a larger drive."
  for i in "${!names[@]}"; do
    # Its line in the drive's list first: a copy that is cut off later leaves nothing without one.
    if [[ "${names[i]}" == zim/* ]]; then drive_list "$base/zim/content-list" line "${lines[i]}" "${lines[i]}"
    elif [[ -n "${lines[i]}" ]]; then drive_list "$base/maps/areas" word "${lines[i]%% *}" "${lines[i]}"; fi
    if [[ -z "${from[i]}" ]]; then log "Already on the drive: ${names[i]}"; continue; fi
    log "Copying ${names[i]} ($(human "$(stat -c %s "${from[i]}")"))"
    drive_temp "$base/${names[i]%/*}" || die "The drive cannot be written to."
    drive_now "${names[i]}" "$(stat -c %s "${from[i]}")"
    copy_summed "${from[i]}" "$DRIVE_TMP" || die "Copying ${names[i]} failed. Is the drive still plugged in?"
    chmod 644 "$DRIVE_TMP" 2>/dev/null || true                      # anyone may read it, also on a computer
    touch -r "${from[i]}" "$DRIVE_TMP" 2>/dev/null || true          # a map's date says how old it is
    drive_list "$base/SHA256SUMS" sum "${names[i]}" ""                  # no line for it while the file changes
    mv -fT "$DRIVE_TMP" "$base/${names[i]}"; DRIVE_TMP=""
    drive_list "$base/SHA256SUMS" sum "${names[i]}" "$SUM  ${names[i]}"
    copied=$((copied + 1))
    if [[ "${names[i]}" == zim/* ]]; then       # the edition it replaces on the drive
      file="${names[i]#zim/}"
      for old in "$base/zim/${file%_*}"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
        if plain_file "$old" && [[ "$(basename "$old")" != "$file" && "$(newer_zim "$(basename "$old")" "$file")" == "$file" ]]; then
          rm -f "$old"; drive_list "$base/SHA256SUMS" sum "zim/$(basename "$old")" ""; log "Removed the older $(basename "$old") from the drive"
        fi
      done
    fi
  done
  rm -f "$base/README.txt"
  cat > "$base/README.txt" <<TXT
Collections and maps for Far Edge OS, copied from a box on $(date '+%Y-%m-%d').

To put them on another box, plug this drive in there and run:
  sudo faredge import <folder of this drive>

The .zim files also open in the Kiwix app on a phone or computer. SHA256SUMS lists the checksum of every file:
  sha256sum -c SHA256SUMS
TXT
  sync -f "$base"
  history "copied $copied file(s) to a drive"
  log "Done: $copied copied, $(( ${#names[@]} - copied )) already there. Unmount the drive before you unplug it."
}
newer_zim() {    # prints the newer of two editions of one collection (the first may be empty). A letter after the date is newer.
  if [[ -z "$1" ]]; then echo "$2"; else printf '%s\n%s\n' "${1%.zim}" "${2%.zim}" | LC_ALL=C sort | tail -n1 | sed 's/$/.zim/'; fi
}

cmd_import() {   # <folder> [collection | maps/<name>]...: copy the collections and maps on a drive to this box, or those named
  local drive="${1:-}" base f name entry e how old have prefix area box zoom areas shown files=() olds=() joined=0 count=0 skipped=0 problems=0 stale="" want=() met=""
  drive_ready import "$drive"; shift
  for e in "$@"; do if [[ "$e" == maps/* ]]; then want+=("$e"); else want+=("${e##*/}"); fi; done      # "wikipedia/knots" as well as "knots"
  drive="$(readlink -f "$drive")"; base="$drive"
  if [[ -d "$drive/far-edge" && ! -L "$drive/far-edge" ]]; then base="$drive/far-edge"; fi
  acquire_lock copy; trap drive_exit EXIT; trap 'exit 130' INT TERM
  exec 8>>"$LIST_LOCK"; flock -w 20 8 || die "The list is being changed by someone else. Try again in a moment."
  e="$(saved_list)"; if [[ -n "$e" ]]; then read -r -a ZIMS <<< "$e"; fi
  secure_library
  shopt -s nullglob
  drive_leftovers "$ZIM_DIR"
  files=("$base"/*.zim); if [[ ! -L "$base/zim" ]]; then files+=("$base"/zim/*.zim); fi
  # The newest edition of each first, so that an older one beside it is not copied for nothing.
  if (( ${#files[@]} )); then mapfile -d '' -t files < <(printf '%s\0' "${files[@]}" | LC_ALL=C sort -zr); fi
  for f in ${files[@]+"${files[@]}"}; do
    name="$(basename "$f")"; printf -v shown '%q' "$name"       # a name from the drive could hold codes for the terminal
    if ! plain_file "$f" || [[ ! "$name" =~ $DRIVE_ZIM_RE ]]; then warn "Left out: $shown is not a plain file with a collection's name."; continue; fi
    if [[ -e "$f.part" ]]; then warn "Left out: $name is an unfinished download."; continue; fi
    prefix="${name%_*}"; have=""
    if (( $# )) && [[ " ${want[*]} " != *" $prefix "* ]]; then continue; fi
    met+=" $prefix "
    for old in "$ZIM_DIR/$prefix"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
      if plain_file "$old" && [[ ! -e "$old.part" ]]; then have="$(newer_zim "$have" "$(basename "$old")")"; fi
    done
    if [[ -n "$have" && "$(newer_zim "$name" "$have")" == "$have" ]]; then
      if [[ "$have" == "$name" ]]; then
        log "Already on this box: $name"
        if ! grep -qF "$name" "$ZIM_DIR/library.xml" 2>/dev/null; then stale=1; fi      # an import cut off before it was listed
      else log "Not needed: $name. This box has a newer one, $have"; fi
      skipped=$((skipped + 1))
    else
      if [[ -L "$ZIM_DIR/$name" || ( -e "$ZIM_DIR/$name" && ! -f "$ZIM_DIR/$name" ) ]]; then
        warn "Refused $name: something that is not an ordinary file is in the way."; problems=$((problems + 1)); continue
      fi
      if ! drive_take "$base" "$f" "$ZIM_DIR" zim; then problems=$((problems + 1)); continue; fi
      mv -fT "$DRIVE_TMP" "$ZIM_DIR/$name"; DRIVE_TMP=""; rm -f "$ZIM_DIR/$name.part"; sync "$ZIM_DIR"; count=$((count + 1))
      history "copied $name from a drive ($how)"
      # The library is made without the older editions before they are deleted, so it never offers a file that is gone.
      # A newer edition that is still downloading is kept.
      olds=(); SUPERSEDED=""
      for old in "$ZIM_DIR/$prefix"_[0-9][0-9][0-9][0-9]-[0-9][0-9]{,[a-z]}.zim; do
        old="$(basename "$old")"
        if [[ "$old" != "$name" && "$(newer_zim "$old" "$name")" == "$name" ]]; then olds+=("$old"); SUPERSEDED+="$old "; fi
      done
      rebuild_library
      for old in ${olds[@]+"${olds[@]}"}; do rm -f "$ZIM_DIR/$old" "$ZIM_DIR/$old.part"; history "removed old $old"; done
      SUPERSEDED=""
    fi
    # On the box's own list, so that later updates look for newer editions. The drive's list says which folder it comes from.
    entry=""
    for e in ${ZIMS[@]+"${ZIMS[@]}"}; do if [[ "${e##*/}" == "$prefix" ]]; then entry="$e"; fi; done
    [[ -z "$entry" ]] || continue
    if plain_file "$base/zim/content-list"; then
      while read -r e; do if [[ "$e" =~ $ENTRY_RE && "${e##*/}" == "$prefix" ]]; then entry="$e"; break; fi; done < <(head -c 20000 "$base/zim/content-list")
    fi
    if [[ -n "$entry" ]] && (( ${#ZIMS[@]} >= MAX_ENTRIES )); then warn "$name can be read, but updates will not replace it: the list is full."
    elif [[ -n "$entry" ]]; then
      ZIMS+=("$entry"); save_list "${ZIMS[@]}"; joined=$((joined + 1)); history "added to the list: $entry"
    else warn "$name can be read, but updates will not replace it: the drive does not say where it comes from."; fi
  done

  if [[ -n "$stale" ]]; then rebuild_library; fi

  if plain_file "$base/maps/areas" && [[ ! -L "$base/maps" && ! -x "$PMTILES_BIN" ]]; then
    for e in ${want[@]+"${want[@]}"}; do if [[ "$e" == maps/* ]]; then met+=" $e "; fi; done
    warn "The maps were left out: the map tool is not installed. Run the installer again while the box can reach the internet."; problems=$((problems + 1))
  elif plain_file "$base/maps/areas" && [[ ! -L "$base/maps" ]]; then
    maps_dir_ready; drive_leftovers "$MAPS_DIR"
    while read -r area box zoom _; do
      valid_area "$area" "$box" "$zoom" || continue
      f="$base/maps/$area.pmtiles"; plain_file "$f" || continue
      if (( $# )) && [[ " ${want[*]} " != *" maps/$area "* ]]; then continue; fi
      met+=" maps/$area "
      areas="$(read_areas)"
      if grep -q "^$area " <<< "$areas"; then
        if ! grep -qxF "$area $box $zoom" <<< "$areas"; then warn "Left out the map $area: this box has another area with that name."; skipped=$((skipped + 1)); continue; fi
        # The date of a map's file is the day it was downloaded, here and on the drive.
        if [[ -f "$MAPS_DIR/$area.pmtiles" ]] && (( $(stat -c %Y "$f") <= $(stat -c %Y "$MAPS_DIR/$area.pmtiles") + 2 )); then
          log "Already on this box, and as new: maps/$area"; skipped=$((skipped + 1)); continue
        fi
      elif (( $(grep -c . <<< "$areas") >= 200 )); then warn "Left out the map $area: the list is full."; problems=$((problems + 1)); continue; fi
      if ! drive_take "$base" "$f" "$MAPS_DIR" maps; then problems=$((problems + 1)); continue; fi
      touch -r "$f" "$DRIVE_TMP" 2>/dev/null || true
      mv -fT "$DRIVE_TMP" "$MAPS_DIR/$area.pmtiles"; DRIVE_TMP=""; rm -f "$MAPS_DIR/$area.refresh"; count=$((count + 1))
      if ! grep -q "^$area " <<< "$areas"; then { if [[ -n "$areas" ]]; then printf '%s\n' "$areas"; fi; echo "$area $box $zoom"; } | save_areas; fi
      history "copied map $area from a drive ($how)"
    done < <(head -c 40000 "$base/maps/areas")
  fi
  for e in ${want[@]+"${want[@]}"}; do
    if [[ "$met" != *" $e "* ]]; then printf -v shown '%q' "$e"; warn "Not on the drive: $shown"; problems=$((problems + 1)); fi
  done
  (( count + skipped + problems )) || die "No collections or maps were found on the drive (looked in $base)."
  history "import from a drive finished: $count copied, $skipped not needed, $problems problem(s)"
  log "Done: $count copied, $skipped not needed, $joined added to the list for updates."
  (( problems == 0 )) || die "$problems could not be copied; see the lines above."
}
drive_take() {   # $1 = the drive's folder, $2 = file, $3 = folder here, $4 = zim | maps: leaves a checked copy in DRIVE_TMP; sets how
  local name size free want trial
  name="$(basename "$2")"; size="$(stat -c %s "$2")"; free="$(space_at "$3")"
  if (( size > free - 200000000 )); then warn "Not enough space for $name: needs $(human "$size"), $(human "$free") free."; return 1; fi
  log "Copying $name ($(human "$size"))"
  if ! drive_temp "$3"; then warn "$3 cannot be written to."; return 1; fi
  drive_now "$name" "$size"
  if ! copy_summed "$2" "$DRIVE_TMP"; then warn "Reading $name failed. Is the drive still plugged in?"; drive_drop; return 1; fi
  want="$(listed_sum "$1" "$4/$name")"; how="checked"
  if [[ -n "$want" && "$want" != "$SUM" ]]; then how=damaged
  elif [[ "$4" == zim && -z "$want" ]] && ! zim_sound "$DRIVE_TMP"; then how=damaged
  elif [[ "$4" == maps ]] && ! "$PMTILES_BIN" verify "$DRIVE_TMP" >/dev/null 2>&1; then how=damaged; fi
  if [[ "$how" == damaged ]]; then
    warn "Refused $name: the copy on the drive is damaged."; history "refused $name from a drive: damaged"; drive_drop; return 1
  fi
  if [[ "$4" == zim ]]; then      # does the library take it? Asked before anything here is replaced: one bad file would stop every rebuild
    if ! trial="$(mktemp -d)"; then warn "Could not check $name: there is no room for temporary files."; drive_drop; return 1; fi
    kiwix-manage "$trial/library.xml" add "$DRIVE_TMP" >/dev/null 2>&1 || true
    if ! grep -q '<book ' "$trial/library.xml" 2>/dev/null; then how=""; fi
    rm -rf "${trial:?}"
    if [[ -z "$how" ]]; then warn "Refused $name: it is not a collection Kiwix can read."; history "refused $name from a drive: not readable"; drive_drop; return 1; fi
  fi
  if [[ -z "$want" ]]; then how="whole, but the drive has no checksum for it"; fi
  chown root:root "$DRIVE_TMP" 2>/dev/null || true; chmod 644 "$DRIVE_TMP" 2>/dev/null || true     # (a drive without owners keeps its own)
}
# ---- end of copying by drive ----

# ---- drives on the Manage page ----
# The page asks for a look, and then names a drive by the id it was given. Which drive that is gets looked up again
# here (admin/drives.py), so it can name no other place.
# One lock covers all of it: a look, and a copy from the moment somebody asks for it until its drive is unmounted. The
# copy inherits it, so there is no moment in between at which somebody else could start another.
DRIVE_LOCK=/run/faredge-drive.flock
DRIVE_PICK_RE='^(maps/[a-z0-9][a-z0-9-]{0,39}|([A-Za-z0-9_-]+/)?[A-Za-z0-9][A-Za-z0-9._-]{0,199})$'
cmd_drive() {    # look | import <id> [name]... | export <id> [name]... | stop
  local what="${1:-}" id="${2:-}" pick child
  need_root
  [[ -r $CONF ]] || die "This box is not installed yet. Run the installer first."
  [[ "$CONTENT" != proxy ]] || die "Proxy mode stores nothing, so there is nothing to copy."
  mkdir -p "$STATE_DIR"
  case "$what" in
    look)
      drive_lock
      drive_list_now || die "The drives could not be listed."
      put drive-job ""                    # what the last copy said was about the drive that was in then
      drives_py tell "$STATE_DIR/drives" ;;
    import | export)
      [[ "$id" =~ ^[0-9a-f]{12}$ ]] || die "Use: faredge drive $what <id>, with an id from: faredge drive look"
      shift 2; (( $# <= 500 )) || die "That is too many names."
      for pick in "$@"; do [[ "$pick" =~ $DRIVE_PICK_RE ]] || die "Not a name of a collection or a map."; done
      drive_lock
      if lock_held; then die "$(lock_busy_message)"; fi
      drive_job starting "$what" "$id" "" ""
      setsid "$0" _run-drive "$what" "$id" "$@" > "$STATE_DIR/drive-log" 2>&1 < /dev/null 9>&- &
      child=$!
      for _ in {1..900}; do
        case "$(sed -n 1p "$STATE_DIR/drive-job" 2>/dev/null)" in
          running) log "Copying has started. Watch it on the Manage page."; return 0 ;;
          failed | stopped) die "$(sed -n 5p "$STATE_DIR/drive-job")" ;;
          "done")  log "$(sed -n 5p "$STATE_DIR/drive-job")"; return 0 ;;
        esac
        kill -0 "$child" 2>/dev/null || break
        sleep 0.1
      done
      kill -0 "$child" 2>/dev/null || { drive_job failed "$what" "$id" "" "The copy could not start."; die "The copy could not start: $(drive_said)"; }
      log "Copying is starting. Watch it on the Manage page." ;;
    stop)
      for _ in {1..30}; do      # a copy that is only just starting has not said yet who it is
        child="$(cat "$DRIVE_LOCK.info" 2>/dev/null || true)"
        if [[ "$child" =~ ^[1-9][0-9]*$ || "$(sed -n 1p "$STATE_DIR/drive-job" 2>/dev/null)" != starting ]]; then break; fi
        sleep 0.1
      done
      if [[ ! "$child" =~ ^[1-9][0-9]*$ ]] || ! lock_held_at "$DRIVE_LOCK"; then die "Nothing is being copied."; fi
      put drive-stop yes
      kill -TERM -- "-$child" 2>/dev/null || die "The copy could not be stopped."
      log "Stopping. Wait until the page says that the drive can be unplugged." ;;
    *) die "Use: faredge drive look | import <id> [name]... | export <id> [name]... | stop" ;;
  esac
}
drives_py() { python3 -I "$SRC_DIR/admin/drives.py" "$@" 7>&-; }
drive_busy() { [[ "$(sed -n 1p "$STATE_DIR/drive-job" 2>/dev/null)" =~ ^(starting|running)$ ]]; }
drive_lock() {   # a look is over soon, so it is waited for, and so is a copy that has just ended; one in hand is not
  if drive_busy && lock_held_at "$DRIVE_LOCK"; then die "A copy to or from a drive is running. Wait for it to finish, or stop it."; fi
  exec 7>>"$DRIVE_LOCK"
  flock -w 20 7 || die "A drive is being read or written. Wait for that to finish."
  # Nobody else holds it, so a copy that still says it is running was cut off, by a power loss for example.
  echo > "$DRIVE_LOCK.info"
  if drive_busy; then drive_broke "The copy was cut off. What was copied before is kept."; fi
}
drive_broke() {  # $1 = what to say about a copy that did not get to say how it ended
  local job; mapfile -t job < "$STATE_DIR/drive-job"
  drive_job failed "${job[1]:-}" "${job[2]:-}" "${job[3]:-}" "$1"
}
drive_wanted() { # asked by the copy itself as it starts: a stop from a moment earlier did not reach it, but left a note
  if [[ -n "${DRIVE_JOB:-}" && -n "$(get drive-stop)" ]]; then exit 130; fi
}
drive_list_now() {   # what the page shows; whoever calls this holds the lock
  drives_py look "$DRIVES_DIR" "$ZIM_DIR" "$STATE_DIR" / > "$STATE_DIR/drives.new" || return 1
  mv -fT "$STATE_DIR/drives.new" "$STATE_DIR/drives"
}
drive_job() {    # state (starting, running, done, failed, stopped), import or export, id, label, what to say
  printf '%s\n' "$1" "$2" "$3" "$4" "$5" > "$STATE_DIR/drive-job.new" && mv -fT "$STATE_DIR/drive-job.new" "$STATE_DIR/drive-job"
}
drive_said() {   # the last line the copy printed, without its colours; before it, up to three warnings with the reasons
  local all; all="$(sed 's/\x1b\[[0-9;]*m//g' "$STATE_DIR/drive-log" 2>/dev/null | tr -d '\000-\010\013-\037' | cut -c1-300)"
  { grep '^!! ' <<< "$all" | head -n 3; grep . <<< "$all" | grep -v '^!! ' | tail -n 1; } | sed 's/^\(==>\|xx\|!!\) *//; s/; see the lines above\.$/./' | tr '\n' ' ' | sed 's/ $//'
}
run_drive() {    # <import|export> <id> [name]...: the copy itself, started by cmd_drive in a session of its own, with its lock
  local what="$1" id="$2" opened=() rc=0 mode=ro said state label="" whose=""
  shift 2
  if [[ "$what" == export ]]; then mode=rw; fi
  flock -n 7 2>/dev/null || die "This is started by: faredge drive $what"
  trap run_drive_ends EXIT
  trap ':' TERM INT          # a stop ends the copy below; this shell stays, to unmount the drive and say how it went
  put drive-stop ""; put drive-now ""; echo "$$" > "$DRIVE_LOCK.info"
  mapfile -t opened < <(drives_py open "$id" "$mode" "$DRIVES_DIR" "$ZIM_DIR" "$STATE_DIR" / 2>&1)
  if (( ${#opened[@]} == 3 )); then
    label="${opened[1]}"; whose="${opened[2]}"
    drive_job running "$what" "$id" "$label" ""
    # A process of its own: there, a step that fails still ends the copy. It does not keep the lock.
    DRIVE_JOB=1 "$0" "$what" "${opened[0]}" "$@" 7>&- || rc=$?
    trap '' TERM INT         # from here on a stop changes nothing, and must not cut off the unmounting
    said="$(drive_said || true)"; said="${said% Unmount the drive before you unplug it.}"
  else trap '' TERM INT; rc=1; said="${opened[0]:-That drive could not be opened.}"; fi
  state="done"; if (( rc )); then state=failed; fi
  if (( rc )) && [[ -n "$(get drive-stop)" ]]; then
    state=stopped; said="Stopped. What was copied before is kept."
    if [[ -z "$whose" ]]; then said="Stopped before anything was copied."; fi      # the drive was not open yet
  fi
  if [[ -n "$whose" ]]; then sync -f "${opened[0]}" 2>/dev/null || true; fi
  drive_list_now || put drives ""
  if ! drives_py tidy; then said+=" The drive is still in use: shut the box down before you unplug it."
  elif [[ "$whose" == theirs ]]; then said+=" Unmount the drive on the computer before you unplug it."
  elif [[ -n "$whose" ]]; then said+=" You can unplug the drive."; fi
  put drive-stop ""; put drive-now ""
  drive_job "$state" "$what" "$id" "$label" "$said"
}
run_drive_ends() {   # also when something above failed in a way nobody thought of: the drive is unmounted, and the page is told
  trap '' TERM INT
  if drive_busy; then
    drives_py tidy || true
    drive_broke "The copy ended with an error. Look for drives again before you unplug it."
  fi
  echo > "$DRIVE_LOCK.info"
}
# ---- end of drives on the Manage page ----

cmd_status() {    # what is being updated, how far along, and when things last changed
  local state cur total have pct z
  state="$(get state)"
  # "running" is only true while something holds the lock (a background update or a foreground install).
  if [[ "$state" == running ]] && ! lock_held; then state="interrupted (run: sudo faredge resume)"; fi
  echo "Version:        $VERSION"
  echo "Content:        $CONTENT$([[ "$CONTENT" == proxy ]] && echo " (fetched on demand from $UPSTREAM)")"
  echo "Hotspot:        $([[ "$HOTSPOT" == 1 ]] && echo on || echo off)    HTTPS: $TLS    Ask: $([[ "$ASK" == 1 ]] && echo "on ($ASK_MODEL)" || echo off)"
  echo "State:          ${state:-never updated}"
  [[ -n "$(get started)"  ]] && echo "Last started:   $(get started)"
  [[ -n "$(get finished)" ]] && echo "Last finished:  $(get finished)"
  if [[ "$(get problems)" =~ ^[1-9] ]]; then echo "Problems:       $(get problems) in the last update (see: faredge log)"; fi
  if [[ -n "$(get phase)" ]]; then echo "Step:           $(get phase)"; fi
  cur="$(get current)"
  if [[ -n "$cur" ]]; then
    total="$(get total)"; have="$(stat -c %s "$ZIM_DIR/$cur" 2>/dev/null || echo 0)"
    pct=""; [[ "$total" =~ ^[0-9]+$ && "$total" -gt 0 ]] && pct=" ($(( have * 100 / total ))%)"
    echo "Current file:   $cur"
    echo "Progress:       $(human "$have") of $(human "$total")$pct"
  fi
  echo; echo "Library in $ZIM_DIR (file, size, downloaded):"
  shopt -s nullglob
  for z in "$ZIM_DIR"/*.zim; do
    printf '  %-58s %8s  %s%s\n' "$(basename "$z")" "$(human "$(stat -c %s "$z")")" \
      "$(date -r "$z" '+%Y-%m-%d %H:%M')" "$([[ -f "$z.part" ]] && echo '  (incomplete)')"
  done
  if [[ -r $HISTORY ]]; then echo; echo "Recent activity:"; tail -n 8 "$HISTORY" | sed 's/^/  /'; fi
}

# Helpers for the health check (top level, so nothing is redefined on each call).
doctor_has_library()  { compgen -G "$ZIM_DIR/*.zim" >/dev/null && [[ -s "$ZIM_DIR/library.xml" ]]; }
doctor_has_hotspot()  { hotspot_exists; }
doctor_update_ok()    {   # the last update neither failed nor was cut off, and skipped nothing
  case "$(get state)" in
    failed)  return 1 ;;
    running) lock_held ;;
    *)       [[ ! "$(get problems)" =~ ^[1-9] ]] ;;
  esac
}
cmd_doctor() {    # health check: is everything that should be running, running? (no root needed)
  local bad=0 label
  # Services can take a while to load a large library after a restart: allow 30 s.
  local web=(curl -fsS --max-time 10 --retry 30 --retry-delay 1 --retry-connrefused -o /dev/null)
  doctor_check() {   # $1 = description, rest = command that succeeds when healthy
    label="$1"; shift
    if "$@" >/dev/null 2>&1; then printf '  \033[1;32mok\033[0m    %s\n' "$label"
    else printf '  \033[1;31mFAIL\033[0m  %s\n' "$label"; bad=$((bad + 1)); fi
  }
  echo "Health check:"
  if [[ "$CONTENT" == proxy ]]; then
    doctor_check "Upstream library answers through the proxy" "${web[@]}" http://127.0.0.1/
  else
    doctor_check "Kiwix service is running"                 systemctl is-active --quiet faredge-library.service
    doctor_check "Kiwix answers on this machine"            "${web[@]}" "http://$KIWIX_ADDR/"
    doctor_check "Library has at least one collection"      doctor_has_library
  fi
  doctor_check "Update page service is running"           systemctl is-active --quiet faredge-console.service
  doctor_check "Update page answers on this machine"      "${web[@]}" "http://$ADMIN_ADDR/api/status"
  doctor_check "Proxy service is running"                 systemctl is-active --quiet faredge-proxy.service
  doctor_check "Library answers over HTTP (port 80)"      "${web[@]}" http://127.0.0.1/
  if [[ "$TLS" == internal ]]; then
    doctor_check "HTTPS answers with a certificate from this box's CA" "${web[@]}" --cacert "$PUBLIC_DIR/ca.crt" https://localhost/
  elif [[ "$TLS" == custom ]]; then
    doctor_check "HTTPS answers (your certificate)"       "${web[@]}" -k https://localhost/
  fi
  if [[ "$HOTSPOT" == 1 ]]; then doctor_check "Hotspot profile exists" doctor_has_hotspot; fi
  if [[ "$ASK" == 1 ]]; then
    doctor_check "Ask service is running"                 systemctl is-active --quiet faredge-ask.service
    doctor_check "Ask page answers through the front door" "${web[@]}" http://127.0.0.1/ask/api/status
    doctor_check "Model server answers ($ASK_SERVER)"     "${web[@]}" "$ASK_SERVER/api/tags"
  fi
  if [[ "$CONTENT" != proxy ]]; then
    doctor_check "Files service is running"                 systemctl is-active --quiet faredge-files.service
    doctor_check "Files page answers through the front door" "${web[@]}" http://127.0.0.1/files/api/catalog
  fi
  if [[ "$CONTENT" != proxy ]]; then doctor_check "Last update finished without problems" doctor_update_ok; fi
  case "$(cat "$CLOCK_STATE" 2>/dev/null)" in
    unconfirmed|device) if ! clock_synced; then
      printf '  \033[1;33mWARN\033[0m  %s\n' "The clock is not confirmed since the box started; HTTPS may fail if it is wrong (faredge clock)"; fi ;;
  esac
  # The machine itself. A warning (power, heat, memory) is shown but does not fail the check; a drive that takes no writes does.
  if [[ -r "$LIB_DIR/admin/health.py" ]]; then
    if [[ "$CONTENT" == proxy ]]; then python3 -I "$LIB_DIR/admin/health.py" || bad=$((bad + 1))
    else python3 -I "$LIB_DIR/admin/health.py" "$ZIM_DIR" || bad=$((bad + 1)); fi
  fi
  if (( bad )); then echo "$bad problem(s) found. 'faredge log' shows what the last update did."; return 1; fi
  echo "All good."
}

hotspot_exists()   { grep -qx faredge-ap <<< "$(nmcli -t -f NAME con show)"; }
# "-e no": without it nmcli escapes ':' and '\' in what it prints, which is not the real value.
hotspot_password() { nmcli -s -e no -g 802-11-wireless-security.psk con show faredge-ap 2>/dev/null || true; }   # root only
hotspot_name()     { nmcli -e no -g 802-11-wireless.ssid con show faredge-ap 2>/dev/null || true; }
# ---- the clock ----
# HTTPS needs it: a browser refuses a certificate that is out of date. With no internet and no battery a Raspberry Pi does not
# know the time when it starts, so the last known time is kept on the drive, and a visitor may offer their device's time.
CLOCK_STATE=/run/faredge.clock   # unconfirmed | device | rtc; no file: another machine keeps the time (a container), or it was confirmed
CLOCK_RTC=/sys/class/rtc/rtc0/since_epoch
CLOCK_FLOOR=1797811200           # 21 December 2026: this version did not exist before it
CLOCK_YEARS=9                    # a time further ahead is a mistake; this box's own certificate authority lasts nearly ten years
CLOCK_NTP=/run/systemd/timesync/synchronized   # made by systemd-timesyncd; timedatectl cannot answer where there is no D-Bus
CLOCK_LAST_SET=/run/faredge.clock-set          # when a visitor last set it, in seconds since the machine started
CLOCK_CERTS=/var/lib/caddy/.local/share/caddy
clock_synced() { [[ -e "$CLOCK_NTP" || "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" == yes ]]; }
clock_settable() { # not in a container, even one that seems to be allowed to
  local caps
  if systemd-detect-virt --quiet --container 2>/dev/null; then return 1; fi
  caps="$(sed -n 's/^CapEff:[[:space:]]*//p' /proc/self/status)"
  (( (16#${caps:-0} >> 25) & 1 ))   # CAP_SYS_TIME
}
clock_read() { local t; t="$(cat "$1" 2>/dev/null || true)"; if [[ "$t" =~ ^[0-9]{1,10}$ ]]; then echo "$t"; else echo 0; fi; }
clock_floor() { local t; t="$(clock_read "$STATE_DIR/clock-sure")"; if (( t > CLOCK_FLOOR )); then echo "$t"; else echo "$CLOCK_FLOOR"; fi; }
clock_write() { printf '%s\n' "$2" > "$STATE_DIR/$1.new" && mv -f "$STATE_DIR/$1.new" "$STATE_DIR/$1"; }
clock_save() {     # the time now, and whether it is one to trust
  local t; t="$(date +%s)"
  if clock_synced; then rm -f "$CLOCK_STATE"; fi
  clock_write clock "$t"
  if [[ ! -e "$CLOCK_STATE" || "$(cat "$CLOCK_STATE")" == rtc ]]; then clock_write clock-sure "$t"; clock_write clock-source sure
  else clock_write clock-source unsure; fi
}
# Certificates made while the clock was ahead are not valid yet once it is put right, and the proxy does not notice: it only
# looks at when they end. They are removed, so that it makes new ones when it starts. The authority that devices trust stays.
# Succeeds if anything was removed.
clock_certs() {
  local cert from removed=1 authority="$CLOCK_CERTS/pki/authorities/local"
  for cert in "$authority/intermediate.crt" "$CLOCK_CERTS"/certificates/local/*/*.crt; do
    [[ -f "$cert" ]] || continue
    from="$(openssl x509 -noout -startdate -in "$cert" 2>/dev/null | cut -d= -f2)" || continue
    from="$(date -u -d "$from" +%s 2>/dev/null)" || continue
    if (( from > $(date +%s) + 60 )); then removed=0; fi
  done
  if (( removed == 0 )); then     # as the proxy's own user: the folder is its own, and could hold links to anywhere
    setpriv --reuid caddy --regid caddy --clear-groups \
      rm -rf "${authority:?}/intermediate.crt" "${authority:?}/intermediate.key" "${CLOCK_CERTS:?}/certificates/local" || return 1
  fi
  return "$removed"
}
cmd_clock_boot() { # before the front door opens: never earlier than when the box was last on
  need_root
  clock_start
  clock_certs || true
}
clock_start() {
  local t last rtc
  if ! clock_settable; then rm -f "$CLOCK_STATE"; return 0; fi
  mkdir -p "$STATE_DIR"
  if clock_synced; then rm -f "$CLOCK_STATE"; clock_save; return 0; fi
  t="$(date +%s)"; last="$(clock_read "$STATE_DIR/clock")"; rtc="$(clock_read "$CLOCK_RTC")"
  # A Raspberry Pi 5 always has a clock chip, but without a battery it forgets. It is believed if it kept going from a time that
  # was known to be right: it is not behind the last time saved, and the system's clock was set from it.
  if [[ "$(get clock-source)" == sure ]] && (( last > 0 && rtc >= last && t >= rtc - 120 && t <= rtc + 120 )); then
    echo rtc > "$CLOCK_STATE"; return 0
  fi
  echo unconfirmed > "$CLOCK_STATE"; chmod 644 "$CLOCK_STATE"
  (( last > CLOCK_FLOOR )) || last="$CLOCK_FLOOR"
  if (( t < last )) && date -u -s "@$last" >/dev/null 2>&1; then history "the clock was behind; set to when the box was last on, until it can be confirmed"; fi
}
cmd_clock_keep() { # runs all the time: the time is saved every ten minutes, when the internet confirms it, and at shutdown
  need_root
  clock_settable || return 0
  local round=0 before="" synced=no
  trap 'clock_save || true; exit 0' TERM INT
  while :; do
    # Asked only while it matters, and not every time: each question starts a system service.
    if [[ ! -e "$CLOCK_STATE" ]]; then synced=yes
    elif (( round % 4 == 0 )); then synced=no; if clock_synced; then synced=yes; fi; fi
    if (( round % 20 == 0 )) || [[ "$synced" != "$before" ]]; then clock_save || true; fi   # a full drive must not end this
    before="$synced"; round=$((round + 1))
    if clock_certs; then systemctl restart faredge-proxy.service || true; fi                # the clock was put back
    sleep 30 >/dev/null 2>&1 & wait $! || true
  done
}
cmd_clock() {      # show, or: set <seconds since 1970>
  local t="${2:-}" floor before up last
  case "${1:-}" in
    "") echo "Time:      $(date '+%Y-%m-%d %H:%M:%S %Z')"
        case "$(cat "$CLOCK_STATE" 2>/dev/null)" in
          rtc)         echo "Confirmed: by the battery clock" ;;
          unconfirmed) if clock_synced; then echo "Confirmed: over the internet"; else echo "Confirmed: no. HTTPS may fail until it is right: open the home page over http:// and use your device's time."; fi ;;
          device)      if clock_synced; then echo "Confirmed: over the internet"; else echo "Confirmed: no. It was set from a visitor's device."; fi ;;
          *)           if clock_synced; then echo "Confirmed: over the internet"; else echo "Confirmed: not known (the machine this runs on keeps the time)"; fi ;;
        esac ;;
    set)
      need_root
      [[ $# -eq 2 && "$t" =~ ^[0-9]{10}$ ]] || die "Use: faredge clock set <seconds since 1970>, for example: faredge clock set \$(date +%s)"
      case "$(cat "$CLOCK_STATE" 2>/dev/null)" in
        unconfirmed|device) ;;
        *) die "This box already knows the time, so it was not changed." ;;
      esac
      if clock_synced; then die "This box has the time from the internet, so it was not changed."; fi
      floor="$(clock_floor)"
      (( t >= floor )) || die "That is earlier than a time this box knows to be past. Check your device's date."
      (( t <= CLOCK_FLOOR + CLOCK_YEARS * 31557600 )) || die "That is too far ahead. Check your device's date."
      # Each one restarts the front door, so not over and over.
      up="$(cut -d. -f1 /proc/uptime)"; last="$(clock_read "$CLOCK_LAST_SET")"
      if (( last > 0 && up - last < 60 )); then die "The clock was set a moment ago. Try again in a minute."; fi
      echo "$up" > "$CLOCK_LAST_SET"
      before="$(now)"
      date -u -s "@$t" >/dev/null 2>&1 || die "The clock could not be set."
      clock_certs || true
      hwclock --systohc --utc >/dev/null 2>&1 || true      # for a clock with a battery; not every system has the command
      # Once for each start, so that this cannot push the updates out of the history.
      if [[ "$(cat "$CLOCK_STATE")" == unconfirmed ]]; then history "the clock was set from a visitor's device (it said $before)"; fi
      echo device > "$CLOCK_STATE"; chmod 644 "$CLOCK_STATE"
      clock_save
      # Its certificates are made again for the new time. A moment later, because the answer to the visitor goes through it too.
      setsid bash -c 'sleep 2; systemctl restart faredge-proxy.service' >/dev/null 2>&1 < /dev/null &
      log "The clock is set. HTTPS is ready in a few seconds." ;;
    *) die "Use: faredge clock | faredge clock set <seconds since 1970>" ;;
  esac
}
# ---- end of the clock ----

cmd_wifi() {      # show how to join the hotspot, as it is actually configured
  need_root
  if [[ "$HOTSPOT" != 1 ]]; then die "The hotspot is off on this box (HOTSPOT=0). It serves the network it is plugged into."; fi
  hotspot_exists || die "The hotspot has not been set up yet."
  local pass; pass="$(hotspot_password)"
  echo "Wi-Fi name:     $(hotspot_name)"
  echo "Wi-Fi password: ${pass:-(not stored in the hotspot profile; set a new one with WIFI_PASS)}"
  echo "Then open:      http://$ALIAS  (or http://$AP_IP)"
}

cmd_ca() {        # the box's own certificate authority: where the certificate is and how to trust it
  if [[ "$TLS" != internal ]]; then die "This box does not use its own certificate authority (TLS=$TLS)."; fi
  [[ -s "$PUBLIC_DIR/ca.crt" ]] || die "The CA certificate has not been created yet. Run the installer first."
  echo "CA certificate:  $PUBLIC_DIR/ca.crt"
  echo "Download it:     http://<this box>/ca.crt   (instructions: http://<this box>/trust)"
  openssl x509 -noout -fingerprint -sha256 -in "$PUBLIC_DIR/ca.crt" | sed 's/^.*=/SHA-256:         /' 
  echo "Valid until:     $(openssl x509 -noout -enddate -in "$PUBLIC_DIR/ca.crt" | cut -d= -f2)"
  echo "Issues certificates for: $(tls_names | tr '\n' ' ')"
  echo "                 (fixed when the installer runs. If this machine's address changes, run the installer again,"
  echo "                 or give it a fixed address on your router.)"
  echo "Compare the SHA-256 above with what your device shows before you trust the certificate."
  echo "The CA's private key never leaves this box (readable only by the proxy's own user)."
}

# Every name and address the box may be reached by; the certificate covers these.
tls_names() {
  { echo localhost; hostname; echo "$(hostname).local"
    if [[ "$HOTSPOT" == 1 ]]; then echo "$ALIAS"; echo "$AP_IP"; fi
    # A client that connects by IP address sends no name. The proxy then answers with the
    # certificate for the address the connection arrived on. Behind port mapping that is
    # an inner address the client never typed, so with TLS_DEFAULT set the machine's own
    # addresses are left out and the proxy answers as TLS_DEFAULT instead.
    if [[ -z "$TLS_DEFAULT" ]]; then
      echo 127.0.0.1
      ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1
    fi
    tr ' ' '\n' <<< "$TLS_NAMES $TLS_DEFAULT"
  } | awk 'NF && !seen[$0]++'
}

box_names() {     # the names the box answers to, besides addresses, one-word names and private endings (host_ok in admin/admin.py)
  tr ' ' '\n' <<< "$ALIAS $TLS_NAMES $TLS_DEFAULT $(hostname)" | sed 's/\.$//' | awk 'NF && !seen[$0]++'
}

case "${1:-install}" in
  install)     ;;                                  # fall through to the installer below
  update)      shift; cmd_update "$@"; exit ;;
  pause)       cmd_pause;  exit ;;
  resume)      cmd_resume; exit ;;
  status)      cmd_status; exit ;;
  doctor)      cmd_doctor; exit ;;
  version|--version|-V) echo "$VERSION"; exit ;;
  wifi)        cmd_wifi;   exit ;;
  clock)       shift; cmd_clock "$@"; exit ;;
  ca)          cmd_ca;     exit ;;
  log)         cat "$HISTORY" 2>/dev/null || echo "No updates recorded yet."; exit ;;
  content)     shift; cmd_content "$@"; exit ;;
  maps)        shift; cmd_maps "$@"; exit ;;
  export)      shift; drive_wanted; cmd_export "$@"; exit ;;
  import)      shift; drive_wanted; cmd_import "$@"; exit ;;
  drive)       shift; cmd_drive "$@"; exit ;;
  _run-drive)  shift; run_drive "$@"; exit ;;
  _run-update) shift; run_update "${1:-}"; exit ;;
  _boot)       cmd_boot; exit ;;
  _clock-boot) cmd_clock_boot; exit ;;
  _clock-keep) cmd_clock_keep; exit ;;
  *)           die "Unknown command '$1'. Use: update | status | pause | resume | content | maps | export | import | drive | log | doctor | wifi | clock | ca | version" ;;
esac

# ---------------------------------------------------------------- preflight
need_root
INSTALL_LOG=/var/log/faredge-install.log
note "---- install started ----"
trap on_exit EXIT
trap 'report_error "$LINENO" "$BASH_COMMAND"' ERR
acquire_lock install

# An installation made under the old name is carried over once: its settings, passwords,
# state and history are kept under the new names, and the old services and command go.
carry() { if [[ -e "$1" && ! -e "$2" ]]; then mv -f "$1" "$2"; fi; }      # $1 = old path, $2 = new path
carry_over() {
  local unit old_ap="${OLD%box}-ap"
  # Any one of these means there is still something to carry (also after a run that stopped half-way).
  [[ -e /etc/$OLD.conf || -e /etc/$OLD.admin || -d /etc/$OLD || -e /usr/local/sbin/$OLD || -d /var/lib/$OLD ]] || return 0
  log "Carrying over an installation made under the old name ($OLD)"
  if lock_held_at "/run/$OLD.flock"; then die "An update started by the old version is still running. Stop it first: sudo $OLD pause"; fi
  for unit in kiwix "$OLD-admin" "$OLD-ask" "$OLD-proxy" "$OLD-resume"; do
    systemctl disable --now "$unit.service" >/dev/null 2>&1 || true
    rm -f "/etc/systemd/system/$unit.service"
  done
  systemctl daemon-reload >/dev/null 2>&1 || true
  carry "/etc/$OLD.conf"             "$CONF"
  carry "/etc/$OLD"                  /etc/faredge
  carry "/var/lib/$OLD"              "$STATE_DIR"
  carry "/var/log/$OLD-updates.log"  "$HISTORY"
  # Where the new name already had its own copy, that one stands and the old one goes.
  # (${OLD:?} stops the command if the name were ever empty, so it can never mean /etc or /var/lib themselves.)
  rm -rf "/etc/${OLD:?}.conf" "/etc/${OLD:?}.admin" "/etc/${OLD:?}" "/var/lib/${OLD:?}" "/var/log/${OLD:?}-updates.log" "/var/log/${OLD:?}-install.log"
  rm -f "/etc/sudoers.d/$OLD" "/usr/local/sbin/$OLD" "/etc/NetworkManager/dnsmasq-shared.d/${OLD%box}.conf" "/run/$OLD.flock" "/run/$OLD.flock.info"
  rm -rf "/usr/local/lib/${OLD:?}" "/var/cache/${OLD:?}"      # the cache held only copies of the catalogue
  # The hotspot keeps its name and password: only the saved profile is renamed.
  if command -v nmcli >/dev/null && grep -qx "$old_ap" <<< "$(nmcli -t -f NAME con show 2>/dev/null)"; then
    nmcli con modify "$old_ap" connection.id faredge-ap >/dev/null 2>&1 || warn "Could not rename the hotspot profile $old_ap."
  fi
  if id "$OLD-ask" &>/dev/null; then userdel "$OLD-ask" >/dev/null 2>&1 || true; fi
  history "carried over from the old name ($OLD)"
}
carry_over

# Is this a system the installer knows how to set up?
# shellcheck disable=SC1091  # the file is on the target system, not here
os_id="$( . /etc/os-release 2>/dev/null; echo "${ID:-unknown} ${ID_LIKE:-}" )"
case " $os_id " in
  *" debian "*|*" raspbian "*|*" ubuntu "*) ;;
  *) [[ -n "${FORCE:-}" ]] || die "Unsupported system ($os_id). This installer supports Raspberry Pi OS, Debian and Ubuntu. Set FORCE=1 to try anyway." ;;
esac
for tool in apt-get systemctl ip df sha256sum; do
  command -v "$tool" >/dev/null || die "Required command '$tool' was not found on this system."
done
for tool in mountpoint setsid flock awk numfmt timeout base32; do
  command -v "$tool" >/dev/null || die "Required command '$tool' was not found on this system."
done
# Hotspot or not? "auto" means: only where there is a Wi-Fi adapter to make one with.
if [[ "$HOTSPOT" == auto ]]; then
  if [[ -d /sys/class/net/wlan0 ]]; then HOTSPOT=1; else HOTSPOT=0; log "No wlan0 Wi-Fi adapter: serving the wired network only (no hotspot)."; fi
fi
if [[ "$HOTSPOT" == 1 && ! -d /sys/class/net/wlan0 ]]; then
  [[ -n "${FORCE:-}" ]] || die "No wlan0 Wi-Fi interface found, so the hotspot cannot be created. Check the adapter with 'ip link', or set HOTSPOT=0 to serve the wired network only."
  warn "No wlan0 interface found; continuing because FORCE is set."
fi
if [[ "$TLS" == custom ]]; then
  [[ -r "${TLS_CERT:-}" && -r "${TLS_KEY:-}" ]] || [[ -s /etc/faredge/tls/cert.pem && -s /etc/faredge/tls/key.pem ]] \
    || die "TLS=custom needs TLS_CERT and TLS_KEY: paths to your certificate (with its chain) and private key, in PEM format."
fi

# Check the project is complete before doing anything slow or irreversible. (The minimum: every
# ask/*.py is copied, so a module added later ships even if it is not named here.)
[[ -f "$SRC_DIR/admin/admin.py" && -f "$SRC_DIR/admin/health.py" && -f "$SRC_DIR/reader/faredge.js" && -f "$SRC_DIR/reader/faredge.css" \
   && -f "$SRC_DIR/admin/index.html" && -f "$SRC_DIR/admin/trust.html" \
   && -f "$SRC_DIR/admin/home.html" && -f "$SRC_DIR/admin/curated.json" && -f "$SRC_DIR/admin/maps.html" && -f "$SRC_DIR/admin/places.py" && -f "$SRC_DIR/admin/names.py" && -f "$SRC_DIR/admin/drives.py" \
   && -f "$SRC_DIR/maps/index.html" && -f "$SRC_DIR/maps/style.js" && -f "$SRC_DIR/brand/far-edge-lockup.svg" \
   && -f "$SRC_DIR/ask/server.py" && -f "$SRC_DIR/ask/answer.py" && -f "$SRC_DIR/ask/retrieve.py" && -f "$SRC_DIR/ask/conversations.py" && -f "$SRC_DIR/ask/medicines.py" && -f "$SRC_DIR/ask/meaning.py" && -f "$SRC_DIR/ask/examples.py" && -f "$SRC_DIR/ask/subjects.py" \
   && -f "$SRC_DIR/ask/index.html" && -f "$SRC_DIR/files/server.py" && -f "$SRC_DIR/files/shelf.py" && -f "$SRC_DIR/files/index.html" ]] \
  || die "The admin/, ask/, files/, maps/, reader/ and brand/ folders were not found next to this script. Download the whole project, not just this file."
[[ -s "$SRC_DIR/VERSION" ]] || die "VERSION file not found next to this script. Download the whole release, not just this file."
if [[ -n "$WIFI_PASS" ]]; then
  (( ${#WIFI_PASS} >= 8 && ${#WIFI_PASS} <= 63 )) || die "WIFI_PASS must be 8 to 63 characters."
fi
# The path goes into systemd unit files and command lines, and its owner and mode
# are changed: keep it plain, and never a system folder.
[[ "$ZIM_DIR" =~ ^/[A-Za-z0-9._/-]+$ && "$ZIM_DIR" != */ && "$ZIM_DIR" != *//* && "/$ZIM_DIR/" != */../* && "/$ZIM_DIR/" != */./* ]] \
  || die "ZIM_DIR must be a plain absolute path (letters, digits, '.', '_', '-', '/'; no spaces, no '..', no trailing '/'). Mount the drive somewhere like /srv/zim."
case "$ZIM_DIR" in
  /usr|/usr/*|/etc|/etc/*|/bin|/bin/*|/sbin|/sbin/*|/lib|/lib/*|/lib64|/lib64/*|/boot|/boot/*|/dev|/dev/*|/proc|/proc/*|/sys|/sys/*|/run|/run/*|/var|/home|/root|/tmp|/var/tmp)
    die "ZIM_DIR cannot be the system folder $ZIM_DIR. Use a folder of its own, such as /srv/zim." ;;
esac
if [[ -L "$ZIM_DIR" ]]; then die "ZIM_DIR must be a real folder, not a symbolic link."; fi

if [[ "$HOTSPOT" == 1 && -n "${SSH_CLIENT:-}" && -z "${FORCE:-}" ]]; then
  if [[ "$(ip route get "${SSH_CLIENT%% *}" 2>/dev/null)" == *"dev wlan0"* ]]; then
    die "You're connected over wlan0; turning it into a hotspot will cut you off. Use Ethernet, or FORCE=1."
  fi
fi
mkdir -p "$ZIM_DIR"
secure_library
mountpoint -q "$ZIM_DIR" || warn "$ZIM_DIR is not a separate mount — content will land on the SD card."

# Packages and content both need the internet. Check now, with a clear message,
# using only bash (curl may not be installed yet).
kiwix_host="${KIWIX_BASE#https://}"; kiwix_host="${kiwix_host%%[:/]*}"
if ! timeout 15 bash -c ": < /dev/tcp/$kiwix_host/443" 2>/dev/null; then
  missing=""
  for tool in kiwix-serve kiwix-manage python3 sudo curl wget visudo caddy openssl $([[ "$HOTSPOT" == 1 ]] && echo nmcli); do   # every one must be present
    command -v "$tool" >/dev/null || missing+=" $tool"
  done
  if [[ -n "${SKIP_DOWNLOAD:-}" && -z "$missing" ]]; then
    warn "No internet connection; continuing because SKIP_DOWNLOAD is set and the software is already installed."
    OFFLINE=1
  else
    die "No internet connection (could not reach $kiwix_host). Connect this machine by Ethernet and run the same command again."
  fi
fi

# From here on things change. If a step fails, say that it is safe to re-run.
INSTALLING=1

# ---------------------------------------------------------------- packages
if [[ -z "${OFFLINE:-}" ]]; then
  log "Installing packages"
  apt-get update -qq >> "$INSTALL_LOG" 2>&1
  packages=(kiwix-tools curl wget python3 sudo caddy openssl iproute2 poppler-utils)   # poppler-utils: PDF titles and authors
  if [[ "$HOTSPOT" == 1 ]]; then packages+=(network-manager); fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${packages[@]}" >> "$INSTALL_LOG" 2>&1
fi
# Debian starts a stock web server with the caddy package. Ours has its own unit and config.
systemctl disable --now caddy.service >/dev/null 2>&1 || true

id kiwix &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin kiwix

# ---------------------------------------------------------------- command
# Install this script (and, further down, admin/) under $LIB_DIR, link it as
# `faredge`, and remember the settings, so later updates need no arguments.
mkdir -p "$LIB_DIR"
[[ "$SELF_FILE" == "$LIB_DIR/install.sh" ]] || install -m 755 "$SELF_FILE" "$LIB_DIR/install.sh"
ln -sfn "$LIB_DIR/install.sh" "$SELF"
# The installed copy keeps its version, so "faredge version" and the update page can report it.
if [[ -f "$SRC_DIR/VERSION" && "$SRC_DIR" != "$LIB_DIR" ]]; then install -m 644 "$SRC_DIR/VERSION" "$LIB_DIR/VERSION"; fi
printf '%s\n' "SSID=$SSID" "ZIM_DIR=$ZIM_DIR" "ALIAS=$ALIAS" "WIFI_COUNTRY=$WIFI_COUNTRY" "ADMIN_PORT=$ADMIN_PORT" "KIWIX_BASE=$KIWIX_BASE" \
  "HOTSPOT=$HOTSPOT" "CONTENT=$CONTENT" "CONTENT_LIST=$CONTENT_LIST" "UPSTREAM=$UPSTREAM" "TLS=$TLS" "TLS_NAMES=$TLS_NAMES" "TLS_DEFAULT=$TLS_DEFAULT" "PUBLIC_HTTPS_PORT=$PUBLIC_HTTPS_PORT" \
  "ASK=$ASK" "ASK_SERVER=$ASK_SERVER" "ASK_MODEL=$ASK_MODEL" "MAPS_DEFAULT=$MAPS_DEFAULT" "DRIVES_DIR=$DRIVES_DIR" > "$CONF"
mkdir -p "$STATE_DIR"; touch "$HISTORY"; chmod 644 "$HISTORY"
publish_list ${ZIMS[@]+"${ZIMS[@]}"}
# A saved list decides what is downloaded; CONTENT only chooses the list a new box starts with.
if [[ -n "$CONTENT_LIST" && "$CONTENT" != proxy ]]; then
  log "Using the saved content list (${#ZIMS[@]} collections). Change it in the console or with: faredge content add | remove"
fi

install_reader

# The map page itself, in proxy mode too: "faredge install" runs from the installed copy, which has to be whole.
mkdir -p "$LIB_DIR/maps"
if [[ "$SRC_DIR" != "$LIB_DIR" ]]; then install -m 644 "$SRC_DIR/maps/index.html" "$SRC_DIR/maps/style.js" "$LIB_DIR/maps/"; fi
# Maps: the viewer and the tool, and on a new box the world map to start with.
if [[ "$CONTENT" != proxy ]]; then
  install_maps
  install_places
  if [[ ! -e "$MAPS_LIST" && "$MAPS_DEFAULT" == world && -x "$PMTILES_BIN" ]]; then
    printf 'world -180,-85,180,85 6\n' | save_areas
    history "map area added: world (the whole world, to zoom 6)"
  fi
  publish_areas
fi

if [[ "$CONTENT" == proxy ]]; then
  log "Proxy mode: nothing is stored here; the library is fetched from $UPSTREAM on demand."
  put state idle
elif [[ -z "${SKIP_DOWNLOAD:-}" ]]; then
  update_content          # first download runs in the foreground so you can watch it
else
  rebuild_library
fi

# ---------------------------------------------------------------- server
# kiwix-serve listens only on this machine; the proxy below is what the network reaches.
if [[ "$CONTENT" == proxy ]]; then
  systemctl stop faredge-library.service >/dev/null 2>&1 || true
  systemctl disable faredge-library.service >/dev/null 2>&1 || true
else
  log "Installing the library server (kiwix-serve)"
  cat > /etc/systemd/system/faredge-library.service <<EOF
[Unit]
Description=Kiwix offline content server
After=network.target local-fs.target
RequiresMountsFor=$ZIM_DIR

[Service]
User=kiwix
ExecStart=/usr/bin/kiwix-serve --address ${KIWIX_ADDR%:*} --port ${KIWIX_ADDR#*:} --library --monitorLibrary $ZIM_DIR/library.xml
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now faredge-library.service
  systemctl restart faredge-library.service
fi

# ---------------------------------------------------------------- the web app
# The home page and the console. There is no admin password: anyone who can reach
# the box on its network may use everything (see the top of admin/admin.py).
log "Installing the web app"
# Earlier versions stored an admin password here. It no longer exists.
if [[ -e /etc/faredge.admin ]]; then rm -f /etc/faredge.admin; history "removed the admin password: the box no longer uses one"; fi
if [[ -n "${ADMIN_PASS:-}" ]]; then warn "ADMIN_PASS is no longer used: the box has no admin password. Anyone on its network can use it."; fi

# The page runs as the unprivileged kiwix user and may run exactly the commands below as root.
# The console's user may start, pause and resume updates and change the content list. The
# list commands take one argument, which the script checks strictly before using it.
# The environment is reset for these commands whatever the rest of the system's sudo
# settings say, because the script takes its settings from the environment.
printf 'Defaults:kiwix env_reset\nkiwix ALL=(root) NOPASSWD: %s update, %s update maps, %s pause, %s resume, %s content add *, %s content remove *, %s maps add *, %s maps refresh *, %s maps remove *, %s clock set *, %s drive look, %s drive import *, %s drive export *, %s drive stop\n' \
  "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" "$SELF" > /etc/sudoers.d/faredge
chmod 440 /etc/sudoers.d/faredge
visudo -cf /etc/sudoers.d/faredge >/dev/null || { rm -f /etc/sudoers.d/faredge; die "sudoers rule failed validation."; }

# The page is a few plain files in admin/ next to this script (a Python standard-library
# server, one HTML file and a small password helper). They are copied into place here; nothing is generated.
mkdir -p "$LIB_DIR/admin"
rm -f "$LIB_DIR/admin.py"   # left behind by versions that generated the page from this script
if [[ "$SRC_DIR" != "$LIB_DIR" ]]; then
  rm -f "$LIB_DIR/admin/hash_password.py"          # from versions that had an admin password
  install -m 644 "$SRC_DIR/admin/admin.py" "$SRC_DIR/admin/health.py" "$SRC_DIR/admin/index.html" "$SRC_DIR/admin/trust.html" \
    "$SRC_DIR/admin/home.html" "$SRC_DIR/admin/curated.json" "$SRC_DIR/admin/maps.html" "$SRC_DIR/admin/places.py" "$SRC_DIR/admin/names.py" "$SRC_DIR/admin/drives.py" "$LIB_DIR/admin/"
  mkdir -p "$LIB_DIR/ask" "$LIB_DIR/files" "$LIB_DIR/brand"
  install -m 644 "$SRC_DIR"/brand/*.svg "$LIB_DIR/brand/"     # the logo, for every page's header
  # Every module of the Ask server, so a new one is never left behind.
  install -m 644 "$SRC_DIR"/ask/*.py "$SRC_DIR/ask/index.html" "$LIB_DIR/ask/"
  install -m 644 "$SRC_DIR"/files/*.py "$SRC_DIR/files/index.html" "$LIB_DIR/files/"
fi

cat > /etc/systemd/system/faredge-console.service <<EOF
[Unit]
Description=Far Edge OS console
After=network.target

[Service]
User=kiwix
CacheDirectory=faredge
StateDirectory=faredge-maps
Environment=NAMES_DIR=/var/lib/faredge-maps
Environment=ZIM_DIR=$ZIM_DIR
Environment=ADMIN_LISTEN=$ADMIN_ADDR
Environment=CONTENT=$CONTENT
Environment=HOTSPOT=$HOTSPOT
Environment=TLS=$TLS
Environment=UPSTREAM=$UPSTREAM
Environment=KIWIX_BASE=$KIWIX_BASE
Environment=ASK=$ASK
Environment=BOX_NAMES=$(box_names | paste -sd, -)
ExecStart=/usr/bin/python3 $LIB_DIR/admin/admin.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now faredge-console.service
systemctl restart faredge-console.service

# At every start of the machine: if an update was cut off (power loss), carry on with it.
# Enabled, not started now: an install in progress holds the lock, and there is nothing to continue.
cat > /etc/systemd/system/faredge-resume.service <<EOF
[Unit]
Description=Continue an interrupted content update (faredge)
After=network-online.target faredge-library.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=$SELF _boot

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable faredge-resume.service

# The clock: put right as far as possible before the front door makes its certificates, then saved every ten minutes.
cat > /etc/systemd/system/faredge-clock.service <<EOF
[Unit]
Description=Keep the clock from going back (faredge)
After=local-fs.target systemd-timesyncd.service
Before=faredge-proxy.service

[Service]
Type=simple
ExecStartPre=$SELF _clock-boot
ExecStart=$SELF _clock-keep
KillMode=mixed
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable faredge-clock.service
systemctl restart faredge-clock.service

# ---------------------------------------------------------------- files
# The Files page: people's own documents ($ZIM_DIR/files) and a catalogue, with metadata, of everything
# stored. It reads files that came from anywhere, so it has its own user with no other rights.
if [[ "$CONTENT" != proxy ]]; then
  log "Installing the Files page"
  if [[ -L "$ZIM_DIR/files" ]]; then die "$ZIM_DIR/files is a link. Remove it and run again."; fi
  [[ -x /usr/bin/pdfinfo ]] || warn "pdfinfo (poppler-utils) is not installed, so PDFs are listed by file name only until the installer runs with internet."
  mkdir -p "$ZIM_DIR/files"        # whoever owns an existing folder keeps it: the documents are theirs
  id faredge-files &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin faredge-files
  cat > /etc/systemd/system/faredge-files.service <<EOF
[Unit]
Description=Far Edge Files page
After=network.target local-fs.target
RequiresMountsFor=$ZIM_DIR

[Service]
User=faredge-files
NoNewPrivileges=true
ProtectSystem=strict
PrivateTmp=true
# A damaged or hostile file can cost the program reading it its memory, not the box. (Raspberry Pi OS
# starts with MemoryMax= having no effect, so LimitAS= sets a limit of its own for each program.)
MemoryMax=512M
LimitAS=1G
OOMPolicy=continue
# The catalogue is kept here as catalog.json, the one place it may write.
StateDirectory=faredge-files
StateDirectoryMode=0755
Environment=ZIM_DIR=$ZIM_DIR
Environment=FILES_LISTEN=$FILES_ADDR
Environment=FILES_CATALOG=/var/lib/faredge-files/catalog.json
Environment=BOX_NAMES=$(box_names | paste -sd, -)
ExecStart=/usr/bin/python3 $LIB_DIR/files/server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now faredge-files.service
  systemctl restart faredge-files.service
else
  systemctl stop faredge-files.service >/dev/null 2>&1 || true
  systemctl disable faredge-files.service >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- ask
# Optional: a page where a language model answers questions from the stored
# collections and shows the passages it used. It needs an Ollama-compatible
# model server (ASK_SERVER); this installer does not install one.
if [[ "$ASK" == 1 ]]; then
  log "Installing the Ask page (model: $ASK_MODEL, model server: $ASK_SERVER)"
  # Its own user: it takes questions from the whole network, so it gets none of the
  # rights the console's user has (that one may run three commands as root).
  id faredge-ask &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin faredge-ask
  cat > /etc/systemd/system/faredge-ask.service <<EOF
[Unit]
Description=Far Edge Ask page
After=network.target faredge-library.service

[Service]
User=faredge-ask
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
# Conversations are kept here (/var/lib/faredge-ask/conversations), the one place it may write.
StateDirectory=faredge-ask
StateDirectoryMode=0700
Environment=ASK_CONVERSATIONS=/var/lib/faredge-ask/conversations
# The index of documents Kiwix cannot search. It can be deleted: it is made again from the documents.
Environment=ASK_INDEX=/var/lib/faredge-ask/documents.db
# What the small model made of the examples and descriptions for questions about health. It can be deleted, too: they are read
# again, which takes some minutes.
Environment=ASK_VECTORS=/var/lib/faredge-ask/meaning.json
Environment=ASK_FILES=http://$FILES_ADDR/api/catalog
Environment=ASK_FILES_DIR=$ZIM_DIR/files
Environment=BOX_NAMES=$(box_names | paste -sd, -)
Environment=ASK_LISTEN=$ASK_ADDR
Environment=ASK_LIBRARY=http://$KIWIX_ADDR
Environment=ASK_SERVER=$ASK_SERVER
Environment=ASK_MODEL=$ASK_MODEL
ExecStart=/usr/bin/python3 $LIB_DIR/ask/server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now faredge-ask.service
  systemctl restart faredge-ask.service
else
  systemctl stop faredge-ask.service >/dev/null 2>&1 || true
  systemctl disable faredge-ask.service >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- proxy
# One front door for the network: a reverse proxy (Caddy) in front of the
# the home page, the library, Ask and Manage. It serves plain HTTP and HTTPS, with
# a certificate from the box's own certificate authority (or yours). The Manage
# page is moved to HTTPS when TLS is on.
log "Installing the front door (HTTP$([[ "$TLS" != off ]] && echo ' and HTTPS'))"
mkdir -p /etc/faredge "$PUBLIC_DIR"
install -m 644 "$LIB_DIR/admin/trust.html" "$PUBLIC_DIR/trust.html"
if [[ "$TLS" == custom && -n "${TLS_CERT:-}" ]]; then
  mkdir -p /etc/faredge/tls
  install -m 644 "$TLS_CERT" /etc/faredge/tls/cert.pem
  install -m 640 -g caddy "$TLS_KEY" /etc/faredge/tls/key.pem
fi
# The upstream's HSTS header is dropped: it would pin this box's name to HTTPS in
# browsers for a year, and plain HTTP must keep working here.
# Kiwix shows collections in a browser sandbox, which a new tab inherits, and Chrome refuses to show a PDF in one.
# So a new tab opened from a collection is let out of it.
# shellcheck disable=SC2016  # ${1} is for the proxy to fill in, not the shell
new_tabs='header_down Content-Security-Policy "sandbox (.*)allow-popups " "sandbox ${1}allow-popups allow-popups-to-escape-sandbox "'
if [[ "$CONTENT" == proxy ]]; then library_backend="reverse_proxy $UPSTREAM {
		header_up Host {upstream_hostport}
		header_down -Strict-Transport-Security
		$new_tabs
	}"
else library_backend="reverse_proxy $KIWIX_ADDR {
		$new_tabs
	}"; fi
# A PDF that is opened as a page of its own opens in the reader. Browsers say so over HTTPS (Sec-Fetch-Dest); over plain HTTP they
# only say that they would like a web page. The reader's own request for the document does neither.
reader_routes=""
if [[ -s "$LIB_DIR/reader/.version" ]]; then reader_routes="	@pdf {
		path_regexp (?i)^/(content|files/data)/.+\.pdf\$
		header Sec-Fetch-Dest document
		not query raw=*
	}
	redir @pdf /reader/web/viewer.html?{http.request.orig_uri}
	@pdf_http {
		path_regexp (?i)^/(content|files/data)/.+\.pdf\$
		header !Sec-Fetch-Dest
		header Accept *text/html*
		not query raw=*
	}
	redir @pdf_http /reader/web/viewer.html?{http.request.orig_uri}
	handle_path /reader/* {
		encode gzip
		root * $LIB_DIR/reader
		file_server
	}"; fi
files_routes=""
if [[ "$CONTENT" != proxy ]]; then files_routes="	# Files: the page, and the documents. The Files service is asked first, and says yes only to a
	# document in its catalogue. Only types a browser shows safely are opened in it; the rest are downloads.
	redir /files /files/
	handle_path /files/data/* {
		forward_auth $FILES_ADDR {
			uri /check
		}
		@download not path *.pdf *.txt *.md *.jpg *.jpeg *.png *.gif *.webp *.mp3 *.m4a *.ogg *.opus *.flac *.wav *.mp4 *.m4v *.webm
		header @download Content-Disposition attachment
		header X-Content-Type-Options nosniff
		root * $ZIM_DIR/files
		file_server
	}
	handle_path /files/* {
		reverse_proxy $FILES_ADDR
	}"; fi
# Proxy mode installs no map viewer, and the map page is of no use without it. (A box that stored maps before has one.)
no_viewer=""; if [[ "$CONTENT" == proxy && ! -e "$LIB_DIR/maps/.versions" ]]; then no_viewer="		respond 404"; fi
# The names the box answers to, for everything it serves: the rule of host_ok in admin/admin.py, which says why, and any
# ts.net name, because nobody can point one of those at an address of their choice.
own_names="$(box_names | awk '!/:/' | sed 's/\./\\./g' | paste -sd'|' -)"
own_names="\[[0-9a-f:.]+\]|[0-9.]+|[^.:]+|.+\.(local|lan|home\.arpa|internal|localhost|ts\.net)${own_names:+|$own_names}"
https_port_suffix=""; [[ "$PUBLIC_HTTPS_PORT" == 443 ]] || https_port_suffix=":$PUBLIC_HTTPS_PORT"
{
  cat <<EOF
# Written by the Far Edge OS installer. Changes here are overwritten on the next install.
{
	admin off
	auto_https disable_redirects
	skip_install_trust
	servers {
		timeouts {
			read_header 10s
			read_body 30s
			idle 2m
		}
	}$([[ -n "$TLS_DEFAULT" && "$TLS" != off ]] && printf '\n\tdefault_sni %s' "$TLS_DEFAULT")
}
(own_names) {
	# For plain HTTP. Over HTTPS only the names in the certificate are served at all.
	# "respond" would come too late here: Caddy runs every "handle" before it.
	@foreign not header_regexp Host "(?i)^($own_names)\.?(:[0-9]+)?\$"
	rewrite @foreign /.not-a-name-of-this-box
	handle /.not-a-name-of-this-box {
		respond "This box does not answer to that name. Use its address, or add the name to TLS_NAMES and run the installer again." 421
	}
}
(library) {
	$library_backend
}
(admin) {
	redir /admin /admin/
	handle_path /admin/* {
		reverse_proxy $ADMIN_ADDR
	}
}
(home) {
	# The front page of the box, and what it needs: the same on HTTP and HTTPS.
	handle / {
		rewrite * /home
		reverse_proxy $ADMIN_ADDR
	}
	handle_path /app/* {
		reverse_proxy $ADMIN_ADDR
	}
	# Kiwix's own list of collections, which used to be the front page.
	redir /library/ /library
	handle /library {
		rewrite * /
		import library
	}
	# Maps: the stored areas (only finished ones, by their plain names), and the viewer.
	redir /maps /maps/
	handle_path /maps/data/* {
		@area path_regexp ^/[a-z0-9][a-z0-9-]*\.pmtiles\$
		handle @area {
			root * $MAPS_DIR
			file_server
		}
		respond 404
	}
$reader_routes
$files_routes
	handle_path /brand/* {
		root * $LIB_DIR/brand
		file_server
	}
	handle_path /maps/* {
$no_viewer
		encode gzip     # the place list for search is 2 MB as text and about 0.8 MB compressed
		root * $LIB_DIR/maps
		file_server
	}
}
(ask) {
	# No flush_interval here: a reply with no length is passed on as it comes anyway, and with -1 this proxy would not tell
	# the Ask server that a person has left, so Stop would not stop the model.
$(if [[ "$ASK" == 1 ]]; then printf '\tredir /ask /ask/\n\thandle_path /ask/* {\n\t\treverse_proxy %s\n\t}' "$ASK_ADDR"; fi)
}
(public_files) {
	handle /ca.crt {
		root * $PUBLIC_DIR
		file_server
	}
	handle /trust {
		root * $PUBLIC_DIR
		rewrite * /trust.html
		file_server
	}
}
EOF
  if [[ "$TLS" != off ]]; then
    printf '%s' "$(tls_names | sed 's#^#https://#' | paste -sd, - | sed 's/,/, /g')"
    cat <<EOF
 {
	$([[ "$TLS" == custom ]] && echo "tls /etc/faredge/tls/cert.pem /etc/faredge/tls/key.pem" || echo "tls internal")
	import public_files
	import home
	import ask
	import admin
	handle {
		import library
	}
}
http:// {
	import own_names
	import public_files
	import home
	import ask
	# A Tailscale name is answered over HTTPS by "tailscale serve", on 443. This proxy cannot do it, even for a name in
	# TLS_NAMES: Caddy leaves ts.net names out of the certificates it makes. (A visitor who already used HTTPS, when
	# serve is pointed at this HTTP port, is not sent round again.)
	@tailnet {
		host *.*.ts.net
		not header X-Forwarded-Proto https
		path /admin /admin/*
	}
	redir @tailnet https://{host}{uri}
	# Plain HTTP that came through "tailscale serve" (it adds this header) goes to HTTPS, where the certificate is trusted.
	@served {
		host *.*.ts.net
		header X-Forwarded-Host *
		not header X-Forwarded-Proto https
	}
	redir @served https://{host}{uri}
	@admin {
		not host *.*.ts.net
		path /admin /admin/*
	}
	redir @admin https://{host}$https_port_suffix{uri}
	handle {
		import library
	}
}
http://:$ADMIN_PORT {
	redir https://{host}$https_port_suffix/admin/
}
EOF
  else
    cat <<EOF
http:// {
	import own_names
	import public_files
	import home
	import ask
	import admin
	handle {
		import library
	}
}
http://:$ADMIN_PORT {
	redir http://{host}/admin/
}
EOF
  fi
} > "$PROXY_CONF.new"
# Check the new configuration before it replaces the working one.
caddy validate --config "$PROXY_CONF.new" --adapter caddyfile >> "$INSTALL_LOG" 2>&1 \
  || { rm -f "$PROXY_CONF.new"; die "The proxy configuration did not validate; the previous one is still in place. See $INSTALL_LOG."; }
mv -f "$PROXY_CONF.new" "$PROXY_CONF"
mkdir -p /var/lib/caddy; chown caddy:caddy /var/lib/caddy
cat > /etc/systemd/system/faredge-proxy.service <<EOF
[Unit]
Description=Far Edge front door (HTTP and HTTPS)
After=network.target
# The clock may be put right several times in a row, and each time restarts this.
StartLimitIntervalSec=0

[Service]
User=caddy
Environment=HOME=/var/lib/caddy
Environment=XDG_DATA_HOME=/var/lib/caddy/.local/share
Environment=XDG_CONFIG_HOME=/var/lib/caddy/.config
AmbientCapabilities=CAP_NET_BIND_SERVICE
ExecStart=/usr/bin/caddy run --config $PROXY_CONF --adapter caddyfile
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now faredge-proxy.service
systemctl restart faredge-proxy.service
if [[ "$TLS" != internal ]]; then rm -f "$PUBLIC_DIR/ca.crt"; fi
if [[ "$TLS" == internal ]]; then
  # The proxy creates its certificate authority the first time it starts. Publish
  # the root CERTIFICATE (never the key) so people can choose to trust it.
  for _ in {1..60}; do [[ -s "$CA_ROOT" ]] && break; sleep 0.5; done
  [[ -s "$CA_ROOT" ]] || die "The proxy did not create its certificate authority. See: journalctl -u faredge-proxy"
  install -m 644 "$CA_ROOT" "$PUBLIC_DIR/ca.crt.new" && mv -f "$PUBLIC_DIR/ca.crt.new" "$PUBLIC_DIR/ca.crt"
fi

# ---------------------------------------------------------------- hotspot
if [[ "$HOTSPOT" == 1 ]]; then
  log "Configuring hotspot '$SSID'"
  if command -v raspi-config &>/dev/null; then raspi-config nonint do_wifi_country "$WIFI_COUNTRY" || true; fi
  rfkill unblock wifi || true

  # friendly name: http://box.lan (NM's shared mode runs dnsmasq and reads this dir)
  mkdir -p /etc/NetworkManager/dnsmasq-shared.d
  echo "address=/$ALIAS/$AP_IP" > /etc/NetworkManager/dnsmasq-shared.d/faredge.conf

  # Create the hotspot, or change the existing one IN PLACE. Changing it in place
  # means the password is never read out and written back (so it cannot be
  # altered by accident) and there is no moment when the hotspot does not exist.
  hotspot_settings=(802-11-wireless.mode ap 802-11-wireless.band bg
    ipv4.method shared ipv4.addresses "$AP_IP/24"
    wifi-sec.key-mgmt wpa-psk connection.autoconnect yes connection.autoconnect-priority 100)
  if hotspot_exists; then
    if [[ -n "$WIFI_PASS" ]]; then
      hotspot_settings+=(wifi-sec.psk "$WIFI_PASS")
    else
      log "Keeping the existing Wi-Fi password"
      if [[ "$(hotspot_password)" == "changeme123" ]]; then
        warn "The hotspot still uses the old published default password. Set WIFI_PASS to change it."
      fi
    fi
    nmcli con modify faredge-ap 802-11-wireless.ssid "$SSID" "${hotspot_settings[@]}" >/dev/null
  else
    if [[ -z "$WIFI_PASS" ]]; then   # first install, none given: make one up (never a published default)
      WIFI_PASS="$(head -c 32 /dev/urandom | base32 | tr -d '=' | tr '[:upper:]' '[:lower:]' | cut -c1-12 | sed 's/..../&-/g; s/-$//')"
      WIFI_PASS_GENERATED=1
    fi
    nmcli con add type wifi ifname wlan0 con-name faredge-ap ssid "$SSID" \
      "${hotspot_settings[@]}" wifi-sec.psk "$WIFI_PASS" >/dev/null
    if [[ -n "${WIFI_PASS_GENERATED:-}" ]]; then
      echo "   Wi-Fi password (generated; 'sudo faredge wifi' shows it again): $WIFI_PASS"
    fi
  fi
  nmcli con up faredge-ap >/dev/null
else
  # Not a hotspot (any more): take the profile down if an earlier install made one.
  if command -v nmcli >/dev/null && hotspot_exists; then nmcli con down faredge-ap >/dev/null 2>&1 || true; nmcli con modify faredge-ap connection.autoconnect no >/dev/null 2>&1 || true; fi
fi

INSTALLING=""
log "Done."
cmd_doctor || warn "Some checks failed. See above; 'sudo faredge doctor' repeats them."
if [[ "$HOTSPOT" == 1 ]]; then
  echo "   Join Wi-Fi '$SSID', then open http://$ALIAS  (or http://$AP_IP)"
else
  echo "   Serving this network. Open http://$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1)  (or http://$(hostname).local where your network resolves .local names)"
fi
if [[ "$TLS" == internal ]]; then
  echo "   HTTPS uses this box's own certificate authority. To trust it on a device, open  /trust  on the box"
  echo "   and compare the fingerprint with:  sudo faredge ca"
fi
if [[ "$ASK" == 1 ]]; then
  echo "   Ask the library: http://<this box>/ask/   (the model server downloads '$ASK_MODEL' on first use if it is missing)"
fi
echo "   Update page: $([[ "$TLS" == off ]] && echo http || echo https)://<this box>$([[ "$TLS" == off ]] || echo "$https_port_suffix")/admin/   (or: sudo faredge update)"
if [[ -n "${WIFI_PASS_GENERATED:-}" ]]; then echo "   Wi-Fi password (generated): $WIFI_PASS"; fi
