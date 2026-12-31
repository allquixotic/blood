# MsQuic 2.6.5 changes its server Initial source connection ID

From the companion root on an Apple silicon Mac, run
`tools/msquic/interop.sh --reproduce` with Swift, Go 1.27.5, Python 3,
OpenSSL CLI and Homebrew OpenSSL 4. The script obtains the pinned MsQuic
library described in [the guide](../../docs/msquic.md), or uses
`MSQUIC_PREFIX`. It builds just this Swift listener and pure Go client.
No Blood code or WebTransport layer is involved.

The listener binds loopback on an ephemeral port. The quic-go v0.67.0
client verifies a freshly generated localhost certificate and logs
Initial packet numbers, CRYPTO ranges and connection IDs. Its packet
connection drops the specified outgoing datagram exactly once. No
payload is edited. A large TLS ClientHello spans two datagrams here.
Keep that split when comparing other Go or TLS versions.

1. The ordinary handshake must connect without loss.
2. With server Retry enabled, dropping either client datagram 1 or 2 must connect.
3. With the default listener, repeat each loss separately.

Expected behavior is successful recovery with one stable server Initial
SCID. On 2.6.5, the first server Initial acknowledges an incomplete
ClientHello and uses the client's original DCID as its SCID. Later
Initials have a new SCID. quic-go reports
`unexpected_source_connection_id` and times out in both cases. See
[RFC 9000 §7.2](https://www.rfc-editor.org/rfc/rfc9000.html#section-7.2).

The Python checker returns 1 only for the matching timeout with two
different IDs, 0 for healthy cases and 2 for unexpected results. Setup
errors in the shell wrapper also fail the run. Controls must pass first.
