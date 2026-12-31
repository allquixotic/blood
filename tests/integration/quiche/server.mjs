// Exercise the same external Google QUICHE binding in its HTTP/3-only server role.
import assert from "node:assert/strict";
import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {Http3Server} from "@fails-components/webtransport";

const [port, pki] = process.argv.slice(2);
const server = new Http3Server({
  host: "127.0.0.1", port: Number(port),
  secret: randomBytes(32).toString("hex"),
  cert: readFileSync(pki + "/leaf.crt", "utf8"),
  privKey: readFileSync(pki + "/leaf.key", "utf8"),
});
const incoming = server.sessionStream("/echo").getReader();
server.setRequestCallback(async (request) => {
  const headers = request.header;
  const ok = headers[":scheme"] === "https" && headers[":path"] === "/echo"
    && headers[":authority"] === "localhost:" + port && headers[":method"] === "CONNECT"
    && headers[":protocol"] === "webtransport" && headers.origin === "https://localhost:" + port;
  return {...request, path: "/echo", status: ok ? 200 : 403};
});
server.startServer();
await server.ready;
console.log("ready");
const {value: session} = await incoming.read();
await session.ready;

async function echo(readable, writable, size, expected) {
  const reader = readable.getReader();
  const writer = writable.getWriter();
  let total = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    assert(value.every(byte => byte === expected));
    total += value.length;
    await writer.write(value);
  }
  assert.equal(total, size);
  await writer.close();
}

async function bidirectional() {
  const {value} = await session.incomingBidirectionalStreams.getReader().read();
  await echo(value.readable, value.writable, 16384, 197);
}

async function unidirectional() {
  const {value} = await session.incomingUnidirectionalStreams.getReader().read();
  await echo(value, await session.createUnidirectionalStream(), 8192, 34);
}

async function datagram() {
  const {value} = await session.datagrams.readable.getReader().read();
  assert.deepEqual(value, new Uint8Array(1024));
  await session.datagrams.createWritable().getWriter().write(value);
}

await Promise.all([bidirectional(), unidirectional(), datagram()]);
assert.deepEqual(await session.closed, {closeCode: 42, reason: "done"});
console.log("verified CONNECT, Origin, payloads and close");
server.stopServer();
await server.closed;
