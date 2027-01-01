#!/bin/bash
# Headless engines with isolated profiles and a pinned synthetic leaf.
set -euo pipefail
cd "$(dirname "$0")/../.."
profile=--dev
if [[ ${1:-} == --release ]]; then
    profile=--release
    shift
fi
base=$PWD/build/browser
mkdir -p "$base/tmp"
export TMPDIR="$base/tmp" UV_CACHE_DIR="$base/uv" UV_NO_BUILD=1
export PLAYWRIGHT_BROWSERS_PATH="$base/browsers"
python="$base/venv/bin/python"
if [[ ! -x $python ]]; then uv venv --python 3.13 "$base/venv"; fi
uv pip install --only-binary :all: --python "$python" playwright==1.66.1
if [[ " $* " != *" --engine chrome "* ]]; then
    "$python" -B -m playwright install firefox webkit
fi
tools/test-pki.sh "$base/pki"
tools/blood browserpeer check
tools/blood browserpeer lint
tools/blood browserpeer build browserpeer.main "$profile" -o "$base/server-new"
mv "$base/server-new" "$base/server"
exec "$python" -B tests/integration/browser/run.py "$@"
