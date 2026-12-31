// Public Node API only. The binding opens HTTP/3 over UDP through Google QUICHE.
import assert from "node:assert/strict";
import {createHash, X509Certificate} from "node:crypto";
import {readFileSync} from "node:fs";
import {WebTransport, quicheLoaded} from "@fails-components/webtransport";
import {Http3WebTransportClient} from "@fails-components/webtransport-transport-http3-quiche";

const [port, cert, mode] = process.argv.slice(2);
assert.equal(typeof Http3WebTransportClient, "function");
const leaf = new X509Certificate(readFileSync(cert));
const pin = createHash("sha256").update(leaf.raw).digest();
await quicheLoaded;
const start = performance.now();
const session = new WebTransport("https://127.0.0.1:" + port + "/echo", {
  requireUnreliable: true,
  serverCertificateHashes: [{algorithm: "sha-256", value: Uint8Array.from(pin)}],
});
// An opening rejection also rejects closed. Observe ready first in that case.
session.closed.catch(() => {});

function payload(length, seed) {
  return Uint8Array.from({length}, (_, i) => (i * 31 + (i >>> 8) + seed) & 255);
}

async function verify(readable, data) {
  const reader = readable.getReader();
  let offset = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    assert.deepEqual(value, data.subarray(offset, offset + value.length));
    offset += value.length;
  }
  assert.equal(offset, data.length, "unexpected length at FIN");
}

async function send(writable, data) {
  const writer = writable.getWriter();
  await writer.write(data.slice());
  await writer.close();
}

async function roundTrip(seed) {
  const {writable, readable} = await session.createBidirectionalStream();
  const data = payload(16384, seed);
  await Promise.all([send(writable, data), verify(readable, data)]);
}

if (mode === "reject") {
  await assert.rejects(session.ready, {name: "WebTransportError"});
  console.log("opening rejected");
} else {
  await session.ready;
  const ready = performance.now();
  assert.equal(session.reliability, "supports-unreliable");
  await Promise.all([0, 1, 2, 3].map(roundTrip));
  const echoed = performance.now();
  const data = payload(8192, 19);
  const incoming = session.incomingUnidirectionalStreams.getReader();
  const remote = incoming.read();
  await send(await session.createUnidirectionalStream(), data);
  const stream = await remote;
  assert.equal(stream.done, false);
  await verify(stream.value, data);
  const writer = session.datagrams.createWritable().getWriter();
  const reader = session.datagrams.readable.getReader();
  for (const size of [1, 256, 1024]) {
    const ping = payload(size, 81);
    await writer.write(ping.slice());
    const reply = await reader.read();
    assert.equal(reply.done, false);
    assert.deepEqual(reply.value, ping);
  }
  session.close({closeCode: 42, reason: "done"});
  const closed = await session.closed;
  assert.deepEqual(closed, {closeCode: 42, reason: "done"});
  console.log(JSON.stringify({readyMs: Math.round(ready - start),
                              bidiMs: Math.round(echoed - ready), closed}));
}
