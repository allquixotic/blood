# Release interoperability on macOS arm64

This is a local loopback report for Blood v0.0.29 and its AWS-LC provider. All certificates and payloads were generated for this suite. No system trust root was changed. The peer versions below were the latest stable releases when checked on 2026-12-31. Build scripts pin them so a later release cannot silently move the test baseline.

## Toolchain

The [0.0.29 release](https://github.com/anomalyco/blood/releases/tag/v0.0.29) changed the compiler store formats and tightened FFI permissions. The standalone workspace has only local Blood packages. The pinned HTTP and QUIC codec selections were byte-identical except for the source revision. The driver already declares `.Random` and uses the same pinned AWS-LC archive as the release. It has no transitive dependency on `crypto.awslc`. The poller has one owner, and C string arguments stay within their calling scope. The SDK's `ffi-links` rewrite migrated the native manifest to ordered, target-specific links. A second preview proposed no changes. Both package builds passed all 77 tests. The upstream package lint pass reported two advisory findings for pairs of boolean parameters in the imported QPACK encoder. No imported encoding logic changed.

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

The [MsQuic loss reproducer](../reproducers/msquic/README.md) and [Proxygen sample reproducers](../reproducers/proxygen/README.md) isolate the same symptoms without Blood. There are six failing matrix entries. Two exercise one MsQuic behavior, two cover the same Proxygen H3 failure, one detects the HQ H2 extra envelope and one uses an incompatible default QUIC version. The version selection is a configuration limitation. `tools/verify.sh --strict` retains a nonzero exit for all unexpected or unsupported outcomes.

## Compatibility limits

- The Proxygen HQ H2 sample adds another DATAGRAM envelope. Only that sample's test payload handles the additional bytes. General application data stays opaque.
- Proxygen's default coroutine client starts with an mvfst-specific QUIC version and exits on a v1 offer. The H3 client run uses the library's public version setter in a test-only build. The unmodified coroutine H3 server rejected an incoming bidirectional stream even with its own sample client. HQ completed the corresponding exchange. Neither failure counts as a pass.
- The [session profiles](session.md) explain when a dedicated server configuration is necessary. The standard server never infers support from DATAGRAM alone. Proxygen's optional H3 exception requires additional evidence and does not override an explicit disable.
- One WebTransport session per authenticated connection, fixed addresses and a bounded stream table are intentional limits. H2 carries datagram capsules over ordered TCP. H3 supports actual unreliable delivery. No claim is made about session pooling, migration, public Internet performance, large-scale hosting, other operating systems or production readiness.

The [Blood package branch](https://github.com/allquixotic/blood/tree/feature/webtransport/pkg/webtransport) has the same session implementation and protocol tests. It is based on the [v0.0.29 release](https://github.com/anomalyco/blood/releases/tag/v0.0.29). The independent driver and cross-language peers live on the companion branch so they can be exercised without adding foreign test runtimes to Blood.
