"""Two localhost-only processes per test using disposable fixture identities."""
import argparse
import asyncio
from pathlib import Path
import socket

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("base", type=Path)
parser.add_argument("--strict", action="store_true",
                    help="also require the default MsQuic listener to recover a lost first ClientHello datagram")
args = parser.parse_args()
base = args.base.resolve()


class OpeningLoss(asyncio.DatagramProtocol):
    """Drop the very first handshake datagram in the chosen direction."""
    def __init__(self, port, direction):
        self.server = ("127.0.0.1", int(port))
        self.client = None
        self.direction = direction
        self.dropped = False
        self.retries = 0
        self.source_id = None
        self.changed = False

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        upstream = address != self.server
        if upstream:
            if address[0] != "127.0.0.1" or self.client not in (None, address):
                return
            self.client = address
        elif len(data) > 6 and data[1:5] == b"\x00\x00\x00\x01":
            if data[0] & 0xf0 == 0xf0:
                self.retries += 1
            elif data[0] & 0xf0 == 0xc0:
                at = 6 + data[5]
                if at < len(data) and at + 1 + data[at] <= len(data):
                    cid = data[at + 1:at + 1 + data[at]]
                    if self.source_id is None:
                        self.source_id = cid
                    self.changed |= self.source_id != cid
        if not self.dropped and self.direction == ("up" if upstream else "down"):
            self.dropped = True
            return
        if self.client:
            self.transport.sendto(data, self.server if upstream else self.client)


async def pair(blood_server, enabled, loss=None, retry=False, repeat=False):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    children = []
    relay = None
    name = (f"Blood {'server' if blood_server else 'client'}, MsQuic DatagramReceiveEnabled={enabled}, "
            f"opening loss={loss}, force Retry={retry}, RepeatPrefix={repeat}")

    async def start(is_server):
        program = "blood" if is_server == blood_server else "mspeer"
        if program == "mspeer":
            profile = "retry" if retry else "default"
        else:
            profile = "repeat" if repeat else "normal"
        p = await asyncio.create_subprocess_exec(
            base / program, "server" if is_server else "client", port, base / "pki",
            "on" if enabled else "off", profile, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        children.append(p)
        return p

    try:
        server = await start(True)
        first = await asyncio.wait_for(server.stdout.readline(), 5)
        if first.strip() != b"ready":
            raise RuntimeError(f"{name}: start failed: {first[:500]!r}")
        if loss or retry:
            relay, gate = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: OpeningLoss(port, loss), local_addr=("127.0.0.1", 0))
            port = str(relay.get_extra_info("sockname")[1])
        await start(False)
        outputs = await asyncio.wait_for(asyncio.gather(*(p.communicate() for p in children)), 14)
        native, other = (0, 1) if blood_server else (1, 0)
        state = str(enabled).lower()
        expected = [None, None]
        expected[native] = f"PASS Blood QUIC v1 server={str(blood_server).lower()} bidi=4099 uni=4099 datagram_rx=true datagram_tx={state}"
        expected[other] = f"PASS MsQuic 2.6.5 server={str(not blood_server).lower()} bidi=4099 uni=4099 datagram_rx={state} datagram_tx=true"
        if relay:
            name += f", observed Retry={gate.retries}, Initial source CID changed={gate.changed}"
        if retry and gate.retries == 0:
            raise RuntimeError(f"{name}: no Retry observed")
        if not blood_server and loss == "up" and not retry and gate.retries:
            raise RuntimeError(f"{name}: expected a handshake without Retry")
        for i, proc in enumerate(children):
            if proc.returncode or expected[i].encode() not in outputs[i][0].splitlines():
                report = [(p.returncode, out[0][:600]) for p, out in zip(children, outputs)]
                raise RuntimeError(f"{name}: {report}")
        if loss and not gate.dropped:
            raise RuntimeError(f"{name}: no datagram dropped")
        print("PASS", name, flush=True)
    finally:
        if relay:
            relay.close()
        for child in children:
            if child.returncode is None:
                child.kill()
                await child.wait()


async def main():
    errors = []
    cases = [(role, enabled, None, False) for role in (True, False) for enabled in (True, False)]
    cases += [(True, True, "up", False), (True, True, "down", False), (False, True, "down", False)]
    cases += [(False, True, loss, True) for loss in (None, "up", "down")]
    cases += [(False, True, loss, False, True) for loss in (None, "up")]
    if args.strict:
        cases.append((False, True, "up", False))
    for case in cases:
        try:
            await pair(*case)
        except Exception as exc:
            errors.append(str(exc) or type(exc).__name__)
            print("FAIL", errors[-1], flush=True)
    if errors:
        raise SystemExit(1)


asyncio.run(main())
