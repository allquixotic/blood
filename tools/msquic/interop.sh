#!/bin/bash
# Build only the test harness. A pinned Homebrew bottle provides the Microsoft
# library, loaded exclusively by the separate Swift peer on Apple silicon.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo 'Requires Apple silicon macOS.' >&2; exit 2; }
group=${UL_WORK_SET:-msquic}
[[ $group =~ ^[a-z][a-z0-9_-]{0,39}$ ]] || exit 2
export UL_WORK_SET="$group"
base="$PWD/build/msquic"
mkdir -p "$base/tmp"
work=$(mktemp -d "$base/tmp/run.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
export TMPDIR="$work"
if [[ -n ${MSQUIC_PREFIX:-} ]]; then
    prefix=$MSQUIC_PREFIX
else
    ossl=${MSQUIC_OPENSSL_PREFIX:-/opt/homebrew/opt/openssl@4}
    for dep in ssl crypto; do
        [[ -f "$ossl/lib/lib$dep.4.dylib" ]] || { echo "Missing $ossl/lib/lib$dep.4.dylib" >&2; exit 2; }
    done
    sha=cb8e95a3f6f045f803ead4946180b458fb8fbf49156c87696f62c1db1747ec71
    file="$base/libmsquic-2.6.5-arm64_sequoia.tar.gz"
    if [[ ! -e "$file" ]]; then
        # Public Homebrew GHCR registry anonymous download.
        curl -fsSL --retry 2 -H 'Authorization: Bearer QQ==' \
            "https://ghcr.io/v2/homebrew/core/libmsquic/blobs/sha256:$sha" -o "$work/download"
        echo "$sha  $work/download" | shasum -a 256 -c - >/dev/null
        mv "$work/download" "$file"
    fi
    echo "$sha  $file" | shasum -a 256 -c -
    tar -xzf "$file" -C "$work"
    prefix="$work/libmsquic/2.6.5"
    lib="$prefix/lib/libmsquic.2.6.5.dylib"
    chmod u+w "$lib"
    install_name_tool -id '@rpath/libmsquic.2.dylib' \
        -change '@@HOMEBREW_PREFIX@@/opt/openssl@4/lib/libssl.4.dylib' "$ossl/lib/libssl.4.dylib" \
        -change '@@HOMEBREW_PREFIX@@/opt/openssl@4/lib/libcrypto.4.dylib' "$ossl/lib/libcrypto.4.dylib" "$lib"
    codesign --force --sign - "$lib"
fi
peer=tests/integration/msquic/peer.swift
if [[ ${1:-} == --reproduce ]]; then peer=reproducers/msquic/server.swift; fi
nice -n 8 swiftc -swift-version 5 -module-cache-path "$base/clang-$group" \
    -import-objc-header "$prefix/include/msquic.h" "$peer" \
    -L "$prefix/lib" -Xlinker -rpath -Xlinker "$prefix/lib" -lmsquic -o "$work/mspeer"
tools/test-pki.sh "$work/pki"
if [[ ${1:-} == --reproduce ]]; then
    export GOWORK=off CGO_ENABLED=0 GOTOOLCHAIN=local GOMAXPROCS=2
    export GOCACHE="$base/gocache" GOMODCACHE="$base/gomod" GOPATH="$base/gopath" GOTMPDIR="$work"
    (cd reproducers/msquic && go mod download && go mod verify &&
        nice -n 10 go build -mod=readonly -trimpath -o "$work/client" .)
    python3 -B reproducers/msquic/check.py "$work"
    exit
fi
tools/blood mspeer check
tools/blood mspeer lint
tools/blood mspeer build mspeer.main --dev -o "$work/blood"
python3 -B tests/integration/msquic/run.py "$work" "$@"
