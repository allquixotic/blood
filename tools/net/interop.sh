#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD/build/work/nativepeer
mkdir -p "$base/tmp" "$base/out"
export TMPDIR="$base/tmp" UV_CACHE_DIR="$base/cache/uv"
tools/test-pki.sh "$base/pki"
tools/blood nativepeer build nativepeer.main --dev -o "$base/out/nativepeer"
if [[ $(otool -L "$base/out/nativepeer" | grep -cE '(ngtcp2|libssl|libcrypto|homebrew)' || :) -ne 0 ]]; then
    echo 'Unapproved external transport dependency' >&2
    exit 1
fi
if [[ " $* " == *" --native-only "* ]]; then
    exec python3 -B tests/integration/network/run.py "$@"
fi
tools/webtransport/build-go-peer.sh
if [[ ! -x $base/python/bin/python ]]; then uv venv "$base/python"; fi
uv pip install --python "$base/python/bin/python" --only-binary :all: h2==4.4.1 hpack==4.2.0 hyperframe==6.2.1
exec "$base/python/bin/python" -B tests/integration/network/run.py "$@"
