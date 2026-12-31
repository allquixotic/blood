"""Pass unmodified HTTP/2 octets between the Blood process and a TLS socket."""
import asyncio
import sys

from bridge import Driver, PKI
from h2_peer import HOST, Peer, check_tls, close, tls_context


async def binding(driver, reader, writer, slow):
    check_tls(writer)

    async def send(record):
        assert record.kind == 's' and record.stream == 0
        writer.write(record.data)
        await writer.drain()

    async def receive():
        data = await reader.read(7 if slow else 65536)
        if not data:
            raise EOFError('TLS closed before the session')
        await driver.exchange('s', data=data)

    driver.io = send
    await driver.run(receive)
    if driver.server:
        await close(writer)
    else:
        while data := await reader.read(65536):
            await driver.exchange('s', data=data)
        await driver.exchange('s', n=1)


async def case(server, slow):
    accepted = asyncio.get_running_loop().create_future()
    endpoint = await asyncio.start_server(
        lambda r, w: accepted.set_result((r, w)), HOST, 0,
        ssl=tls_context(cert=PKI/'leaf.crt', key=PKI/'leaf.key'),
    )
    port = endpoint.sockets[0].getsockname()[1]
    async with asyncio.timeout(15), endpoint, Driver('h2', server, port) as driver:
        client_socket = await asyncio.open_connection(
            HOST, port, ssl=tls_context(ca=PKI/'ca.crt'), server_hostname='localhost',
        )
        server_socket = await accepted
        independent = Peer(not server, port, bulk=True, strict=True, slow=slow)
        blood, hyper = (server_socket, client_socket) if server else (client_socket, server_socket)

        async def serve():
            try:
                await independent.run(*hyper)
            finally:
                await close(hyper[1])

        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(serve())
                group.create_task(binding(driver, *blood, slow))
        finally:
            await close(blood[1])
    print('PASS HTTP/2-16 Blood ' + ('server' if server else 'client') +
          ' vs hyper-h2 TLS 1.3, bidi + uni + datagram + drain + close' +
          (' (delayed and fragmented)' if slow else ''))


async def main():
    for role in sys.argv[1:] or ['client', 'server']:
        for slow in (False, True):
            await case(role == 'server', slow)


if __name__ == '__main__':
    asyncio.run(main())
