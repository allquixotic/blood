#!/usr/bin/env python3
"""Select only pure integer, Huffman and static-table code from the pinned Blood tree."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "upstream-blood"
DEST = ROOT / "src/shared/webtransport/wire_codec.blood"
REV = "c28f09053cb2fdabfd3bd6ee6aa8222ad3614309"

def read(name):
    return subprocess.check_output(["git", "-C", SDK, "show", f"{REV}:{name}"]).decode()

def select(name, *ranges):
    lines = read("pkg/" + name + ".blood").splitlines()
    pieces = ["\n".join(lines[a-1:b]) for a, b in ranges]
    return f"// pkg/{name}.blood\n" + "\n\n".join(pieces).replace("pub ", "priv ").rstrip()

def generate():
    license_header = "\n".join(("// " + line).rstrip() for line in read("LICENSE").splitlines())
    parts = [
        f"// Imported by tools/webtransport/sync_codec.py from Blood {REV}.\n{license_header}\nnamespace webtransport",
        select("http/h2/hpack", (12, 18), (201, 377), (426, 481), (1053, 1055), (1059, 1146), (1909, None))
            .replace("HpackError", "Error"),
        select("http/h3/huffman", (5, 48), (58, None)),
        select("http/h3/qpack", (8, 9), (37, 56), (98, 117), (305, 389), (630, 663), (1392, None)),
        select("quic/varint", (8, 13), (25, None))
            .replace('Error.InvalidArgument { detail: "value exceeds 62-bit QUIC varint maximum" }', 'Error.Argument')
            .replace('Error.BufferTooSmall { needed: 1 }', 'Error.Truncated')
            .replace('Error.BufferTooSmall { needed: len }', 'Error.Truncated')
            .replace('Error.BufferTooSmall', 'Error.Truncated'),
        select("http/h3/frame", (14, 31)),
    ]
    return "\n\n".join(parts) + "\n"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    output = generate()
    if parser.parse_args().check:
        if DEST.read_text() != output:
            sys.exit("wire_codec.blood differs from the pinned selection")
    else:
        DEST.write_text(output)
