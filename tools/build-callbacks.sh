#!/bin/bash
set -euo pipefail
cd "$1"
export RUSTUP_HOME=$2
version=nightly-2026-12-30
mkdir -p vendor/lib
file=vendor/lib/libulcallbacks.a
if [[ -f "$file" && "$file" -nt callbacks.rs ]]; then exit 0; fi
# Object only. No Rust runtime, crates, allocator or unwinding.
rustup run "$version" rustc --edition=2021 --crate-type lib --emit obj -C opt-level=2 -C panic=abort -Dwarnings callbacks.rs -o vendor/lib/callbacks.o
ar rcs "$file" vendor/lib/callbacks.o
