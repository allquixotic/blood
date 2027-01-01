#!/usr/bin/env python3
"""Check the companion against a local checkout of the Blood package branch."""
import argparse
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def package_files(*dirs):
    files = {}
    for directory in dirs:
        for path in directory.glob("*.blood"):
            if path.name in files or path.is_symlink():
                raise SystemExit(f"unexpected package file {path}")
            source = path.read_bytes()
            if path.name == "wire_codec.blood":
                # Each tree has its own one-line note naming the pinned source.
                line, _, source = source.partition(b"\n")
                if not line.startswith(b"// ") or not line.endswith(b"c28f09053cb2fdabfd3bd6ee6aa8222ad3614309."):
                    raise SystemExit(f"unexpected codec provenance in {path}")
            files[path.name] = source
    if "package.blood" not in files:
        raise SystemExit(f"missing package in {dirs[0]}")
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood", type=Path, help="Blood checkout containing pkg/webtransport")
    args = parser.parse_args()
    local = package_files(root / "src/shared/webtransport", root / "tests/webtransport")
    peer = package_files(args.blood / "pkg/webtransport")
    diff = sorted(name for name in local.keys() | peer.keys() if local.get(name) != peer.get(name))
    if diff:
        raise SystemExit("different or missing files: " + ", ".join(diff))
    print(f"Matched {len(local)} Blood package and test files")
