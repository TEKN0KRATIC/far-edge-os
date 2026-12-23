#!/usr/bin/env bash
# Checks a built image before it is published: no secrets, keys, personal details or box
# state may be in it.
#   scripts/check-image.sh <image>
# Fails (exit 1) and says what it found. Run by .github/workflows/images.yml before every
# push; run it by hand on any image built locally.
#
# What it checks:
#   1. The project's own files in the image (/src, /opt/sim) with gitleaks, a secret scanner.
#   2. The same files for email addresses. Only GitHub's no-reply addresses and the
#      example domains are allowed, so no one's personal address can ship.
#   3. The image's settings (environment, labels, build history) for anything that looks
#      like a token, password or key.
#   4. That no state a box makes for itself is baked in: settings, generated passwords,
#      the certificate authority, SSH keys, downloaded models.
set -Eeuo pipefail
GITLEAKS="ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"

image="${1:?Usage: scripts/check-image.sh <image>}"
work="$(mktemp -d)"
container=""
cleanup() { [[ -z "$container" ]] || docker rm -f "$container" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT
failed=0
fail() { printf 'FAIL  %s\n' "$*"; failed=1; }
pass() { printf 'ok    %s\n' "$*"; }

container="$(docker create "$image")"
mkdir -p "$work/fs"
# All but the system's own programs. If this is cut short the script stops: what is missing would pass.
docker export "$container" | tar -x -C "$work/fs" --anchored --exclude=usr --exclude=dev --exclude=proc --exclude=sys
for dir in src opt/sim; do
  [[ -d "$work/fs/$dir" ]] || { echo "The image has no /$dir: is this a Far Edge OS image?" >&2; exit 2; }
done
# search <l: names of files, ho: the matches themselves> <pattern> <folders>. A search that could not read everything
# stops the script, as long as its result is first put in a variable: a failure inside <<< "$(...)" would be ignored.
search() { local rc=0; grep "-rIE$1" -e "$2" "${@:3}" || rc=$?; (( rc < 2 )) || { echo "Could not search the image's files." >&2; exit 2; }; }

# 1. Secrets in the project's files.
for dir in src opt/sim; do       # one at a time: given two folders, gitleaks looks at neither
  if docker run --rm -v "$work/fs/$dir:/scan:ro" "$GITLEAKS" dir /scan --no-banner --redact --exit-code 1 >"$work/gitleaks.txt" 2>&1; then
    pass "no secrets found in /$dir"
  else
    fail "gitleaks found something that looks like a secret in /$dir:"; sed 's/^/      /' "$work/gitleaks.txt"
  fi
done

# 1b. Known token and key formats, matched outright: gitleaks skips values that do not look
#     random enough, and a test or placeholder token is still a leak if it is real.
known='gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
hits="$(search l "$known" "$work/fs/src" "$work/fs/opt/sim")"
if [[ -n "$hits" ]]; then
  fail "files with a token or private key in a known format:"; while IFS= read -r f; do printf '      %s\n' "${f#"$work/fs"}"; done <<< "$hits"
else pass "no known token or key formats in /src or /opt/sim"; fi

# 2. Email addresses in the project's files.
allowed='@users\.noreply\.github\.com$|@example\.(com|org|net)$'
emails="$(search ho '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' "$work/fs/src" "$work/fs/opt/sim")"
emails="$(sort -u <<< "$emails" | grep -vE "$allowed" || true)"
if [[ -z "$emails" ]]; then pass "no personal email addresses in /src or /opt/sim"
else fail "email addresses in the image's own files:"; while IFS= read -r e; do printf '      %s\n' "$e"; done <<< "$emails"; fi

# 3. Settings, labels and build history.
meta="$(docker image inspect "$image" --format '{{range .Config.Env}}{{println .}}{{end}}{{range $k, $v := .Config.Labels}}{{$k}}={{$v}}{{println}}{{end}}')"
meta+=$'\n'"$(docker history --no-trunc --format '{{.CreatedBy}}' "$image")"
if grep -iE '(token|secret|pass(w(or)?d|phrase)?|api[_-]?key|private[_-]?key|credential)[A-Za-z_]*=' <<< "$meta" | grep -vE '^PATH=' >"$work/meta.txt"; then
  fail "the image's settings or build steps name a secret:"; sed 's/^/      /' "$work/meta.txt"
else pass "no secrets in the image's environment, labels or build steps"; fi
if grep -qE 'gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}' <<< "$meta"; then fail "a GitHub token is in the image's settings or build steps"; fi

# 4. State a box makes for itself must not be in the image.
baked=()
for path in etc/faredge.conf etc/faredge srv/zim var/lib/faredge var/lib/faredge-ask var/lib/caddy/.local root/.ssh root/.ollama etc/sudoers.d/faredge; do
  if [[ -e "$work/fs/$path" ]]; then baked+=("/$path"); fi
done
while IFS= read -r -d '' key; do baked+=("${key#"$work/fs"}"); done < <(find "$work/fs/src" "$work/fs/opt/sim" "$work/fs/root" "$work/fs/etc/ssh" \
  \( -name '*.pem' -o -name '*.key' -o -name 'id_*' -o -name '*.p12' -o -name 'ssh_host_*' -o -name '.env' -o -name 'local.env' \) -print0 2>/dev/null)
keys="$(search l '-----BEGIN [A-Z ]*PRIVATE KEY-----' "$work/fs/etc" "$work/fs/var" "$work/fs/root" "$work/fs/srv" "$work/fs/home")"
while IFS= read -r key; do [[ -z "$key" ]] || baked+=("${key#"$work/fs"}"); done <<< "$keys"
if (( ${#baked[@]} )); then fail "box state or key files are in the image:"; printf '      %s\n' "${baked[@]}"
else pass "no settings, passwords, certificate authority, keys or models baked in"; fi

if (( failed )); then echo "The image must not be published."; exit 1; fi
echo "The image is clean."
