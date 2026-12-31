#!/usr/bin/env python3
"""Resolve the latest stable FTLC release, verify its GitHub digest and install locally."""
import hashlib
import json
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "build/ftlc"
for path in ("bin", "cache", "tmp"):
    (root / path).mkdir(parents=True, exist_ok=True)
if sys.platform != "win32":
    import fcntl
    guard = (root / "install.lock").open("a")
    fcntl.flock(guard, fcntl.LOCK_EX)
dest = root / "bin" / ("ftlc.exe" if platform.system() == "Windows" else "ftlc")
stamp = root / "release"
# Setup and candidate builds always query upstream. Compiler invocations
# in a single native build share a recent check to avoid exhausting GitHub
# API limits while compiling the individual translation units.
if sys.argv[1:] == ["--ensure"]:
    if dest.is_file() and stamp.is_file() and 0 <= time.time() - stamp.stat().st_mtime < 300:
        if stamp.read_text().split()[-1:] == ["sha256:" + hashlib.sha256(dest.read_bytes()).hexdigest()]:
            sys.exit(0)
elif sys.argv[1:]:
    sys.exit("usage: tools/setup-ftlc.py [--ensure]")
asset = {("Darwin","arm64"): "ftlc-a64-macos",
         ("Linux","x86_64"): "ftlc-x64-linux",
         ("Windows","AMD64"): "ftlc-x64-windows"}[(platform.system(),platform.machine())]
def fetch(url):
    return subprocess.check_output(["curl","--proto","=https","--proto-redir","=https",
                                    "--retry","3","-fsSL",url])

release = json.loads(fetch("https://api.github.com/repos/rysana-os/ftlc/releases/latest"))
tag = release["tag_name"]
if release["draft"] or release["prerelease"] or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tag):
    raise SystemExit("Expected a stable FTLC release")
entry = next(a for a in release["assets"] if a["name"] == asset)
digest = entry["digest"]
def valid(data):
    return "sha256:" + hashlib.sha256(data).hexdigest() == digest

if not dest.is_file() or not valid(dest.read_bytes()):
    payload = fetch(f"https://github.com/rysana-os/ftlc/releases/download/{tag}/{asset}")
    if not valid(payload):
        raise SystemExit("FTLC archive digest mismatch")
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as temp:
        temp.write(payload)
        partial = Path(temp.name)
    partial.chmod(0o755)
    partial.replace(dest)
version = subprocess.check_output([dest, "--version"], text=True)
if f"ftlc {tag} " not in version:
    raise SystemExit("FTLC version mismatch")
with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
    temp.write(f"{tag} {asset} {digest}\n".encode())
Path(temp.name).replace(stamp)
print(version.splitlines()[0], digest)
