# Real browser clients against a native Blood listener

Run on Apple silicon with uv, the local Blood SDK and installed stable Google Chrome.

```sh
tools/browser/interop.sh
tools/browser/interop.sh --engine chrome --mode retry --repeat 3
tools/browser/interop.sh --mode direct --streams 640
```

The [runner](../tests/integration/browser/run.py) uses Playwright 1.66.1 in an isolated Python 3.13 environment. It installs the pinned Firefox and WebKit engine builds under `build/browser`. Chrome is the installed stable application at its standard Mac path, launched headlessly with a temporary profile. Its version is reported at runtime. WebKit coverage is separate from a test of the shipping Safari application.

The [page](../tests/integration/browser/client.html) opens a browser WebTransport session on a loopback secure context. The page and target use different schemes on the same host and port. Only the fresh, short-lived ECDSA leaf is pinned with [serverCertificateHashes](https://www.w3.org/TR/webtransport/#dom-webtransportoptions-servercertificatehashes). There are no changes to system trust, flags ignoring certificate errors or external test services. The [Blood listener](../tests/integration/browser/server/main.blood) uses the normal AWS-LC, QUIC and WebTransport binding and checks the Origin including the port.

| Client observed on macOS arm64 | Negotiated H3 profile | QUIC reliable-reset parameter offered |
| --- | --- | --- |
| Google Chrome 159.0.8154.113 | 02 | No |
| Playwright Firefox 162.0.1 | 02 | Yes |
| Playwright WebKit 27.2 | 07 | No |

These are observed wire choices for the tested binaries. [Google QUICHE](https://github.com/google/quiche/blob/main/quiche/quic/core/http/quic_spdy_session.cc) has multiple draft codepoints. Library support alone does not predict a browser's choice. The [standalone Google QUICHE suite](quiche.md) also exercises a Blood client. The [session guide](session.md) covers selection and required fields.

Each run includes the following modes per engine. A missing result, process failure or unexpected rejection fails the run.

- `direct` establishes a session with exact Origin matching.
- `retry` requires the server to issue a QUIC Retry and validate the returned token.
- `loss` discards exactly the first client datagram before admission.
- `retry-loss` discards exactly the first Retry response and requires a subsequent challenge.
- `reject` requires a browser handshake error, a server 403 and no established session for a mismatched Origin.

Successful cases echo four concurrent 16 KiB bidirectional streams by default, one 8 KiB unidirectional stream in each direction and three datagrams of 1, 256 and 1,024 bytes. The page verifies every byte, stream EOF and session shutdown. The server checks counts and close code 42. Loss cases interrupt startup only. They do not require retransmission of unreliable datagrams.

In a separate direct run each engine completed 640 bidirectional streams in groups of four. This transfers 10 MiB of verified bidirectional payload each way before the uni and datagram checks. The measured bidirectional phase took 5,916 ms in Chrome, 6,446 ms in Firefox and 3,055 ms in WebKit. These single development-build observations include script scheduling and verification on a shared machine. Use these observations to detect stalls. Browser rankings and deployment throughput require controlled measurements.
