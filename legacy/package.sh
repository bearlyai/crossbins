#!/bin/bash
# Repack only the theme compiler in the exact archive served by driver-4-b.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
cd "$root"
case "${1:-}" in
  signed|unsigned) ;;
  *) exit 64 ;;
esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --proto '=https' --max-time 180 --retry 2 \
  https://github.com/bearlyai/crossbins/releases/download/2026-12-21-driver-4-b/cua-driver-darwin-universal.tar.gz -o "$work/original.tgz"
cd "$work"
echo '2b0987aad72304bb41570201e4ec11e493ee8a086dc3c36a01f1c6ee25174a44  original.tgz' | shasum -a 256 -c -
tar xzf original.tgz
folder=bearly-computer-use-helper-0.28.2-bearly.1-darwin-universal
mv bearly-computer-use-helper-0.28.2-darwin-universal "$folder"
app="$work/$folder/Bearly Computer Use Helper.app"
theme="$app/Contents/MacOS/cua-cursor-theme"
codesign --verify --deep --strict "$app"
requirements() {
  for file in "$app" "$theme" "$work/$folder/cua-driver"; do
    codesign -dr - "$file" 2>&1 | grep '^designated => '
  done
}
requirements > before.txt
"$root/check.sh" "$root/cua-cursor-theme"
install -m 755 "$root/cua-cursor-theme" "$theme"
if [[ "$1" == signed ]]; then
  "$root/../sign-macos.sh" legacy "$app"
  requirements > after.txt
  diff -u before.txt after.txt
  codesign --verify --deep --strict "$app"
  xcrun stapler validate "$app"
  "$root/check.sh" "$theme"
fi
archive="$root/$1-0.28.2-bearly.1.tar.gz"
COPYFILE_DISABLE=1 tar czf "$archive" "$folder"
shasum -a 256 "$archive"
