#!/bin/bash
# Pure-Go peer linked only to this test. No C or C++ dependency builds.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
base=$root/build/work/ulstreampeer
cache=$root/build/work/wtpeer
mkdir -p "$base/tmp" "$base/out"
export TMPDIR="$base/tmp"
tools/test-pki.sh "$base/pki"
tools/blood ulstreampeer check
tools/blood ulstreampeer lint
tools/blood ulstreampeer build ulstreampeer.main --dev -o "$base/out/native"
tools/webtransport/build-go-peer.sh
export GOCACHE="$cache/gocache" GOMODCACHE="$cache/gomod" GOPATH="$cache/gopath"
export GOTMPDIR="$base/tmp" GOWORK=off CGO_ENABLED=0 GOTOOLCHAIN=local GOMAXPROCS=3
(
    cd tests/integration/webtransport/gopeer
    nice -n 8 go build -mod=readonly -trimpath \
        -o "$base/out/go" "$root/tests/integration/wire/echo/main.go"
)
exec python3 -B tests/integration/wire/streams.py
