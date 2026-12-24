#!/bin/bash
# Desktop 5.2.3–5.2.11 still invokes the sibling cursor-theme authoring CLI.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
source_commit=fc188250b4ca8549b8e61f937fdb1fb560770e86
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git init -q "$work/source"
git -C "$work/source" remote add origin https://github.com/trycua/cua.git
git -C "$work/source" fetch --quiet --depth=1 --filter=blob:none origin "$source_commit"
test "$(git -C "$work/source" rev-parse FETCH_HEAD)" = "$source_commit"
git -C "$work/source" archive FETCH_HEAD libs/cua-driver/rust | tar xf - -C "$work"
cd "$work/libs/cua-driver/rust"
git apply "$root/zip.patch"
# Stripping host proc macros on recent macOS can leave a misaligned LINKEDIT string pool.
export CARGO_PROFILE_RELEASE_STRIP=none
rustup toolchain install 1.97.1 --profile minimal --no-self-update
rustup target add --toolchain 1.97.1 aarch64-apple-darwin x86_64-apple-darwin
cargo test --target "$(rustc -Vv | awk '/^host:/ {print $2}')" --release --locked -p cursor-theme-cli
cargo build --release --locked -p cursor-theme-cli --target aarch64-apple-darwin --target x86_64-apple-darwin
lipo -create "${CARGO_TARGET_DIR:-target}"/{aarch64,x86_64}-apple-darwin/release/cua-cursor-theme -output "$root/cua-cursor-theme"
