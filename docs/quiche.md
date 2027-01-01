# Standalone Google QUICHE interoperability

Run this separately from the headless browser tests. After the repository's normal Blood setup, use native Apple silicon Node.js 20 or newer, Python 3, curl, tar and OpenSSL on macOS.

Pass `--release` first to build both Blood endpoints with optimizations. The default is a development build.

```sh
tools/quiche/interop.sh
tools/quiche/interop.sh --release --repeat 2
tools/quiche/interop.sh --mode reverse --repeat 3
```

The first invocation downloads public release archives into `build/google-quiche/archives`. Each run verifies their hashes from [runtime.json](../tools/quiche/runtime.json), extracts only the runtime packages in a fresh temporary directory and runs the prebuilt N-API module without npm installation hooks. The runner builds the Blood fixtures and creates a fresh short-lived test CA and localhost leaf under `build/google-quiche`. Both network endpoints bind to IPv4 loopback. No system trust changes or public test servers are involved.

## Which implementation runs

The external peer is the [fails-components WebTransport v1.6.14 release](https://github.com/fails-components/webtransport/releases/tag/v1.6.14) using [its native binding to Google QUICHE](https://github.com/fails-components/webtransport/blob/v1.6.14/readme.md#L20-L30). The release's [submodule tree](https://github.com/fails-components/webtransport/tree/v1.6.14/transports/http3-quiche/third_party) pins [google/quiche 0687d645](https://github.com/google/quiche/commit/0687d6457df802a2f33f9aabc289471421f50e3f). The tag and published npm modules reference the same source tree. The binding's [macOS arm64 build](https://github.com/fails-components/webtransport/blob/v1.6.14/.github/workflows/publish-packages.yml#L55-L100) supplies the native addon. Its archive SHA-256 is `cf7fb7cd626440bcb2806691fe297c5efbfa64d3264d22ac688194a5ea837669`.

This exercises a third-party release embedding Google's code with the Node event loop. It does not cover a separately built Google command-line tool, Google QUICHE main, Cloudflare quiche or Chrome. The Node client requires unreliable transport and the Node server uses `Http3Server` exclusively. The Blood implementation continues to use AWS-LC.

## Cases

The default run executes all four modes, each in a fresh pair of processes. Use `--mode` to choose one or `--repeat N` to repeat.

| Mode | Client | Server | Checks |
| --- | --- | --- | --- |
| `direct` | Google QUICHE | Blood | Pin the leaf SHA-256 and negotiate draft 07. Echo four concurrent 16 KiB bidirectional streams and one 8 KiB unidirectional stream with FIN. Compare all bytes and three datagrams of 1, 256 and 1024 bytes. Check both ends for close code 42. |
| `retry` | Google QUICHE | Blood | Run the same exchange and require the Blood listener to issue QUIC Retry. |
| `reject` | Google QUICHE | Blood | Require Origin on the same authority. Check that opening fails, the server returns HTTP 403 and no streams or datagrams are delivered. |
| `reverse` | Blood | Google QUICHE | Authenticate localhost against the temporary CA. Check CONNECT headers including authority, path and Origin. Verify both directions of a 16 KiB bidirectional stream, an 8 KiB unidirectional echo and a 1024-byte datagram. Require the external peer to receive close code 42 and reason `done`. |

The binding [sets the authority to localhost without a port](https://github.com/fails-components/webtransport/blob/v1.6.14/transports/http3-quiche/src/http3client.cc#L624-L642) and omits Origin. It [uses the Google default versions](https://github.com/fails-components/webtransport/blob/v1.6.14/transports/http3-quiche/src/http3clientsession.cc#L57-L69), [drafts 02 and 07](https://github.com/google/quiche/blob/0687d6457df802a2f33f9aabc289471421f50e3f/quiche/quic/core/http/quic_spdy_session.h#L156-L159). [Draft 07 §3.3](https://www.ietf.org/archive/id/draft-ietf-webtrans-http3-07.html#section-3.3) allows non-browser clients to omit Origin. The dedicated test listener therefore expects exactly `localhost` and `/echo`, selects `.Draft07` and permits an absent Origin. Any supplied Origin is rejected there. The browser control still requires an exact allowed Origin. This exercise makes no claim of draft 02, draft 17 or reliable stream reset coverage.

## Verification

On 2026-12-31 on Apple silicon with Node.js v26.15.1, `tools/quiche/interop.sh --repeat 5` passed all 20 sessions, including five expected 403 responses. Each successful Blood server reported draft 7, ordinary resets, five finished streams, 73,728 stream bytes, three datagrams and close code 42. Each reverse session verified the CONNECT request and the peer's close reason. The printed client timings describe individual loopback runs and carry no performance threshold. Both Blood fixtures passed check, lint and development builds. `tools/blood gqpeer test` passed 139 tests across its local dependencies.
