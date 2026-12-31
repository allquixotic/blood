"""Run the compiled Blood WebTransport peer over independent, test-only I/O."""
from __future__ import annotations

import asyncio
import os
import socket
from dataclasses import dataclass
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]
BINARY = BASE / 'build/work/wtpeer/out/peer'
PKI = Path(os.environ.get('WT_TEST_PKI', BASE / 'build/work/wtpeer/pki'))
STREAM = b'attack'
DATAGRAM = b'pos'
BULK = b'room-state'
MAX_PAYLOAD = b'z' * 1149


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@dataclass
class Record:
    kind: str
    stream: int
    fin: bool
    code: int
    extra: int
    data: bytes


class Driver:
    """One connection. Feed all wire bytes unmodified to the Blood process."""
    def __init__(self, proto, server, port):
        self.proto = proto
        self.args = [BINARY, proto, 'server' if server else 'client', f'localhost:{port}']
        self.server = server
        self.opened = None
        self.connected = False
        self.closed = False
        self.draining = False
        self.datagram = False
        self.bidi = False
        self.uni = False
        self.max_datagram = False
        self.cancelled = False
        self.stream_bytes = {}
        self.io = None

    async def __aenter__(self):
        self.proc = await asyncio.create_subprocess_exec(
            *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            limit=1048576,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.proc.returncode is None:
            self.proc.stdin.close()
        try:
            async with asyncio.timeout(3):
                code = await self.proc.wait()
        except TimeoutError:
            self.proc.kill()
            await self.proc.wait()
            raise
        if not exc and code:
            raise RuntimeError(f'Blood test driver exited {code}')

    async def exchange(self, kind=None, stream=0, n=0, data=b''):
        if kind:
            payload = data.hex() or '-' if isinstance(data, bytes) else str(data)
            self.proc.stdin.write(f'{kind} {stream} {int(n)} {payload}\n'.encode('ascii'))
            await self.proc.stdin.drain()
        events = []
        while True:
            line = await self.proc.stdout.readline()
            if line == b'.\n':
                break
            if not line:
                raise RuntimeError(f'Blood driver stopped after {kind} id={stream} n={n}')
            if os.getenv("WT_TRACE"):
                print('Blood', line.decode('ascii').strip()[:260], flush=True)
            desc = line.decode('ascii').rstrip('\n').split(' ')
            if desc[0] == 'open':
                self.opened = int(desc[1])
                continue
            category, typ, sid, fin, code, extra, raw = desc
            record = Record(typ, int(sid), bool(int(fin)), int(code), int(extra), bytes.fromhex(raw))
            if category == 'event':
                events.append(record)
            else:
                assert category == 'wire'
                await self.io(record)
        for e in events:
            await self.process(e)

    async def process(self, event: Record):
        if event.kind == 'connected':
            assert event.code == 200 and not self.connected
            self.connected = True
        elif event.kind == 'datagram':
            if event.data == MAX_PAYLOAD:
                self.max_datagram = True
                return
            assert event.data == DATAGRAM
            self.datagram = True
            if self.server:
                await self.exchange('datagram', data=event.data)
        elif event.kind == 'stream':
            accrued = self.stream_bytes.setdefault(event.stream, bytearray())
            accrued.extend(event.data)
            if event.fin:
                if event.stream & 2:
                    assert accrued == BULK
                    self.uni = True
                    if self.server:
                        await self.exchange('open', n=1)
                        await self.exchange('send', self.opened, 1, bytes(accrued))
                else:
                    assert accrued == STREAM
                    self.bidi = True
                    if self.server:
                        await self.exchange('send', event.stream, 1, bytes(accrued))
        elif event.kind == 'drain':
            self.draining = True
        elif event.kind == 'reset':
            assert self.server and event.code == 77 and event.extra
            assert event.stream in self.stream_bytes and not self.stream_bytes[event.stream]
            self.cancelled = True
        elif event.kind == 'closed':
            assert event.extra and event.code == 0, event
            self.closed = True
        else:
            raise AssertionError(f'unexpected event {event}')

    async def initiate(self):
        await self.exchange('open', n=0)
        await self.exchange('send', self.opened, 1, STREAM)
        await self.exchange('open', n=1)
        await self.exchange('send', self.opened, 1, BULK)
        await self.exchange('datagram', data=DATAGRAM)

    async def run(self, read):
        await self.exchange()
        while not self.connected:
            await read()
        if not self.server:
            await self.initiate()
        retries = 0
        while not (self.datagram and self.uni and self.bidi):
            if self.server or self.datagram:
                await read()
            else:
                try:
                    async with asyncio.timeout(0.5):
                        await read()
                except TimeoutError:
                    if retries >= 3:
                        raise
                    retries += 1
                    await self.exchange('datagram', data=DATAGRAM)
        if self.proto == 'h3':
            if self.server:
                while not (self.max_datagram and self.cancelled):
                    await read()
                await self.exchange('datagram', data=MAX_PAYLOAD)
            else:
                await self.exchange('open', n=1)
                await self.exchange('send', self.opened, 0, b'keep')
                await self.exchange('abort', self.opened, 77, 4)
                await self.exchange('datagram', data=MAX_PAYLOAD)
                while not self.max_datagram:
                    await read()
        if self.server:
            while not self.closed:
                await read()
            if self.proto == 'h2':
                assert self.draining, 'no drain signal before peer closure'
        else:
            await self.exchange('drain')
            await self.exchange('close', data=b'done')
            assert self.closed
