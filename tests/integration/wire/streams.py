"""Long-lived native QUIC streams against an independent draft-16 implementation."""
import asyncio
import json
import os
from pathlib import Path
import socket
import sys

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "build/work/ulstreampeer"
EXPECTED = b"passed sent=640 received=640"


async def run(server_kind, impaired):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    client_kind = "go" if server_kind == "native" else "native"
    label = f"{server_kind}-server-{client_kind}-client" + ("-loss" if impaired else "")
    environment = dict(os.environ, UL_NATIVE_AUTHORITY=f"localhost:{port}")
    children = []
    relay = None

    async def child(*args):
        proc = await asyncio.create_subprocess_exec(*args, cwd=ROOT, env=environment,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        children.append(proc)
        return proc

    async def finish(proc, role):
        out = await proc.stdout.read()
        code = await proc.wait()
        if code or EXPECTED not in out:
            raise RuntimeError(f"{label} {role} exited {code}: {out.decode(errors='replace')}")
        return out.decode().strip()

    try:
        server = await child(BASE / "out" / server_kind, "server", str(port), BASE / "pki")
        ready = await asyncio.wait_for(server.stdout.readline(), 8)
        if not ready.startswith(b"ready"):
            raise RuntimeError(f"{label} startup failed: {ready!r}")
        target = port
        if impaired:
            relay = await child(sys.executable, "-B", ROOT / "tools/wire/relay.py", "--target", str(port),
                                "--udp-drop-every", "59", "--udp-reorder-every", "47")
            target = int(json.loads(await asyncio.wait_for(relay.stdout.readline(), 8))["port"])
        client = await child(BASE / "out" / client_kind, "client", str(target), BASE / "pki")
        replies = await asyncio.wait_for(asyncio.gather(
            finish(server, "server"), finish(client, "client"), return_exceptions=True), 55)
        errors = [str(reply) for reply in replies if isinstance(reply, Exception)]
        if errors:
            raise RuntimeError("\n".join(errors))
        native = replies[0 if server_kind == "native" else 1]
        summary = native.splitlines()[-1]
        fields = dict(item.split("=") for item in summary.split() if "=" in item)
        if int(fields["updates"]) < 1 or int(fields["initial"]) >= 640 or int(fields["limit"]) < 640:
            raise RuntimeError(f"{label} stream credit or key update missing: {summary}")
        suffix = ""
        if relay:
            relay.terminate()
            output, _ = await asyncio.wait_for(relay.communicate(), 5)
            stats = json.loads(output)
            for side in ("c2s", "s2c"):
                count = stats[f"udp_{side}_dropped"]
                if count < 10:
                    raise RuntimeError(f"{label} insufficient loss in {side}")
                suffix += f" {side}_dropped={count}"
        print(f"PASS {label} {summary}{suffix}", flush=True)
    finally:
        for proc in children:
            if proc.returncode is None:
                proc.kill()
        await asyncio.gather(*(proc.wait() for proc in children))


async def main():
    for impaired in (False, True):
        for role in ("native", "go"):
            await run(role, impaired)


if __name__ == "__main__":
    asyncio.run(main())
