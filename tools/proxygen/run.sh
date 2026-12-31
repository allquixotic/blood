#!/bin/bash
# Run the requested live peers, withholding the test compiler from Blood.
set -euo pipefail
cd "$(dirname "$0")/../.."
base="$PWD/build/proxygen"
mkdir -p "$base/tmp"
export TMPDIR="$base/tmp" UL_WORK_SET="${UL_WORK_SET:-proxygen}"
mode="${1:-samples}"
if [[ $# -gt 0 ]]; then shift; fi
case "$mode" in
    samples|hq|hq-source|control|stock) ;;
    *) echo 'usage: tools/proxygen/run.sh [samples|hq|hq-source|control|stock] [--route h2|h3] [--native client|server|neither]' >&2; exit 2;;
esac
tools/test-pki.sh "$base/pki"
tools/blood wtbaton check
tools/blood wtbaton lint
tools/blood wtbaton build wtbaton.main --dev -o "$base/native"
case "$mode" in
    samples|hq-source|stock) tools/proxygen/samples.sh "$mode" ;;
    hq)
        zip="$base/proxygen.zip"
        if [[ ! -f "$zip" ]]; then
            gh api repos/meta/proxygen/actions/artifacts/17790675038/zip > "$zip.tmp"
            mv "$zip.tmp" "$zip"
        fi
        echo "a18211152eb9ef9ff489b3762d706b794afe984af3b4576950912d939d6703aa  $zip" | shasum -a 256 -c -
        unzip -qo "$zip" 'mac/bin/hq' 'mac/lib/*' -d "$base"
        python3 -B tools/proxygen/bottles.py --hq
        ;;
esac
exec python3 -B tests/integration/proxygen/interop.py "$mode" "$@"
