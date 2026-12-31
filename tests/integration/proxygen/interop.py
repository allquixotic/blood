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
    children, logs = {}, {}
    hq = sample in ("hq", "hq-source", "stock-hq")
    fixture = "control" if sample == "control" else "proxygen"
    if hq and sample != "stock-hq":
        fixture = "hq"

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
            if sample in ("hq-source", "stock-hq"):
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
        result = logs.get(role, b"") + result
        logs[role] = result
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
        # Both samples log their own startup under --v=3. Wait for the
        # requested address as well as the marker to avoid a startup race.
        ready = b"HQ server started at:" if hq else b"Socket max reads per event set to"
        address = f"On VipID=127.0.0.1:{port}".encode()
        logs["server"] = b""
        while line := await server.stdout.readline():
            logs["server"] += line
            if ready in logs["server"] and address in logs["server"]:
                return
        await collect("server")
        raise RuntimeError(f"{label} sample server exited before client")

    async def exchange():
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
                # Retain both diagnostics, including the client's receipt of a
                # Version Negotiation packet after the native listener stops.
                results = await asyncio.wait_for(
                    asyncio.gather(*map(asyncio.shield, readers), return_exceptions=True), 22)
                for result in results:
                    if isinstance(result, Exception):
                        raise result
            note = " (HQ nested DATAGRAM compatibility)" if (
                b"nested DATAGRAM" in logs["client"]) else ""
            print("PASS", label + note, flush=True)
        finally:
            for proc in children.values():
                if proc.returncode is None:
                    proc.kill()
            await asyncio.gather(*readers, return_exceptions=True)
            await asyncio.gather(*(proc.wait() for proc in children.values()))
    try:
        await exchange()
    except Exception as exc:
        # Preserve strict failures. A recognizable diagnostic explains the
        # stage reached, but a missing or different failure stays unexpected.
        srv, cli = logs.get("server", b""), logs.get("client", b"")
        if sample == "stock-hq" and b"nested DATAGRAM payload=1006 expected=1003" in cli:
            raise RuntimeError("HQ H2 emitted a nested DATAGRAM, 1006 payload bytes instead of 1003") from exc
        if sample == "stock" and b"unsupported QUIC version 4207849474" in srv and (
                b"Received version negotiation packet" in cli):
            raise RuntimeError("client configuration: MVFST 0xfaceb002, no retry after a QUIC v1 offer") from exc
        if sample == "stock" and b"httpError=261" in srv and re.search(
                rb"control-frame-on-request-stream .*with ingress=\n.*00000000\s+40 41 00\b", srv):
            raise RuntimeError("Coro H3 server rejected WT_STREAM preface 40 41 00 as H3_FRAME_UNEXPECTED") from exc
        raise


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
        # No duplicate capsule accommodation or QUIC v1 connector override.
        cases = [("h2", "client", "stock-hq")]
        cases += [("h3", role, "stock") for role in ("neither", "client", "server")]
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
