# webtransport-go behavior tests

The source for these cases is [quic-go/webtransport-go v0.14.0](https://github.com/quic-go/webtransport-go/tree/v0.14.0), commit `fa03ec426e23679e64608e9286331ab2759d4ebf`. The Go module checksum is `h1:Tl6ZQNnHyFvlNpa3911c3w87t8ybJXoxw/mDOPzVifY=`. Each adapted Blood test file includes the [MIT license](https://github.com/quic-go/webtransport-go/blob/v0.14.0/LICENSE) and names the original cases. The Go library advertises WebTransport over HTTP/3 draft 16 using `0x2c7cf000`. Draft 17 uses `0x20b8933b`.

## Reproduce

Run from the standalone workspace with its pinned Blood SDK.

```sh
UL_WORK_SET=gotests tools/blood webtransport check
UL_WORK_SET=gotests tools/blood webtransport lint
UL_WORK_SET=gotests BLOOD_NO_VERDICT_CACHE=1 tools/blood webtransport test webtransport --dev -k webtransport-go
UL_WORK_SET=gotests BLOOD_NO_VERDICT_CACHE=1 tools/blood webtransport test webtransport --release -k webtransport-go
```

These 31 tests run without Go, sockets or certificates. They pair two Blood sessions at the ordered plaintext boundary or inject independently encoded HTTP/3 frames into one endpoint. The integration cases exercise the protocol state machines with simulated delivery. A live exchange with the unmodified Go release requires the separate native interoperability harness.

## Coverage

| Blood tests | Go sources | Expected behavior |
| --- | --- | --- |
| [Protocol, 14](../tests/webtransport/go_protocol_tests.blood) | [transport](https://github.com/quic-go/webtransport-go/blob/v0.14.0/transport_test.go), [config](https://github.com/quic-go/webtransport-go/blob/v0.14.0/config_test.go), [errors](https://github.com/quic-go/webtransport-go/blob/v0.14.0/errors_test.go) | Literal draft-16 SETTINGS succeed in automatic mode. Strict draft 17 rejects that identifier. Both profiles require datagrams and extended CONNECT. Check that asymmetric flow control settings are applied, reject DATA before response HEADERS, and exercise 10,000 deterministic stream error mappings plus the reserved values and both boundaries. |
| Protocol | [server](https://github.com/quic-go/webtransport-go/blob/v0.14.0/server_test.go), [capsule](https://github.com/quic-go/webtransport-go/blob/v0.14.0/capsule_test.go), [session](https://github.com/quic-go/webtransport-go/blob/v0.14.0/session_test.go) | Early stream 0 must reach the session established later on CONNECT stream 4. Verify quarter stream IDs, stream count bounds through 2^60, forbidden H2 credit capsules, single-integer capsule bodies, exact close bytes and UTF-8 preservation. |
| [Flow control, 8](../tests/webtransport/go_flow_tests.blood) | [flow control integration](https://github.com/quic-go/webtransport-go/blob/v0.14.0/integrationtests/flow_control_test.go), [flow controller](https://github.com/quic-go/webtransport-go/blob/v0.14.0/flow_control_test.go), [outgoing streams](https://github.com/quic-go/webtransport-go/blob/v0.14.0/streams_map_outgoing_test.go), [capsule](https://github.com/quic-go/webtransport-go/blob/v0.14.0/capsule_test.go) | Block a third open on each initiator and direction, restore credit at the last half-close, and resume an interrupted ten-byte payload at five bytes. Check zero credit and shared grants. Require one blocked notice per distinct grant and stream class. Receiving a notice must leave peer credit unchanged. Reject duplicate or smaller stream grants. |
| [Integration, 9](../tests/webtransport/go_integration_tests.blood) | [WebTransport integration](https://github.com/quic-go/webtransport-go/blob/v0.14.0/integrationtests/webtransport_test.go) | Exercise draft 16 with a fixed endpoint and an automatic endpoint. Check 5 KiB bidi and 10 KiB uni echoes, immediate FINs, dual cancellation with error 127, shutdown with 16 pending streams, and cancellation of open halves. Deliver 83 of 100 numbered 800-byte datagrams in reverse order and verify the exact survivors. Interleave five independent pairs. Check Origin policy, an offered protocol, and two invalid protocol selections. |

## Differences in API and scope

- Blood writes a complete application record or reports `.Blocked`. Tests split larger writes explicitly and retry before and after a grant. They check terminal errors on retry after shutdown. Scheduling of Go goroutines, cancellation of blocked goroutines, timeouts and Go context propagation belong to Go's runtime and transport API.
- Blood requires a configured Origin for browser traffic and permits native requests without one unless `require_origin` is set. Go's default same-origin check is represented by configuring that origin explicitly. Blood currently accepts a single configured application protocol. Multi-offer preference ordering is outside this port.
- The Blood close API rejects overlong local reasons with `.Argument` so callers can retry. The Go API truncates. The tests require a 1,024-byte UTF-8 reason to survive exactly and an overlong attempt to emit no bytes.
- The existing driver owns one session per connection. [Session pooling](https://github.com/quic-go/webtransport-go/blob/v0.14.0/integrationtests/session_pooling_test.go) on a shared HTTP/3 connection remains outside the tested profile. Five interleaved sessions exercise isolation across independent connections. The suite measures neither throughput nor network loss rates.
