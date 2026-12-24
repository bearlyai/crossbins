#!/bin/bash
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
test "$(lipo -archs "$1" | tr ' ' '\n' | sort | xargs)" = "arm64 x86_64"
for arch in arm64 x86_64; do
  lipo "$1" -thin "$arch" -output "$tmp/$arch"
  LC_ALL=C grep -aqF 'zip-9.0.5/' "$tmp/$arch"
  if LC_ALL=C grep -aqF 'zip-8.' "$tmp/$arch"; then exit 1; fi
  echo "$arch has zip 9.0.5 and no zip 8 markers"
done
