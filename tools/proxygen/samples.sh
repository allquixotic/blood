#!/bin/bash
# Apple Clang is authorized only for these unmodified upstream test peers.
set -euo pipefail
cd "$(dirname "$0")/../.."
tools_dir="$PWD/tools/proxygen"
mkdir -p build/proxygen/{tmp,peer-cmake}
cd build/proxygen
export TMPDIR="$PWD/tmp"
if [[ ! -d src/.git ]]; then
    git clone --depth=1 --single-branch --branch v2026.12.28.00 https://github.com/meta/proxygen.git src
fi
[[ "$(git -C src rev-parse HEAD)" == b3851f54cab115d70b00858694027766ae8174a2 ]] &&
    [[ -z "$(git -C src status --porcelain)" ]] || { echo "Expected a clean pinned Proxygen tree" >&2; exit 1; }
python3 -B "$tools_dir/bottles.py"
cmp -s "$tools_dir/CMakeLists.txt" peer-cmake/CMakeLists.txt || cp "$tools_dir/CMakeLists.txt" peer-cmake/
export CC=/usr/bin/clang CXX=/usr/bin/clang++
export CMAKE_PREFIX_PATH="$(printf '%s:' "$PWD"/prefix/opt/*)"
export PKG_CONFIG_PATH="$(printf '%s:' "$PWD"/prefix/opt/*/lib/pkgconfig)"
export DYLD_LIBRARY_PATH="$PWD/prefix/lib"
export CFLAGS="-I$PWD/prefix/include" CXXFLAGS="-I$PWD/prefix/include"
cmake -G Ninja -S peer-cmake -B apple -DCMAKE_CXX_STANDARD=20 -DCMAKE_BUILD_TYPE=Release \
    '-DCMAKE_CXX_FLAGS_RELEASE=-O0 -DNDEBUG -w' -DOPENSSL_ROOT_DIR="$PWD/prefix/opt/openssl@4" \
    -DBUILD_TESTS=OFF -DBUILD_SAMPLES=ON
targets=(batonserver batonclient)
if [[ "${1:-samples}" == samples ]]; then targets+=(batonclientv1); fi
if [[ "${1:-samples}" == hq-source ]]; then targets=(hq); fi
if [[ "${1:-samples}" == stock || "${1:-samples}" == reproduce ]]; then targets+=(hq); fi
nice -n 12 ninja -j "${PROXYGEN_JOBS:-3}" -C apple "${targets[@]}"
if [[ "${1:-samples}" == reproduce ]]; then exit 0; fi
f=src/proxygen/lib/http/codec/webtransport
SDKROOT="$(xcrun --show-sdk-path)" nice -n 12 "$CXX" \
    -I"$PWD/prefix/include" -I"$PWD/src" -I"$PWD/apple/proxygen/generated" \
    -DGLOG_USE_GLOG_EXPORT -std=c++20 -O0 -DNDEBUG -w \
    "$f/WebTransportFramer.cpp" "$f/test/WebTransportFramerTest.cpp" \
    -L"$PWD/prefix/lib" -lfolly -lmvfst -lfmt -lglog -lgflags -lgtest_main -lgtest -o framer-apple
./framer-apple
