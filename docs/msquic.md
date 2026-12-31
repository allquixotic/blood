# Microsoft MsQuic transport tests

[MsQuic v2.6.5](https://github.com/microsoft/msquic/releases/tag/v2.6.5)
at `a184457bfdc955bf06591583e8b95e0c84267bcb` exposes QUIC streams and
DATAGRAMs. The independent peer uses that [public API](https://github.com/microsoft/msquic/blob/v2.6.5/src/inc/msquic.h)
directly. Both ends negotiate Blood's `h3` ALPN, then exchange synthetic
transport payloads. This exercise covers the QUIC layer only. MsQuic has no
HTTP/3 or WebTransport session API in this release.

## Running on Apple silicon

From the project root with the Blood SDK, AWS-LC, Swift, Python 3 and
Homebrew OpenSSL 4 available, run

```sh
export UL_WORK_SET=msquic
tools/blood ulquic test ulquic --release
tools/msquic/interop.sh
tools/msquic/interop.sh --strict
tools/msquic/interop.sh --reproduce
```

The final command adds an ordinary client startup case with a known failure,
described below. It exits nonzero when that exchange fails.

The runner downloads the public [Homebrew libmsquic](https://formulae.brew.sh/formula/libmsquic)
2.6.5 arm64 Sequoia bottle, checks its pinned SHA-256 and caches it under
`build/msquic`. It relocates the library references in a disposable copy
and signs that copy locally. Set `MSQUIC_OPENSSL_PREFIX` if OpenSSL 4 is
outside `/opt/homebrew/opt/openssl@4`. For an existing installation set
`MSQUIC_PREFIX` to the directory containing `include/msquic.h` and `lib/`
to skip the download and relocation. The Swift peer checks the linked
MsQuic version at runtime. The test uses a prebuilt peer library because
FTLC 0.5.10 could not link the macOS dynamic library in a local source build.

Only the independent Swift process links MsQuic and its OpenSSL dependency.
The Blood process uses AWS-LC. Each run creates a temporary test CA and
localhost certificate, verifies the server identity and uses IPv4 loopback
only. No trust-store changes are needed. The programs and the temporary
certificate directory are removed on exit.

## Ported behavior

[Blood tests](../tests/ulquic/msquic_tests.blood) retain the upstream MIT
notice. Eight cases adapt Microsoft test scenarios and a ninth protects
connection ID handling observed during interop.

| Upstream source | Adaptation |
| --- | --- |
| [DatagramTest.cpp](https://github.com/microsoft/msquic/blob/v2.6.5/src/test/lib/DatagramTest.cpp) | `QuicTestDatagramNegotiation`, `QuicTestDatagramSend` and `QuicTestDatagramDrop` cover directional permission, selective loss without retransmission and delivery of ten out of twenty queued messages. Blood deadlines cancel alternate messages. The local opt-out test models the negotiated limit. Live peers also negotiate it on the wire. |
| [DataTest.cpp](https://github.com/microsoft/msquic/blob/v2.6.5/src/test/lib/DataTest.cpp) | `QuicTestStreamBlockUnblockConnFlowControl` in both directions, `QuicTestTinyStreamRecvWindow`, `QuicTestStreamAbortConnFlowControl` and both `QuicTestStreamReliableReset` scenarios check stream credit, final sizes and delivery of a reliable prefix across several writes. `QuicTestConnectAndPing_Send` informs the live payload exchange. |
| [HandshakeTest.cpp](https://github.com/microsoft/msquic/blob/v2.6.5/src/test/lib/HandshakeTest.cpp) | `QuicTestChangeMaxStreamID` checks independent uni and bidi credit. The live fixture adapts `QuicTestConnect_RandomLoss` by dropping exactly one opening UDP datagram in a specified direction. |

Reliable reset is a Blood-only behavioral test. MsQuic's preview
[transport parameter](https://github.com/microsoft/msquic/blob/v2.6.5/src/core/crypto_tls.c#L69)
and [frame type](https://github.com/microsoft/msquic/blob/v2.6.5/src/core/frame.h#L153)
are `0x17f7586d2cb570` and `0x21`. Blood uses `0x1d` and `0x24`. The
fixture makes no claim of wire compatibility for these different drafts.

## Live exchange and first-packet loss

Both processes must receive the complete 4,099-byte patterned payload and
FIN on a bidirectional stream and on a peer-initiated unidirectional stream.
MsQuic always sends a DATAGRAM. Blood sends one when MsQuic enables receive
and checks for `.Unsupported` otherwise. A Python relay forwards opaque
datagrams for loss and Retry cases, counts Retry packets and compares clear
source connection IDs on server Initial headers.

| Blood role and startup | MsQuic configuration | Cases |
| --- | --- | --- |
| Client and server | DATAGRAM receive enabled and disabled | Four direct exchanges |
| Server | Default handshake | Drop first client or first server datagram |
| Client, normal | Default handshake | Drop first server datagram |
| Client | Force Retry with `QUIC_PARAM_GLOBAL_RETRY_MEMORY_PERCENT=0` | No loss, drop first or second client datagram, drop first server datagram |
| Server with Blood Retry | Default client | No loss, drop first client or first server datagram |
| Client, `--strict` only | Default handshake | Drop either first or second client datagram |

On Apple silicon the standard suite passed 14/14. The strict run passed
14/16 and exited 1. Both failures involved a split ClientHello at a
default MsQuic listener. When either fragment arrived alone the listener
sent an Initial with the original destination ID as its source, then
used a different source ID once the missing fragment arrived. The
[listener](https://github.com/microsoft/msquic/blob/v2.6.5/src/core/listener.c#L842)
generates a new source ID during connection registration.
[RFC 9000 §7.2](https://www.rfc-editor.org/rfc/rfc9000.html#section-7.2)
requires a client to discard subsequent Initial packets with a different
source ID. The regression test pins that rule even when the first
accepted Initial carries only an ACK.

An [independent quic-go reproducer](../reproducers/msquic/README.md)
observed the same two failures with no Blood component. The MsQuic
[Retry setting](https://github.com/microsoft/msquic/blob/v2.6.5/docs/Settings.md#L129)
applies only to the disposable test process. All four cases passed with
it enabled. Blood's [optional server Retry](retry.md) passed all three
cases in the opposite direction. Initial retransmission follows loss
recovery. We removed the experimental client option that always copied
the first fragment. It costs a padded Initial on healthy paths and
does not cover loss of the other fragment. We found no corresponding
shipped option in the tested client libraries.
