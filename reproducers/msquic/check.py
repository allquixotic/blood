"""RFC 9000 section 7.2. One local handshake per process pair, without Blood."""
from pathlib import Path
import re
import selectors
import subprocess
import sys

base = Path(sys.argv[1]).resolve()


def run(mode, drop):
    print(f"listener={mode} client_datagram_dropped={drop}", flush=True)
    s = subprocess.Popen([base / "mspeer", mode], cwd=base, text=True, stdout=subprocess.PIPE)
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(s.stdout, selectors.EVENT_READ)
            if not sel.select(timeout=6):
                raise RuntimeError("MsQuic did not start")
        port = int(s.stdout.readline())
        c = subprocess.run([base / "client", str(port), "pki/ca.crt", str(drop)], cwd=base,
                           text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
        print(c.stdout, flush=True)
        if s.poll() is not None or (drop and c.stdout.count("drop client UDP") != 1):
            raise RuntimeError("wrong listener or loss setup")
        if ("server retry " in c.stdout) != (mode == "retry"):
            raise RuntimeError("unexpected Retry behavior")
        if c.returncode == 0 and "connected" in c.stdout.splitlines():
            return False
        initial = re.search(r"server initial PN=\d+ SCID=(\w+).* ACK ", c.stdout)
        next_id = re.search(r"ignored server initial SCID=(\w+).*unexpected_source_connection_id", c.stdout)
        if (mode == "default" and drop and initial and next_id and initial[1] != next_id[1]
                and "timeout" in c.stdout.lower()):
            return True
        raise RuntimeError("unexpected handshake result")
    finally:
        s.terminate()
        s.wait(timeout=5)


try:
    for mode, drop in (("default", 0), ("retry", 1), ("retry", 2)):
        run(mode, drop)
    failures = [i for i in (1, 2) if run("default", i)]
except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
    print(f"INCONCLUSIVE {exc}", file=sys.stderr)
    sys.exit(2)
if failures:
    print("REPRODUCED changing server Initial SCID after loss", failures)
    sys.exit(1)
print("PASS default and Retry controls")
