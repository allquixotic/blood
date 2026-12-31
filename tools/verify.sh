#!/bin/bash
# Run sequentially. Several peers use the same build products and test PKI.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --strict ) ]]; then
    echo 'usage: tools/verify.sh [--strict]' >&2
    exit 2
fi
case ${PROXYGEN_HQ:-hq} in
    hq|hq-source) ;;
    *) echo 'PROXYGEN_HQ must be hq or hq-source' >&2; exit 2 ;;
esac
unset UL_WORK_SET UL_CANDIDATE UL_SNAPSHOT_WEBTRANSPORT UL_SNAPSHOT_ULQUIC UL_SNAPSHOT_ULNET
export BLOOD_NO_VERDICT_CACHE=1
python3 -B tools/webtransport/sync_codec.py --check
tools/blood all check
tools/blood all lint
for name in webtransport ulquic ulnet; do
    tools/blood "$name" test "$name" --dev
    tools/blood "$name" test "$name" --release
done
tools/net/interop.sh
tools/net/streams.sh
tools/webtransport/interop.sh
tools/browser/interop.sh
tools/quiche/interop.sh
tools/msquic/interop.sh
tools/proxygen/run.sh control
tools/proxygen/run.sh samples
tools/proxygen/run.sh "${PROXYGEN_HQ:-hq}"
if [[ ${1:-} == --strict ]]; then
    # Exercise both diagnostic suites even if one fails.
    rc=0
    tools/msquic/interop.sh --strict || rc=1
    tools/proxygen/run.sh stock || rc=1
    exit "$rc"
fi
echo 'Standard matrix complete. Use --strict for the additional loss and stock sample diagnostics.'
