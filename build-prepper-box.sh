#!/usr/bin/env bash
# build-prepper-box.sh — turn a Raspberry Pi into an offline "prepper disk":
#   Wi-Fi hotspot + Kiwix server + curated offline content.
#
# Install (on the Pi, Raspberry Pi OS Lite 64-bit, Bookworm or later), from the
# project folder (this script needs the admin/ folder that sits beside it):
#   sudo SSID=PrepperBox WIFI_PASS='something-long' bash ./build-prepper-box.sh
#
# Run it again any time to change a setting; anything you do not pass keeps its
# current value, including the Wi-Fi password.
#
# The installer also installs itself as the `prepperbox` command:
#   sudo prepperbox update     start a content update in the background
#   prepperbox status          what is updating now, progress, and update history
#   sudo prepperbox pause      stop the update, keeping the partial download
#   sudo prepperbox resume     carry on from where it stopped
#   prepperbox log             full update history with dates and times
#   prepperbox doctor          health check: services, ports, library, hotspot
#   sudo prepperbox wifi       show the hotspot name and password
# The same controls are on a web page served by the box: http://box.lan:8080
#
# Env overrides:
#   SSID                 hotspot name (default PrepperBox)
#   WIFI_PASS            hotspot password, 8-63 characters. If unset: kept as it
#                        is on a re-run, generated and shown once on a first install
#   ZIM_DIR              where content lives (mount your SSD here first)
#   ALIAS                hostname clients can type (default box.lan)
#   WIFI_COUNTRY         regulatory domain (default US)
#   ADMIN_PASS           password for the update page's buttons (random if unset)
#   ADMIN_PORT           port of the update page (default 8080)
#   SKIP_DOWNLOAD=1      only (re)configure services, no downloads
#   SKIP_VERIFY=1        do not check downloads against the published checksums (this run only)
#   KIWIX_BASE           download from a mirror (https only; remembered for later updates)
#   FORCE=1              proceed despite a failed safety check (SSH over wlan0, unknown OS, no wlan0)

set -Eeuo pipefail    # -E: the error reporter below also sees failures inside functions
(( BASH_VERSINFO[0] >= 4 )) || { echo "bash 4 or newer is required (this is $BASH_VERSION)." >&2; exit 1; }

CONF=/etc/prepperbox.conf          # settings saved by the installer
STATE_DIR=/var/lib/prepperbox      # what the updater is doing right now
umask 022                          # status files are read by the (unprivileged) update page
HISTORY=/var/log/prepperbox-updates.log
SELF=/usr/local/sbin/prepperbox
LOCK_FILE=/run/prepperbox.flock    # locked (flock) by an install or a background update while it runs
LOCK_INFO=/run/prepperbox.flock.info   # "<pid> <install|update>" of whoever holds it
INSTALL_LOG=""                     # set by the installer; log/warn/die also append here
LIB_DIR=/usr/local/lib/prepperbox  # installed copy of this script and admin/
SELF_FILE="$(readlink -f "${BASH_SOURCE[0]}")"   # this script, whatever it is called
SRC_DIR="$(dirname "$SELF_FILE")"                # admin/ is expected next to it
VERSION="$(head -n1 "$SRC_DIR/VERSION" 2>/dev/null || true)"; VERSION="${VERSION//[[:space:]]/}"; VERSION="${VERSION:-unknown}"   # the release this copy came from

# Saved settings fill in anything not given on the command line.
if [[ -r $CONF ]]; then
  while IFS='=' read -r key value; do
    [[ $key =~ ^(SSID|ZIM_DIR|ALIAS|WIFI_COUNTRY|ADMIN_PORT|KIWIX_BASE)$ && -z "${!key:-}" ]] && printf -v "$key" '%s' "$value"
  done < "$CONF"
fi

SSID="${SSID:-PrepperBox}"
WIFI_PASS="${WIFI_PASS:-}"         # empty = keep the current one, or generate one on a first install
ZIM_DIR="${ZIM_DIR:-/srv/zim}"
ALIAS="${ALIAS:-box.lan}"
WIFI_COUNTRY="${WIFI_COUNTRY:-US}"
ADMIN_PORT="${ADMIN_PORT:-8080}"
AP_IP="10.42.0.1"   # NetworkManager's default for ipv4.method=shared
KIWIX_BASE="${KIWIX_BASE:-https://download.kiwix.org/zim}"   # override to use a mirror
[[ "$KIWIX_BASE" =~ ^https://[A-Za-z0-9._:/-]+$ ]] || { echo "KIWIX_BASE must be an https:// address." >&2; exit 1; }

# "<directory>/<filename prefix>" on download.kiwix.org. The newest dated
# file matching each prefix is fetched. Edit this list to taste; anything
# not found is skipped with a warning.
ZIMS=(
  "wikipedia/wikipedia_en_all_maxi"            # full Wikipedia w/ images (large)
  "wikipedia/wikipedia_en_medicine_maxi"       # WikiMed
  "wikivoyage/wikivoyage_en_all_maxi"
  "ifixit/ifixit_en_all"
  "stack_exchange/diy.stackexchange.com_en_all"
  "stack_exchange/gardening.stackexchange.com_en_all"
  "stack_exchange/cooking.stackexchange.com_en_all"
)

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
# another. Anyone, root or not, can ask "is it held?" without disturbing it.
lock_held() {      # true while an install or update is running
  [[ -e "$LOCK_FILE" ]] && ! flock -sn "$LOCK_FILE" true 2>/dev/null
}
lock_owner() { if lock_held; then cut -d' ' -f1 "$LOCK_INFO" 2>/dev/null || true; fi; }
lock_what()  { if lock_held; then cut -d' ' -f2 "$LOCK_INFO" 2>/dev/null || true; fi; }
lock_busy_message() { echo "A prepperbox $(lock_what) is already running (PID $(lock_owner)). Wait for it to finish, or stop it with: sudo prepperbox pause"; }

acquire_lock() {   # $1 = what is taking the lock: "install" or "update"
  exec 9>>"$LOCK_FILE"
  flock -n 9 || die "$(lock_busy_message)"
  echo "$$ $1" > "$LOCK_INFO"; HAVE_LOCK=1
}

on_exit() {        # runs however the script ends, so recorded state is always true
  if [[ -n "${MARK_FAILED:-}" && "$(get state)" == running ]]; then
    put state failed; rm -f "$STATE_DIR/phase"; history "stopped with an error${FAIL_HINT:-}"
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

latest_zim() {   # $1 = "dir/prefix" -> prints newest matching filename
  local dir="${1%/*}" prefix="${1##*/}"
  local page
  local rc=0
  page="$("${CURL[@]}" "$KIWIX_BASE/$dir/")" || rc=$?
  if (( rc == 22 )); then return 0; fi        # the server answered "no such folder": nothing to print
  if (( rc )); then return 2; fi              # 2 = could not reach the server at all
  { grep -oE "${prefix}_[0-9]{4}-[0-9]{2}\.zim" <<< "$page" || true; } | sort -u | tail -n1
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

update_content() {   # download newer editions, drop old ones, rebuild the library
  local entry dir prefix file url old rc total have need free progress=-q
  secure_library
  local problems=0 reached=0
  [[ -t 1 ]] && progress="-q --show-progress"
  mkdir -p "$STATE_DIR"
  put state running; put started "$(now)"; rm -f "$STATE_DIR"/{current,total,phase}
  MARK_FAILED=1
  history "update started"

  for entry in "${ZIMS[@]}"; do
    dir="${entry%/*}"; prefix="${entry##*/}"
    rc=0; file="$(latest_zim "$entry")" || rc=$?
    if (( rc == 2 )); then
      # If nothing has answered yet, the server or the connection is down: stop now
      # instead of timing out once per title.
      if (( reached == 0 )); then
        history "server unreachable: $KIWIX_BASE"
        die "Could not reach $KIWIX_BASE. Check the internet connection, then ${INSTALLING:+run the same command again.}${INSTALLING:-run: sudo prepperbox resume}"
      fi
      warn "Could not reach the download server for $entry (skipping)"
      history "server unreachable: $entry"; problems=$((problems + 1)); continue
    fi
    reached=1
    if [[ -z "$file" ]]; then
      warn "Not found on mirror: $entry (skipping)"; history "not found: $entry"; problems=$((problems + 1)); continue
    fi

    # Only ever read, serve or write an ordinary file. A link could point anywhere
    # on the system, and a pipe or device in the way would hang the download.
    if [[ -L "$ZIM_DIR/$file" || -L "$ZIM_DIR/$file.part" || ( -e "$ZIM_DIR/$file" && ! -f "$ZIM_DIR/$file" ) ]]; then
      warn "Refusing $file: something that is not an ordinary file is in the way in $ZIM_DIR. Remove it and update again."
      history "refused $file: not an ordinary file"
      problems=$((problems + 1)); continue
    fi

    if [[ -f "$ZIM_DIR/$file" && ! -f "$ZIM_DIR/$file.part" ]]; then
      log "Up to date: $file"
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
          problems=$((problems + 1)); continue
        fi
      else
        warn "Could not check free space for $file (size or free space unknown); downloading anyway."
      fi
      put current "$file"; put total "$total"; put phase downloading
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
        rm -f "$STATE_DIR"/{current,total,phase}; problems=$((problems + 1)); continue
      fi

      # Check the file against the checksum Kiwix publishes before trusting it.
      # The .part marker stays until this passes, so an interruption re-checks.
      if [[ -z "${SKIP_VERIFY:-}" ]]; then
        put phase verifying; log "Verifying $file"
        rc=0; verify_zim "$ZIM_DIR/$file" "$url" || rc=$?
        if (( rc == 1 )); then
          rm -f "$ZIM_DIR/$file" "$ZIM_DIR/$file.part"; rm -f "$STATE_DIR"/{current,total,phase}
          warn "Checksum mismatch for $file: deleted. It will be downloaded again on the next update."
          history "checksum mismatch: deleted $file"
          problems=$((problems + 1)); continue      # the previous edition, if any, is kept
        elif (( rc == 3 )); then
          rm -f "$STATE_DIR"/{current,total,phase}
          warn "Could not fetch the checksum for $file. It stays marked incomplete and will be checked on the next update."
          history "checksum unavailable, not yet verified: $file"
          problems=$((problems + 1)); continue      # .part stays, so it is not served or trusted yet
        elif (( rc == 2 )); then
          warn "The server publishes no checksum for $file; keeping it unverified."
          history "no checksum published for $file"
        else
          history "verified $file"
        fi
      fi
      rm -f "$ZIM_DIR/$file.part"
      touch "$ZIM_DIR/$file"            # file date = when it was downloaded
      history "finished $file"
      rm -f "$STATE_DIR"/{current,total,phase}
    fi

    # drop superseded versions of the same title
    for old in "$ZIM_DIR/${prefix}"_*.zim; do
      if [[ -e "$old" && "$(basename "$old")" != "$file" ]]; then
        log "Removing old $(basename "$old")"; rm -f "$old" "$old.part"
        history "removed old $(basename "$old")"
      fi
    done
  done

  rebuild_library
  put state idle; put finished "$(now)"; put problems "$problems"
  if (( problems )); then history "update finished with $problems problem(s); see the lines above"
  else history "update finished"; fi
}

# ---------------------------------------------------------------- updates
updater_pid() {   # prints the PID of a live background update, if any (works without root)
  if [[ "$(lock_what)" == update ]]; then lock_owner; fi
}

cmd_update() {    # start (or resume) an update in the background
  need_root
  if lock_held; then
    if [[ "$(lock_what)" == update ]]; then die "An update is already running. See: prepperbox status"; fi
    die "$(lock_busy_message)"
  fi
  mkdir -p "$STATE_DIR"
  local marker rc=0 reason
  marker="---- update requested $(now) ----"; echo "$marker" >> "$STATE_DIR/run.log"
  setsid "$0" _run-update >> "$STATE_DIR/run.log" 2>&1 < /dev/null 9>&- &
  local child=$!
  # Only say "started" once the job really holds the lock. If it ended first,
  # its exit status says whether that was a quick success or a failure.
  for _ in {1..100}; do
    if [[ "$(lock_owner)" == "$child" ]]; then
      log "Update started in the background. Watch it with: prepperbox status"; return 0
    fi
    kill -0 "$child" 2>/dev/null || break
    sleep 0.1
  done
  if kill -0 "$child" 2>/dev/null; then
    log "Update is starting in the background. Watch it with: prepperbox status"; return 0
  fi
  wait "$child" || rc=$?
  if (( rc )); then
    # Show what this attempt printed, not a line left over from an earlier run.
    reason="$(sed -n "\\|^$marker\$|,\$p" "$STATE_DIR/run.log" | tail -n +2 | tail -n 1 | sed 's/\x1b\[[0-9;]*m//g')"
    die "The update could not start: ${reason:-no message; see $STATE_DIR/run.log}"
  fi
  log "Update finished straight away. See: prepperbox status"
}

run_update() {    # the background job itself (started by cmd_update)
  need_root
  mkdir -p "$STATE_DIR"
  trap on_exit EXIT
  trap 'report_error "$LINENO" "$BASH_COMMAND"' ERR
  acquire_lock update
  FAIL_HINT=" (see $STATE_DIR/run.log)"
  trap 'put state paused; rm -f "$STATE_DIR/phase"; history "paused"; exit 0' TERM INT
  update_content
}

cmd_pause() {     # stop the download but keep the partial file and its .part marker
  need_root
  local pid; pid="$(updater_pid)"
  [[ "$pid" =~ ^[0-9]+$ ]] || die "No update is running."
  # The job leads its own process group (setsid), so this reaches wget too. If it
  # has just ended by itself, there is nothing to signal, which is fine.
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  # The lock is held until the job and its downloader have really gone, so once
  # this loop ends a resume can start at once.
  for _ in {1..60}; do lock_held || break; sleep 0.25; done
  if lock_held; then
    die "The update (PID $pid) has been told to stop but is still finishing its current step. Check again with: prepperbox status"
  fi
  log "Paused. The partial download is kept. Continue with: sudo prepperbox resume"
}

cmd_resume() {
  need_root
  case "$(get state)" in
    paused|failed|running) cmd_update ;;   # "running" with no live process = interrupted by power loss
    *) die "Nothing to resume. Start an update with: sudo prepperbox update" ;;
  esac
}

cmd_status() {    # what is being updated, how far along, and when things last changed
  local state cur total have pct z
  state="$(get state)"
  # "running" is only true while something holds the lock (a background update or a foreground install).
  if [[ "$state" == running ]] && ! lock_held; then state="interrupted (run: sudo prepperbox resume)"; fi
  echo "Version:        $VERSION"
  echo "State:          ${state:-never updated}"
  [[ -n "$(get started)"  ]] && echo "Last started:   $(get started)"
  [[ -n "$(get finished)" ]] && echo "Last finished:  $(get finished)"
  if [[ "$(get problems)" =~ ^[1-9] ]]; then echo "Problems:       $(get problems) in the last update (see: prepperbox log)"; fi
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
  doctor_check "Kiwix service is running"                 systemctl is-active --quiet kiwix.service
  doctor_check "Library answers on port 80"               "${web[@]}" http://127.0.0.1/
  doctor_check "Update page service is running"           systemctl is-active --quiet prepperbox-admin.service
  doctor_check "Update page answers on port $ADMIN_PORT"  "${web[@]}" "http://127.0.0.1:$ADMIN_PORT/api/status"
  doctor_check "Library has at least one collection"      doctor_has_library
  doctor_check "Hotspot profile exists"                   doctor_has_hotspot
  doctor_check "Last update finished without problems"    doctor_update_ok
  if (( bad )); then echo "$bad problem(s) found. 'prepperbox log' shows what the last update did."; return 1; fi
  echo "All good."
}

hotspot_exists()   { grep -qx prepper-ap <<< "$(nmcli -t -f NAME con show)"; }
# "-e no": without it nmcli escapes ':' and '\' in what it prints, which is not the real value.
hotspot_password() { nmcli -s -e no -g 802-11-wireless-security.psk con show prepper-ap 2>/dev/null || true; }   # root only
hotspot_name()     { nmcli -e no -g 802-11-wireless.ssid con show prepper-ap 2>/dev/null || true; }
cmd_wifi() {      # show how to join the hotspot, as it is actually configured
  need_root
  hotspot_exists || die "The hotspot has not been set up yet."
  local pass; pass="$(hotspot_password)"
  echo "Wi-Fi name:     $(hotspot_name)"
  echo "Wi-Fi password: ${pass:-(not stored in the hotspot profile; set a new one with WIFI_PASS)}"
  echo "Then open:      http://$ALIAS  (or http://$AP_IP)"
}

case "${1:-install}" in
  install)     ;;                                  # fall through to the installer below
  update)      cmd_update; exit ;;
  pause)       cmd_pause;  exit ;;
  resume)      cmd_resume; exit ;;
  status)      cmd_status; exit ;;
  doctor)      cmd_doctor; exit ;;
  version|--version|-V) echo "$VERSION"; exit ;;
  wifi)        cmd_wifi;   exit ;;
  log)         cat "$HISTORY" 2>/dev/null || echo "No updates recorded yet."; exit ;;
  _run-update) run_update; exit ;;
  *)           die "Unknown command '$1'. Use: update | status | pause | resume | log | doctor | wifi | version" ;;
esac

# ---------------------------------------------------------------- preflight
need_root
INSTALL_LOG=/var/log/prepperbox-install.log
note "---- install started ----"
trap on_exit EXIT
trap 'report_error "$LINENO" "$BASH_COMMAND"' ERR
acquire_lock install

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
if [[ ! -d /sys/class/net/wlan0 ]]; then
  [[ -n "${FORCE:-}" ]] || die "No wlan0 Wi-Fi interface found, so the hotspot cannot be created. Check the adapter with 'ip link'. Set FORCE=1 to continue anyway."
  warn "No wlan0 interface found; continuing because FORCE is set."
fi

# Check the project is complete before doing anything slow or irreversible.
[[ -f "$SRC_DIR/admin/admin.py" && -f "$SRC_DIR/admin/index.html" && -f "$SRC_DIR/admin/hash_password.py" ]] \
  || die "admin/ folder not found next to this script. Download the whole project, not just this file."
[[ -s "$SRC_DIR/VERSION" ]] || die "VERSION file not found next to this script. Download the whole release, not just this file."
if [[ -n "$WIFI_PASS" ]]; then
  (( ${#WIFI_PASS} >= 8 && ${#WIFI_PASS} <= 63 )) || die "WIFI_PASS must be 8 to 63 characters."
fi
[[ -z "${ADMIN_PASS:-}" ]] || (( ${#ADMIN_PASS} >= 8 )) || die "ADMIN_PASS must be at least 8 characters."
# The path goes into systemd unit files and command lines, and its owner and mode
# are changed: keep it plain, and never a system folder.
[[ "$ZIM_DIR" =~ ^/[A-Za-z0-9._/-]+$ && "$ZIM_DIR" != */ && "$ZIM_DIR" != *//* && "/$ZIM_DIR/" != */../* && "/$ZIM_DIR/" != */./* ]] \
  || die "ZIM_DIR must be a plain absolute path (letters, digits, '.', '_', '-', '/'; no spaces, no '..', no trailing '/'). Mount the drive somewhere like /srv/zim."
case "$ZIM_DIR" in
  /usr|/usr/*|/etc|/etc/*|/bin|/bin/*|/sbin|/sbin/*|/lib|/lib/*|/lib64|/lib64/*|/boot|/boot/*|/dev|/dev/*|/proc|/proc/*|/sys|/sys/*|/run|/run/*|/var|/home|/root|/tmp|/var/tmp)
    die "ZIM_DIR cannot be the system folder $ZIM_DIR. Use a folder of its own, such as /srv/zim." ;;
esac
if [[ -L "$ZIM_DIR" ]]; then die "ZIM_DIR must be a real folder, not a symbolic link."; fi

if [[ -n "${SSH_CLIENT:-}" && -z "${FORCE:-}" ]]; then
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
  for tool in kiwix-serve kiwix-manage nmcli python3 sudo curl wget visudo; do   # every one must be present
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
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq kiwix-tools curl wget network-manager python3 sudo >> "$INSTALL_LOG" 2>&1
fi

id kiwix &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin kiwix

# ---------------------------------------------------------------- command
# Install this script (and, further down, admin/) under $LIB_DIR, link it as
# `prepperbox`, and remember the settings, so later updates need no arguments.
mkdir -p "$LIB_DIR"
[[ "$SELF_FILE" == "$LIB_DIR/build-prepper-box.sh" ]] || install -m 755 "$SELF_FILE" "$LIB_DIR/build-prepper-box.sh"
ln -sfn "$LIB_DIR/build-prepper-box.sh" "$SELF"
# The installed copy keeps its version, so "prepperbox version" and the update page can report it.
if [[ -f "$SRC_DIR/VERSION" && "$SRC_DIR" != "$LIB_DIR" ]]; then install -m 644 "$SRC_DIR/VERSION" "$LIB_DIR/VERSION"; fi
printf '%s\n' "SSID=$SSID" "ZIM_DIR=$ZIM_DIR" "ALIAS=$ALIAS" "WIFI_COUNTRY=$WIFI_COUNTRY" "ADMIN_PORT=$ADMIN_PORT" "KIWIX_BASE=$KIWIX_BASE" > "$CONF"
mkdir -p "$STATE_DIR"; touch "$HISTORY"; chmod 644 "$HISTORY"

if [[ -z "${SKIP_DOWNLOAD:-}" ]]; then
  update_content          # first download runs in the foreground so you can watch it
else
  rebuild_library
fi

# ---------------------------------------------------------------- server
log "Installing kiwix-serve service on port 80"
cat > /etc/systemd/system/kiwix.service <<EOF
[Unit]
Description=Kiwix offline content server
After=network.target local-fs.target
RequiresMountsFor=$ZIM_DIR

[Service]
User=kiwix
AmbientCapabilities=CAP_NET_BIND_SERVICE
ExecStart=/usr/bin/kiwix-serve --port 80 --library --monitorLibrary $ZIM_DIR/library.xml
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now kiwix.service
systemctl restart kiwix.service

# ---------------------------------------------------------------- admin
# A small web page for updates: http://box.lan:8080 shows what is updating and
# when, with Update / Pause / Resume buttons. Viewing is open to anyone on the
# hotspot; the buttons ask for the admin password.
log "Installing update page on port $ADMIN_PORT"
if [[ -n "${ADMIN_PASS:-}" || ! -s /etc/prepperbox.admin ]]; then
  if [[ -z "${ADMIN_PASS:-}" ]]; then
    ADMIN_PASS="$(head -c 32 /dev/urandom | base32 | tr -d '=' | tr '[:upper:]' '[:lower:]' | cut -c1-16 | sed 's/..../&-/g; s/-$//')"; ADMIN_PASS_GENERATED=1
  fi
  # Stored as a slow, salted hash (PBKDF2). The password is handed over in the
  # environment, not on the command line, so it never shows in the process list.
  # The new file is private from the moment it exists. "-I": python loads nothing from the current folder.
  ( umask 077; ADMIN_PASS="$ADMIN_PASS" python3 -I "$SRC_DIR/admin/hash_password.py" > /etc/prepperbox.admin.new )
  chown root:kiwix /etc/prepperbox.admin.new; chmod 640 /etc/prepperbox.admin.new
  mv -f /etc/prepperbox.admin.new /etc/prepperbox.admin
fi
chown root:kiwix /etc/prepperbox.admin; chmod 640 /etc/prepperbox.admin   # only a salted hash is stored
if [[ "$(head -c 14 /etc/prepperbox.admin)" != 'pbkdf2_sha256$' ]]; then
  warn "The admin password is still stored in the older, weaker format. Run this again with ADMIN_PASS='a new password' to replace it."
fi

# The page runs as the unprivileged kiwix user and may run exactly these three commands as root.
printf 'kiwix ALL=(root) NOPASSWD: %s update, %s pause, %s resume\n' "$SELF" "$SELF" "$SELF" > /etc/sudoers.d/prepperbox
chmod 440 /etc/sudoers.d/prepperbox
visudo -cf /etc/sudoers.d/prepperbox >/dev/null || { rm -f /etc/sudoers.d/prepperbox; die "sudoers rule failed validation."; }

# The page is a few plain files in admin/ next to this script (a Python standard-library
# server, one HTML file and a small password helper). They are copied into place here; nothing is generated.
mkdir -p "$LIB_DIR/admin"
rm -f "$LIB_DIR/admin.py"   # left behind by versions that generated the page from this script
if [[ "$SRC_DIR" != "$LIB_DIR" ]]; then
  install -m 644 "$SRC_DIR/admin/admin.py" "$SRC_DIR/admin/index.html" "$SRC_DIR/admin/hash_password.py" "$LIB_DIR/admin/"
fi

cat > /etc/systemd/system/prepperbox-admin.service <<EOF
[Unit]
Description=Prepper box update page
After=network.target

[Service]
User=kiwix
Environment=ZIM_DIR=$ZIM_DIR
Environment=ADMIN_PORT=$ADMIN_PORT
ExecStart=/usr/bin/python3 $LIB_DIR/admin/admin.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now prepperbox-admin.service
systemctl restart prepperbox-admin.service

# ---------------------------------------------------------------- hotspot
log "Configuring hotspot '$SSID'"
if command -v raspi-config &>/dev/null; then raspi-config nonint do_wifi_country "$WIFI_COUNTRY" || true; fi
rfkill unblock wifi || true

# friendly name: http://box.lan (NM's shared mode runs dnsmasq and reads this dir)
mkdir -p /etc/NetworkManager/dnsmasq-shared.d
echo "address=/$ALIAS/$AP_IP" > /etc/NetworkManager/dnsmasq-shared.d/prepper.conf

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
  nmcli con modify prepper-ap 802-11-wireless.ssid "$SSID" "${hotspot_settings[@]}" >/dev/null
else
  if [[ -z "$WIFI_PASS" ]]; then   # first install, none given: make one up (never a published default)
    WIFI_PASS="$(head -c 32 /dev/urandom | base32 | tr -d '=' | tr '[:upper:]' '[:lower:]' | cut -c1-12 | sed 's/..../&-/g; s/-$//')"
    WIFI_PASS_GENERATED=1
  fi
  nmcli con add type wifi ifname wlan0 con-name prepper-ap ssid "$SSID" \
    "${hotspot_settings[@]}" wifi-sec.psk "$WIFI_PASS" >/dev/null
  if [[ -n "${WIFI_PASS_GENERATED:-}" ]]; then
    echo "   Wi-Fi password (generated; 'sudo prepperbox wifi' shows it again): $WIFI_PASS"
  fi
fi
nmcli con up prepper-ap >/dev/null

INSTALLING=""
log "Done."
cmd_doctor || warn "Some checks failed. See above; 'sudo prepperbox doctor' repeats them."
echo "   Join Wi-Fi '$SSID', then open http://$ALIAS  (or http://$AP_IP)"
echo "   Update, pause, resume and see progress: http://$ALIAS:$ADMIN_PORT  (or: sudo prepperbox update)"
if [[ -n "${WIFI_PASS_GENERATED:-}" ]]; then echo "   Wi-Fi password (generated): $WIFI_PASS"; fi
if [[ -n "${ADMIN_PASS_GENERATED:-}" ]]; then echo "   Admin password for the update page (shown once, write it down): $ADMIN_PASS"; fi
