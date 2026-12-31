# Stateless server Retry

A listener can use [QUIC v1 Retry](https://www.rfc-editor.org/rfc/rfc9000.html#section-8.1.2)
when validating an address before allocating TLS or application state is worth an extra round trip. Normal admission stays the default. The policy is independent of WebTransport draft selection.

1. Create one `ulquic.RetryKey.new()?` per listener. Keep the key in memory across attempts and call `key.destroy()` at shutdown.
2. Route established traffic first. On an unknown path handle version negotiation, then call `key.challenge(first, addr, now)?`. Send a returned packet only to its source. A challenge does not reserve a connection. Apply the same bounded admission budget as ordinary handshakes.
3. On `.None` call `ulquic.Connection.accept_retry(identity, first, addr, now, key)?`. It validates the token and Initial before allocating TLS. A failed validation must never fall through to ordinary admission.

Use the same monotonic milliseconds throughout. The private token uses AWS-LC AES-256-GCM and a fresh random nonce, binds the source IP and port, client SCID and Retry SCID, and protects the original destination ID and issue time. The ten-second lifetime limits reuse. The separate public packet tag follows [RFC 9001 §5.8](https://www.rfc-editor.org/rfc/rfc9001.html#section-5.8). Address validation grants no application authorization. Retire the key before the AES-GCM random nonce invocation limit and on restart. This listener has no shared key distribution, replay database or seamless key rotation. Invalid tokens are discarded. RFC 9000 §8.1.2 recommends an immediate INVALID_TOKEN close for otherwise valid packets, so a failed validation can take longer to surface here.

[Native tests](../tests/ulquic/retry_server_tests.blood) cover endpoint and connection ID binding, expiry, unrelated keys, reordering, repeated Retry, successful TLS and Initial key discard. [MsQuic](msquic.md) and [browser](browser.md) tests use independent clients.
