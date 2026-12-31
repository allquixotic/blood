"""Exercise the release Google QUICHE binding and Blood in separate processes."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import select
import shutil
import socket
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "build/google-quiche"
PKI = BASE / "pki"
LOCK = ROOT / "tools/quiche/runtime.json"
BINDING = "@fails-components/webtransport-transport-http3-quiche"
MODES = ("direct", "retry", "reject", "reverse")


def extract(artifact, target, native=False):
    url = artifact["resolved"]
    archive = BASE / "archives" / url.rsplit("/", 1)[-1]
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        tmp = archive.with_suffix(".part")
        subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "3",
                        "--max-time", "90", url, "-o", tmp], check=True)
        tmp.replace(archive)
    data = archive.read_bytes()
    if native:
        verified = "sha256:" + hashlib.sha256(data).hexdigest() == artifact["digest"]
    else:
        digest = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
        verified = "sha512-" + digest == artifact["integrity"]
    if not verified:
        raise RuntimeError(f"checksum mismatch in {archive}")
    target.mkdir(parents=True, exist_ok=True)
    # The four npm archives have a package/ prefix. The release addon already
    # carries its build/Release/ path. No npm hooks or native builds are run.
    args = [] if native else ["--strip-components", "1"]
    subprocess.run(["tar", "-xzf", "-", "-C", target, *args], input=data, check=True)


def prepare(peer):
    runtime = subprocess.check_output(["node", "-p", "process.platform + '-' + process.arch"], text=True).strip()
    if runtime != "darwin-arm64":
        raise SystemExit(f"expected native Apple silicon Node.js, got {runtime}")
    lock = json.loads(LOCK.read_text())
    modules = peer / "node_modules"
    for name, artifact in lock["modules"].items():
        extract(artifact, modules / name)
    extract(lock[runtime], modules / BINDING, native=True)
    for name in ("client.mjs", "server.mjs"):
        shutil.copyfile(HERE / name, peer / name)
    version = subprocess.check_output(["node", "--version"], text=True).strip()
    print(f"{BINDING} {lock['modules'][BINDING]['version']} {runtime} Node.js {version}", flush=True)


def run(peer, mode):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    if mode == "reverse":
        listener = ["node", peer / "server.mjs", port, PKI]
        caller = [BASE / "client", port, PKI / "ca.crt"]
    else:
        profile = "node-required" if mode == "reject" else "node-quiche"
        listener = [BASE / "server", port, PKI, mode, profile]
        caller = ["node", peer / "client.mjs", port, PKI / "leaf.crt", mode]
    server = subprocess.Popen(listener, stdout=subprocess.PIPE, text=True)
    try:
        if not select.select([server.stdout], [], [], 8)[0] or server.stdout.readline().strip() != "ready":
            raise RuntimeError("loopback listener did not start")
        client = subprocess.run(caller, stdout=subprocess.PIPE, text=True, timeout=18)
        if client.returncode:
            raise RuntimeError(f"{mode}: client exited {client.returncode}, output {client.stdout}")
        output = server.communicate(timeout=5)[0].splitlines()
    finally:
        if server.poll() is None:
            server.kill()
            print(server.communicate()[0], flush=True)
    print(mode, client.stdout.strip(), *output, sep=" | ", flush=True)
    if mode == "reverse":
        ok = ("connected draft=7 unreliable=true" in client.stdout.splitlines()
              and "verified bidi=16384 uni=8192 datagram=1024" in client.stdout.splitlines()
              and "verified CONNECT, Origin, payloads and close" in output)
    elif mode == "reject":
        ok = ("opening rejected" in client.stdout.splitlines() and "rejected status=403" in output
              and not any(line.startswith("connected ") for line in output)
              and "echo finished=0 bytes=0 datagrams=0" in output)
    else:
        ok = ("connected draft=7 reset=false" in output and "close code=42" in output
              and "echo finished=5 bytes=73728 datagrams=3" in output
              and ("retry" in output) == (mode == "retry"))
    if server.returncode or not ok:
        raise RuntimeError(f"{mode}: unexpected result, listener exited {server.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    with tempfile.TemporaryDirectory(dir=BASE / "tmp") as folder:
        path = Path(folder)
        prepare(path)
        for _ in range(args.repeat):
            for selected in [args.mode] if args.mode else MODES:
                run(path, selected)
