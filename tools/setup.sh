#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(uname -sm)" = "Darwin arm64" || { echo 'Mac-first development currently requires macOS arm64' >&2; exit 1; }
if [[ ! -d upstream-blood ]]; then
    git clone --depth 1 --branch v0.0.28 https://github.com/anomalyco/blood.git upstream-blood
fi
[[ $(git -C upstream-blood rev-parse HEAD) = c3b7430d145ebedb7248e0b92a86780d14c8c211 ]]
mkdir -p build/{tools,downloads,tmp,logs}
archive=blood-0.0.28-macos-arm64.tar.gz
if [[ ! -f build/downloads/$archive ]]; then
    curl -fLSs --retry 3 "https://github.com/anomalyco/blood/releases/download/v0.0.28/$archive" -o "build/downloads/$archive.part"
    mv "build/downloads/$archive.part" "build/downloads/$archive"
fi
echo "67037f4b13d6e8eacfd9f320dac2a02f9f6fe393263bed06d02ba281db2d9ee1  build/downloads/$archive" | shasum -a 256 -c -
if [[ ! -x build/tools/blood || ! -s build/tools/std-store/sysroot.k2 ]]; then
    tar -xzf "build/downloads/$archive" -C build/tools
fi
build/tools/blood --version | grep '^blood 0\.0\.28 '
export RUSTUP_HOME=$PWD/build/rust TMPDIR=$PWD/build/tmp
if ! rustup run nightly-2026-12-30 rustc --version >/dev/null 2>&1; then
    rustup toolchain install nightly-2026-12-30 --profile minimal --no-self-update
fi

python3 tools/setup-ftlc.py
