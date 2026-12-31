"""Two localhost-only processes per test using disposable fixture identities."""
import argparse
import asyncio
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("base", type=Path)
parser.add_argument("--strict", action="store_true",
                    help="also require default MsQuic to recover loss of either ClientHello datagram")
args = parser.parse_args()
base = args.base.resolve()


class OpeningLoss(asyncio.DatagramProtocol):
    """Drop at most one UDP datagram. Never modify packet contents."""
    def __init__(self, port, loss):
        self.server = ("127.0.0.1", int(port))
        self.client = None
        self.loss = loss
        self.count = {"client": 0, "server": 0}
        self.dropped = False
        self.retries = 0
        self.source_ids = []
        self.original = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        upstream = address != self.server
        if upstream:
            if address[0] != "127.0.0.1" or self.client not in (None, address):
                return
            self.client = address
            if self.original is None and len(data) > 6 and data[0] & 0xf0 == 0xc0:
                self.original = data[6:6 + data[5]].hex()
        elif len(data) > 6 and data[1:5] == b"\x00\x00\x00\x01":
            if data[0] & 0xf0 == 0xf0:
                self.retries += 1
            elif data[0] & 0xf0 == 0xc0:
                at = 6 + data[5]
                if at < len(data) and at + 1 + data[at] <= len(data):
                    cid = data[at + 1:at + 1 + data[at]].hex()
                    if cid not in self.source_ids:
                        self.source_ids.append(cid)
        sender = "client" if upstream else "server"
        self.count[sender] += 1
        if self.loss == f"{sender}-{self.count[sender]}":
            self.dropped = True
            return
        if self.client:
            self.transport.sendto(data, self.server if upstream else self.client)


async def pair(blood_server, enabled, loss=None, retry=False):
    port = "0"
    children = []
    relay = None
    name = (f"Blood {'server' if blood_server else 'client'}, MsQuic DatagramReceiveEnabled={enabled}, "
            f"opening loss={loss}, force Retry={retry}")

    async def start(is_server):
        program = "blood" if is_server == blood_server else "mspeer"
        profile = "default" if program == "mspeer" else "normal"
        if is_server and retry:
            profile = "retry"
        p = await asyncio.create_subprocess_exec(
            base / program, "server" if is_server else "client", port, base / "pki",
            "on" if enabled else "off", profile, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        children.append(p)
        return p

    try:
        server = await start(True)
        first = await asyncio.wait_for(server.stdout.readline(), 5)
        fields = first.split()
        if len(fields) != 2 or fields[0] != b"ready" or not fields[1].isdigit() or not 1 <= int(fields[1]) <= 65535:
            raise RuntimeError(f"{name}: start failed: {first[:500]!r}")
        port = fields[1].decode()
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
            name += f", observed Retry={gate.retries}, Initial SCIDs={len(gate.source_ids)}"
            if len(gate.source_ids) > 1:
                name += f", original DCID={gate.original}, server SCIDs={gate.source_ids}"
            if bool(gate.retries) != retry:
                raise RuntimeError(f"{name}: incorrect Retry behavior")
            if loss and not gate.dropped:
                raise RuntimeError(f"{name}: no datagram dropped")
        for i, proc in enumerate(children):
            if proc.returncode or expected[i].encode() not in outputs[i][0].splitlines():
                report = [(p.returncode, out[0][:600]) for p, out in zip(children, outputs)]
                raise RuntimeError(f"{name}: {report}")
        if relay and len(gate.source_ids) != 1:
            raise RuntimeError(f"{name}: expected a single server Initial SCID")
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
    cases = [(role, enabled) for role in (True, False) for enabled in (True, False)]
    cases += [(True, True, "client-1"), (True, True, "server-1"), (False, True, "server-1")]
    cases += [(role, True, loss, True) for role in (True, False)
              for loss in (None, "client-1", "server-1")]
    cases.append((False, True, "client-2", True))
    if args.strict:
        cases += [(False, True, loss) for loss in ("client-1", "client-2")]
    for case in cases:
        try:
            await pair(*case)
        except Exception as exc:
            errors.append(str(exc) or type(exc).__name__)
            print("FAIL", errors[-1], flush=True)
    if errors:
        raise SystemExit(1)


asyncio.run(main())
