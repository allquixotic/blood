// Test-only Microsoft QUIC peer. The pinned public header supplies all ABI types.
// Each subprocess handles exactly one connection. It owns the buffers until exit.
import Darwin
import Dispatch

func die(_ message: String) -> Never {
    fputs("\(message)\n", stderr)
    exit(1)
}
func checked(_ status: UInt32, _ operation: String) {
    if Int32(bitPattern: status) > 0 { die("\(operation) failed (\(status))") }
}
func bytes(_ input: [UInt8]) -> UnsafeMutablePointer<QUIC_BUFFER> {
    let data = UnsafeMutablePointer<UInt8>.allocate(capacity: input.count)
    data.initialize(from: input, count: input.count)
    let descriptor = UnsafeMutablePointer<QUIC_BUFFER>.allocate(capacity: 1)
    descriptor.initialize(to: QUIC_BUFFER(Length: UInt32(input.count), Buffer: data))
    return descriptor
}
let args = CommandLine.arguments
guard args.count == 6, ["retry", "default"].contains(args[5]), ["server", "client"].contains(args[1]),
      let port = UInt16(args[2]), port != 0 || args[1] == "server", ["on","off"].contains(args[4]) else {
    die("expected server|client <port> <test-pki> on|off retry|default")
}
let server = args[1] == "server"
let enabled = args[4] == "on"
let pki = args[3]
var table: UnsafeRawPointer?
checked(MsQuicOpenVersion(2, &table), "open")
let api = table!.load(as: QUIC_API_TABLE.self)
var version = [UInt32](repeating: 0, count: 4)
var size: UInt32 = 16
checked(api.GetParam(nil, UInt32(QUIC_PARAM_GLOBAL_LIBRARY_VERSION), &size, &version), "library version")
guard version.prefix(3).elementsEqual([2,6,5]) else { die("unexpected MsQuic version \(version)") }
if args[5] == "retry" {
    guard server else { die("Retry requires the server role") }
    // Require the client to echo a Retry token before allocating state
    // for a fragmented ClientHello.
    var threshold: UInt16 = 0
    checked(api.SetParam(nil, UInt32(QUIC_PARAM_GLOBAL_RETRY_MEMORY_PERCENT), 2, &threshold), "configure Retry")
}
var registration: HQUIC?
var config: HQUIC?
checked(api.RegistrationOpen(nil, &registration), "registration")
let alpn = bytes(Array("h3".utf8))
var settings = QUIC_SETTINGS()
settings.IsSet.PeerBidiStreamCount = 1
settings.IsSet.PeerUnidiStreamCount = 1
settings.IsSet.DatagramReceiveEnabled = 1
settings.PeerBidiStreamCount = 16
settings.PeerUnidiStreamCount = 16
settings.DatagramReceiveEnabled = enabled ? 1 : 0
checked(api.ConfigurationOpen(registration, alpn, 1, &settings,
    UInt32(MemoryLayout<QUIC_SETTINGS>.size), nil, &config), "configuration")
var cred = QUIC_CREDENTIAL_CONFIG()
if server {
    cred.Type = QUIC_CREDENTIAL_TYPE_CERTIFICATE_FILE
    (pki + "/leaf.key").withCString { key in
        (pki + "/leaf.crt").withCString { cert in
            var files = QUIC_CERTIFICATE_FILE(PrivateKeyFile: key, CertificateFile: cert)
            withUnsafeMutablePointer(to: &files) {
                cred.CertificateFile = $0
                checked(api.ConfigurationLoadCredential(config, &cred), "server identity")
            }
        }
    }
} else {
    cred.Type = QUIC_CREDENTIAL_TYPE_NONE
    cred.Flags = QUIC_CREDENTIAL_FLAGS(rawValue: QUIC_CREDENTIAL_FLAG_CLIENT.rawValue |
        QUIC_CREDENTIAL_FLAG_USE_TLS_BUILTIN_CERTIFICATE_VALIDATION.rawValue |
        QUIC_CREDENTIAL_FLAG_SET_CA_CERTIFICATE_FILE.rawValue)
    (pki + "/ca.crt").withCString { ca in
        cred.CaCertificateFile = ca
        checked(api.ConfigurationLoadCredential(config, &cred), "local test trust root")
    }
}

func content(_ server: Bool, _ offset: Int) -> UInt8 {
    UInt8((server ? 128 : 0) + offset % 127)
}
let payload = bytes((0..<4099).map { content(server, $0) })
let datagram = bytes(Array("msquic".utf8))
let done = DispatchSemaphore(value: 0)

// MsQuic serializes callbacks for a connection and all its streams.
var bidi: HQUIC?
var incomingUni: HQUIC?
var bidiReceived = 0
var uniReceived = 0
var gotBidi = false
var gotUni = false
var gotDatagram = false
var sentDatagram = false
var connected = false
var canSend = false

func progress() {
    if gotBidi && gotUni && sentDatagram && (gotDatagram == enabled) {
        done.signal()
    }
}
func sendDatagram(_ conn: HQUIC) {
    if connected && canSend && !sentDatagram {
        checked(api.DatagramSend(conn, datagram, 1, QUIC_SEND_FLAG_NONE, nil), "datagram")
        sentDatagram = true
        progress()
    }
}
func sendPayload(_ stream: HQUIC) {
    checked(api.StreamSend(stream, payload, 1, QUIC_SEND_FLAG_FIN, nil), "stream send")
}
let streamCallback: QUIC_STREAM_CALLBACK_HANDLER = { stream, _, event in
    let e = event!.pointee
    switch e.Type {
    case QUIC_STREAM_EVENT_RECEIVE:
        guard stream == bidi || stream == incomingUni else { die("unexpected readable stream") }
        let receive = e.RECEIVE
        var count = stream == bidi ? bidiReceived : uniReceived
        guard receive.AbsoluteOffset == UInt64(count) else { die("incorrect stream offset") }
        for buffer in UnsafeBufferPointer(start: receive.Buffers, count: Int(receive.BufferCount)) {
            let chunk = UnsafeBufferPointer(start: buffer.Buffer, count: Int(buffer.Length))
            for byte in chunk {
                guard byte == content(!server, count) else { die("stream payload mismatch") }
                count += 1
            }
        }
        if stream == bidi { bidiReceived = count } else { uniReceived = count }
    case QUIC_STREAM_EVENT_PEER_SEND_SHUTDOWN:
        if stream == bidi && !gotBidi && bidiReceived == 4099 {
            if server { sendPayload(stream!) }
            gotBidi = true
        } else if stream == incomingUni && !gotUni && uniReceived == 4099 {
            gotUni = true
        } else { die("unexpected stream FIN") }
        progress()
    case QUIC_STREAM_EVENT_SHUTDOWN_COMPLETE:
        api.StreamClose(stream)
    default: break
    }
    return 0
}
func initiate(_ conn: HQUIC, uni: Bool) {
    var stream: HQUIC?
    checked(api.StreamOpen(conn, uni ? QUIC_STREAM_OPEN_FLAG_UNIDIRECTIONAL : QUIC_STREAM_OPEN_FLAG_NONE,
                           streamCallback, nil, &stream), "stream open")
    if !uni { bidi = stream }
    checked(api.StreamStart(stream, QUIC_STREAM_START_FLAG_IMMEDIATE), "stream start")
    sendPayload(stream!)
}
let connectionCallback: QUIC_CONNECTION_CALLBACK_HANDLER = { conn, _, event in
    let e = event!.pointee
    switch e.Type {
    case QUIC_CONNECTION_EVENT_CONNECTED:
        let n = e.CONNECTED
        guard UnsafeBufferPointer(start: n.NegotiatedAlpn, count: Int(n.NegotiatedAlpnLength))
            .elementsEqual("h3".utf8) else { die("ALPN mismatch") }
        connected = true
        if !server { initiate(conn!, uni: false) }
        initiate(conn!, uni: true)
        sendDatagram(conn!)
    case QUIC_CONNECTION_EVENT_PEER_STREAM_STARTED:
        let peer = e.PEER_STREAM_STARTED
        if peer.Flags.rawValue & QUIC_STREAM_OPEN_FLAG_UNIDIRECTIONAL.rawValue != 0 {
            guard incomingUni == nil else { die("unexpected second uni stream") }
            incomingUni = peer.Stream
        } else {
            guard server && bidi == nil else { die("unexpected bidi stream") }
            bidi = peer.Stream
        }
        api.SetCallbackHandler(peer.Stream, unsafeBitCast(streamCallback, to: UnsafeMutableRawPointer.self), nil)
    case QUIC_CONNECTION_EVENT_DATAGRAM_STATE_CHANGED:
        canSend = e.DATAGRAM_STATE_CHANGED.SendEnabled != 0 && e.DATAGRAM_STATE_CHANGED.MaxSendLength >= 6
        sendDatagram(conn!)
    case QUIC_CONNECTION_EVENT_DATAGRAM_RECEIVED:
        let buf = e.DATAGRAM_RECEIVED.Buffer.pointee
        guard enabled && !gotDatagram &&
              UnsafeBufferPointer(start: buf.Buffer, count: Int(buf.Length)).elementsEqual("blood".utf8)
              else { die("unexpected datagram") }
        gotDatagram = true
        progress()
    case QUIC_CONNECTION_EVENT_SHUTDOWN_INITIATED_BY_TRANSPORT:
        die("transport status \(e.SHUTDOWN_INITIATED_BY_TRANSPORT.Status) code \(e.SHUTDOWN_INITIATED_BY_TRANSPORT.ErrorCode)")
    default: break
    }
    return 0
}
let accept: QUIC_LISTENER_CALLBACK_HANDLER = { _, _, event in
    if event!.pointee.Type == QUIC_LISTENER_EVENT_NEW_CONNECTION {
        let conn = event!.pointee.NEW_CONNECTION.Connection
        api.SetCallbackHandler(conn, unsafeBitCast(connectionCallback, to: UnsafeMutableRawPointer.self), nil)
        return api.ConnectionSetConfiguration(conn, config)
    }
    return 0
}
var addr = QUIC_ADDR()
addr.Ipv4.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
addr.Ipv4.sin_family = sa_family_t(AF_INET)
addr.Ipv4.sin_addr.s_addr = UInt32(0x7f000001).bigEndian
addr.Ipv4.sin_port = port.bigEndian
if server {
    var listener: HQUIC?
    checked(api.ListenerOpen(registration, accept, nil, &listener), "listener")
    checked(api.ListenerStart(listener, alpn, 1, &addr), "listen")
    var length = UInt32(MemoryLayout<QUIC_ADDR>.size)
    checked(api.GetParam(listener, UInt32(QUIC_PARAM_LISTENER_LOCAL_ADDRESS), &length, &addr), "bound address")
    print("ready \(UInt16(bigEndian: addr.Ipv4.sin_port))")
    fflush(stdout)
} else {
    var connection: HQUIC?
    checked(api.ConnectionOpen(registration, connectionCallback, nil, &connection), "client")
    checked(api.SetParam(connection, UInt32(QUIC_PARAM_CONN_REMOTE_ADDRESS),
                         UInt32(MemoryLayout<QUIC_ADDR>.size), &addr), "loopback address")
    checked(api.ConnectionStart(connection, config, sa_family_t(AF_INET), "localhost", port), "start")
}
guard done.wait(timeout: .now() + 10) == .success else { die("MsQuic exchange timed out") }
usleep(250_000)
print("PASS MsQuic 2.6.5 server=\(server) bidi=4099 uni=4099 datagram_rx=\(enabled) datagram_tx=true")
