# Release interoperability on macOS arm64

This is a local loopback report for Blood v0.0.30 and its AWS-LC provider. All certificates and payloads were generated for this suite. No system trust root was changed. The peer versions below were the latest stable releases when checked on 2026-12-31. Build scripts pin them so a later release cannot silently move the test baseline.

## Toolchain

The [0.0.30 release](https://github.com/anomalyco/blood/releases/tag/v0.0.30) tightens checking of borrowed inline storage and raises the compiler minimum on macOS arm64. The public library signatures are unchanged. On this Mac, Apple Clang 21 meets the new requirement. The migration preview changed only the workspace toolchain pin. The first signature query regenerated the staged lock and produced the same output as the next query.

The standalone workspace uses local Blood packages. Its native driver pins the same AWS-LC 5.19.0-1 archives as the SDK on the supported targets. Regenerating the HTTP and QUIC codecs changed only the source revision. The package and companion match across all 19 Blood source, manifest and test files after accounting for their different provenance comments.

On 2027-01-01 both development and release builds passed all 77 session tests in each tree. The package linter still advises replacing two pairs of boolean parameters in imported QPACK code. Both build modes passed the 15 browser cases and all four standalone Google QUICHE modes. The optimized builds also completed two rounds of QUICHE and a 640-stream transfer on each of Chrome, Firefox and WebKit. Run these after setup to repeat the optimized checks.

```sh
tools/browser/interop.sh --release
tools/browser/interop.sh --release --mode direct --streams 640
tools/quiche/interop.sh --release --repeat 2
```

## What changed

The initial H3 implementation required a draft-17 SETTINGS number. Both roles failed to open with stock webtransport-go v0.14.0. A local substitution in the Go dependency had masked that difference. Blood now advertises both supported numbers and records the negotiated profile. By default two Blood endpoints still select 17. The unmodified Go release selects 16. A modified peer remains only as a named control. The H2 implementation distinguishes the two FIN encodings at CONNECT. Blocked writers emit one advisory capsule per exhausted grant.

The session tests grew from 24 to 77. Of the 53 additions, 31 derive from Go, 12 from Proxygen and ten exercise deployment profiles, negotiation, reset semantics and Origin validation. The QUIC tests add eight Microsoft scenarios, a regression for the observed connection ID change, one startup policy case, two Retry cases and two version negotiation cases. The suites retain their respective upstream license notices. These are behavioral ports of relevant cases. They do not reproduce every upstream test or claim certification.

## Tested boundaries

| Layer | Proof | Scope |
| --- | --- | --- |
| Session engine | 77 passed in development and release builds | HTTP/2 and HTTP/3 plaintext, CONNECT, headers, flow control, stream association, close, datagrams, fragmentation and error paths. Includes five interleaved connections. |
| Standalone native driver | 57 QUIC and 5 binding tests passed in both builds | AWS-LC, QUIC packet delivery, stream credit, unreliable data, loss recovery, connection IDs, routing and backpressure. |
| Native loopback | 21 cases passed with `tools/net/interop.sh` | Independent Go H3 and hyper-h2 peers, same-implementation controls, certificate and authority failures, fallback, version negotiation, reset and payload edges. Four names containing `control17` use the modified Go module. The version test checks the stateless response to a synthetic long header before a separate real Go connection. |
| [webtransport-go v0.14.0](go-tests.md) | Four sustained runs passed with `tools/net/streams.sh` | Both roles, 640 streams each way, key updates, with and without UDP loss. The Go builder verifies module checksums, version and absence of replacements. |
| Binding bridge | Six exchanges and one expected refusal with `tools/webtransport/interop.sh` | Blood session over aioquic or Python TLS. pywebtransport lacks a required reset parameter and stops before CONNECT. Excluded from native transport evidence. |
| [Browsers](browser.md) | Chrome 159, Firefox 162, WebKit 27.2 | Deployed drafts 02 and 07. Direct and Retry handshakes, Origin policy, 640-stream sessions and verified datagrams. |
| [Google QUICHE](quiche.md) | Released Node binding 1.6.14 | Native Blood client and server. Draft 07, verified peer identity, Retry and rejection on required Origin. |
| [MsQuic v2.6.5](msquic.md) | 14/14 standard, 14/16 strict | QUIC transport only. A default listener changes its Initial SCID under single-fragment loss. Both directions pass with server Retry. |
| [Proxygen v2026.12.28.00](proxygen.md) | Five live pairings | Both the verified CI artifact and the source-built HQ server on H2 and H3, coroutine server on H2, coroutine client on H2 and a client explicitly configured for QUIC v1 on H3. See the separate sample limitations below. |

## Strict diagnostics

The [MsQuic loss reproducer](../reproducers/msquic/README.md) and [Proxygen sample reproducers](../reproducers/proxygen/README.md) isolate the same symptoms without Blood. The 0.0.30 run reproduced the same six failing matrix entries as 0.0.29, with no new failures. Two exercise one MsQuic behavior, two cover the same Proxygen H3 failure, one detects the HQ H2 extra envelope and one uses an incompatible default QUIC version. The version selection is a configuration limitation. `tools/verify.sh --strict` retains a nonzero exit for all unexpected or unsupported outcomes.

## Compatibility limits

- The Proxygen HQ H2 sample adds another DATAGRAM envelope. Only that sample's test payload handles the additional bytes. General application data stays opaque.
- Proxygen's default coroutine client starts with an mvfst-specific QUIC version and exits on a v1 offer. The H3 client run uses the library's public version setter in a test-only build. The unmodified coroutine H3 server rejected an incoming bidirectional stream even with its own sample client. HQ completed the corresponding exchange. Neither failure counts as a pass.
- The [session profiles](session.md) explain when a dedicated server configuration is necessary. The standard server never infers support from DATAGRAM alone. Proxygen's optional H3 exception requires additional evidence and does not override an explicit disable.
- One WebTransport session per authenticated connection, fixed addresses and a bounded stream table are intentional limits. H2 carries datagram capsules over ordered TCP. H3 supports actual unreliable delivery. No claim is made about session pooling, migration, public Internet performance, large-scale hosting, other operating systems or production readiness.

The [Blood package branch](https://github.com/allquixotic/blood/tree/feature/webtransport/pkg/webtransport) has the same session implementation and protocol tests. It is based on the [v0.0.30 release](https://github.com/anomalyco/blood/releases/tag/v0.0.30). The independent driver and cross-language peers live on the companion branch so they can be exercised without adding foreign test runtimes to Blood.
