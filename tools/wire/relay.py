#!/usr/bin/env python3
"""Local test relay for opaque UDP datagrams and TCP streams. Never decrypts."""
import argparse
import asyncio
import contextlib
import errno
import json
import os
from pathlib import Path
import signal
import socket
import tempfile

HOST = "127.0.0.1"
MAX_PATHS = 128
MAX_BACKLOG = 4096
MAX_BYTES = 8 * 1024 * 1024
MAX_IDLE = 90
DIRECTIONS = ("c2s", "s2c")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, required=True, help="loopback UDP and TCP server port")
    parser.add_argument("--listen", type=int, default=0, help="loopback relay port, zero picks one")
    parser.add_argument("--drop-udp", action="store_true")
    parser.add_argument("--udp-drop-every", type=int, default=0, help="drop each Nth packet per path per direction")
    parser.add_argument("--udp-delay-ms", type=int, default=0, help="one-way datagram delay")
    parser.add_argument("--udp-reorder-every", type=int, default=0, help="delay each Nth datagram by 30 ms")
    parser.add_argument("--tcp-chunk", type=int, default=65536, help="maximum bytes per read and write")
    parser.add_argument("--tcp-delay-ms", type=int, default=0, help="one-way delay per TCP chunk")
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--stats-file", type=Path)
    args = parser.parse_args()
    if not 1 <= args.target <= 65535 or not 0 <= args.listen <= 65535 or args.target == args.listen:
        parser.error("use distinct valid target and relay ports")
    if not 1 <= args.tcp_chunk <= 65536:
        parser.error("TCP chunks must be 1 to 65536 bytes")
    if not 0 <= args.tcp_delay_ms <= 10000 or not 0 <= args.udp_delay_ms <= 10000:
        parser.error("delays must be 0 to 10000 milliseconds")
    if args.udp_drop_every < 0 or args.udp_reorder_every < 0:
        parser.error("supply nonnegative packet intervals")
    if args.ready_file and args.stats_file and args.ready_file.resolve() == args.stats_file.resolve():
        parser.error("use different files for readiness and counters")
    return args


def publish(path, record):
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as output:
        json.dump(record, output, sort_keys=True)
        output.write("\n")
    os.replace(output.name, path)


class Route:
    def __init__(self, relay, client):
        self.relay = relay
        self.client = client
        self.last = relay.loop.time()
        self.count = dict.fromkeys(DIRECTIONS, 0)
        self.newest = dict.fromkeys(DIRECTIONS, 0)
        self.connected = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        # A different local port for each client keeps their QUIC paths separate.
        self.sock.connect((HOST, relay.args.target))
        relay.loop.add_reader(self.sock, self.receive)

    def receive(self):
        for _ in range(64):
            try:
                packet = self.sock.recv(65535)
            except BlockingIOError:
                break
            except OSError:
                self.relay.stats["udp_socket_errors"] += 1
                break
            self.enqueue("s2c", packet)

    def enqueue(self, side, packet):
        self.last = self.relay.loop.time()
        self.count[side] += 1
        ordinal = self.count[side]
        args, stats = self.relay.args, self.relay.stats
        stats[f"udp_{side}_received"] += 1
        if args.drop_udp or (args.udp_drop_every and ordinal % args.udp_drop_every == 0):
            stats[f"udp_{side}_dropped"] += 1
            return
        delay = args.udp_delay_ms
        if args.udp_reorder_every and ordinal % args.udp_reorder_every == 0:
            delay += 30
        if not delay:
            self.forward(side, packet, ordinal)
            return
        if stats["udp_queued"] >= MAX_BACKLOG or stats["udp_bytes_queued"] + len(packet) > MAX_BYTES:
            stats[f"udp_{side}_dropped"] += 1
            stats["udp_overflow"] += 1
            return
        stats["udp_queued"] += 1
        stats["udp_bytes_queued"] += len(packet)
        stats["udp_peak_packets"] = max(stats["udp_peak_packets"], stats["udp_queued"])
        stats["udp_peak_bytes"] = max(stats["udp_peak_bytes"], stats["udp_bytes_queued"])
        self.relay.loop.call_later(delay / 1000, self.deliver, side, packet, ordinal)

    def deliver(self, side, packet, ordinal):
        stats = self.relay.stats
        stats["udp_queued"] -= 1
        stats["udp_bytes_queued"] -= len(packet)
        self.forward(side, packet, ordinal)

    def forward(self, side, packet, ordinal):
        stats = self.relay.stats
        try:
            if not self.connected:
                raise ConnectionError()
            if side == "c2s":
                n = self.sock.send(packet)
            else:
                n = self.relay.udp.sendto(packet, self.client)
            if n != len(packet):
                raise ConnectionError()
        except OSError:
            stats[f"udp_{side}_dropped"] += 1
            stats["udp_socket_errors"] += 1
            return
        if self.newest[side] > ordinal:
            stats[f"udp_{side}_reordered"] += 1
        self.newest[side] = max(self.newest[side], ordinal)
        stats[f"udp_{side}_forwarded"] += 1
        stats[f"udp_{side}_bytes"] += n

    def close(self):
        self.connected = False
        self.relay.loop.remove_reader(self.sock)
        self.sock.close()


def socket_reason(exc):
    """Stable labels only. Exception strings may contain local address data."""
    if isinstance(exc, asyncio.TimeoutError):
        return "timeout"
    if isinstance(exc, BrokenPipeError):
        return "pipe"
    if isinstance(exc, ConnectionResetError):
        return "reset"
    if isinstance(exc, ConnectionAbortedError):
        return "aborted"
    if exc.errno == errno.ENOTCONN:
        return "not_connected"
    return "other"


class Relay:
    def __init__(self, args):
        self.args = args
        self.loop = asyncio.get_running_loop()
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.setblocking(False)
        self.paths = {}
        self.tunnels = set()
        self.stats = dict.fromkeys((
            "udp_socket_errors", "udp_overflow", "udp_queued", "udp_bytes_queued",
            "udp_peak_packets", "udp_peak_bytes", "tcp_connections", "tcp_refused",
            "tcp_errors", "tcp_before_eof_errors", "tcp_after_eof_errors", "tcp_queued",
            "tcp_bytes_queued", "tcp_peak_chunks", "tcp_peak_bytes", "tcp_completed",
            "tcp_cancelled", "tcp_both_eof_errors",
        ), 0)
        for side in DIRECTIONS:
            for label in ("received", "forwarded", "bytes", "dropped", "reordered"):
                self.stats[f"udp_{side}_{label}"] = 0
            for label in ("chunks", "bytes", "eof", "after_eof_bytes", "unconfirmed_bytes"):
                self.stats[f"tcp_{side}_{label}"] = 0

    def receive(self):
        for _ in range(128):
            try:
                packet, client = self.udp.recvfrom(65535)
            except BlockingIOError:
                break
            except OSError:
                self.stats["udp_socket_errors"] += 1
                break
            if client[0] != HOST:
                continue
            if client not in self.paths:
                if len(self.paths) >= MAX_PATHS:
                    self.stats["udp_c2s_received"] += 1
                    self.stats["udp_c2s_dropped"] += 1
                    self.stats["udp_overflow"] += 1
                    continue
                self.paths[client] = Route(self, client)
            self.paths[client].enqueue("c2s", packet)

    async def forward(self, source, dest, side, eof, failure):
        try:
            await self.copy(source, dest, side, eof, failure)
        except (OSError, asyncio.TimeoutError) as exc:
            if "first" not in failure:
                phase = ("before", "after", "both")[len(eof)]
                failure["first"] = (side, failure[side], socket_reason(exc), phase)
            raise

    async def copy(self, source, dest, side, eof, failure):
        stats = self.stats
        while True:
            failure[side] = "read"
            data = await asyncio.wait_for(source.read(self.args.tcp_chunk), MAX_IDLE)
            if not data:
                eof.add(side)
                stats[f"tcp_{side}_eof"] += 1
                failure[side] = "finish"
                if dest.can_write_eof():
                    dest.write_eof()
                return
            # Count held chunks in both directions, excluding socket buffers.
            stats["tcp_queued"] += 1
            stats["tcp_bytes_queued"] += len(data)
            stats["tcp_peak_chunks"] = max(stats["tcp_peak_chunks"], stats["tcp_queued"])
            stats["tcp_peak_bytes"] = max(stats["tcp_peak_bytes"], stats["tcp_bytes_queued"])
            try:
                if self.args.tcp_delay_ms:
                    await asyncio.sleep(self.args.tcp_delay_ms / 1000)
                failure[side] = "write"
                dest.write(data)
                failure[side] = "drain"
                await asyncio.wait_for(dest.drain(), MAX_IDLE)
            except (OSError, asyncio.TimeoutError, asyncio.CancelledError):
                # A failed drain does not tell us how much the peer received.
                stats[f"tcp_{side}_unconfirmed_bytes"] += len(data)
                raise
            finally:
                stats["tcp_queued"] -= 1
                stats["tcp_bytes_queued"] -= len(data)
            self.stats[f"tcp_{side}_chunks"] += 1
            self.stats[f"tcp_{side}_bytes"] += len(data)
            if eof:
                self.stats[f"tcp_{side}_after_eof_bytes"] += len(data)

    async def accept(self, reader, writer):
        if len(self.tunnels) >= MAX_PATHS or writer.get_extra_info("peername")[0] != HOST:
            self.stats["tcp_refused"] += 1
            writer.close()
            return
        task = asyncio.current_task()
        self.tunnels.add(task)
        self.stats["tcp_connections"] += 1
        remote = None
        jobs = []
        eof = set()
        failure = {}
        try:
            upstream, remote = await asyncio.wait_for(asyncio.open_connection(HOST, self.args.target), 3)
            jobs = [
                asyncio.create_task(self.forward(reader, remote, "c2s", eof, failure)),
                asyncio.create_task(self.forward(upstream, writer, "s2c", eof, failure)),
            ]
            await asyncio.gather(*jobs)
        except asyncio.CancelledError:
            self.stats["tcp_cancelled"] += 1
            raise
        except (OSError, asyncio.TimeoutError) as exc:
            side, stage, reason, phase = failure.get("first", ("c2s", "connect", socket_reason(exc), "before"))
            self.stats["tcp_errors"] += 1
            self.stats["tcp_before_eof_errors" if phase == "before" else "tcp_after_eof_errors"] += 1
            if phase == "both":
                self.stats["tcp_both_eof_errors"] += 1
            key = f"tcp_error_{side}_{stage}_{reason}_{phase}"
            self.stats[key] = self.stats.get(key, 0) + 1
        else:
            self.stats["tcp_completed"] += 1
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            writer.close()
            if remote is not None:
                remote.close()
            self.tunnels.discard(task)

    def save(self):
        self.stats["udp_active"] = len(self.paths)
        self.stats["tcp_active"] = len(self.tunnels)
        publish(self.args.stats_file, self.stats)

    async def serve(self):
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            self.loop.add_signal_handler(sig, stop.set)
        server = await asyncio.start_server(self.accept, HOST, self.args.listen)
        async with server, contextlib.AsyncExitStack() as cleanup:
            cleanup.callback(self.udp.close)
            port = server.sockets[0].getsockname()[1]
            if port == self.args.target:
                raise ValueError("ephemeral port matched target")
            self.udp.bind((HOST, port))
            self.loop.add_reader(self.udp, self.receive)
            cleanup.callback(self.loop.remove_reader, self.udp)
            record = dict(host=HOST, port=port, target=self.args.target)
            self.save()
            publish(self.args.ready_file, record)
            print(json.dumps(record), flush=True)
            while not stop.is_set():
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), 1)
                for endpoint, route in list(self.paths.items()):
                    if self.loop.time() - route.last > MAX_IDLE:
                        route.close()
                        del self.paths[endpoint]
                self.save()
            server.close()
            pending = list(self.tunnels)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            self.save()
            await asyncio.gather(*self.tunnels, return_exceptions=True)
            for route in self.paths.values():
                route.close()
            self.paths.clear()
            self.save()
            print(json.dumps(self.stats, sort_keys=True), flush=True)


async def main():
    await Relay(arguments()).serve()


if __name__ == "__main__":
    asyncio.run(main())
