#!/bin/bash
# Independent of Blood, including build and local certificate setup.
set -euo pipefail
cd "$(dirname "$0")/../.."
case "${1:-}" in
    h2|h3) ;;
    *) echo "usage: tools/proxygen/reproduce.sh h2|h3" >&2; exit 2 ;;
esac
tools/proxygen/samples.sh reproduce || exit 2
base=build/proxygen
exec python3 -B reproducers/proxygen/reproduce.py "$1" \
    --coro "$base/apple/batonserver" --client "$base/apple/batonclient" \
    --hq "$base/apple/proxygen/proxygen/httpserver/hq" --libdir "$base/prefix/lib"
