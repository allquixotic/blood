#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(uname -sm)" = "Darwin arm64" || { echo 'Mac-first development currently requires macOS arm64' >&2; exit 1; }
version=0.0.29
rev=e81cbcb1b714fe58b5f7105029795fb684385674
repo=https://github.com/anomalyco/blood.git
export BLOOD_TOOLCHAIN=local
if [[ ! -d upstream-blood ]]; then
    git clone --depth 1 --branch "v$version" "$repo" upstream-blood
elif [[ $(git -C upstream-blood rev-parse HEAD) != "$rev" ]]; then
    if [[ -n $(git -C upstream-blood status --porcelain) ]] || git -C upstream-blood symbolic-ref -q HEAD >/dev/null; then
        echo "Preserving local upstream-blood checkout. Supply a clean detached checkout at $rev." >&2
        exit 1
    fi
    git -C upstream-blood fetch --depth 1 "$repo" "refs/tags/v$version:refs/tags/v$version"
    [[ $(git -C upstream-blood rev-parse 'FETCH_HEAD^{commit}') == "$rev" ]]
    git -C upstream-blood checkout --detach "$rev"
fi
[[ $(git -C upstream-blood rev-parse HEAD) == "$rev" ]]
mkdir -p build/{downloads,tmp,logs}
archive="blood-$version-macos-arm64.tar.gz"
if [[ ! -f build/downloads/$archive ]]; then
    curl -fLSs --retry 3 "https://github.com/anomalyco/blood/releases/download/v$version/$archive" -o "build/downloads/$archive.part"
    mv "build/downloads/$archive.part" "build/downloads/$archive"
fi
echo "f9d08c66232ecf20ac9b57653e9556fd1f21e956e72cae2ba7cf829e303e7e86  build/downloads/$archive" | shasum -a 256 -c -
if [[ ! -x build/tools/blood || ! -x build/tools/blood-dev || ! -s build/tools/std-store/sysroot.k2 ]] ||
   [[ $(build/tools/blood --version) != "blood $version "* ]]; then
    # Replace the entire SDK together, including its versioned standard store.
    next=$(mktemp -d build/tmp/sdk.XXXXXXXX)
    tar -xzf "build/downloads/$archive" -C "$next"
    [[ $("$next/blood" --version) == "blood $version "* && -x $next/blood-dev && -s $next/std-store/sysroot.k2 ]]
    if [[ -e build/tools ]]; then mv build/tools "$next.previous"; fi
    if ! mv "$next" build/tools; then
        if [[ -d $next.previous ]]; then mv "$next.previous" build/tools; fi
        exit 1
    fi
fi
build/tools/blood --version
export RUSTUP_HOME=$PWD/build/rust TMPDIR=$PWD/build/tmp
if ! rustup run nightly-2026-12-30 rustc --version >/dev/null 2>&1; then
    rustup toolchain install nightly-2026-12-30 --profile minimal --no-self-update
fi

python3 tools/setup-ftlc.py
