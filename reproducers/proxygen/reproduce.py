"""Local Proxygen Devious Baton regression cases. Requires no Blood code.

Exit 0 for correct behavior, 1 for the exact observed defect, 2 for an
unexpected result or failure in the matched control.
"""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time

HOST = "127.0.0.1"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def h2_frame(kind, stream, data=b"", flags=0):
    return len(data).to_bytes(3, "big") + struct.pack("!BBI", kind, flags, stream) + data


def h2_datagram(port, cert):
    """Reply to baton 244 with 245. Return the first complete DATAGRAM capsule."""
    ctx = ssl.create_default_context(cafile=str(cert))
    ctx.set_alpn_protocols(["h2"])
    # Literal HPACK fields, no Huffman or dynamic table. This request uses
    # Proxygen's compatibility settings and its WT_STREAM_WITH_FIN code.
    fields = [(":method", "CONNECT"), (":scheme", "https"),
              (":authority", f"localhost:{port}"), (":protocol", "webtransport"),
              (":path", "/webtransport/devious-baton?version=0&count=1&baton=244")]
    headers = b"".join(bytes([0, len(k)]) + k.encode() + bytes([len(v)]) + v.encode()
                       for k, v in fields)
    settings = b"".join(struct.pack("!HI", 0x2B60 + i, value) for i, value in
                        enumerate([1, 65535, 16384, 16384, 8, 8, 16384]))
    with socket.create_connection((HOST, port), timeout=10) as tcp, \
            ctx.wrap_socket(tcp, server_hostname="localhost") as tls, tls.makefile("rb") as reader:
        require(tls.selected_alpn_protocol() == "h2", "missing h2 ALPN")
        tls.sendall(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + h2_frame(4, 0, settings))
        body, accepted, replied = b"", False, False
        for _ in range(40):
            head = reader.read(9)
            require(len(head) == 9, "unexpected HTTP/2 EOF")
            kind, flags, sid = struct.unpack("!BBI", head[3:])
            data = reader.read(int.from_bytes(head[:3], "big"))
            if kind == 4 and not flags & 1:
                peer = dict(struct.iter_unpack("!HI", data))
                require(peer.get(8) == peer.get(0x2B60) == 1, "missing server settings")
                tls.sendall(h2_frame(4, 0, flags=1) + h2_frame(1, 1, headers, 4))
            elif kind == 1 and sid == 1:
                # HPACK static table index 8 is :status 200.
                require(data.startswith(b"\x88"), "expected HTTP 200")
                accepted = True
            elif kind == 0 and sid == 1:
                require(accepted and not flags & 8, "unexpected padded or early DATA")
                body += data
                if not replied:
                    # Type 0x190b4d3c, length 2004, server uni stream 3.
                    prefix = bytes.fromhex("99 0b 4d 3c 47 d4")
                    pad = bytes.fromhex("47 d0") + b"a" * 2000
                    first = prefix + b"\x03" + pad + bytes([244])
                    if len(body) < len(first):
                        continue
                    require(body.startswith(first), "unexpected initial stream or baton")
                    body = body[len(first):]
                    # Client opens bidirectional stream 0 with FIN.
                    tls.sendall(h2_frame(0, 1, prefix + b"\x00" + pad + bytes([245])))
                    replied = True
                if len(body) >= 3:
                    require(body[0] == 0 and body[1] >> 6 == 1, "expected DATAGRAM")
                    size = int.from_bytes(body[1:3], "big") & 0x3FFF
                    if len(body) >= 3 + size:
                        return body[:3 + size]
    raise RuntimeError("missing DATAGRAM")


@contextmanager
def server(exe, hq, tmp, env):
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind((HOST, 0))
        port = tcp.getsockname()[1]
        udp.bind((HOST, port))
    cmd = [exe, f"--host={HOST}", f"--port={port}", f"--h2port={port}", "--threads=1",
           "--cert=leaf.crt", "--key=leaf.key", "--logtostderr=1", "--v=3"]
    if hq:
        cmd += ["--mode=server", "--logdir="]
    log = tmp / ("hq.log" if hq else "coro.log")
    with log.open("wb") as output, subprocess.Popen(
            cmd, cwd=tmp, env=env, stdout=output, stderr=output) as child:
        try:
            deadline = time.monotonic() + 15
            while child.poll() is None and time.monotonic() < deadline:
                # These are the pinned samples' startup messages at --v=3.
                trace = log.read_text()
                ready = "HQ server started at:" if hq else "Socket max reads per event set to"
                if ready in trace and f"On VipID={HOST}:{port}" in trace:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError(f"listener failed: {log.read_text()[-400:]}")
            yield port, log
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            require(child.returncode == 0 or (hq and child.returncode == -signal.SIGINT),
                    f"unexpected server exit {child.returncode}")


def h2(args, tmp, env):
    application = bytes.fromhex("43 e8") + b"a" * 1000 + bytes([245])
    expected = bytes.fromhex("00 43 eb") + application
    for hq, exe in [(False, args.coro), (True, args.hq)]:
        with server(exe, hq, tmp, env) as (port, log):
            capsule = h2_datagram(port, tmp / "leaf.crt")
        require("Sending datagram on baton=245" in log.read_text(), "wrong datagram")
        print("H2", "HQ" if hq else "Coro", "capsule bytes", len(capsule),
              "prefix", capsule[:8].hex(" "))
        if hq and capsule == bytes.fromhex("00 43 ee") + expected:
            print("FAIL H2 HQ nested one complete DATAGRAM inside another")
            return 1
        require(capsule == expected, "unrecognized capsule or failed Coro control")
    return 0


def h3(args, tmp, env):
    # Change only the server between runs. Both peers come from the tag.
    for hq, exe in [(True, args.hq), (False, args.coro)]:
        with server(exe, hq, tmp, env) as (port, log):
            result = subprocess.run([args.client, f"--host={HOST}", f"--port={port}",
                                     "--h3", "--wait_for_settings", "--count=1",
                                     "--baton=242", "--timeout_ms=10000", "--logtostderr=1"],
                                    cwd=tmp, env=env, capture_output=True, timeout=18, text=True)
        client = result.stdout + result.stderr
        trace = log.read_text()
        require("status=200" in client and "Parsed baton=242" in client,
                f"client did not receive the first baton: {client[-400:]}")
        print("H3", "HQ" if hq else "Coro", "HTTP 200, baton 242, client exit", result.returncode)
        if not hq and result.returncode == 1 and "finished batons=0/1" in client:
            require(re.search(r"control-frame-on-request-stream .*with ingress=\n"
                              r".*00000000\s+40 41 00\b", trace) and "httpError=261" in trace,
                    "Coro failure did not match WT_STREAM preface rejection")
            print("FAIL H3 Coro rejected 40 41 00 with H3_FRAME_UNEXPECTED (0x105)")
            return 1
        require(result.returncode == 0 and "finished batons=1/1 datagrams=1" in client
                and "Parsed baton=255" in trace, "failed H3 control or unexpected result")
        print("H3 server received baton 255, client finished batons=1/1 datagrams=1")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["h2", "h3"])
    parser.add_argument("--coro", type=Path, required=True, help="unmodified DeviousBatonServer")
    parser.add_argument("--hq", type=Path, required=True, help="unmodified hq")
    parser.add_argument("--client", type=Path, help="unmodified DeviousBatonClient (H3 only)")
    parser.add_argument("--libdir", type=Path, help="optional macOS peer dylib directory")
    args = parser.parse_args()
    if args.case == "h3" and not args.client:
        parser.error("--client is required for h3")
    args.coro, args.hq = args.coro.resolve(), args.hq.resolve()
    if args.client:
        args.client = args.client.resolve()
    base = Path("build/proxygen")
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base.resolve()) as directory:
        tmp = Path(directory)
        (tmp / "cert.cnf").write_text(
            "[req]\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n"
            "[ext]\nsubjectAltName=DNS:localhost\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n")
        subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:prime256v1", "-sha256", "-days", "1",
                        "-subj", "/CN=localhost", "-config", "cert.cnf", "-keyout", "leaf.key",
                        "-out", "leaf.crt"], check=True, cwd=tmp, stdout=subprocess.DEVNULL)
        env = dict(os.environ, TMPDIR=str(tmp))
        if args.libdir:
            env["DYLD_LIBRARY_PATH"] = str(args.libdir.resolve())
        return (h2 if args.case == "h2" else h3)(args, tmp, env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, struct.error, subprocess.SubprocessError) as error:
        print("INCONCLUSIVE", error, file=sys.stderr)
        sys.exit(2)
