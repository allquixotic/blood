# Real browser clients against a native Blood listener

Run on Apple silicon with uv, the local Blood SDK and installed stable Google Chrome.

Pass `--release` first to build the Blood listener with optimizations. The default is a development build.

```sh
tools/browser/interop.sh
tools/browser/interop.sh --release --mode direct --streams 640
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

The standard four-stream case retains its eleven-second page deadline. For extended runs the page also fails after eleven seconds without a completed, fully verified bidirectional stream. The absolute deadline scales at 100 ms per stream with an eleven-second floor and a 64-second maximum. Passing requires all requested streams and the original payload, datagram, FIN and close checks. The reported completion count helps distinguish a slow run from a stalled one.

In the initial 0.0.28 direct run each engine completed 640 bidirectional streams in groups of four. This transfers 10 MiB of verified bidirectional payload each way before the uni and datagram checks. The measured bidirectional phase took 5,916 ms in Chrome, 6,446 ms in Firefox and 3,055 ms in WebKit. These single development-build observations include script scheduling and verification on a shared machine. Use these observations to detect stalls. Browser rankings and deployment throughput require controlled measurements.

During the 0.0.29 upgrade a busy Mac exceeded the original fixed eleven-second cutoff on Firefox. Progress traces showed that data was still arriving. With the updated fixture, alternating the two SDKs on Firefox completed 640 streams each time. The bidirectional phase took 8,843 and 11,446 ms on 0.0.28 and 6,555 and 8,705 ms on 0.0.29. A separate 0.0.29 pass completed on Chrome, Firefox and WebKit in 7,934, 9,949 and 2,892 ms respectively. The variable load precludes attributing timing differences to the compiler.

## Firefox datagram timeout

On 2027-01-01 the standard development and optimized matrices each passed all 15 cases on Blood 0.0.30. A separate stress comparison alternated three batches of ten Firefox 162.0.1 sessions per SDK against development builds with the same fixture, certificate and payloads.

```sh
tools/browser/interop.sh --engine firefox --mode retry-loss --repeat 10
```

Blood 0.0.29 passed 29 of 30 sessions and 0.0.30 passed 30 of 30. The failed 0.0.29 session completed the streams and reached the datagram step before the 11-second deadline. The integrated game fixture also observed this symptom on 0.0.30. WebTransport datagrams can be lost. This comparison cannot locate the loss or establish a change in its frequency. The test requires all three echoes, with no application retransmission or automatic rerun on failure.

The page reports completed writer calls as `written` and verified payloads as `echoed`. A resolved write alone does not confirm delivery. After 2.5 seconds without a session event, the listener prints its stream and datagram counts, queue blocks, expirations and QUIC losses. The runner still requires three successful writes, three byte-verified echoes and three datagrams at the listener.
