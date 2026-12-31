"""HTTP/3 binding interop. aioquic supplies only test-side QUIC/TLS, not HTTP or WT."""
import asyncio
import os
import sys

from aioquic.asyncio import QuicConnectionProtocol, connect, serve
from aioquic.quic import events
from aioquic.quic.configuration import QuicConfiguration

from bridge import BASE, Driver, PKI, free_port


class Pipe(QuicConnectionProtocol):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.queue = asyncio.Queue()
        self.handshake = asyncio.Event()
        self.dropped = False
        self.final_sizes = {}

    def quic_event_received(self, event):
        if isinstance(event, events.HandshakeCompleted):
            assert event.alpn_protocol == 'h3'
            self.handshake.set()
        elif isinstance(event, (
            events.StreamDataReceived, events.DatagramFrameReceived, events.StreamReset,
            events.StopSendingReceived, events.ConnectionTerminated,
        )):
            if isinstance(event, events.StreamReset):
                # StreamReset omits both sizes in aioquic 1.10.0. Check the
                # actual RESET_STREAM_AT and pass QUIC's final offset to Blood.
                receiver = self._quic._streams[event.stream_id].receiver
                assert receiver._reliable_size == 3
                self.final_sizes[event.stream_id] = receiver.final_size
            self.queue.put_nowait(event)

    async def write(self, w):
        if w.kind == 's':
            self._quic.send_stream_data(w.stream, w.data, end_stream=w.fin)
        elif w.kind == 'd':
            self._quic.send_datagram_frame(w.data)
        elif w.kind == 'stop':
            self._quic.stop_stream(w.stream, w.code)
        elif w.kind == 'reset':
            # aioquic already sent RESET_STREAM in response to STOP_SENDING.
            if w.stream != 0 or w.extra:
                self._quic.reset_stream_at(w.stream, w.code, w.extra)
        else:
            raise AssertionError(w)
        self.transmit()

    async def read(self):
        e = await self.queue.get()
        if os.getenv("WT_TRACE"):
            print('QUIC', str(e)[:270], flush=True)
        if isinstance(e, events.StreamDataReceived):
            await self.driver.exchange('s', e.stream_id, e.end_stream, e.data)
        elif isinstance(e, events.DatagramFrameReceived):
            # Drop a single received DATAGRAM at the transport boundary.
            # The sender must issue a fresh application update to make progress.
            if e.data == b'\x00pos' and not self.dropped:
                self.dropped = True
                return
            await self.driver.exchange('d', data=e.data)
        elif isinstance(e, events.StreamReset):
            await self.driver.exchange('reset', e.stream_id, e.error_code,
                                       self.final_sizes.pop(e.stream_id))
        elif isinstance(e, events.StopSendingReceived):
            await self.driver.exchange('stop', e.stream_id, e.error_code)
        else:
            raise AssertionError(f'unexpected QUIC event before WT close: {e}')

    async def run(self, driver):
        await self.handshake.wait()
        # A missing QUIC extension must never silently run as the pinned draft.
        if os.getenv("WT_TRACE"):
            print("TP reset, max-dgram", self._quic._remote_reset_stream_at, self._quic._remote_max_datagram_frame_size, flush=True)
        assert self._quic._remote_reset_stream_at
        assert self._quic._remote_max_datagram_frame_size >= 1153
        self.driver = driver
        driver.io = self.write
        await driver.run(self.read)
        assert self.dropped and driver.max_datagram


async def independent_peer(server, port, ready=None):
    executable = BASE/'build/work/wtpeer/out/wtgo'
    creds = ['-cert', PKI/'leaf.crt', '-key', PKI/'leaf.key'] if server else ['-ca', PKI/'ca.crt']
    proc = await asyncio.create_subprocess_exec(
        executable, '-port', str(port), '-bulk', '-edge', *creds, 'server' if server else 'client',
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        if ready is not None:
            assert await proc.stdout.readline() == f'READY h3 localhost:{port}\n'.encode()
            ready.set()
        out = await proc.stdout.read()
        assert await proc.wait() == 0 and b'PASS independent HTTP/3' in out, out
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def case(server):
    port = free_port()
    cfg = QuicConfiguration(is_client=not server, alpn_protocols=['h3'], max_datagram_frame_size=65535,
                            reliable_stream_reset=True, max_datagram_size=1200)
    cert, key, ca = PKI/'leaf.crt', PKI/'leaf.key', PKI/'ca.crt'
    async with asyncio.timeout(15), Driver('h3', server, port) as driver, asyncio.TaskGroup() as group:
        if server:
            cfg.load_cert_chain(cert, key)
            accepted = asyncio.get_running_loop().create_future()

            def connected(*a, **kw):
                pipe = Pipe(*a, **kw)
                if not accepted.done():
                    accepted.set_result(pipe)
                return pipe

            endpoint = await serve('127.0.0.1', port, configuration=cfg, create_protocol=connected)
            try:
                independent = group.create_task(independent_peer(False, port))
                pipe = await accepted
                await pipe.run(driver)
                await independent
            finally:
                endpoint.close()
        else:
            cfg.load_verify_locations(cafile=str(ca))
            cfg.server_name = 'localhost'
            ready = asyncio.Event()
            independent = group.create_task(independent_peer(True, port, ready))
            await ready.wait()
            async with connect('127.0.0.1', port, configuration=cfg, create_protocol=Pipe) as pipe:
                await pipe.run(driver)
                await independent
    print('PASS HTTP/3-16 Blood ' + ('server' if server else 'client') +
          ' vs webtransport-go over loopback QUIC, bidi + uni + loss + max DATAGRAM + RESET_STREAM_AT + close')


async def main():
    for role in sys.argv[1:] or ['client', 'server']:
        await case(role == 'server')


if __name__ == '__main__':
    asyncio.run(main())
