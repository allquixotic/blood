# Using the session engine

`webtransport` is a capability-free Blood package. The application supplies a transport that has completed TLS 1.3 authentication and selected ALPN `h3` or `h2`. Each connection owns a single session. A server can have independent connections in progress concurrently. Session pooling on a single connection is outside this profile.

## Negotiation

- HTTP/3 uses extended CONNECT, QPACK with zero dynamic table capacity, HTTP Datagrams, QUIC DATAGRAM and bilateral RESET_STREAM_AT. The driver supplies the negotiated datagram budget and reset capability. Both sides advertise the supported draft IDs. The highest mutual setting wins, regardless of order, according to [draft 17 §7.1](https://datatracker.ietf.org/doc/html/draft-ietf-webtrans-http3-17#section-7.1).
- HTTP/2 uses extended CONNECT, HPACK and capsules on a single reliable TCP stream. A DATAGRAM capsule can wait behind earlier bytes. The server chooses one encoding in its initial settings. The client fixes its choice before sending CONNECT and ignores later attempts to change the encoding.
- `Config.profile` defaults to `.Auto`. For H3 this supports both [draft 17](https://datatracker.ietf.org/doc/html/draft-ietf-webtrans-http3-17) (`0x20b8933b`) and [draft 16](https://datatracker.ietf.org/doc/html/draft-ietf-webtrans-http3-16) (`0x2c7cf000`). Use `.Current` or `.Previous` to restrict the negotiation to one. Only the older H3 profile also accepts the earlier CONNECT token `webtransport` alongside `webtransport-h3`.
- An H2 server defaults to [draft 16](https://datatracker.ietf.org/doc/html/draft-ietf-webtrans-http2-16), setting `0x2b67` and FIN tag `0x190b4d3b`. Use `.Previous` on a dedicated Proxygen H2 listener for `0x2b60` and FIN tag `0x190b4d3c`. An Auto client maps this older ID to Proxygen's encoding. Other implementations using the older setting with different FIN semantics need their own profile. No request bytes distinguish the two H2 server choices reliably.
- `.Proxygen` is a dedicated H3 server exception for the pinned Devious Baton client. A client omitting both WT settings must still send DATAGRAM support, all three WT limits with at least one nonzero value and the earlier CONNECT token. Explicitly disabled settings cannot trigger this mode. The ordinary H3 profiles require positive advertisement. Check `negotiated().profile` as well as `draft`. A zero draft reports a nonstandard profile and never implies draft conformance.

## Driver contract

1. Create `Session.new(Config { ... })`. Supply the exact HTTPS authority and path. Validate certificates independently of routing. For browser endpoints configure the allowed Origin and require its presence. An empty allowlist rejects any supplied Origin. Leave the optional application protocol empty only when no protocol selection is required.
2. Drain `take_output()` initially and after every input or application operation. H3 wire records describe reliable stream bytes, DATAGRAM, STOP_SENDING or RESET_STREAM_AT. Include the association prefix in the guaranteed reset offset. H2 produces ordered TLS plaintext on ID zero. Retain reliable output until the transport accepts it.
3. Feed ordered plaintext through `receive(id, data, fin)`, using H3 stream IDs or H2 ID zero. Deliver H3 datagrams, STOP_SENDING and resets through the matching receive methods. Pass a reset only after delivery of its guaranteed prefix. Terminal errors end the session. Drain best-effort shutdown output before closing the appropriate connection or stream.
4. Drain `take_events()`. On Connected, inspect `negotiated()` for the selected peer limits, maximum payload and reliability. Stream events may begin with empty data. Preserve FIN even with empty payloads. A local close event and a peer FIN are distinct.
5. Use `open_stream(uni)`, `send(id, data, fin)` and `datagram(data)` for application traffic. On Blocked, drain queued output and retry reliable payloads after credit returns. The sender queues at most one data or stream-count blocked notice per exhausted grant. Fresh datagrams can replace stale ones before submission. H3 DATAGRAM frames are never retransmitted. Wait for the peer FIN or a bounded deadline during shutdown.

Header blocks are bounded at 16 KiB. Frame or capsule bodies are bounded at 128 KiB. Output and event queues are individually bounded at 1 MiB and 2,048 records. At most 256 live stream records are retained. Test the actual workload against these limits.

## Tests and native driver

Run `blood test pkg/webtransport` to exercise the plaintext session and protocol fixtures. No external service is required. The [native companion](https://github.com/allquixotic/blood/tree/feature/webtransport-interop) contains the separately built AWS-LC callback bridge, Blood QUIC driver, loopback test peers and release-specific interoperability results. The pure session package has no ambient socket access or TLS provider.
