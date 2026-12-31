# Two Proxygen WebTransport regressions

These checks run on loopback without Blood, its test certificates, or a
modified Proxygen implementation. They target [meta/proxygen
v2026.12.28.00](https://github.com/meta/proxygen/tree/b3851f54cab115d70b00858694027766ae8174a2).
Each test runs the working control first. The two tests switch which server
is the control.

## Run

From the project root on an Apple Silicon Mac with a compatible macOS 27 SDK,
Git, CMake, Ninja, Apple Clang, Python 3 and OpenSSL, run each command separately.

```sh
tools/proxygen/reproduce.sh h2
tools/proxygen/reproduce.sh h3
```

The commands build the unmodified HQ and Devious Baton sample binaries,
using the [pinned local build dependencies](../../tools/proxygen/bottles.lock)
including mvfst, Folly, Fizz and Wangle 2026.12.14.00. These wrappers do not
run the Blood SDK or the client target with the QUIC v1 option. The first
build can take several minutes. Outputs stay under `build/proxygen/`.

For an independent run, copy just [reproduce.py](reproduce.py) to a writable
directory. Use the release's `hq`, `DeviousBatonServer` and
`DeviousBatonClient` executables. The last two come from
[the coroutine sample](https://github.com/meta/proxygen/tree/v2026.12.28.00/proxygen/lib/http/coro/server/samples/devious).
Our build names them `batonserver` and `batonclient`. Supply their actual paths
and optionally `--libdir` for a private macOS dynamic library directory.

```sh
python3 reproduce.py h2 --coro ./batonserver --hq ./hq
python3 reproduce.py h3 --coro ./batonserver --hq ./hq --client ./batonclient
```

The one-file runner needs Python 3.9+ with ALPN support and the OpenSSL CLI.
It creates ephemeral localhost credentials, runs only on 127.0.0.1, and
removes its scratch directory on exit. It returns 0 when both paths work,
1 for the exact defect described below and 2 for an inconclusive test or
setup error. A failed control never counts as a reproduced bug. The startup
markers, HPACK status encoding and diagnostic checks target this exact tag.

## H2 HQ emits a DATAGRAM capsule inside another DATAGRAM capsule

The Python client opens an extended CONNECT over TLS with ALPN `h2` using
the release's settings and FIN convention. It verifies the first complete
2,003-byte stream payload from server stream 3 (baton 244), then replies
on client stream 0 with baton 245 and FIN. The [sample sender](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/httpserver/samples/hq/devious/DeviousBaton.cpp#L203-L210)
calls `sendDatagram` once with the two-byte encoding of 1,000, that many
`a` bytes, and the counter. Both servers log that send. The check compares
every byte of the resulting capsule and requires the following exact forms.

| Server | Total capsule bytes | Start of HTTP/2 DATA payload |
| --- | ---: | --- |
| Coroutine control | 1,006 | `00 43 eb 43 e8 61 61 61` |
| HQ | 1,009 | `00 43 ee 00 43 eb 43 e8` |

[WebTransport over HTTP/2 §6.11](https://www.ietf.org/archive/id/draft-ietf-webtrans-http2-16.html#section-6.11)
uses the DATAGRAM capsule from [RFC 9297 §3.5](https://www.rfc-editor.org/rfc/rfc9297.html#section-3.5).
The value must deliver the original 1,003 application bytes. Here the outer
length is 1,006 and its payload begins with an extra `00 43 eb`.

[WtSessionBase::sendDatagram](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/webtransport/WtUtils.cpp#L531-L539)
queues the result of [H2WtSession::frameDatagram](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/webtransport/WebTransportSession.cpp#L128-L137).
[WebTransportWriteLoop](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/webtransport/WebTransportSession.cpp#L292-L296)
then encodes the queued capsule as a new datagram. The
[coroutine write loop](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/coro/util/CoroWtSession.cpp#L142-L146)
appends the already framed buffer directly. The comparison concerns these
two outbound H2 paths, independent of differences between draft SETTINGS
and FIN codepoints.

## H3 coroutine server rejects a client-initiated WebTransport stream

The runner calls the same unmodified coroutine client twice with
`--h3 --wait_for_settings --count=1 --baton=242`. Both servers return
HTTP 200 and the client parses baton 242. The HQ control receives baton 255,
the client receives zero and reports `finished batons=1/1 datagrams=1`.
The coroutine server instead logs `control-frame-on-request-stream`,
a hex dump beginning `40 41 00` and HTTP/3 error 261
(`H3_FRAME_UNEXPECTED`). The client reports zero completed batons and exits 1.
No client version override or version negotiation is involved in this test.

The first three bytes encode signal `0x41` followed by CONNECT stream ID 0,
as in [HTTP/3 draft 16 §4.3](https://www.ietf.org/archive/id/draft-ietf-webtrans-http3-16.html#section-4.3)
and [draft 17 §4.3](https://www.ietf.org/archive/id/draft-ietf-webtrans-http3-17.html#section-4.3).
They identify a WebTransport bidirectional stream at offset zero. The
[coroutine dispatch path](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/coro/HTTPCoroSession.cpp#L2770-L2797)
sends incoming bidirectional streams to the dispatcher on the client side
only. On the server it installs a request codec, which
[rejects WEBTRANSPORT_BIDI](https://github.com/meta/proxygen/blob/v2026.12.28.00/proxygen/lib/http/codec/HQStreamCodec.cpp#L82-L93).
This reproduces with the same three leading bytes both when more stream data
follows in the same read (Meta client) and when the prefix arrives separately
(the additional mixed-peer check in [the integration suite](../../docs/proxygen.md)).
