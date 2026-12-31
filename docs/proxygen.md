# Meta Proxygen interoperability

The peer is [meta/proxygen v2026.12.28.00](https://github.com/meta/proxygen/releases/tag/v2026.12.28.00),
commit [b3851f5](https://github.com/meta/proxygen/tree/b3851f54cab115d70b00858694027766ae8174a2).
Tests use a local ephemeral CA, a fresh localhost certificate, synthetic input and
one IPv4 loopback TCP or UDP port per run. No service, device or game data is needed.

## Reproduce on an Apple Silicon Mac

For the integration suite, set up the workspace SDK and AWS-LC first. The
operators use Bash, Python 3.9+, Git, OpenSSL for the temporary certificate
and standard macOS command-line tools. The source builds also need CMake,
Ninja and Apple Clang with C++20 support. The pinned arm64 Golden Gate bottles
require a compatible macOS SDK and runtime.

```sh
tools/blood webtransport test
tools/proxygen/run.sh samples
tools/proxygen/run.sh hq
tools/proxygen/run.sh control
```

| Mode | Blood endpoint | Meta endpoint | Loopback result |
| --- | --- | --- | --- |
| samples | H2 client | Unmodified coroutine server | Pass |
| samples | H2 server | Unmodified coroutine client | Pass |
| samples | H3 server | Coroutine client configured for QUIC v1 | Pass |
| hq | H2 client | Release CI HQ server | Pass with the HQ application framing described below |
| hq | H3 client | Release CI HQ server | Pass |
| hq-source | H2 and H3 client | Unmodified HQ server built from the tag | Pass, same HQ H2 framing |
| control | H2 and H3, both roles | None | Pass, local sanity checks only |

The sample operator checks the Proxygen checkout revision, builds unmodified
coroutine binaries and a separate QUIC v1 client, and runs the upstream
`WebTransportFramerTest.cpp` suite. The 64 upstream cases include QMux and
are independent checks of the reference library. Count the 12 adapted Blood
tests separately. `PROXYGEN_JOBS` sets the low-priority Ninja concurrency
(default 3). Logs, private test keys, third-party code, binaries and build
caches stay below ignored `build/`. Use `--route h2` or `--route h3` and
`--native server` or `--native client` after the mode to select one pair.

The `hq` mode uses GitHub CLI access to the
[upstream macOS CI artifact](https://github.com/meta/proxygen/actions/runs/51635526442/artifacts/17790675038).
The operator verifies the ZIP digest before extracting the original HQ executable.
Two packaged dylibs (glog and libssl) failed macOS signature verification on
the test host. The operator loads verified, process-local glog and OpenSSL
bottles for this peer. No system libraries or signing settings are changed.
For a run independent of the artifact lifetime, `tools/proxygen/run.sh hq-source`
builds the release's own `hq` target from the pinned checkout. This source
build passed both H2 and H3 on the same Mac.

## What the tests assert

The Blood peer follows [DeviousBatonTest.Basic](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/httpserver/samples/hq/devious/test/DeviousBatonTests.cpp)
and the [sample protocol](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/httpserver/samples/hq/devious/DeviousBaton.cpp).
It requests version 0, one baton, starting at 242. It verifies every byte of
each 2,000-byte pad, the QUIC varint length, incrementing counter, FIN and
wrap to zero over unidirectional and bidirectional streams. This start value
also triggers one datagram per side, with 1,000 bytes of padding, at counters
245 and 246. The Blood client expects eight complete reliable messages and
the server expects seven. H3 uses unreliable datagrams. H2 carries the
same application message over a reliable capsule. A run requires successful
process results plus the peer's parsed counters and datagram send log, or
its HTTP 200 and `finished batons=1/1 datagrams=1` confirmation. The sample
server does not report a received datagram count. The test can confirm that
the Blood client sent its datagram, while receipt by that server remains
unobserved.

The [Blood cases](../tests/webtransport/proxygen_tests.blood) port behavior from
the following release tests and compare independent fixed bytes where useful.

| Source relative to `proxygen/lib/http/` | Behavior |
| --- | --- |
| `webtransport/test/WtUtilsTest.cpp`, `codec/test/HTTP2CodecTest.cpp` | Directional SETTINGS, extended CONNECT gates and H3 DATAGRAM requirements |
| `codec/webtransport/test/WebTransportFramerTest.cpp` | Stream payloads and FIN, RESET, STOP, drain, close, stream and data limits |
| `codec/webtransport/test/WebTransportCapsuleCodecTest.cpp` | Fragmented and adjacent capsules, binary datagrams, padding and close codes |
| `webtransport/test/FlowControllerTest.cpp` | Credit reservation, exact boundaries, blocked sends and grants |

The compatibility tests also cover the release's actual settings and tokens.
H2 uses `0x2b60`, stream type `0x190b4d3b` without FIN and
`0x190b4d3c` with FIN. H3 HQ advertises `0x2c7cf000`. Its coroutine
client sends `webtransport` and three WebTransport flow limits, omitting
the H3 WebTransport setting. The Blood server uses explicit `.Proxygen`
only for this sample. Tests require the normal profiles to reject that
omission. Both the H2 compatibility mode and this H3 exception report draft 0.

## Exceptions and open interoperability gaps

* The non-coroutine HQ H2 server calls `writeDatagram` in both
  [H2WtSession::frameDatagram and WebTransportWriteLoop](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/webtransport/WebTransportSession.cpp).
  Only the `hq` and `hq-source` compatibility runs accept the additional
  `00 43 eb` inside a datagram, and only for an exact match to the expected
  application bytes. They print a compatibility note. The transport preserves
  every received byte because a real application could use that same prefix.
  The coroutine H2 exchange verifies ordinary single encapsulation.
* The release's H3 coroutine client defaults to mvfst's private version
  `0xfaceb002`. In the `stock` diagnostic the Blood server responds with
  a stateless QUIC Version Negotiation packet offering v1. The client exits
  with `Received version negotiation packet` and does not retry. This is
  a client configuration limit. [RFC 9000 §6.2](https://www.rfc-editor.org/rfc/rfc9000.html#section-6.2)
  does not require a client to start another connection with a different version.
  The extra client target builds a separate copy of
  [HTTPCoroConnector.cpp](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/coro/client/HTTPCoroConnector.cpp)
  with one call to `setSupportedVersions({quic::QuicVersion::QUIC_V1})`
  before connection startup. The sample has no corresponding flag. The
  checkout and WebTransport implementation stay unchanged. Meta's sample
  client uses a test-only certificate verifier. Use it only on loopback.
* The coroutine H3 server accepts CONNECT, then reports
  `control-frame-on-request-stream` on the first client WebTransport
  bidirectional preface `40 41 00`. This also reproduces between the two
  unmodified Meta coroutine samples. See [HTTPQuicCoroSession::onNewBidirectionalStream](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/coro/HTTPCoroSession.cpp#L2770).
  The release's HQ H3 server completes the same sequence with Blood.

## Strict diagnostics

```sh
tools/proxygen/run.sh stock
```

The strict operator returns nonzero on failure, preserves both endpoints'
logs under `build/proxygen/stock*` and runs four checks on these release
binaries. Select a row with `--route` and `--native`.

| Route | Native role | Observed failure |
| --- | --- | --- |
| h2 | client | HQ H2 sends 1,006 application bytes instead of 1,003. Strict mode rejects the nested DATAGRAM. |
| h3 | neither | The unmodified coroutine server rejects the unmodified coroutine client's `40 41 00` with H3_FRAME_UNEXPECTED. |
| h3 | client | Same server, same rejected prefix and HTTP/3 error with Blood as client. |
| h3 | server | Default Meta client selects `0xfaceb002` and exits on the v1 offer. This happens before WebTransport negotiation. |

To isolate the two server defects without Blood, run each command separately.

```sh
tools/proxygen/reproduce.sh h2
tools/proxygen/reproduce.sh h3
```

Each command runs an unmodified control before checking for the specific
failure. Both returned 1 for a reproduced defect. See the [standalone script,
wire evidence and specification references](../reproducers/proxygen/README.md)
for details. The H2 test uses a Python standard library client, and the H3
test uses the unmodified Meta client against both servers. The successful
pairings above do not establish compatibility across every QUIC version,
migration scenario or non-loopback path.

The Apple Clang exception applies only to this external test peer. FTLC 0.5.10
could not compile the full Folly C++20 dependency path on this Mac. These
operators keep all third-party compilation separate from Blood and its AWS-LC
provider. The sample build uses SHA-256-pinned [Homebrew dependencies](../tools/proxygen/bottles.lock),
including Folly, mvfst, Fizz and Wangle 2026.12.14.00. The CMake wrapper maps
the Folly coroutine transport target to that build's monolithic Folly library.
No third-party binaries ship with the project. Proxygen's BSD license is
[included with the fixture](../tests/integration/proxygen/LICENSE) and in the
ported tests.
