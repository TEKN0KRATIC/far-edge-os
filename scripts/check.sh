#!/usr/bin/env bash
# Local and CI checks: bash syntax, shellcheck, Python lint, unit tests.
# Uses a local shellcheck if present, otherwise the official Docker image.
set -euo pipefail
cd "$(dirname "$0")/.."

SHELL_FILES=(install.sh scripts/*.sh sim/entrypoint.sh sim/shims/*)

echo "==> bash syntax"
for f in "${SHELL_FILES[@]}"; do bash -n "$f"; done

echo "==> shellcheck"
if command -v shellcheck >/dev/null; then
  shellcheck -x "${SHELL_FILES[@]}"
elif command -v docker >/dev/null; then
  docker run --rm -v "$PWD:/mnt:ro" -w /mnt koalaman/shellcheck:v0.10.0 -x "${SHELL_FILES[@]}"
else
  echo "shellcheck not available (install it or Docker)" >&2; exit 1
fi

echo "==> no markup or Python embedded in shell scripts"
# (this file is skipped: it contains the patterns themselves)
if grep -nE '<html|<!doctype|^import |PYEOF' install.sh sim/entrypoint.sh sim/shims/*; then
  echo "Shell scripts must not embed HTML or Python; put it in admin/." >&2; exit 1
fi

echo "==> the old working name is gone"
# It is written once, in install.sh, so that an old installation can be carried over.
# (The pattern is split here so that this file does not contain it.)
# The project's own old names only: third-party collections may have the word in their titles.
old="prep""per"
found="$(git grep -n -i -E "${old}[-_ ]?box|${old}-(sim|ap)|${old}\.conf" -- . || [[ $? -eq 1 ]])"   # 1 = nothing found; anything else stops here
if grep -v '^install.sh:[0-9]*:OLD='"$old"'box$' <<< "$found" | grep .; then
  echo "The old name must not come back. Use faredge / Far Edge." >&2; exit 1
fi

echo "==> the logo files are the owner's, unchanged"
( cd brand && if command -v sha256sum >/dev/null; then sha256sum -c --quiet SHA256SUMS; else shasum -a 256 -c --quiet SHA256SUMS; fi ) \
  || { echo "A file in brand/ differs from brand/SHA256SUMS. Copy it again from the brand repository; do not edit it here." >&2; exit 1; }

echo "==> no personal details or tokens in the repository"
# This repository is public and its files go into the published image. Only GitHub's no-reply
# addresses and the example domains may appear; tokens in known formats never.
emails="$(git grep -hoIE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' -- . | sort -u \
  | grep -vE '@users\.noreply\.github\.com$|@example\.(com|org|net)$' || true)"
if [[ -n "$emails" ]]; then echo "Email addresses found; remove them:" >&2; echo "$emails" >&2; exit 1; fi
if git grep -nIE 'gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|-----BEGIN [A-Z ]*PRIVATE KEY-----' -- . ':!scripts/check-image.sh' ':!scripts/check.sh'; then
  echo "Something that looks like a token or private key is committed. Remove it, and revoke it if it is real." >&2; exit 1
fi

echo "==> python"
python3 -m py_compile admin/admin.py admin/health.py admin/drives.py files/server.py files/shelf.py
# Lint with ruff if it is installed (RUFF=/path/to/ruff overrides). Say so when it is not, so a pass is not misread.
if [[ -n "${RUFF:-}" ]]; then "$RUFF" check admin tests ask files
elif python3 -m ruff --version >/dev/null 2>&1; then python3 -m ruff check admin tests ask files
elif command -v ruff >/dev/null; then ruff check admin tests ask files
else echo "   NOTE: ruff is not installed, so the Python lint was SKIPPED (pip install ruff)."; fi
python3 -m unittest discover -s tests -v
echo "All checks passed."
