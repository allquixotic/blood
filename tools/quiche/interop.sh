#!/bin/bash
# Native Google QUICHE client, pinned public Node binding. No package install hooks.
set -euo pipefail
cd "$(dirname "$0")/../.."
profile=--dev
if [[ ${1:-} == --release ]]; then
    profile=--release
    shift
fi
base=$PWD/build/google-quiche
mkdir -p "$base/tmp"
export TMPDIR="$base/tmp" UL_WORK_SET=google-quiche
tools/test-pki.sh "$base/pki"
tools/blood browserpeer check
tools/blood browserpeer lint
tools/blood browserpeer build browserpeer.main "$profile" -o "$base/server"
tools/blood gqpeer check
tools/blood gqpeer lint
tools/blood gqpeer build gqpeer.main "$profile" -o "$base/client"
exec python3 -B tests/integration/quiche/run.py "$@"
