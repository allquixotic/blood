#!/bin/bash
# The primary peer always uses the unmodified release. Keep the draft-17
# setting substitution only as a separate, explicitly named control.
set -euo pipefail
cd "$(dirname "$0")/../.."
base="$PWD/build/work/wtpeer"
mkdir -p "$base/gotmp" "$base/out"
export GOCACHE="$base/gocache" GOMODCACHE="$base/gomod" GOPATH="$base/gopath"
export GOTMPDIR="$base/gotmp" TMPDIR="$base/gotmp"
export GOWORK=off CGO_ENABLED=0 GOTOOLCHAIN=local GOMAXPROCS=3
cd tests/integration/webtransport/gopeer
go mod download
go mod verify
nice -n 8 go build -mod=readonly -trimpath -o "$base/out/wtgo" .
# A replace directive (or a local workspace) would invalidate this comparison.
go version -m "$base/out/wtgo" | awk '
    $1 == "=>" { replaced=1 }
    $1 == "dep" && $2 == "github.com/quic-go/webtransport-go" && $3 == "v0.14.0" && $4 ~ /^h1:/ { found=1 }
    END { exit !(found && !replaced) }
'
echo "Verified unmodified webtransport-go v0.14.0"
python3 - "$base" <<'PY'
import shutil
from pathlib import Path
import sys
base = Path(sys.argv[1])
source = base / "gomod/github.com/quic-go/webtransport-go@v0.14.0"
target = base / "webtransport-go-17"
if target.exists():
    target.chmod(0o700)
    for d in target.rglob("*"):
        if d.is_dir() and not d.is_symlink():
            d.chmod(0o700)
    shutil.rmtree(target)
shutil.copytree(source, target, copy_function=shutil.copyfile)
protocol = target / "protocol.go"
original = protocol.read_text()
old = "settingsWebTransportEnabled = 0x2c7cf000"
assert original.count(old) == 1
protocol.write_text(original.replace(old, "settingsWebTransportEnabled = 0x20b8933b"))
mod = Path('go.mod').read_text()
(base / 'peer.mod').write_text(mod + f'\nreplace github.com/quic-go/webtransport-go => "{target}"\n')
shutil.copyfile('go.sum', base / 'peer.sum')
PY
nice -n 8 go build -mod=readonly -modfile="$base/peer.mod" -trimpath -o "$base/out/wtgo-17" .
