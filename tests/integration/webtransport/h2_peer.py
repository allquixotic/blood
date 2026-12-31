#!/usr/bin/env python3
"""Loopback-only HTTP/2 draft-16 test peer using hyper-h2, Python TLS, and
an independent Capsule Protocol implementation. No Blood or translated frames.
"""
from __future__ import annotations

import argparse
import asyncio
import ssl
from pathlib import Path

from h2 import events
from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.settings import SettingCodes

HOST = '127.0.0.1'
DATAGRAM, DRAIN, CLOSE = 0, 0x78AE, 0x2843
STREAM, FIN = 0x190B4D3C, 0x190B4D3B
MAX_BIDI, MAX_UNI = 0x190B4D3F, 0x190B4D40
WT_ENABLED = 0x2B67
LIMITS = {0x2B61: 262144, 0x2B62: 65536, 0x2B63: 65536, 0x2B66: 65536,
          0x2B64: 16, 0x2B65: 16}
DGRAM = b'pos'
BIDI = b'attack'
BULK = b'room-state'


def varint(value):
    for tag, size in enumerate((1, 2, 4, 8)):
        bits = 8 * size - 2
        if 0 <= value < (1 << bits):
            return ((tag << bits) | value).to_bytes(size, 'big')
    raise ValueError(value)


def integer(data, pos=0):
    end = pos + (1 << (data[pos] >> 6))
    if end > len(data):
        raise IndexError
    mask = (1 << (8 * (end - pos) - 2)) - 1
    return int.from_bytes(data[pos:end], 'big') & mask, end


def pack(kind, body=b''):
    return varint(kind) + varint(len(body)) + body


def unpack(buffer):
    while buffer:
        try:
            kind, pos = integer(buffer)
            length, pos = integer(buffer, pos)
        except IndexError:
            break
        assert length <= 1 << 20
        end = pos + length
        if end > len(buffer):
            break
        body = bytes(buffer[pos:end])
        del buffer[:end]
        yield kind, body


def tls_context(*, ca=None, cert=None, key=None):
    if ca is None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
    else:
        ctx = ssl.create_default_context(cafile=str(ca))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(['h2'])
    return ctx


def check_tls(writer):
    secured = writer.get_extra_info('ssl_object')
    assert secured.version() == 'TLSv1.3'
    assert secured.selected_alpn_protocol() == 'h2'


async def close(writer):
    writer.close()
    await writer.wait_closed()


class Peer:
    def __init__(self, server, port, *, bulk=False, slow=False, strict=False):
        self.server = server
        self.port = port
        self.bulk = bulk
        self.slow = slow
        self.strict = strict
        self.conn = H2Connection(config=H2Configuration(
            client_side=not server, header_encoding='utf-8'))
        self.sid = None
        self.connected = False
        self.finished = set()
        self.streams = {}
        self.datagram = False
        self.draining = False
        self.close_message = None
        self.sent_close = False
        self.done = False
        self.capsules = bytearray()

    @property
    def target(self):
        return {
            ':method': 'CONNECT', ':protocol': 'webtransport',
            ':authority': f'localhost:{self.port}', ':scheme': 'https', ':path': '/game',
        }

    def send(self, kind, data=b'', *, end=False):
        frame = pack(kind, data)
        # A capsule can span multiple HTTP/2 DATA frames.
        chunk = 3 if self.slow else self.conn.max_outbound_frame_size
        for pos in range(0, len(frame), chunk):
            self.conn.send_data(self.sid, frame[pos:pos + chunk],
                                end_stream=end and pos + chunk >= len(frame))

    def capsule(self, kind, body):
        assert self.connected and self.close_message is None
        if kind == DATAGRAM:
            if self.server:
                self.send(DATAGRAM, body)
            else:
                assert body == DGRAM
            self.datagram = True
        elif kind in (FIN, STREAM):
            stream, pos = integer(body)
            assert stream not in self.finished
            assert stream == 0 or (self.bulk and stream == (2 if self.server else 3))
            buf = self.streams.setdefault(stream, bytearray())
            buf.extend(body[pos:])
            assert len(buf) <= 65536
            if kind == FIN:
                self.finished.add(stream)
                if self.server:
                    self.send(FIN, varint(3 if stream else 0) + buf)
                else:
                    assert buf == (BULK if stream else BIDI)
        elif kind in (MAX_BIDI, MAX_UNI):
            n, end = integer(body)
            assert end == len(body) and n >= 1
        elif kind == DRAIN:
            assert not body
            self.draining = True
        elif kind == CLOSE:
            assert 4 <= len(body) <= 1028
            self.close_message = (int.from_bytes(body[:4], 'big'), body[4:].decode('utf-8'))
        else:
            raise AssertionError(f'unexpected capsule {kind:#x}')

    def complete(self):
        return self.datagram and 0 in self.finished and (
            not self.bulk or (2 if self.server else 3) in self.finished
        )

    def event(self, e):
        if isinstance(e, events.RemoteSettingsChanged):
            settings = self.conn.remote_settings
            if not self.server and self.sid is None and settings.get(WT_ENABLED) == 1:
                assert settings[SettingCodes.ENABLE_CONNECT_PROTOCOL] == 1
                assert all(settings.get(key, 0) for key in LIMITS)
                self.sid = self.conn.get_next_available_stream_id()
                self.conn.send_headers(self.sid, list(self.target.items()))
        elif isinstance(e, events.RequestReceived):
            assert self.server and self.sid is None and not e.stream_ended
            assert all(self.conn.remote_settings.get(key, 0) for key in LIMITS)
            fields = dict(e.headers)
            assert all(fields.get(k) == v for k, v in self.target.items()), fields
            self.sid = e.stream_id
            self.conn.send_headers(self.sid, [(':status', '200')])
            self.connected = True
        elif isinstance(e, events.ResponseReceived):
            assert not self.server and e.stream_id == self.sid and not e.stream_ended
            assert dict(e.headers)[':status'] == '200'
            self.connected = True
            if self.slow:
                self.send(STREAM, varint(0) + BIDI[:2])
            self.send(DATAGRAM, DGRAM)
            if self.bulk:
                self.send(FIN, varint(2) + BULK)
            self.send(FIN, varint(0) + (BIDI[2:] if self.slow else BIDI))
        elif isinstance(e, events.DataReceived):
            assert e.stream_id == self.sid
            self.conn.acknowledge_received_data(e.flow_controlled_length, e.stream_id)
            self.capsules.extend(e.data)
            for kind, body in unpack(self.capsules):
                self.capsule(kind, body)
        elif isinstance(e, events.StreamEnded):
            assert e.stream_id == self.sid and self.complete() and not self.capsules
            if self.server:
                if self.strict:
                    assert self.draining and self.close_message == (0, 'done')
                self.conn.end_stream(self.sid)
            self.done = True
        elif isinstance(e, (events.StreamReset, events.ConnectionTerminated)):
            raise AssertionError(e)

    async def run(self, reader, writer):
        check_tls(writer)
        self.conn.initiate_connection()
        params = dict(LIMITS)
        if self.server:
            params.update({SettingCodes.ENABLE_CONNECT_PROTOCOL: 1, WT_ENABLED: 1})
        self.conn.update_settings(params)
        while True:
            out = self.conn.data_to_send()
            if out:
                if self.slow:
                    await asyncio.sleep(0.02)
                writer.write(out)
                await writer.drain()
            if self.done:
                break
            data = await reader.read(65536)
            if not data:
                break
            for event in self.conn.receive_data(data):
                self.event(event)
            if not self.server and self.complete() and not self.sent_close:
                self.send(DRAIN)
                self.send(CLOSE, b'\0\0\0\0done', end=True)
                self.sent_close = True
        assert self.complete() and not self.capsules
        if self.strict:
            assert self.done, 'missing HTTP/2 END_STREAM'


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=('client', 'server'))
    parser.add_argument('port', type=int)
    parser.add_argument('--cert', type=Path)
    parser.add_argument('--key', type=Path)
    parser.add_argument('--ca', type=Path)
    parser.add_argument('--bulk', action='store_true')
    parser.add_argument('--slow', action='store_true')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--timeout', type=float, default=30)
    args = parser.parse_args()
    server = args.role == 'server'
    peer = Peer(server, args.port, bulk=args.bulk, slow=args.slow, strict=args.strict)
    async with asyncio.timeout(args.timeout):
        if server:
            if not args.cert or not args.key:
                parser.error('--cert and --key are required')
            ready = asyncio.get_running_loop().create_future()
            endpoint = await asyncio.start_server(
                lambda r, w: ready.set_result((r, w)), HOST, args.port,
                ssl=tls_context(cert=args.cert, key=args.key),
            )
            try:
                print(f'READY h2 localhost:{args.port}', flush=True)
                reader, writer = await ready
            finally:
                endpoint.close()
        else:
            if not args.ca:
                parser.error('--ca is required')
            reader, writer = await asyncio.open_connection(
                HOST, args.port, ssl=tls_context(ca=args.ca), server_hostname='localhost',
            )
        try:
            await peer.run(reader, writer)
        finally:
            await close(writer)
            if server:
                await endpoint.wait_closed()
    print(f'PASS independent HTTP/2 {args.role}')


if __name__ == '__main__':
    asyncio.run(main())
