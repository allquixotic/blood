#!/bin/bash
# Exercise the native Blood HTTP/2 and HTTP/3 bindings over real loopback
# connections. The test I/O bridges intentionally do not exercise shipped TLS/QUIC.
set -euo pipefail
cd "$(dirname "$0")/../.."
base="$PWD/build/work/wtpeer"
suite=tests/integration/webtransport
mkdir -p "$base/out" "$base/uv-tmp"
export UV_CACHE_DIR="$base/uv" TMPDIR="$base/uv-tmp" UV_NO_BUILD=1
export WT_TEST_PKI="$base/binding-pki"
python="$base/venv/bin/python"
if ! [ -x "$python" ]; then
    uv venv --python "${PYTHON:-$(command -v python3)}" "$base/venv"
fi
uv pip install --only-binary :all: --python "$python" -r "$suite/requirements.txt"
tools/test-pki.sh "$WT_TEST_PKI"
tools/webtransport/build-go-peer.sh
tools/blood wtpeer check
tools/blood wtpeer lint
tools/blood wtpeer build wtpeer.main --dev -o "$base/out/peer"
"$python" -B "$suite/over_quic.py"
"$python" -B "$suite/over_tls.py"
"$python" -B "$suite/h3.py"
