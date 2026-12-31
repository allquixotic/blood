"""Exercise Meta Devious Baton binaries over ephemeral loopback sockets."""
import argparse
import asyncio
import os
from pathlib import Path
import re
import signal
import socket
import sys

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "build/proxygen"
PKI = BASE / "pki"


def free_port():
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        port = tcp.getsockname()[1]
        udp.bind(("127.0.0.1", port))
        return port


async def pair(binding, blood, sample):
    port = free_port()
    label = f"{sample}-{binding}-blood-{blood}"
    children = {}
    hq = sample in ("hq", "hq-source")
    fixture = "hq" if hq else "control" if sample == "control" else "proxygen"

    async def start(role):
        native = blood == "both" or role == blood
        env = dict(os.environ, TMPDIR=str(BASE / "tmp"))
        if native:
            cmd = [BASE / "native", binding, role, str(port), PKI, fixture]
        else:
            env["DYLD_LIBRARY_PATH"] = str(BASE / "prefix/lib")
            exe = BASE / "apple" / ("baton" + role)
            if sample == "proxygen-v1" and role == "client":
                exe = BASE / "apple/batonclientv1"
            if sample == "hq-source":
                exe = BASE / "apple/proxygen/proxygen/httpserver/hq"
            if sample == "hq":
                exe = BASE / "mac/bin/hq"
                env["DYLD_LIBRARY_PATH"] = os.pathsep.join(
                    str(BASE / d) for d in ("hqfix", "mac/lib"))
            cmd = [exe, "--host=127.0.0.1", f"--port={port}", "--logtostderr=1"]
            if role == "server":
                cmd += [f"--cert={PKI / 'leaf.crt'}", f"--key={PKI / 'leaf.key'}",
                        "--threads=1", f"--h2port={port}", "--v=3"]
                if hq:
                    cmd += ["--mode=server", "--logdir="]
            else:
                cmd += ["--baton=242", "--count=1", "--timeout_ms=12000", "--wait_for_settings"]
                if binding == "h3":
                    cmd.append("--h3")
        child = await asyncio.create_subprocess_exec(
            *cmd, cwd=BASE, env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        children[role] = child
        return child

    async def collect(role):
        proc = children[role]
        result, _ = await proc.communicate()
        (BASE / f"{label}-{role}.log").write_bytes(result)
        # HQ's H2 thread explicitly raises SIGINT after shutdown.
        stopped = hq and role == "server" and proc.returncode == -signal.SIGINT
        if proc.returncode != 0 and not stopped:
            raise RuntimeError(f"{label} {role} exit {proc.returncode}: {result[-850:]!r}")
        if role == blood or blood == "both":
            expected = b"messages=7" if role == "server" else b"messages=8"
            if b"PASS baton " + expected + b" datagrams=1 sent=1" not in result:
                raise RuntimeError(f"{label} {role} missing baton confirmation")
        elif role == "client":
            if (b"finished batons=1/1 datagrams=1" not in result or
                    b"status=200" not in result or b"lossTimeoutExpired" in result):
                raise RuntimeError(f"{label} incomplete client run: {result[-500:]!r}")
        elif role == "server":
            received = list(map(int, re.findall(rb"Parsed baton=(\d+)", result)))
            if received != list(range(243, 256, 2)) or b"Sending datagram on baton=245" not in result:
                raise RuntimeError(f"{label} missing independent server confirmation: {received!r}")

    async def wait_listener(server):
        # Check our own child's listen sockets without opening a second
        # connection to the sample. Each server binds both sockets at start.
        while server.returncode is None:
            probe = await asyncio.create_subprocess_exec(
                "lsof", "-nP", "-a", "-p", str(server.pid), "-i", "-Fn",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await probe.communicate()
            names = out.splitlines()
            if names.count(f"n127.0.0.1:{port}".encode()) >= 2:
                return
            await asyncio.sleep(0.1)
        await collect("server")
        raise RuntimeError(f"{label} sample server exited before client")

    readers = []
    try:
        server = await start("server")
        if blood in ("client", "neither"):
            await asyncio.wait_for(wait_listener(server), 15)
        elif await asyncio.wait_for(server.stdout.readline(), 8) != b"ready\n":
            raise RuntimeError(f"{label} native server failed to start")
        readers.append(asyncio.create_task(collect("server")))
        await start("client")
        readers.append(asyncio.create_task(collect("client")))
        if blood in ("client", "neither"):
            await asyncio.wait_for(asyncio.shield(readers[1]), 20)
            server.send_signal(signal.SIGINT)
            await asyncio.wait_for(asyncio.shield(readers[0]), 8)
        else:
            await asyncio.wait_for(asyncio.gather(*map(asyncio.shield, readers)), 22)
        print("PASS", label, flush=True)
    finally:
        for proc in children.values():
            if proc.returncode is None:
                proc.kill()
        await asyncio.gather(*readers, return_exceptions=True)
        await asyncio.gather(*(proc.wait() for proc in children.values()))


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", nargs="?", default="samples",
                        choices=["samples", "hq", "hq-source", "control", "stock"])
    parser.add_argument("--route", choices=["h2", "h3"])
    parser.add_argument("--native", choices=["client", "server", "neither"])
    args = parser.parse_args()
    if args.mode == "samples":
        cases = [("h2", "client", "proxygen"), ("h2", "server", "proxygen"),
                 ("h3", "server", "proxygen-v1")]
    elif args.mode == "stock":
        # All three diagnostics run unmodified stock coroutine binaries.
        # No expected-failure logic converts errors into a passing verdict.
        cases = [("h3", role, "stock") for role in ("neither", "client", "server")]
    else:
        role = "both" if args.mode == "control" else "client"
        cases = [(binding, role, args.mode) for binding in ("h2", "h3")]
    cases = [(binding, who, sample) for binding, who, sample in cases
             if (not args.route or binding == args.route) and (not args.native or who == args.native)]
    if not cases:
        parser.error("no matching test in this mode, see docs/proxygen.md")
    failures = 0
    for binding, who, sample in cases:
        try:
            await pair(binding, who, sample)
        except Exception as exc:
            failures += 1
            print("FAIL", sample, binding, who, repr(exc), file=sys.stderr)
    return int(failures != 0)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
