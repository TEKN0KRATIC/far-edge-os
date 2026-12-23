#!/usr/bin/env bash
# Build the release archive and its checksum file from the tag for a version.
#   scripts/release.sh             build dist/far-edge-os-<version>.tar.gz and dist/SHA256SUMS
#   scripts/release.sh --publish   also create the GitHub release with both attached
# Everything is read from the TAG (files, VERSION, changelog), never from the
# working tree, so uncommitted edits and the branch you are on do not matter.
# The archive is "git archive" of the tag with fixed settings: rebuilding from
# the same tag gives the same files, and with the same gzip the same checksum.
set -euo pipefail
cd "$(dirname "$0")/.."

publish=""
case "${1:-}" in
  "") ;;
  --publish) publish=1 ;;
  *) echo "Usage: scripts/release.sh [--publish]" >&2; exit 2 ;;
esac

version="$(head -n1 VERSION)"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "VERSION must look like 1.2.3 (found '$version')." >&2; exit 1; }
tag="v$version"
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { echo "Tag $tag does not exist. Create it on the release commit first." >&2; exit 1; }
[[ "$(git show "$tag:VERSION" | head -n1)" == "$version" ]] || { echo "VERSION at $tag is not $version." >&2; exit 1; }
notes="$(git show "$tag:CHANGELOG.md" | awk -v v="## $version " 'index($0, v) == 1 {on=1; next} on && /^## / {exit} on')"
[[ -n "${notes//[[:space:]]/}" ]] || { echo "CHANGELOG.md at $tag has no section starting '## $version '." >&2; exit 1; }

name="far-edge-os-$version"
# Every file the box runs, and the docs. ask/eval/ (the test questions and their tools) stays out.
files=(install.sh admin ':(glob)ask/*.py' ask/index.html ask/README.md files maps reader brand LICENSE VERSION README.md CHANGELOG.md)
mkdir -p dist
tmp="$(mktemp "dist/.$name.XXXXXX")"; trap 'rm -f "$tmp"' EXIT
# tar.umask is pinned so file modes in the archive do not depend on this machine's git settings.
# gzip -n: no timestamp or name in the header.
git -c tar.umask=0022 archive --format=tar --prefix="$name/" "$tag" -- "${files[@]}" | gzip -9 -n > "$tmp"
mv -f "$tmp" "dist/$name.tar.gz"; trap - EXIT
if command -v sha256sum >/dev/null; then sum=(sha256sum); else sum=(shasum -a 256); fi
( cd dist && "${sum[@]}" "$name.tar.gz" > SHA256SUMS )
echo "Built dist/$name.tar.gz from $tag"
cat dist/SHA256SUMS

if [[ -n "$publish" ]]; then
  printf '%s\n' "$notes" | gh release create "$tag" "dist/$name.tar.gz" dist/SHA256SUMS --title "Far Edge OS $version" --notes-file - --verify-tag
fi
