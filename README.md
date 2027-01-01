# WebTransport for Blood

This companion to the [Blood package](https://github.com/allquixotic/blood/tree/feature/webtransport/pkg/webtransport) contains the native driver and independent peers for [Blood issue 13441](https://github.com/anomalyco/blood/issues/13441).

A standalone implementation for dedicated WebTransport connections. The HTTP/3 and HTTP/2 state machines and header codecs are pure Blood. Native loopback runs use a Blood QUIC v1 driver, the Blood SDK's AWS-LC TLS and cryptography archives, and a small Rust callback bridge. External peers run only in tests. No game checkout, database, account, test server or private certificate is required.

## Try it on macOS arm64

```sh
git clone --single-branch --branch feature/webtransport-interop https://github.com/allquixotic/blood.git blood-webtransport
cd blood-webtransport
```

Use the Blood v0.0.30 SDK, Python 3.12 or newer, Git, uv, Go 1.26 or newer, OpenSSL CLI, rustup and Xcode command-line tools. Blood on macOS arm64 requires Apple Clang 17 or newer, or upstream Clang 18 or newer. The setup script checks the SDK digest, pins the compiler sources, installs the callback compiler under build and verifies the current FTLC release. All native tests bind loopback and generate a temporary local trust root under build.

```sh
tools/setup.sh
tools/verify.sh
```

For an existing checkout, stop active builds before rerunning `tools/setup.sh`. It upgrades the clean, detached source checkout, verifies the SDK archive and replaces the entire SDK including the standard store. The old SDK remains in `build/tmp/sdk.*.previous`. A checkout with local changes or an active branch is left intact. The runner checks the workspace pin before compiling and uses separate databases and object caches for each Blood version.

The full matrix also needs the prerequisites in the [browser](docs/browser.md), [Google QUICHE](docs/quiche.md), [MsQuic](docs/msquic.md) and [Proxygen](docs/proxygen.md) guides. The Proxygen test binaries use Apple Clang in an isolated build. Use `PROXYGEN_HQ=hq-source tools/verify.sh` to build HQ locally instead of using the release commit’s CI artifact. The longer `tools/verify.sh --strict` additionally runs the two default MsQuic opening-loss cases and unchanged Proxygen sample diagnostics. These have [known failures](docs/results.md) and give a nonzero exit on this setup.

For a shorter run without the Swift and C++ test peers, run these after setup.

```sh
tools/blood all check
tools/blood all lint
BLOOD_NO_VERDICT_CACHE=1 tools/blood webtransport test webtransport
BLOOD_NO_VERDICT_CACHE=1 tools/blood ulquic test ulquic
BLOOD_NO_VERDICT_CACHE=1 tools/blood ulnet test ulnet
tools/net/interop.sh
tools/net/streams.sh
tools/webtransport/interop.sh
```

Run the last three commands sequentially. They share the Go module cache and test binaries. The native checks exercise QUIC and TLS in both roles. The binding bridge separately exercises the Blood HTTP and WebTransport layers over aioquic or Python TLS. The final pywebtransport case checks that a peer without the required reliable-reset transport parameter cannot complete the handshake.

- [Session API and profiles](docs/session.md)
- [webtransport-go scenarios and attribution](docs/go-tests.md)
- [Headless browsers](docs/browser.md) and [Google QUICHE](docs/quiche.md)
- [Server Retry](docs/retry.md)
- [MsQuic QUIC cases](docs/msquic.md)
- [Proxygen profiles and fixtures](docs/proxygen.md)
- [Results and interoperability limits](docs/results.md)

## Maintaining the package

After editing the session engine, run `python3 tools/compare-package.py /path/to/blood` against a checkout of `feature/webtransport`. It compares the package, implementation and all Blood tests. The only excluded line is the generated codec’s attribution comment, which must still name the same pinned source revision. The command never changes either checkout. The native driver, test peers and build helpers belong only in this project.

This implementation is experimental. The tests measure the listed profiles on Mac loopback. They do not establish Internet performance, production readiness, general HTTP serving, or interoperability with every WebTransport draft. No generated key, compiled dependency or executable belongs in a public source export.
