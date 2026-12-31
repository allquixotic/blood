"""Verify path selection on real sockets before a lease is issued."""
from __future__ import annotations

import asyncio
from contextlib import closing
import os
import socket


async def check_route(out, pki, case):
    native = out / "nativepeer"
    # Reserve UDP and TCP at the same loopback address. For fallback, leave
    # UDP bound but deliberately consume nothing. For refusals, any TCP
    # connection in the listen queue is proof of an illegal retry.
    with closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as udp, \
         closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as tcp:
        udp.bind(("127.0.0.1", 0))
        address = udp.getsockname()
        tcp.bind(address)
        port = str(address[1])
        silent = case == "blocked-udp"
        if silent:
            tcp.close()
        else:
            udp.close()
            tcp.listen(2)
            tcp.setblocking(False)
        env = {k: v for k, v in os.environ.items() if k not in ("UL_TEST_UNTRUSTED", "UL_NATIVE_AUTHORITY")}
        active = []
        async def launch(mode, role):
            child = await asyncio.create_subprocess_exec(
                native, mode, role, port, pki, "bulk", env=env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            active.append(child)
            return child
        try:
            server = await launch("h2" if silent else "h3", "server")
            assert await asyncio.wait_for(server.stdout.readline(), 5) == b"ready\n"
            if case == "certificate":
                env["UL_TEST_UNTRUSTED"] = "yes"
            elif case == "authority":
                env["UL_NATIVE_AUTHORITY"] = "wrong.invalid"
            client = await launch("auto", "client")
            log, _ = await asyncio.wait_for(client.communicate(), 8)
            (out / f"auto-{case}-client.log").write_bytes(log)
            if case in ("certificate", "authority"):
                expected = b"Certificate" if case == "certificate" else b"rejected status=405"
                assert client.returncode != 0 and expected in log, (case, log)
                assert b"path=h2" not in log and b"passed" not in log, log
            else:
                expected = b"path=h2 reason=udp-no-response" if silent else b"path=h3 reason=quic-established"
                assert client.returncode == 0 and expected in log and b"passed bidi" in log, log
            if silent:
                udp.setblocking(False)
                assert len(udp.recv(65535)) == 1200
                assert len(udp.recv(65535)) == 1200, "client never retried the lost Initial"
            else:
                try:
                    unexpected, _ = tcp.accept()
                except BlockingIOError:
                    pass
                else:
                    unexpected.close()
                    raise AssertionError(f"unexpected TCP retry in {case}")
            if case != "certificate":
                reply, _ = await asyncio.wait_for(server.communicate(), 4)
                (out / f"auto-{case}-server.log").write_bytes(reply)
                assert server.returncode == 0, reply
                assert (b"rejected status=405" if case == "authority" else b"passed bidi") in reply, reply
            print("PASS auto-" + case, flush=True)
        finally:
            for child in active:
                if child.returncode is None:
                    child.kill()
                    await child.wait()


async def routes(out, pki):
    for name in ("primary", "blocked-udp", "certificate", "authority"):
        await check_route(out, pki, name)
