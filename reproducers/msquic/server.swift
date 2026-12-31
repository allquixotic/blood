// Single-process, handshake-only MsQuic listener bound to the loopback interface.
import Darwin
import Dispatch

func check(_ status: UInt32) {
    guard Int32(bitPattern: status) <= 0 else { fatalError("MsQuic status \(status)") }
}
var table: UnsafeRawPointer?
check(MsQuicOpenVersion(2, &table))
let api = table!.load(as: QUIC_API_TABLE.self)
var version = [UInt32](repeating: 0, count: 4)
var size: UInt32 = 16
check(api.GetParam(nil, UInt32(QUIC_PARAM_GLOBAL_LIBRARY_VERSION), &size, &version))
guard version.prefix(3).elementsEqual([2, 6, 5]) else { fatalError("Unexpected MsQuic \(version)") }
if CommandLine.arguments.last == "retry" {
    var threshold: UInt16 = 0
    check(api.SetParam(nil, UInt32(QUIC_PARAM_GLOBAL_RETRY_MEMORY_PERCENT), 2, &threshold))
}
var registration: HQUIC?
var config: HQUIC?
var listener: HQUIC?
check(api.RegistrationOpen(nil, &registration))

let connected: QUIC_CONNECTION_CALLBACK_HANDLER = { conn, _, event in
    if event!.pointee.Type == QUIC_CONNECTION_EVENT_CONNECTED {
        print("connected")
        fflush(stdout)
    }
    if event!.pointee.Type == QUIC_CONNECTION_EVENT_SHUTDOWN_COMPLETE { api.ConnectionClose(conn) }
    return 0
}
let incoming: QUIC_LISTENER_CALLBACK_HANDLER = { _, _, event in
    if event!.pointee.Type == QUIC_LISTENER_EVENT_NEW_CONNECTION {
        let conn = event!.pointee.NEW_CONNECTION.Connection
        api.SetCallbackHandler(conn, unsafeBitCast(connected, to: UnsafeMutableRawPointer.self), nil)
        return api.ConnectionSetConfiguration(conn, config)
    }
    return 0
}

var address = QUIC_ADDR()
address.Ipv4.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
address.Ipv4.sin_family = sa_family_t(AF_INET)
address.Ipv4.sin_addr.s_addr = UInt32(0x7f000001).bigEndian
var proto = Array("interop".utf8)
proto.withUnsafeMutableBufferPointer { p in
    var alpn = QUIC_BUFFER(Length: UInt32(p.count), Buffer: p.baseAddress)
    check(api.ConfigurationOpen(registration, &alpn, 1, nil, 0, nil, &config))
    "pki/leaf.key".withCString { key in
        "pki/leaf.crt".withCString { cert in
            var files = QUIC_CERTIFICATE_FILE(PrivateKeyFile: key, CertificateFile: cert)
            withUnsafeMutablePointer(to: &files) { pointer in
                var cred = QUIC_CREDENTIAL_CONFIG()
                cred.Type = QUIC_CREDENTIAL_TYPE_CERTIFICATE_FILE
                cred.CertificateFile = pointer
                check(api.ConfigurationLoadCredential(config, &cred))
            }
        }
    }
    check(api.ListenerOpen(registration, incoming, nil, &listener))
    check(api.ListenerStart(listener, &alpn, 1, &address))
}
size = UInt32(MemoryLayout<QUIC_ADDR>.size)
check(api.GetParam(listener, UInt32(QUIC_PARAM_LISTENER_LOCAL_ADDRESS), &size, &address))
print(UInt16(bigEndian: address.Ipv4.sin_port))
fflush(stdout)
dispatchMain()
