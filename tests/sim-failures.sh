#!/usr/bin/env bash
# Failure tests, run against the simulator. Start it first:
#   SIM_ZIMS="wikipedia/wikipedia_en_ray-charles_maxi wikipedia/wikipedia_en_knots_maxi" docker compose -f docker-compose.sim.yml up -d --build
# (two small titles, so the library is never empty while one is broken)
# then:  tests/sim-failures.sh            every section, one after another
#        tests/sim-failures.sh 9 13b      only these sections (each leaves the box as it found it)
# tests/sim-suite.sh runs all of them on four simulators side by side, which is quicker.
# Each test breaks something on purpose and checks the box reports it and recovers.
set -euo pipefail
cd "$(dirname "$0")/.."
export COMPOSE_FILE=docker-compose.sim.yml     # every "docker compose" below means the simulator

box()  { docker compose exec -T box "$@"; }
sh_()  { docker compose exec -T box bash -c "$1"; }
pass() { printf '  \033[1;32mPASS\033[0m  %s\n' "$1"; }
fail() { printf '  \033[1;31mFAIL\033[0m  %s\n' "$1"; FAILED=$((FAILED + 1)); }
expect() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }   # $1 = name, $2 = condition
state() { sh_ 'cat /var/lib/faredge/state'; }
# Output of a command that is allowed to fail; never pipe these (this script uses pipefail).
doctor() { box faredge doctor 2>&1 || true; }
status() { box faredge status 2>&1 || true; }
HIST=/var/log/faredge-updates.log
count() { sh_ "grep -c -- '$1' $HIST || true"; }                 # how many history lines match
# Wait until the history has gained a line matching $1 (count above $2), up to $3 seconds.
wait_history() { for _ in $(seq 1 "$3"); do (( $(count "$1") > $2 )) && return 0; sleep 1; done; return 1; }
# Wait for a run to be completely over: its "update finished" line AND its lock released.
wait_done() { wait_history 'update finished' "$1" "$2" || true; for _ in $(seq 1 20); do sh_ '! faredge status | grep -q "^State: *running" && flock -sn /run/faredge.flock true' && return 0; sleep 0.5; done; return 1; }
catalog_has() { sh_ "curl -fsS http://127.0.0.1:8081/catalog/v2/entries | grep -q '$1'"; }
wait_catalog() { for _ in $(seq 1 "$3"); do if catalog_has "$1"; then [[ $2 == yes ]] && return 0; else [[ $2 == no ]] && return 0; fi; sleep 1; done; return 1; }
START_OF='cut -d")" -f2- /proc/$P/stat | awk "{print \$20}"'     # start time of process $P, as the lock records it
FAILED=0
ONLY=" $* "                            # the sections asked for; none means all
for s in "$@"; do grep -qxF "if want $s; then" tests/sim-failures.sh || { echo "There is no section $s."; exit 2; }; done
want() { [[ "$ONLY" == "  " || "$ONLY" == *" $1 "* ]]; }
CONF_FILE=/etc/faredge.conf            # the saved settings; CONTENT_LIST is the list of titles
ZIM="$(sh_ 'ls /srv/zim/*ray-charles*.zim 2>/dev/null | head -n1')"
[[ -n "$ZIM" && "$(sh_ 'ls /srv/zim/*.zim | wc -l')" -ge 2 ]] || { echo "Start the simulator with the two titles named at the top of this file."; exit 1; }
NAME="$(basename "$ZIM")"

# The container's own environment carries the settings it was started with. A person
# typing commands on a real box has none of them set, so these checks drop them and
# let the saved settings decide.
plain() { docker compose exec -T box env -u HOTSPOT -u CONTENT -u CONTENT_LIST -u TLS -u FORCE "$@"; }
listed() { plain faredge content list 2>&1 || true; }
as_console() { sh_ "setpriv --reuid kiwix --regid kiwix --init-groups sudo -n /usr/local/sbin/faredge $1 2>&1" || true; }
CA=/var/lib/faredge/public/ca.crt
BOX_IP="$(sh_ "hostname -i | awk '{print \$1}'")"
AREA=simtest; AREA_BOX=-105.30,39.98,-105.24,40.03          # a few streets in Boulder, Colorado: a small download
code() { local path="$1"; shift; sh_ "curl -s -o /dev/null -w '%{http_code}' $* http://127.0.0.1$path" 2>/dev/null || true; }
code_of() { sh_ "curl -s -o /dev/null -m 20 -w '%{http_code} %{redirect_url}' $1"; }

if want 1; then
echo "1. A corrupted download is detected, deleted, and fetched again"
n="$(count 'update finished')"; v="$(count "verified $NAME")"; m="$(count "checksum mismatch: deleted $NAME")"
sh_ "printf 'XXXX' | dd of='$ZIM' bs=1 seek=4096 conv=notrunc status=none && touch '$ZIM.part'"
box faredge update >/dev/null; wait_done "$n" 120 || true
expect "mismatch recorded for that file"   "(( \$(count 'checksum mismatch: deleted $NAME') == m + 1 ))"
expect "corrupt file was removed"          "sh_ '! test -e \"$ZIM\"'"
expect "update ended cleanly (idle)"       "[[ \$(state) == idle ]]"
expect "status reports the problem"        "[[ \"\$(status)\" == *'Problems:'* ]]"
expect "the server stops listing the deleted title, without a restart" "wait_catalog 'Ray Charles' no 30"
expect "doctor flags the incomplete update" "grep -q 'FAIL.*Last update' <<< \"\$(doctor)\""
n="$(count 'update finished')"
box faredge update >/dev/null; wait_done "$n" 180 || true
expect "file downloaded again"             "sh_ 'test -s \"$ZIM\" && ! test -e \"$ZIM.part\"'"
expect "the new copy was verified"         "(( \$(count 'verified $NAME') == v + 1 ))"
expect "the server lists it again, without a restart" "wait_catalog 'Ray Charles' yes 30"
expect "doctor is happy again"             "box faredge doctor >/dev/null 2>&1"
fi

if want 2; then
echo "2. Only one install or update can run at a time"
sh_ "sed -i 's#^CONTENT_LIST=#CONTENT_LIST=wikivoyage/wikivoyage_en_all_nopic #' $CONF_FILE"   # a large title, so the update takes a while
n="$(count 'downloading wikivoyage')"
box faredge update >/dev/null; wait_history 'downloading wikivoyage' "$n" 30 || true
out="$(box setpriv --reuid kiwix --regid kiwix --clear-groups faredge status 2>&1 || true)"
expect "status seen without root says running"    "grep -q '^State: *running' <<< \"\$out\""
expect "doctor without root accepts a live update" "box setpriv --reuid kiwix --regid kiwix --clear-groups faredge doctor >/dev/null 2>&1"
out="$(sh_ 'SKIP_DOWNLOAD=1 faredge install 2>&1' || true)"
expect "install refuses while an update runs"     "[[ \"\$out\" == *'already running'* ]]"
expect "...without the misleading 'did not finish'" "[[ \"\$out\" != *'did not finish'* ]]"
out="$(box faredge update 2>&1 || true)"
expect "second update refuses"                    "[[ \"\$out\" == *'already running'* ]]"
box faredge pause >/dev/null
expect "pause releases the lock"                  "sh_ 'flock -sn /run/faredge.flock true'"
expect "state is paused"                          "[[ \$(state) == paused ]]"
expect "partial file and its marker are kept"     "sh_ 'ls /srv/zim/wikivoyage_en_all_nopic_*.zim.part >/dev/null'"
expect "no leftover 'verifying' step"             "sh_ '! test -e /var/lib/faredge/phase'"
expect "pause was not recorded as a failed download" "(( \$(count 'download interrupted: wikivoyage') == 0 ))"
n="$(count 'resumed wikivoyage')"
box faredge resume >/dev/null; wait_history 'resumed wikivoyage' "$n" 30 || true
expect "resume continues the same file"           "(( \$(count 'resumed wikivoyage') == n + 1 ))"
# The machine shuts down: the update is told to stop, but nobody asked for a pause.
pid="$(sh_ 'cut -d" " -f1 /run/faredge.flock.info')"; e="$(count 'stopped with an error')"
sh_ "kill -TERM -- -$pid" || true
for _ in $(seq 1 40); do sh_ 'flock -sn /run/faredge.flock true' && break; sleep 0.25; done
expect "a shutdown is not recorded as a pause"    "[[ \$(state) == running ]] && grep -q '^State: *interrupted' <<< \"\$(status)\""
expect "...nor as a failure"                      "(( \$(count 'stopped with an error') == e ))"
expect "the collection's line is left as it was"  "sh_ \"grep -q '^wikivoyage/wikivoyage_en_all_nopic.downloading' /var/lib/faredge/queue\""
n="$(count 'resumed wikivoyage')"
sh_ 'setsid faredge _boot >/dev/null 2>&1 < /dev/null &'
wait_history 'resumed wikivoyage' "$n" 30 || true
expect "it carries on at the next start"          "(( \$(count 'resumed wikivoyage') == n + 1 ))"
box faredge pause >/dev/null
expect "a pause after that is still a pause"      "[[ \$(state) == paused ]]"
sh_ "rm -f /srv/zim/wikivoyage_en_all_nopic_*; sed -i 's#wikivoyage/wikivoyage_en_all_nopic ##' $CONF_FILE; echo idle > /var/lib/faredge/state; rm -f /var/lib/faredge/{current,total,phase}"
fi

if want 3; then
echo "3. Locks: held by a live run, left behind by a dead one, or naming an unrelated process"
LOCK=/run/faredge.flock
# Another run holds the lock (a stand-in process holding the same kernel lock).
# setsid gives the stand-in its own process group, so it can be found and killed as a unit
# (looking for "the newest sleep" could pick the simulator's own keep-alive sleep instead).
sh_ "setsid flock -x $LOCK sleep 60 & echo \$! > /tmp/holder.pid; sleep 0.5; echo \"\$(cat /tmp/holder.pid) install\" > $LOCK.info"
out="$(box faredge update 2>&1 || true)"
expect "update refuses while another run holds the lock" "[[ \"\$out\" == *'already running'* && \"\$out\" != *'Update started'* ]]"
expect "the other run is left alone"                     "sh_ 'kill -0 \"\$(cat /tmp/holder.pid)\"'"
# The holder dies without cleaning up (a crash): its note stays, but the kernel has dropped the lock.
sh_ 'kill -9 -- "-$(cat /tmp/holder.pid)"; sleep 0.3; echo failed > /var/lib/faredge/state'
expect "the kernel released the dead holder's lock"      "sh_ 'flock -sn /run/faredge.flock true'"
expect "a dead run's leftover note does not look like a running one" "[[ \"\$(status)\" != *'State:          running'* ]]"
out="$(sh_ 'faredge _run-update 2>&1' || true)"
expect "the next run starts with no manual cleanup"     "[[ \$(state) == idle && \"\$out\" != *'already running'* ]]"
# A leftover note names a PID that now belongs to an unrelated live process. Nothing holds the lock.
sh_ "sleep 60 & echo \$! > /tmp/other.pid; echo \"\$(cat /tmp/other.pid) update\" > $LOCK.info"
out="$(box faredge pause 2>&1 || true)"
expect "pause finds nothing to pause"                    "[[ \"\$out\" == *'No update is running'* ]]"
expect "the unrelated process was not signalled"         "sh_ 'kill -0 \"\$(cat /tmp/other.pid)\"'"
out="$(box faredge update 2>&1 || true)"
expect "update is not blocked by the leftover note"      "[[ \"\$out\" != *'already running'* ]]"
wait_done 0 60 || true
sh_ 'kill "$(cat /tmp/other.pid)" 2>/dev/null || true'
# Two updates started at the same instant: exactly one may run.
sh_ "sed -i 's#^CONTENT_LIST=#CONTENT_LIST=wikivoyage/wikivoyage_en_all_nopic #' $CONF_FILE"   # a large title, so the update takes a while
out="$(sh_ '(faredge update 2>&1 &) ; (faredge update 2>&1 &) ; sleep 6' || true)"
expect "of two simultaneous updates, one starts and one refuses" "[[ \$(grep -c 'Update start' <<< \"\$out\") == 1 && \$(grep -c 'already running' <<< \"\$out\") == 1 ]]"
box faredge pause >/dev/null 2>&1 || true
sh_ "rm -f /srv/zim/wikivoyage_en_all_nopic_*; sed -i 's#wikivoyage/wikivoyage_en_all_nopic ##' $CONF_FILE; echo idle > /var/lib/faredge/state; rm -f /var/lib/faredge/{current,total,phase}"
fi

if want 4; then
echo "4. An unreachable download server is reported quickly, and resume recovers"
start=$SECONDS
sh_ 'KIWIX_BASE=https://127.0.0.1:9/zim faredge _run-update >/dev/null 2>&1' && rc=0 || rc=$?
expect "update exits with an error"        "(( rc != 0 ))"
expect "...within a minute, not once per title" "(( SECONDS - start < 60 ))"
expect "state is failed"                   "[[ \$(state) == failed ]]"
expect "library still served"              "sh_ 'curl -fsS -o /dev/null http://127.0.0.1:8081/'"
expect "other collection untouched"        "sh_ 'ls /srv/zim/*knots*.zim >/dev/null'"
expect "doctor names the failed update"    "grep -q 'FAIL.*Last update' <<< \"\$(doctor)\""
n="$(count 'update finished')"
box faredge resume >/dev/null; wait_done "$n" 120 || true
expect "resume recovers (idle)"            "[[ \$(state) == idle ]]"
fi

if want 5; then
echo "5. A failure deep inside a step is reported with its line and command"
sh_ 'mv /usr/bin/kiwix-manage /usr/bin/kiwix-manage.off; : > /var/lib/faredge/run.log'
sh_ 'faredge _run-update >> /var/lib/faredge/run.log 2>&1' && rc=0 || rc=$?
sh_ 'mv /usr/bin/kiwix-manage.off /usr/bin/kiwix-manage'
expect "update fails"                      "(( rc != 0 ))"
expect "the log names the line and command" "sh_ 'grep -q \"Stopped at line [0-9]* while running: kiwix-manage\" /var/lib/faredge/run.log'"
expect "state is failed"                   "[[ \$(state) == failed ]]"
expect "the live catalogue was not damaged" "sh_ 'test -s /srv/zim/library.xml && curl -fsS -o /dev/null http://127.0.0.1:8081/'"
n="$(count 'update finished')"
box faredge resume >/dev/null; wait_done "$n" 120 || true
expect "resume recovers (idle)"            "[[ \$(state) == idle ]]"
fi

if want 6; then
echo "6. The health check notices a stopped service"
expect "doctor passes when healthy"        "box faredge doctor >/dev/null 2>&1"
expect "it looks at the machine too"        "grep -q 'Content drive: .* free of' <<< \"\$(doctor)\" && sh_ 'curl -fsS http://127.0.0.1:8082/api/health | grep -q Memory'"
expect "a container leaves the clock alone"  "[[ \$(box faredge clock) == *'the machine this runs on keeps the time'* ]] && sh_ '! test -e /run/faredge.clock'"
out="$(sh_ 'setpriv --reuid kiwix --regid kiwix --init-groups sudo -n /usr/local/sbin/faredge clock set 1798000000 2>&1' || true)"
expect "and a visitor cannot set it"         "[[ \"\$out\" == *'already knows the time'* ]]"
# A certificate made while the clock was a year ahead: the proxy keeps it for ever, so the box must notice.
sh_ 'cd /var/lib/caddy/.local/share/caddy/pki/authorities/local && openssl req -new -key intermediate.key -subj /CN=ahead 2>/dev/null | openssl x509 -req -CA root.crt -CAkey root.key -not_before "$(date -u -d "+365 days" +%Y%m%d%H%M%SZ)" -not_after "$(date -u -d "+372 days" +%Y%m%d%H%M%SZ)" -out intermediate.crt 2>/dev/null; chown caddy:caddy intermediate.crt'
expect "(a certificate from the future is in place)" "sh_ 'openssl x509 -noout -subject -in /var/lib/caddy/.local/share/caddy/pki/authorities/local/intermediate.crt | grep -q ahead'"
root_before="$(sh_ 'sha256sum < /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt')"
box faredge _clock-boot >/dev/null 2>&1 || true; box systemctl restart faredge-proxy.service; sleep 5
expect "certificates from the future are replaced" "sh_ 'curl -fsS -o /dev/null --cacert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt https://localhost/ && ! openssl x509 -noout -subject -in /var/lib/caddy/.local/share/caddy/pki/authorities/local/intermediate.crt | grep -q ahead'"
expect "and the authority stays the same"    "[[ \"\$(sh_ 'sha256sum < /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt')\" == \"\$root_before\" ]]"
sh_ 'echo unconfirmed > /run/faredge.clock'
expect "doctor says when it is not confirmed" "grep -q 'WARN.*clock is not confirmed' <<< \"\$(doctor)\" && sh_ 'curl -fsS http://127.0.0.1/app/api/status | grep -q \"clock_sure.: false\"'"
sh_ 'rm -f /run/faredge.clock'
box systemctl stop faredge-library.service
expect "doctor names the stopped service"  "grep -q 'FAIL.*Kiwix service' <<< \"\$(doctor)\""
box systemctl start faredge-library.service
expect "doctor passes after restart"       "box faredge doctor >/dev/null 2>&1"
expect "doctor works without root"         "box setpriv --reuid kiwix --regid kiwix --clear-groups faredge doctor >/dev/null 2>&1"
fi

if want 7; then
echo "7. The Wi-Fi password is never reset or defaulted by accident"
psk() { sh_ 'nmcli -s -e no -g 802-11-wireless-security.psk con show faredge-ap'; }   # the real stored value
before="$(psk)"
sh_ 'WIFI_PASS= SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1' || true
expect "a re-run without WIFI_PASS keeps the password"   "[[ -n \"\$before\" && \"\$(psk)\" == \"\$before\" ]]"
out="$(sh_ 'WIFI_PASS= SSID=RenamedBox SKIP_DOWNLOAD=1 faredge install 2>&1' || true)"
expect "...also when another setting changes"            "[[ \"\$(psk)\" == \"\$before\" && \"\$out\" == *'Keeping the existing Wi-Fi password'* ]]"
expect "the new name was applied"                        "[[ \"\$(sh_ 'nmcli -e no -g 802-11-wireless.ssid con show faredge-ap')\" == RenamedBox ]]"
# nmcli prints ':' and '\\' escaped by default; a password with them must survive re-runs unchanged.
odd='p:a\\ss w:ord\\1'
deletes="$(sh_ 'grep -c "con delete faredge-ap" /var/log/sim/nmcli.log || true')"
docker compose exec -T -e WIFI_PASS="$odd" -e SKIP_DOWNLOAD=1 box faredge install >/dev/null 2>&1 <<< "" || true
sh_ 'export SKIP_DOWNLOAD=1; WIFI_PASS= faredge install >/dev/null 2>&1; WIFI_PASS= SSID=Again faredge install >/dev/null 2>&1' || true
expect "a password with ':' and '\\' survives two re-runs byte for byte" "[[ \"\$(psk)\" == \"\$odd\" ]]"
expect "...and the stand-in really does escape by default, like nmcli" "[[ \"\$(sh_ 'nmcli -s -g 802-11-wireless-security.psk con show faredge-ap')\" != \"\$odd\" ]]"
expect "'faredge wifi' shows it exactly, with the live name"         "[[ \"\$(box faredge wifi)\" == *'Again'*\"\$odd\"* ]]"
expect "the profile was changed in place, never deleted"                "[[ \"\$(sh_ 'grep -c \"con delete faredge-ap\" /var/log/sim/nmcli.log || true')\" == \"\$deletes\" ]]"
# A profile whose password cannot be read back (held elsewhere) must be kept, not replaced by a generated one.
sh_ "sed -i '/^802-11-wireless-security.psk\t/d' /var/lib/sim/nm/faredge-ap"
out="$(sh_ 'WIFI_PASS= SKIP_DOWNLOAD=1 faredge install 2>&1' || true)"
expect "an unreadable password is left alone, not regenerated"          "[[ \"\$out\" != *'generated'* && -z \"\$(psk)\" ]]"
sh_ 'WIFI_PASS=a-brand-new-passphrase SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1' || true
expect "an explicit WIFI_PASS replaces it"               "[[ \"\$(psk)\" == a-brand-new-passphrase ]]"
sh_ 'nmcli con delete faredge-ap'
out="$(sh_ 'WIFI_PASS= SSID=FarEdge SKIP_DOWNLOAD=1 faredge install 2>&1' || true)"
gen="$(psk)"
expect "a first install with no password generates one"  "[[ \${#gen} -ge 12 && \"\$gen\" != changeme123 && \"\$gen\" != a-brand-new-passphrase ]]"
expect "...and shows it once"                            "[[ \"\$out\" == *\"Wi-Fi password (generated\"*\"\$gen\"* ]]"
sh_ 'nmcli con delete faredge-ap'; sh_ 'WIFI_PASS= SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1' || true
expect "two generated passwords differ"                  "[[ \"\$(psk)\" != \"\$gen\" ]]"
expect "'faredge wifi' shows name and password"       "[[ \"\$(box faredge wifi)\" == *FarEdge*\"\$(psk)\"* ]]"
out="$(box setpriv --reuid kiwix --regid kiwix --clear-groups faredge wifi 2>&1 || true)"
expect "...but only to root"                             "[[ \"\$out\" == *'Run with sudo'* ]]"
out="$(sh_ "WIFI_PASS=$(printf 'x%.0s' {1..64}) faredge install 2>&1" || true)"
expect "an over-long password is rejected"               "[[ \"\$out\" == *'8 to 63 characters'* ]]"
sh_ 'WIFI_PASS=simulated-password SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1' || true

expect "the installed command reports its version"        "[[ \"\$(box faredge version)\" == \"\$(cat VERSION)\" ]]"
expect "status and the update page report it too"         "sh_ 'faredge status | grep -q \"^Version: *[0-9]\"' && sh_ 'curl -fsS http://127.0.0.1:8082/api/status | grep -q \"\\\"version\\\": \\\"[0-9]\"'"
fi

if want 8; then
echo "8. The web-facing user cannot tamper with what root-run updates write"
expect "the library belongs to root"                     "[[ \"\$(sh_ 'stat -c %U /srv/zim /srv/zim/library.xml | sort -u')\" == root ]]"
expect "the server's user can read it"                   "box setpriv --reuid kiwix --regid kiwix --clear-groups head -c 4 $ZIM >/dev/null 2>&1"
expect "...but cannot write to it"                       "! box setpriv --reuid kiwix --regid kiwix --clear-groups touch /srv/zim/planted 2>/dev/null"
expect "the library is still served"                     "sh_ 'curl -fsS -o /dev/null http://127.0.0.1:8081/'"
# A box installed by an older version has a library owned by the web-facing user,
# who could have planted a link where a download will go. The update must take the
# folder back and drop the link BEFORE it writes anything.
KNOTS="$(sh_ 'ls /srv/zim/*knots*.zim | head -n1')"
sh_ "rm -f '$KNOTS' /tmp/victim; chown -R kiwix:kiwix /srv/zim"
box setpriv --reuid kiwix --regid kiwix --clear-groups ln -s /tmp/victim "$KNOTS"
box setpriv --reuid kiwix --regid kiwix --clear-groups ln -s /etc/hostname /srv/zim/stray.zim
n="$(count 'update finished')"; r="$(count 'removed symbolic link')"
box faredge update >/dev/null; wait_done "$n" 180 || true
expect "planted links are removed and recorded"          "(( \$(count 'removed symbolic link') == r + 2 ))"
expect "nothing was created through the link"            "sh_ '! test -e /tmp/victim'"
expect "the title was downloaded as an ordinary file"    "sh_ 'test -f \"$KNOTS\" && ! test -L \"$KNOTS\"'"
expect "the folder and its files are root's again"       "[[ \"\$(sh_ 'stat -c %U /srv/zim /srv/zim/*.zim /srv/zim/library.xml | sort -u')\" == root ]]"
expect "the server's user cannot write there again"      "! box setpriv --reuid kiwix --regid kiwix --clear-groups touch /srv/zim/planted 2>/dev/null"
# Something that is not a file where a download belongs (here a pipe, which would hang the download).
sh_ "rm -f '$KNOTS'; mkfifo '$KNOTS'"
n="$(count 'update finished')"; r="$(count 'refused .*not an ordinary file')"
box faredge update >/dev/null; wait_done "$n" 120 || true
expect "a pipe in the way is refused, not written to"    "(( \$(count 'refused .*not an ordinary file') == r + 1 ))"
expect "...and the update still finishes"                 "[[ \$(state) == idle ]]"
sh_ "rm -f '$KNOTS'"; n="$(count 'update finished')"
box faredge update >/dev/null; wait_done "$n" 180 || true
expect "with it gone, the title downloads again"         "sh_ 'test -f \"$KNOTS\"'"
# The web app: no password anywhere, but a limit on how often anyone may act.
expect "no admin password is stored"                     "sh_ '! test -e /etc/faredge.admin'"
api() { sh_ "curl -s -o /dev/null -w '%{http_code}' -X POST -H 'X-Requested-With: faredge' http://127.0.0.1:8082/api/pause"; }
box systemctl restart faredge-console.service; sh_ 'for i in $(seq 1 40); do curl -fsS -o /dev/null http://127.0.0.1:8082/api/status && break; sleep 0.25; done'
out="$(sh_ "curl -s -X POST -H 'X-Requested-With: faredge' http://127.0.0.1:8082/api/pause")"
expect "an action reaches the command with no password"  "[[ \"\$out\" == *'No update is running'* ]]"
expect "...but not without the page's header"            "[[ \$(sh_ \"curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8082/api/pause\") == 403 ]]"
for _ in $(seq 1 30); do api >/dev/null; done
expect "many actions in a minute are refused"            "[[ \$(api) == 429 ]]"
expect "status stays readable meanwhile"                 "sh_ 'curl -fsS -o /dev/null http://127.0.0.1:8082/api/status'"
expect "the home page is the front page"                 "[[ \$(sh_ 'curl -fsS http://127.0.0.1/') == *'Knowledge, when you need it'* ]]"
expect "Kiwix's own list is still there"                 "sh_ 'curl -fsS -o /dev/null http://127.0.0.1/library'"
box systemctl restart faredge-console.service; sh_ 'for i in $(seq 1 40); do curl -fsS -o /dev/null http://127.0.0.1:8082/api/status && break; sleep 0.25; done'
out="$(box env "ZIM_DIR=/srv/my zim" faredge install 2>&1 || true)"
expect "a content path with spaces is rejected up front" "[[ \"\$out\" == *'ZIM_DIR must be a plain absolute path'* ]]"
for bad in /usr //srv/zim /srv/../etc /srv/zim/ /tmp; do
  out="$(box env "ZIM_DIR=$bad" faredge install 2>&1 || true)"
  expect "content path $bad is rejected up front"        "[[ \"\$out\" == *'ZIM_DIR '* ]]"
done
expect "rejected paths changed nothing"                  "[[ \"\$(sh_ 'stat -c %a /usr /tmp | xargs')\" == '755 1777' ]]"
fi

if want 9; then
echo "9. The front door: HTTPS with the box's own CA, and nothing else exposed"
HTTPS_PORT="$(sh_ 'grep ^PUBLIC_HTTPS_PORT= /etc/faredge.conf | cut -d= -f2')"   # the HTTPS port as clients see it
expect "the library is served over plain HTTP"           "[[ \"\$(code_of http://127.0.0.1/)\" == 200* ]]"
expect "a PDF in a collection can open in a new tab"     "sh_ 'z=\$(basename \$(ls /srv/zim/*.zim | head -n1) .zim); curl -fsSL -D - -o /dev/null http://127.0.0.1/content/\$z | grep -qi \"^content-security-policy:.*allow-popups allow-popups-to-escape-sandbox \"'"
expect "the CA certificate is published over HTTP"       "sh_ 'curl -fsS http://127.0.0.1/ca.crt | openssl x509 -noout -subject >/dev/null'"
expect "HTTPS verifies against that certificate"         "sh_ 'curl -fsS --cacert $CA -o /dev/null https://localhost/ && curl -fsS --cacert $CA -o /dev/null https://box.lan/ --resolve box.lan:443:127.0.0.1'"
expect "HTTPS is refused without it"                     "! sh_ 'curl -fsS -o /dev/null https://localhost/' 2>/dev/null"
expect "the console is served over HTTPS at /admin/"     "sh_ 'curl -fsS --cacert $CA https://localhost/admin/api/status | grep -q \"\\\"tls\\\": \\\"internal\\\"\"'"
expect "over HTTP the console redirects to HTTPS"        "[[ \"\$(code_of http://127.0.0.1/admin/)\" == \"302 https://127.0.0.1:$HTTPS_PORT/admin/\" ]]"
expect "a Tailscale name is sent to 443"                "[[ \"\$(code_of \"-H 'Host: pi.tail1.ts.net' http://127.0.0.1/admin/\")\" == \"302 https://pi.tail1.ts.net/admin/\" ]]"
expect "tailscale serve over HTTP is sent to HTTPS"     "[[ \"\$(code_of \"-H 'Host: pi.tail1.ts.net' -H 'X-Forwarded-Host: pi.tail1.ts.net' http://127.0.0.1/files/\")\" == \"302 https://pi.tail1.ts.net/files/\" ]]"
expect "a visitor already on HTTPS is not sent round"   "[[ \"\$(code_of \"-H 'Host: pi.tail1.ts.net' -H 'X-Forwarded-Host: pi.tail1.ts.net' -H 'X-Forwarded-Proto: https' http://127.0.0.1/ca.crt\")\" == 200* ]]"
expect "a Tailscale name without it still opens"        "[[ \"\$(code_of \"-H 'Host: pi.tail1.ts.net' http://127.0.0.1/ca.crt\")\" == 200* ]]"
for page in / /library /maps/data/world.pmtiles /ca.crt; do
  expect "$page is refused under another site's name"    "[[ \"\$(code_of \"-H 'Host: evil.example.net' http://127.0.0.1$page\")\" == 421* ]]"
done
expect "...and nothing is served to it over HTTPS"       "sh_ '[[ -z \"\$(curl -sk -m 20 -H \"Host: evil.example.net\" https://127.0.0.1/library)\" && -n \"\$(curl -skL -m 20 https://127.0.0.1/library)\" ]]'"
for name in 10.0.0.9:8480 '[fd00::9]' faredge box.lan. my-box.local; do
  expect "the library opens under $name"                 "[[ \"\$(code_of \"-H 'Host: $name' http://127.0.0.1/library\")\" == 200* ]]"
done
expect "the old console address redirects too"           "[[ \"\$(code_of http://127.0.0.1:8080/)\" == \"302 https://127.0.0.1:$HTTPS_PORT/admin/\" ]]"
expect "the trust page is served"                        "sh_ 'curl -fsS http://127.0.0.1/trust | grep -q \"Trust this box\"'"
expect "the CA key is private to the proxy's user"       "[[ \"\$(sh_ 'stat -c \"%a %U\" /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.key')\" == '600 caddy' ]]"
expect "the web-facing user cannot read the CA key"      "! box setpriv --reuid kiwix --regid kiwix --clear-groups cat /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.key >/dev/null 2>&1"
out="$(plain faredge ca 2>&1 || true)"
expect "faredge ca shows the fingerprint"             "grep -Eq '^SHA-256: +([0-9A-F]{2}:){31}[0-9A-F]{2}\$' <<< \"\$out\""
expect "(control) the front door answers on that address"  "[[ -n \"$BOX_IP\" ]] && sh_ 'curl -fsS -o /dev/null -m 5 http://$BOX_IP/'"
expect "the library server does not listen on the network address" "! sh_ 'curl -s -o /dev/null -m 3 http://$BOX_IP:8081/'"
expect "the console's server does not listen on the network address" "! sh_ 'curl -s -o /dev/null -m 3 http://$BOX_IP:8082/api/status'"
FP="$(plain faredge ca | grep '^SHA-256')"
plain env FORCE=1 SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
expect "a re-install keeps the same certificate authority" "[[ \"\$(plain faredge ca | grep '^SHA-256')\" == \"$FP\" ]]"
fi

if want 10; then
echo "10. Other ways to run it: no hotspot, proxy content, no TLS"
plain env HOTSPOT=0 SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
out="$(plain faredge doctor 2>&1 || true)"
expect "with the hotspot off, the box still passes its health check" "[[ \"\$out\" == *'All good.'* ]]"
expect "...the health check no longer asks for a hotspot" "[[ \"\$out\" != *Hotspot* ]]"
expect "...and the wifi command says so"                 "[[ \"\$(plain faredge wifi 2>&1 || true)\" == *'hotspot is off'* ]]"
expect "...and the setting is remembered"                "sh_ 'grep -qx HOTSPOT=0 /etc/faredge.conf'"
plain env CONTENT=proxy faredge install >/dev/null 2>&1
expect "proxy mode: the local library server is stopped" "! box systemctl is-active --quiet faredge-library.service"
# Kiwix's public library answers scripts with a confirmation page (people click through it once
# a week), so this can only check that the answer comes from there, not what a person would see.
expect "proxy mode: the answer comes from the upstream library" "sh_ 'curl -fsS -m 30 -o /tmp/upstream.html http://127.0.0.1/ && grep -qiE \"kiwix|access confirmation\" /tmp/upstream.html'"
expect "proxy mode: the upstream's HTTPS pinning header is not passed on" "sh_ 'curl -s -m 30 -D /tmp/upstream.headers -o /dev/null http://127.0.0.1/ && test -s /tmp/upstream.headers && ! grep -qi strict-transport-security /tmp/upstream.headers'"
expect "proxy mode: the same over HTTPS"                 "sh_ 'curl -fsS -m 30 --cacert $CA -o /dev/null https://localhost/'"
expect "proxy mode: update is refused with an explanation" "[[ \"\$(plain faredge update 2>&1 || true)\" == *'Proxy mode stores nothing'* ]]"
expect "proxy mode: health check passes"                 "plain faredge doctor >/dev/null 2>&1"
# A box that was in proxy mode from the start has no map viewer; its own copy of the installer must be whole all the same.
sh_ 'mv /usr/local/lib/faredge/maps /tmp/maps-kept'; plain env -u MAPS_DEFAULT CONTENT=proxy bash /src/install.sh >/dev/null 2>&1 || true
expect "proxy mode: the installed copy can run again"    "plain env -u MAPS_DEFAULT faredge install >/dev/null 2>&1"
expect "...and offers no map page that cannot work"      "[[ \"\$(sh_ 'curl -s -o /dev/null -w \"%{http_code}\" http://127.0.0.1/maps/')\" == 404 ]]"
sh_ 'rm -rf /usr/local/lib/faredge/maps; mv /tmp/maps-kept /usr/local/lib/faredge/maps'
expect "the choice of no world map is remembered"        "sh_ 'grep -qx MAPS_DEFAULT=none $CONF_FILE'"
expect "proxy mode: the console reports it"              "sh_ 'curl -fsS --cacert $CA https://localhost/admin/api/status | grep -q \"\\\"content\\\": \\\"proxy\\\"\"'"
plain env CONTENT=sample CONTENT_LIST="$(sh_ 'grep ^CONTENT_LIST= /etc/faredge.conf | cut -d= -f2-')" TLS=off SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
expect "TLS off: health check passes"                    "plain faredge doctor >/dev/null 2>&1"
expect "TLS off: the console is served over plain HTTP"  "sh_ 'curl -fsS http://127.0.0.1/admin/api/status | grep -q \"\\\"tls\\\": \\\"off\\\"\"'"
expect "TLS off: nothing listens on 443"                 "! sh_ 'curl -sk -o /dev/null -m 3 https://127.0.0.1/'"
expect "TLS off: no CA certificate is offered"           "[[ \"\$(code_of http://127.0.0.1/ca.crt)\" != 200* ]]"
expect "back to local content: stored collections are served again" "sh_ 'curl -fsS http://127.0.0.1/catalog/v2/entries | grep -q \"Ray Charles\"'"
# The Ask page is off unless asked for. Turned on, it is served through the front door even
# before any model server exists, and says so instead of pretending.
expect "Ask is off by default: no page at /ask/"         "[[ \"\$(code_of http://127.0.0.1/ask/api/status)\" != 200* ]]"
sh_ "mkdir -p /srv/zim/files && echo 'To make a zeppelin mooring, walk the nose line to the mast, take three turns, and make it fast before the wind changes again.' > /srv/zim/files/mooring.txt"
for _ in {1..45}; do [[ "$(code /files/data/mooring.txt)" == 200 ]] && break; sleep 1; done
plain env ASK=1 ASK_SERVER=http://127.0.0.1:9 SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
expect "Ask on: the page is served through the front door" "sh_ 'curl -fsS http://127.0.0.1/ask/ | grep -q \"Ask the library\"'"
expect "Ask on: it reports that the model server is not reachable" "sh_ 'curl -fsS http://127.0.0.1/ask/api/status | grep -q \"not reachable\"'"
for _ in {1..40}; do sh_ 'curl -fsS http://127.0.0.1/ask/api/status | grep -q "\"documents\": {\"documents\": 1,"' && break; sleep 1; done
expect "Ask on: a document in the files folder is indexed"  "sh_ 'curl -fsS http://127.0.0.1/ask/api/status | grep -q \"\\\"documents\\\": {\\\"documents\\\": 1,\"'"
sh_ "rm -f /srv/zim/files/mooring.txt"
expect "Ask on: its server does not listen on the network address" "! sh_ 'curl -s -o /dev/null -m 3 http://$BOX_IP:8083/api/status'"
out="$(plain faredge doctor 2>&1 || true)"
expect "Ask on: the health check names the missing model server" "[[ \"\$out\" == *'FAIL'*'Model server answers'* ]]"
expect "Ask on: a question without the page's header is refused" "[[ \"\$(sh_ \"curl -s -o /dev/null -w '%{http_code}' -X POST -d '{}' http://127.0.0.1/ask/api/ask\")\" == 403 ]]"
out="$(plain env ASK=1 CONTENT=proxy faredge install 2>&1 || true)"
expect "Ask with proxy content is rejected"              "[[ \"\$out\" == *'ASK=1 needs content stored on this box'* ]]"
plain env ASK=0 SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
expect "Ask off again: the page is gone and the service stopped" "[[ \"\$(code_of http://127.0.0.1/ask/api/status)\" != 200* ]] && ! box systemctl is-active --quiet faredge-ask.service"
# Restore the simulator's normal settings for the sections below and for re-runs.
plain env HOTSPOT=1 FORCE=1 TLS=internal SKIP_DOWNLOAD=1 faredge install >/dev/null 2>&1
expect "restored: hotspot on, HTTPS on, health check passes" "box faredge doctor >/dev/null 2>&1 && sh_ 'grep -qx HOTSPOT=1 /etc/faredge.conf && grep -qx TLS=internal /etc/faredge.conf'"
fi

if want 11; then
echo "11. Bad input is rejected before anything changes"
for bad in 'HOTSPOT=maybe' 'CONTENT=everything' 'TLS=sometimes' 'UPSTREAM=http://plain.example' 'UPSTREAM=https://host.example/path' 'TLS_NAMES=a;b' 'ADMIN_PORT=8081' 'ADMIN_PORT=80 {' 'ALIAS=box.lan, http://x'; do
  out="$(box env "$bad" faredge install 2>&1 || true)"
  expect "$bad is rejected"                              "[[ \"\$out\" == *'must be'* || \"\$out\" == *'may contain'* ]]"
done

out="$(sh_ 'WIFI_PASS=short faredge install 2>&1' || true)"
expect "short Wi-Fi password rejected"     "[[ \"\$out\" == *'8 to 63 characters'* ]]"
out="$(sh_ 'mkdir -p /tmp/alone && cp /opt/far-edge-os/install.sh /tmp/alone/ && bash /tmp/alone/install.sh 2>&1' || true)"
expect "missing admin/ rejected"           "[[ \"\$out\" == *'folders were not found next to this script'* ]]"
out="$(sh_ 'cp -R /opt/far-edge-os/. /tmp/alone/ && rm /tmp/alone/VERSION && bash /tmp/alone/install.sh 2>&1; rm -rf /tmp/alone' || true)"
expect "missing VERSION rejected"          "[[ \"\$out\" == *'VERSION file not found'* ]]"
out="$(sh_ 'KIWIX_BASE=http://example.org/zim faredge status 2>&1' || true)"
expect "non-https mirror rejected"         "[[ \"\$out\" == *'must be an https'* ]]"
out="$(sh_ 'FORCE= faredge install 2>&1' || true)"
expect "missing Wi-Fi adapter stops the install early" "[[ \"\$out\" == *'No wlan0'* ]]"
expect "failed installs released the lock" "sh_ 'flock -sn /run/faredge.flock true'"
fi

if want 12; then
echo "12. The content list: add and remove, and nothing but plain entries"
NEW=other/zimgit-knots_en; NEWFILE=/srv/zim/zimgit-knots_en_2024-08.zim; DECOY=/srv/zim/zimgit-knots_en_extra_2024-08.zim
expect "the default is the small sample set"   "grep -q 'CONTENT=\"\${CONTENT:-sample}\"' install.sh"
plain faredge content add "$NEW" >/dev/null 2>&1 || true
expect "an entry is added"                     "[[ \$(listed) == *$NEW* ]]"
expect "the list is kept beside the content"   "sh_ 'grep -qx $NEW /srv/zim/content-list'"
expect "the console's copy is updated"         "sh_ 'grep -qx $NEW /var/lib/faredge/content-list'"
out="$(plain faredge content add "$NEW" 2>&1 || true)"
expect "adding it twice changes nothing"       "[[ \"\$out\" == *'Already on the list'* && \$(listed | grep -c zimgit) == 1 ]]"
for bad in '../etc/passwd' 'wikipedia/../x' 'wikipedia/a b' 'wikipedia' 'a/b/c' 'wikipedia/-x' 'wikipedia/a;id' ''; do
  out="$(plain faredge content add "$bad" 2>&1 || true)"
  expect "refused: '$bad'"                     "[[ \"\$out\" == *'Give one entry'* ]]"
done
out="$(plain faredge content add a/b c/d 2>&1 || true)"
expect "two entries at once are refused"       "[[ \"\$out\" == *'Give one entry'* ]]"
sh_ "cp $CONF_FILE /tmp/conf.bak && sed -i '/^CONTENT_LIST=/d' $CONF_FILE"
expect "the list survives lost settings"       "[[ \$(listed) == *$NEW* ]]"
sh_ "cp /srv/zim/content-list /tmp/list.bak && printf 'wikipedia/../../etc/x\n' > /srv/zim/content-list"
expect "a list file with anything odd is ignored" "[[ \$(listed) != *etc/x* && \$(listed) == *wikipedia_en_* ]]"
sh_ "cp /tmp/list.bak /srv/zim/content-list && cp /tmp/conf.bak $CONF_FILE && rm -f /tmp/conf.bak /tmp/list.bak"
out="$(sh_ "CONTENT_LIST='wikipedia/../x' faredge status 2>&1" || true)"
expect "an odd entry given by hand is refused"  "[[ \"\$out\" == *'CONTENT_LIST entries look like'* ]]"
# Someone who can write to the library folder plants a link where the list is kept.
sh_ "printf keep > /tmp/victim && rm -f /srv/zim/content-list && ln -s /tmp/victim /srv/zim/content-list"
plain faredge content add other/planted-link-test >/dev/null 2>&1 || true
expect "a planted link is not written through"  "sh_ '[[ \$(cat /tmp/victim) == keep && -f /srv/zim/content-list && ! -L /srv/zim/content-list ]]'"
plain faredge content remove other/planted-link-test >/dev/null 2>&1 || true
sh_ "rm -f /tmp/victim"
expect "sudo resets the environment for the console's user" "sh_ 'grep -q \"^Defaults:kiwix env_reset\" /etc/sudoers.d/faredge && visudo -cf /etc/sudoers.d/faredge >/dev/null'"
# Files as an interrupted download would leave them, plus another collection whose name starts the same way.
REISSUE="${NEWFILE%.zim}b.zim"             # the same collection re-issued within the month
sh_ "touch $NEWFILE $NEWFILE.part $REISSUE $REISSUE.part $DECOY $DECOY.part"
out="$(plain faredge content remove "$NEW" 2>&1 || true)"
expect "an entry is removed"                   "[[ \"\$out\" == *'Removed'* && \$(listed) != *$NEW* ]]"
expect "its files are deleted"                 "sh_ '! test -e $NEWFILE && ! test -e $NEWFILE.part'"
expect "a re-issued edition is its own too"     "sh_ '! test -e $REISSUE && ! test -e $REISSUE.part'"
expect "a longer name is another collection"   "sh_ 'test -e $DECOY'"
sh_ "rm -f $DECOY $DECOY.part"
expect "the rest is still served"              "wait_catalog ray-charles yes 20"
out="$(plain faredge content remove "$NEW" 2>&1 || true)"
expect "removing what is not listed says so"   "[[ \"\$out\" == *'Not on the list'* ]]"
out="$(as_console "content add $NEW")"
expect "the console's user may add"            "[[ \"\$out\" == *'Added'* ]]"
out="$(as_console "content remove $NEW")"
expect "the console's user may remove"         "[[ \"\$out\" == *'Removed'* ]]"
out="$(as_console "content add $NEW extra")"
expect "but not with extra arguments"          "[[ \"\$out\" == *'Give one entry'* ]]"
out="$(as_console "install")"
expect "and may not run the installer"         "[[ \"\$out\" != *'==>'* && \$(listed) != *$NEW* ]]"
expect "list changes released the lock"        "sh_ 'flock -sn /run/faredge.flock true'"
fi

if want 13; then
echo "13. The downloads record: one true line per collection, and an interrupted update carries on"
Q=/var/lib/faredge/queue
qstate() { sh_ "awk -F'\t' -v e='$1' '\$1 == e { print \$2 }' $Q"; }
qnote()  { sh_ "awk -F'\t' -v e='$1' '\$1 == e { print \$5 }' $Q"; }
n="$(count 'update finished')"
plain faredge update >/dev/null; wait_done "$n" 120 || true
expect "one line per collection on the list"   "(( \$(sh_ \"wc -l < $Q\") == \$(listed | wc -l) ))"
expect "collections already stored say so"     "[[ \$(qstate wikipedia/wikipedia_en_knots_maxi) == current ]]"
expect "the line names the file and its size"  "sh_ \"grep -qP '^wikipedia/wikipedia_en_knots_maxi\tcurrent\twikipedia_en_knots_maxi_[0-9-]+[a-z]?\\\\.zim\t[0-9]+\t\$' $Q\""
sh_ 'KIWIX_BASE=https://127.0.0.1:9/zim faredge _run-update >/dev/null 2>&1' || true
expect "an unreachable server is the reason given" "[[ \$(qstate wikipedia/wikipedia_en_ray-charles_maxi) == failed && \$(qnote wikipedia/wikipedia_en_ray-charles_maxi) == *'could not reach'* ]]"
expect "what was not reached stays queued"     "[[ \$(qstate wikipedia/wikipedia_en_knots_maxi) == queued ]]"
# A download that will be found damaged: the reason is recorded against that collection only.
n="$(count 'update finished')"
sh_ "printf 'XXXX' | dd of='$ZIM' bs=1 seek=4096 conv=notrunc status=none && touch '$ZIM.part'"
plain faredge update >/dev/null; wait_done "$n" 120 || true
expect "a damaged file's line says why"        "[[ \$(qstate wikipedia/wikipedia_en_ray-charles_maxi) == failed && \$(qnote wikipedia/wikipedia_en_ray-charles_maxi) == *checksum* ]]"
expect "the other collection is unaffected"    "[[ \$(qstate wikipedia/wikipedia_en_knots_maxi) == current ]]"
n="$(count 'update finished')"
plain faredge update >/dev/null; wait_done "$n" 180 || true
expect "the next update downloads it again"    "[[ \$(qstate wikipedia/wikipedia_en_ray-charles_maxi) == done ]]"
# Power lost mid-update: the state still says running, and nothing holds the lock.
sh_ 'echo running > /var/lib/faredge/state'
expect "status calls that interrupted"         "grep -q '^State: *interrupted' <<< \"\$(status)\""
n="$(count 'update finished')"; c="$(count 'continuing the update that was interrupted')"
plain faredge _boot >/dev/null 2>&1 || true
wait_done "$n" 120 || true
expect "start-up carries on with it"           "(( \$(count 'continuing the update that was interrupted') == c + 1 )) && [[ \$(state) == idle ]]"
sh_ 'echo paused > /var/lib/faredge/state'
c="$(count 'update started')"
plain faredge _boot >/dev/null 2>&1 || true
expect "a paused update is left paused"        "(( \$(count 'update started') == c )) && [[ \$(state) == paused ]]"
sh_ 'echo idle > /var/lib/faredge/state'
expect "the start-up service is installed"     "sh_ 'grep -q \"ExecStart=/usr/local/sbin/faredge _boot\" /etc/systemd/system/faredge-resume.service'"
fi

if want 13b; then
echo "13b. Offline maps: the viewer, saving an area, serving it, removing it"
areas() { plain faredge maps list 2>&1 || true; }
expect "the map tool is installed"               "sh_ '/usr/local/lib/faredge/bin/pmtiles version >/dev/null'"
expect "the Manage page for map areas is served" "[[ \$(sh_ 'curl -fsS http://127.0.0.1:8082/maps') == *'Map areas'* ]]"
page="$(sh_ 'curl -fsS http://127.0.0.1/maps/' || true)"
expect "the map page only shows maps"            "[[ \$page == *'Layers'* && \$page != *'Download this area'* && \$page != *'size(a.size)'* ]]"
expect "the logo is served over plain HTTP"        "sh_ 'curl -fsS -o /dev/null -w \"%{content_type}\" http://127.0.0.1/brand/far-edge-lockup.svg' | grep -q svg"
expect "and over HTTPS"                          "sh_ 'curl -fsS --cacert $CA -o /dev/null https://localhost/brand/far-edge-lockup-reversed.svg'"
expect "both map pages share one style"          "[[ \$(code /maps/style.js) == 200 ]]"
expect "the place list for search is served"     "sh_ 'curl -fsS http://127.0.0.1/maps/places.json | grep -q Denver'"
expect "and credits its source"                  "sh_ 'curl -fsS http://127.0.0.1/maps/places.json | head -c 300 | grep -q \"CC BY 4.0\"'"
expect "the viewer offers search"                "[[ \$page == *'Search towns, streets, places'* ]]"
expect "the viewer and its parts are served"     "[[ \$(code /maps/) == 200 && \$(code /maps/vendor/maplibre-gl.js) == 200 && \$(code /maps/vendor/pmtiles.js) == 200 && \$(code '/maps/fonts/Noto%20Sans%20Regular/0-255.pbf') == 200 ]]"
expect "the simulator starts with no map"        "[[ -z \$(areas) ]]"
for bad in "../x $AREA_BOX 10" "Up $AREA_BOX 10" "ok 10,10,5,5 10" "ok 0,0,1,95 10" "ok $AREA_BOX 16" "ok $AREA_BOX x" "ok 0,0,1,1;id 10"; do
  out="$(plain faredge maps add $bad 2>&1 || true)"
  expect "refused: maps add $bad"                "[[ \"\$out\" == *'Use: faredge maps add'* ]]"
done
out="$(as_console "maps add $AREA $AREA_BOX 13")"
expect "the web app's user may save an area"     "[[ \"\$out\" == *'Added the map area $AREA'* && \$(areas) == *$AREA* ]]"
out="$(as_console "maps add $AREA $AREA_BOX 13")"
expect "a name can only be used once"            "[[ \"\$out\" == *'already saved'* ]]"
expect "the list is kept beside the maps"        "sh_ 'grep -q \"^$AREA \" /srv/zim/maps/areas'"
n="$(count 'update finished')"; full="$(count '  update started')"     # a full update's line, not "map update started"
sh_ "echo failed > /var/lib/faredge/state"        # as an earlier collection update that failed would leave it
as_console "update maps" >/dev/null 2>&1 || true; wait_done "$n" 180 || true
expect "saving starts a maps-only update"        "(( \$(count 'map update started') >= 1 ))"
expect "an unfinished collection update is kept" "[[ \$(sh_ 'cat /var/lib/faredge/state') == failed ]] && (( \$(count 'still to finish') >= 1 ))"
sh_ "echo idle > /var/lib/faredge/state"
expect "the map tool's working files are gone"   "sh_ '! test -e /srv/zim/maps/.work'"
expect "it leaves the collections alone"         "[[ \$(count '  update started') == $full ]]"
expect "the update downloads the area"           "(( \$(count 'finished map $AREA') >= 1 )) && sh_ 'test -s /srv/zim/maps/$AREA.pmtiles'"
expect "the map tool says the file is sound"     "sh_ '/usr/local/lib/faredge/bin/pmtiles verify /srv/zim/maps/$AREA.pmtiles >/dev/null 2>&1'"
expect "its line in the downloads list is done"  "sh_ \"grep -q '^maps/$AREA.done.maps/$AREA.pmtiles' /var/lib/faredge/queue\""
expect "it is served, in pieces as the viewer asks" "[[ \$(code /maps/data/$AREA.pmtiles \"-H 'Range: bytes=0-126'\") == 206 ]]"
named() { sh_ "curl -fsS 'http://127.0.0.1/app/api/names?q=$1&lat=40&lon=-105.27'" 2>/dev/null || true; }
for _ in {1..90}; do [[ "$(named boulder)" == *'"waiting": []'* ]] && break; sleep 1; done
expect "names in the saved area are found"       "[[ \$(named boulder) == *'\"name\": \"'*oulder* && \$(named zzzzqq) == '{\"results\": [], \"waiting\": []}' ]]"
expect "the web user keeps the list of names"    "[[ \$(sh_ 'stat -c %U /var/lib/faredge-maps/$AREA.names') == kiwix ]]"
sh_ "touch /srv/zim/maps/$AREA.downloading.pmtiles"
expect "unfinished files and the list are not served" "[[ \$(code /maps/data/$AREA.downloading.pmtiles) == 404 && \$(code /maps/data/areas) == 404 ]]"
sh_ "rm -f /srv/zim/maps/$AREA.downloading.pmtiles"
out="$(as_console "maps refresh $AREA")"
expect "a newer map can be asked for"            "[[ \"\$out\" == *'downloads a newer map of $AREA'* ]] && [[ \$(code /maps/data/$AREA.pmtiles \"-H 'Range: bytes=0-126'\") == 206 ]]"
was="$(sh_ "stat -c %i /srv/zim/maps/$AREA.pmtiles")"; n="$(count 'update finished')"; got="$(count "finished map $AREA")"
as_console "update maps" >/dev/null 2>&1 || true; wait_done "$n" 180 || true
expect "and it takes the old one's place"        "(( \$(count 'finished map $AREA') == got + 1 )) && [[ \$(sh_ 'stat -c %i /srv/zim/maps/$AREA.pmtiles') != \"\$was\" ]] && sh_ '! test -e /srv/zim/maps/$AREA.refresh'"
# Asked for while another area downloads: this update has already passed the first area, and still has to come back to it.
as_console "maps add ${AREA}two $AREA_BOX 10" >/dev/null 2>&1 || true
sh_ "rm -f /tmp/held /tmp/go; cd /usr/local/lib/faredge/bin && mv pmtiles pmtiles.real && printf '#!/bin/bash\\ntouch /tmp/held; for i in {1..120}; do test -e /tmp/go && break; sleep 0.5; done; exec /usr/local/lib/faredge/bin/pmtiles.real \"\$@\"\\n' > pmtiles && chmod 755 pmtiles"
n="$(count 'update finished')"; got="$(count "finished map $AREA\$")"
as_console "update maps" >/dev/null 2>&1 || true
for _ in {1..60}; do sh_ 'test -e /tmp/held' && break; sleep 0.5; done
as_console "maps refresh $AREA" >/dev/null 2>&1 || true
sh_ 'touch /tmp/go'; wait_done "$n" 180 || true
expect "asked for during an update, it is not passed over" "sh_ 'test -e /tmp/held && ! test -e /srv/zim/maps/$AREA.refresh' && (( \$(count 'finished map $AREA\$') == got + 1 ))"
sh_ 'mv -f /usr/local/lib/faredge/bin/pmtiles.real /usr/local/lib/faredge/bin/pmtiles'
as_console "maps remove ${AREA}two" >/dev/null 2>&1 || true
out="$(as_console "maps refresh nowhere")"
expect "not for an area that is not saved"       "[[ \"\$out\" == *'No map area is called nowhere'* ]] && sh_ '! test -e /srv/zim/maps/nowhere.refresh'"
out="$(as_console "maps remove $AREA")"
expect "removing deletes the map"                "[[ \"\$out\" == *'Removed the map area $AREA'* ]] && sh_ '! test -e /srv/zim/maps/$AREA.pmtiles' && [[ \$(areas) != *$AREA* ]]"
expect "list changes released the lock"          "sh_ 'flock -sn /run/faredge.flock true'"
# A maps-only update paused while a collection update is still to finish: Resume has to do the whole of it.
# The map tool is held up at its first use, so that there is time to stop it. By then leftovers of an earlier run are gone.
hold_maps() {   # $1 = the state to start from; the update is left waiting in the map tool
  sh_ "echo $1 > /var/lib/faredge/state; echo > /var/lib/faredge/only; rm -f /tmp/held; mkdir -p /srv/zim/maps/.work; touch /srv/zim/maps/.work/left-over"
  as_console "update maps" >/dev/null 2>&1 || true
  for _ in {1..60}; do sh_ 'test -e /tmp/held' && return; sleep 0.5; done
}
state_is() { sh_ "[[ \$(cat /var/lib/faredge/state) == $1 && -z \$(cat /var/lib/faredge/only) ]]"; }
as_console "maps add $AREA $AREA_BOX 13" >/dev/null 2>&1 || true
sh_ "cp /var/lib/faredge/state /tmp/state-before; cd /usr/local/lib/faredge/bin && mv pmtiles pmtiles.real && printf '#!/bin/bash\\ntouch /tmp/held; sleep 60\\n' > pmtiles && chmod 755 pmtiles"
hold_maps failed
expect "leftovers in the map tool's folder are cleared" "sh_ 'test -e /tmp/held && ! test -e /srv/zim/maps/.work'"
box faredge pause >/dev/null 2>&1 || true
expect "a paused maps-only update leaves the whole update to resume" "state_is paused"
hold_maps paused
sh_ 'kill -TERM -- -$(cut -d" " -f1 /run/faredge.flock.info)' || true
for _ in {1..40}; do sh_ 'flock -sn /run/faredge.flock true' && break; sleep 0.25; done
expect "a shutdown does not undo a pause made before" "state_is paused"
sh_ "mv -f /usr/local/lib/faredge/bin/pmtiles.real /usr/local/lib/faredge/bin/pmtiles; cat /tmp/state-before > /var/lib/faredge/state"
as_console "maps remove $AREA" >/dev/null 2>&1 || true
fi

if want 14; then
echo "14. The Files page"
sh_ "mkdir -p /srv/zim/files/notes && echo hello > '/srv/zim/files/notes/plan b.txt' && echo x > /srv/zim/files/notes/page.html && ln -sf /etc/passwd /srv/zim/files/notes/link.txt"
for _ in {1..45}; do [[ "$(code '/files/data/notes/plan%20b.txt')" == 200 ]] && break; sleep 1; done
expect "a new document is listed and opens"      "[[ \$(code '/files/data/notes/plan%20b.txt') == 200 ]] && sh_ 'grep -q \"plan b\" /var/lib/faredge-files/catalog.json'"
expect "web pages and links are not served"      "[[ \$(code /files/data/notes/page.html) == 404 && \$(code /files/data/notes/link.txt) == 404 ]]"
expect "the PDF reader is served"                "[[ \$(code /reader/web/viewer.html) == 200 && \$(code /reader/build/pdf.worker.mjs) == 200 && \$(code /reader/faredge.js) == 200 ]]"
goes() { sh_ "curl -s -o /dev/null -w '%{redirect_url}' ${2:-} 'http://127.0.0.1$1'" 2>/dev/null || true; }
expect "a PDF opened as a page goes to it"       "[[ \$(goes '/files/data/notes/a%20%26%20b.pdf' \"-H 'Sec-Fetch-Dest: document'\") == */reader/web/viewer.html\?/files/data/notes/a%20%26%20b.pdf ]]"
expect "the reader itself gets the document"     "[[ -z \$(goes /content/x/a.pdf \"-H 'Sec-Fetch-Dest: empty'\") && -z \$(goes /content/x/a.pdf) && -z \$(goes '/content/x/a.pdf?raw' \"-H 'Sec-Fetch-Dest: document'\") ]]"
expect "and over plain HTTP too"                 "[[ \$(goes /content/x/a.PDF \"-H 'Accept: text/html,*/*'\") == */reader/web/viewer.html\?/content/x/a.PDF && -z \$(goes /content/x/a.pdf \"-H 'Sec-Fetch-Dest: iframe' -H 'Accept: text/html'\") ]]"
expect "the reader's modules have the right type" "sh_ 'curl -fsS -o /dev/null -w \"%{content_type}\" http://127.0.0.1/reader/build/pdf.mjs | grep -q javascript'"
expect "another site's name is refused"          "[[ \$(code '/files/data/notes/plan%20b.txt' \"-H 'Host: evil.example.net'\") == 421 ]]"
expect "collections are in the catalogue"        "sh_ 'grep -q .source.:..collection /var/lib/faredge-files/catalog.json'"
sh_ "rm -rf /srv/zim/files/notes"
fi

if want 15; then
echo "15. Copying by drive"
KNOTS=wikipedia/wikipedia_en_knots_maxi; USB=/tmp/usb
sh_ "rm -rf $USB; mkdir $USB"
as_console "content add $KNOTS" >/dev/null 2>&1 || true; as_console "maps add $AREA $AREA_BOX 10" >/dev/null 2>&1 || true
n=$(count "update finished"); as_console update >/dev/null 2>&1 || true; wait_done "$n" 300 || true
expect "a folder that is not a drive is refused" "! plain faredge export $USB >/dev/null 2>&1"
out="$(plain env FORCE=1 faredge export $USB $KNOTS maps/$AREA 2>&1 || true)"
expect "a collection and a map are exported"     "[[ \"\$out\" == *'2 copied'* ]] && sh_ 'cd $USB/far-edge && sha256sum -c --quiet SHA256SUMS'"
as_console "content remove $KNOTS" >/dev/null 2>&1 || true; as_console "maps remove $AREA" >/dev/null 2>&1 || true
expect "(both are gone from the box)"            "sh_ '! ls /srv/zim/wikipedia_en_knots_maxi_*.zim /srv/zim/maps/$AREA.pmtiles 2>/dev/null | grep -q .'"
sh_ "cp -r $USB $USB-bad; for f in $USB-bad/far-edge/zim/*.zim $USB-bad/far-edge/maps/$AREA.pmtiles; do printf X | dd of=\$f bs=1 seek=5000 conv=notrunc 2>/dev/null; done"
out="$(plain faredge import $USB-bad 2>&1 || true)"
expect "damaged copies are refused"              "[[ \"\$out\" == *'0 copied, 0 not needed'* ]] && sh_ '! ls /srv/zim/wikipedia_en_knots_maxi_*.zim /srv/zim/maps/$AREA.pmtiles 2>/dev/null | grep -q .'"
box_id="$(docker compose ps -q box)"; box_net="$(docker inspect -f '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}}{{end}}' "$box_id")"
docker network disconnect "$box_net" "$box_id"
expect "(the box has no network)"                "! sh_ 'curl -s -m 5 -o /dev/null https://download.kiwix.org/'"
out="$(plain faredge import $USB 2>&1 || true)"
expect "with no network, a good drive fills the box" "[[ \"\$out\" == *'2 copied, 0 not needed, 1 added'* ]]"
docker network connect --ip "${SIM_NET:-10.42.0}.1" --alias box "$box_net" "$box_id"; sleep 2
expect "they are on the lists and served"        "sh_ 'faredge content list | grep -qx $KNOTS && faredge maps list | grep -q \"^$AREA \" && grep -q wikipedia_en_knots_maxi /srv/zim/library.xml' && [[ \$(code /maps/data/$AREA.pmtiles) == 200 ]]"
sh_ "rm -rf $USB $USB-bad"
# The same from the Manage page, with a drive the computer has mounted.
drive() { docker compose exec -T box curl -s -X POST -H 'X-Requested-With: faredge' -d "${2:-}" "http://127.0.0.1:8082/api/drive/$1" || true; }
drives() {   # $1 = what to print of the page's "drive" part, d
  docker compose exec -T box python3 -c 'import json, sys, urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8082/api/status"))["drive"]; print(eval(sys.argv[1]))' "$1" 2>/dev/null || true
}
drive_done() { for _ in {1..120}; do [[ "$(drives 'd["job"]["state"]')" =~ ^(done|failed|stopped)$ ]] && break; sleep 0.5; done; drives 'd["job"]["state"] + ": " + d["job"]["said"]'; }
out="$(drive look)"; id="$(drives 'd["drives"][0]["id"]')"
expect "the page finds the drive"                "[[ \"\$out\" == *'1 drive found'* && \"\$id\" =~ ^[0-9a-f]{12}\$ ]]"
out="$(drive export '{"drive": "000000000000"}')"
expect "and refuses one that is not there"       "[[ \"\$out\" == *'not there any more'* ]]"
drive export "{\"drive\": \"$id\", \"names\": [\"$KNOTS\", \"maps/$AREA\"]}" >/dev/null; out="$(drive_done)"
expect "the page copies to it"                   "[[ \"\$out\" == 'done: Done: 2 copied'* ]] && sh_ 'cd /drives/stick/far-edge && sha256sum -c --quiet SHA256SUMS'"
as_console "content remove $KNOTS" >/dev/null 2>&1 || true; as_console "maps remove $AREA" >/dev/null 2>&1 || true
drive look >/dev/null; out="$(drives '" ".join(i["name"] + "=" + i["here"] for i in d["drives"][0]["items"])')"
expect "it says what is new for this box"        "[[ \"\$out\" == \"wikipedia_en_knots_maxi=no maps/$AREA=no\" ]]"
drive import "{\"drive\": \"$id\", \"names\": [\"wikipedia_en_knots_maxi\"]}" >/dev/null; out="$(drive_done)"
expect "and copies only what was chosen"         "[[ \"\$out\" == 'done: Done: 1 copied'* ]] && sh_ 'ls /srv/zim/wikipedia_en_knots_maxi_*.zim && ! ls /srv/zim/maps/$AREA.pmtiles' >/dev/null 2>&1"
as_console "maps remove $AREA" >/dev/null 2>&1 || true
fi

if want 16; then
echo "16. An installation made under the old name is carried over"
WAS="prep""perbox"                       # the old name, split so that this file does not contain it
list_before="$(listed)"; lines_before="$(sh_ "wc -l < $HIST")"
# Put this box back the way the old version left one: its files under the old names, and nothing under the new.
# The state and proxy folders are really moved, each with a marker, so the checks below can tell a carry from a fresh start.
sh_ "mv /etc/faredge.conf /etc/$WAS.conf && echo 'an old password hash' > /etc/$WAS.admin && mv $HIST /var/log/$WAS-updates.log
     rm -f /usr/local/sbin/faredge && ln -s /usr/local/lib/faredge/install.sh /usr/local/sbin/$WAS
     touch /etc/sudoers.d/$WAS /etc/systemd/system/$WAS-admin.service
     mv /var/lib/faredge /var/lib/$WAS && echo kept > /var/lib/$WAS/marker
     mv /etc/faredge /etc/$WAS && echo kept > /etc/$WAS/marker
     mkdir -p /var/cache/$WAS && touch /var/cache/$WAS/old-copy"
out="$(docker compose exec -T box env -u HOTSPOT -u CONTENT -u CONTENT_LIST -u TLS -u ADMIN_PASS FORCE=1 SKIP_DOWNLOAD=1 /opt/far-edge-os/install.sh 2>&1 || true)"
expect "the installer says it is carrying it over" "[[ \"\$out\" == *'Carrying over an installation made under the old name'* ]]"
expect "the install finishes"                    "[[ \"\$out\" == *'Done.'* ]]"
expect "the settings are kept, list included"    "[[ \$(listed) == \"\$list_before\" ]]"
expect "the state folder was moved, not started afresh" "sh_ '[[ \$(cat /var/lib/faredge/marker) == kept ]]'"
expect "the proxy's folder was moved too"        "sh_ '[[ \$(cat /etc/faredge/marker) == kept ]]'"
expect "the old admin password is gone"          "sh_ '! test -e /etc/faredge.admin'"
expect "the history is kept and says so"         "(( \$(sh_ \"wc -l < $HIST\") > lines_before )) && (( \$(count 'carried over from the old name') == 1 ))"
expect "nothing is left under the old name"      "[[ -z \$(sh_ \"ls -d /etc/$WAS* /var/log/$WAS* /var/lib/$WAS /var/cache/$WAS /usr/local/sbin/$WAS /usr/local/lib/$WAS /etc/sudoers.d/$WAS /etc/systemd/system/$WAS* 2>/dev/null\") ]]"
expect "the new command works"                   "[[ \$(box faredge version) == \$(head -n1 VERSION) ]]"
out="$(docker compose exec -T box env -u HOTSPOT -u CONTENT -u CONTENT_LIST -u TLS -u ADMIN_PASS FORCE=1 SKIP_DOWNLOAD=1 /opt/far-edge-os/install.sh 2>&1 || true)"
expect "a second run has nothing to carry over"  "[[ \"\$out\" != *'Carrying over'* && \"\$out\" == *'Done.'* ]]"
expect "the box is healthy afterwards"           "box faredge doctor >/dev/null 2>&1"
sh_ 'rm -f /var/lib/faredge/marker /etc/faredge/marker'
# An update started by the old version is still running: nothing is touched, and the message says what to do.
sh_ "touch /etc/$WAS.conf /run/$WAS.flock && (flock -x 9; sleep 20) 9>>/run/$WAS.flock >/dev/null 2>&1 &"
sleep 1
out="$(docker compose exec -T box env -u HOTSPOT -u CONTENT -u CONTENT_LIST -u TLS -u ADMIN_PASS FORCE=1 SKIP_DOWNLOAD=1 /opt/far-edge-os/install.sh 2>&1 || true)"
expect "a running old update stops the carry-over" "[[ \"\$out\" == *'started by the old version is still running'* ]] && sh_ 'test -e /etc/$WAS.conf'"
sh_ "pkill -f '[s]leep 20' || true; rm -f /etc/$WAS.conf /run/$WAS.flock"      # [s]: so the search does not match this command itself
fi

echo
if (( FAILED )); then echo "$FAILED check(s) failed."; exit 1; fi
if (( $# )); then echo "Sections $* passed. This was not the whole suite."; else echo "All failure tests passed."; fi
