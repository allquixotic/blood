"""Two independent processes on localhost. Every positive case checks both exit statuses."""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import socket
import sys

from routes import routes

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "build/work/nativepeer"
OUT = BASE / "out"
PKI = BASE / "pki"
PEERS = Path(os.environ.get("UL_SNAPSHOT_WEBTRANSPORT", ROOT)) / "tests/integration/webtransport"
NATIVE = OUT / "nativepeer"
GO = ROOT / "build/work/wtpeer/out/wtgo"


def free_port(udp):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def command(path, role, port, native, slow, edge, aligned=False):
    if native:
        return [NATIVE, path, role, str(port), PKI, "bulk", *([edge] if edge else [])]
    if path == "h3":
        pki = ["-ca", PKI/"ca.crt"] if role == "client" else ["-cert", PKI/"leaf.crt", "-key", PKI/"leaf.key"]
        return [GO.with_name("wtgo-17") if aligned else GO, "-port", str(port), *pki, "-bulk", *(["-edge"] if edge else []), role]
    pki = ["--ca", PKI/"ca.crt"] if role == "client" else ["--cert", PKI/"leaf.crt", "--key", PKI/"leaf.key"]
    return [sys.executable, "-B", PEERS/"h2_peer.py", role, str(port), *pki, "--bulk", "--strict", *(["--slow"] if slow else [])]


class Impair(asyncio.DatagramProtocol):
    """Local UDP only. Drop first flight, reorder one pair, duplicate one packet."""
    def __init__(self, server):
        self.server = ("127.0.0.1", server)
        self.client = None
        self.sent = self.received = 0
        self.held = None

    def connection_made(self, transport):
        self.io = transport

    def datagram_received(self, data, addr):
        if addr == self.server:
            self.received += 1
            if self.received == 2:
                self.held = data
                asyncio.get_running_loop().call_later(.04, self.release)
                return
            self.io.sendto(data, self.client)
            self.release()
        elif addr[0] == "127.0.0.1" and self.client in (None, addr):
            self.client = addr
            self.sent += 1
            if self.sent == 1:
                return
            self.io.sendto(data, self.server)
            if self.sent == 5:
                self.io.sendto(data, self.server)

    def release(self):
        if self.held:
            self.io.sendto(self.held, self.client)
            self.held = None


async def pair(path, who, slow=False, impair=False, edge=False, aligned=False, version=False):
    name = "-".join([path, who, *(["control17"] if aligned else []), *(["slow"] if slow else []), *(["loss"] if impair else []), *(["edge"] if edge else [])])
    if version:
        name += "-version"
    port = free_port(path == "h3")
    tasks = {}
    transport = None
    async def start(role, target):
        cmd = command(path, role, target, who in (role, "both"), slow, ("native" if who == "both" else "go") if edge else None, aligned)
        env = dict(os.environ, UL_NATIVE_AUTHORITY=f"localhost:{port}")
        child = await asyncio.create_subprocess_exec(*cmd, cwd=ROOT, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        tasks[role] = child
        return child

    try:
        server = await start("server", port)
        ready = await asyncio.wait_for(server.stdout.readline(), 8)
        if not ready.lower().startswith(b"ready"):
            raise RuntimeError(f"{name}: server did not start: {ready!r}")
        if version:
            # Check stateless VN on the same listener that will next serve a
            # genuine stock v1 client. The probe is a synthetic long header.
            loop = asyncio.get_running_loop()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.setblocking(False)
                probe.connect(("127.0.0.1", port))
                header = bytes.fromhex("c0 faceb002 08 0102030405060708 03 091011")
                await loop.sock_sendall(probe, header.ljust(1252, bytes(1)))
                reply = await asyncio.wait_for(loop.sock_recv(probe, 2048), 2)
                expected = bytes.fromhex("00000000 03 091011 08 0102030405060708 00000001")
                if not reply or (reply[0] & 0xc0) != 0xc0 or reply[1:] != expected:
                    raise RuntimeError(f"{name}: invalid version response {reply!r}")
        target = port
        if impair:
            transport, relay = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: Impair(port), local_addr=("127.0.0.1", 0))
            target = transport.get_extra_info("sockname")[1]
        client = await start("client", target)
        logs = await asyncio.wait_for(asyncio.gather(server.communicate(), client.communicate()), 18)
        failures = []
        for (role, child), (log, _) in zip(tasks.items(), logs):
            (OUT / f"{name}-{role}.log").write_bytes(log)
            if child.returncode != 0:
                failures.append(f"{role}: {child.returncode} {log[-1000:]!r}")
            elif who in (role, "both"):
                draft = 17 if path == "h3" and (who == "both" or aligned) else 16
                expected = f"draft={draft} unreliable={str(path == 'h3').lower()}".encode()
                length = 1169 if who == "both" else 1149
                if edge and f"passed reset=77 datagram={length}".encode() not in log:
                    failures.append(f"{role}: missing partial reset or large datagram echo")
                if path == "h2" and b"received END_STREAM" not in log:
                    failures.append(f"{role}: HTTP/2 peer did not finish the CONNECT stream")
                if expected not in log or b"passed bidi datagram uni=true" not in log:
                    failures.append(f"{role}: missing negotiation or echo evidence {log!r}")
            elif b"PASS independent" not in log:
                failures.append(f"{role}: missing independent peer confirmation {log!r}")
        if failures:
            raise RuntimeError(f"{name}: " + " ".join(failures))
        if impair and (relay.sent < 5 or relay.received < 3):
            raise RuntimeError(f"{name}: impairment scenario did not run")
        print("PASS", name, flush=True)
    finally:
        if transport:
            transport.close()
        for proc in tasks.values():
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--native-only", action="store_true")
    args = parser.parse_args()
    if args.repeat <= 0:
        parser.error("repeat must be positive")
    for _ in range(args.repeat):
        await routes(OUT, PKI)
        for path in ("h3", "h2"):
            await pair(path, "both")
            if not args.native_only:
                for role in ("server", "client"):
                    await pair(path, role)
                    if path == "h2":
                        await pair(path, role, slow=True)
        if not args.native_only:
            await pair("h3", "server", version=True)
            for role in ("client", "server"):
                await pair("h3", role, aligned=True)
                await pair("h3", role, aligned=True, edge=True)
        await pair("h3", "both", impair=True)
        for role in ("both",) if args.native_only else ("both", "client", "server"):
            await pair("h3", role, edge=True)


if __name__ == "__main__":
    asyncio.run(main())
