"""Compatibility check for pywebtransport 0.24.1.

This peer has the draft-17 HTTP setting but lacks reliable stream reset.
Never report a successful handshake as WebTransport interoperability.
"""
import asyncio

from aioquic.asyncio import connect
from aioquic.quic.configuration import QuicConfiguration
from pywebtransport import ServerConfig, WebTransportServer

from bridge import PKI, free_port


async def main():
    port = free_port()
    server = ServerConfig(bind_host='127.0.0.1', bind_port=port,
                          certfile=str(PKI/'leaf.crt'), keyfile=str(PKI/'leaf.key'))
    cfg = QuicConfiguration(is_client=True, alpn_protocols=['h3'], server_name='localhost',
                            max_datagram_frame_size=65535, reliable_stream_reset=True)
    cfg.load_verify_locations(cafile=str(PKI/'ca.crt'))
    async with asyncio.timeout(10), WebTransportServer(config=server) as endpoint:
        await endpoint.listen()
        async with connect('127.0.0.1', port, configuration=cfg) as peer:
            assert peer._quic._remote_max_datagram_frame_size > 0
            assert not peer._quic._remote_reset_stream_at, 'refresh peer compatibility evidence'
    print('PASS pywebtransport 0.24.1 lacks required TP 0x1d, skipped CONNECT')


if __name__ == '__main__':
    asyncio.run(main())
