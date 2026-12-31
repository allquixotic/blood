"""Stage public arm64 Golden Gate Homebrew bottles for the test peer only."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

BASE = Path(__file__).resolve().parents[2] / "build/proxygen"
PREFIX = BASE / "prefix"
CACHE = BASE / "bottles"


def bottle(name, digest):
    target = CACHE / f"{digest}.tar.gz"
    archive = target
    if not target.is_file():
        # Anonymous pull of a public Homebrew bottle by content digest.
        repo = "homebrew/core/" + name.replace("@", "/")
        auth = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{repo}:pull"
        with urlopen(auth, timeout=30) as response:
            grant = json.load(response)["token"]
        req = Request(f"https://ghcr.io/v2/{repo}/blobs/sha256:{digest}")
        req.add_unredirected_header("Authorization", f"Bearer {grant}")
        archive = target.with_suffix(".part")
        with urlopen(req, timeout=120) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    sha = hashlib.sha256()
    with archive.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
    if sha.hexdigest() != digest:
        raise SystemExit(f"unexpected {name} download, check {archive}")
    if archive != target:
        archive.replace(target)
    return target


def link(src, dst):
    if not dst.is_symlink() and not dst.exists():
        dst.symlink_to(src)


def prepare(name, version, archive):
    root = PREFIX / "Cellar" / name / version
    if not root.exists():
        with tempfile.TemporaryDirectory(dir=PREFIX) as scratch:
            subprocess.run(["tar", "-xzf", archive, "-C", scratch], check=True)
            root.parent.mkdir(exist_ok=True)
            (Path(scratch) / name / version).rename(root)
    opt = PREFIX / "opt" / name
    link(root, opt)
    for sub in ("lib", "include", "bin"):
        for item in (opt / sub).glob("*"):
            if item.name not in ("cmake", "pkgconfig"):
                link(item, PREFIX / sub / item.name)

    # Resolve dependencies in the private extraction. Let Clang find the
    # selected SDK's libc++ headers before any C headers in the bottle SDK.
    for file in (opt / "lib/cmake").rglob("*.cmake"):
        original = file.read_text()
        updated = original.replace("@@HOMEBREW_PREFIX@@", str(PREFIX))
        updated = updated.replace("@@HOMEBREW_CELLAR@@", str(PREFIX / "Cellar"))
        updated = re.sub(r";/Library/Developer/CommandLineTools/SDKs/[^/]+/usr/include", "", updated)
        if "/Library/Developer/CommandLineTools/SDKs/" in updated:
            sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
            updated = re.sub(r"/Library/Developer/CommandLineTools/SDKs/[^/]+/usr/lib/", sdk + "/usr/lib/", updated)
        if original != updated:
            file.chmod(0o644)
            file.write_text(updated)


def main():
    for d in (CACHE, BASE / "hqfix", *(PREFIX / s for s in ("Cellar", "opt", "lib", "include", "bin"))):
        d.mkdir(parents=True, exist_ok=True)
    hq = sys.argv[1:] == ["--hq"]
    for row in Path(__file__).with_name("bottles.lock").read_text().splitlines():
        name, version, digest = row.split()
        if hq and name not in ("glog", "openssl@4"):
            continue
        print("Verifying", name, version, flush=True)
        prepare(name, version, bottle(name, digest))
    if hq:
        for lib in ("libglog.2.dylib", "libssl.4.dylib", "libcrypto.4.dylib"):
            link(PREFIX / "lib" / lib, BASE / "hqfix" / lib)


if __name__ == "__main__":
    main()
