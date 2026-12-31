//! AWS-LC 5.19 C ABI bridge. Blood cannot construct SSL_QUIC_METHOD function
//! pointers or retain a callback buffer across SSL_do_handshake. No packet,
//! certificate, TLS record or stream processing happens in this file.
#![no_std]
use core::{ffi::c_void as Opaque, mem::size_of, ptr::{self, copy_nonoverlapping as copy}};

type Ptr = *mut Opaque;
type Secret = unsafe extern "C" fn(Ptr, i32, Ptr, *const u8, usize) -> i32;

#[repr(C)]
struct Methods {
    read: Secret,
    write: Secret,
    data: unsafe extern "C" fn(Ptr, i32, *const u8, usize) -> i32,
    flush: extern "C" fn(Ptr) -> i32,
    alert: extern "C" fn(Ptr, i32, u8) -> i32,
}

extern "C" {
    fn anomaly_awslc_SSL_set_quic_method(ssl: Ptr, methods: *const Methods) -> i32;
    fn anomaly_awslc_SSL_set_ex_data(ssl: Ptr, i: i32, data: Ptr) -> i32;
    fn anomaly_awslc_SSL_get_ex_data(ssl: Ptr, i: i32) -> Ptr;
    fn anomaly_awslc_SSL_CIPHER_get_protocol_id(cipher: Ptr) -> u16;
    fn anomaly_awslc_SSL_get_peer_quic_transport_params(ssl: Ptr, p: *mut *const u8, n: *mut usize);
    fn anomaly_awslc_SSL_get0_alpn_selected(ssl: Ptr, p: *mut *const u8, n: *mut u32);
    fn anomaly_awslc_SSL_CTX_set_alpn_select_cb(ctx: Ptr,
        cb: unsafe extern "C" fn(Ptr, *mut *const u8, *mut u8, *const u8, u32, Ptr) -> i32, arg: Ptr);
    fn anomaly_awslc_OPENSSL_zalloc(n: usize) -> Ptr;
    fn anomaly_awslc_OPENSSL_clear_free(ptr: Ptr, n: usize);
    fn anomaly_awslc_OPENSSL_cleanse(ptr: Ptr, n: usize);
}

struct Buffer<const N: usize> { bytes: [u8; N], used: usize, suite: u16 }
impl<const N: usize> Buffer<N> {
    unsafe fn append(&mut self, ptr: *const u8, n: usize) -> i32 {
        if n > N - self.used || ptr.is_null() { return 0; }
        copy(ptr, self.bytes.as_mut_ptr().add(self.used), n);
        self.used += n;
        1
    }
    unsafe fn drain(&mut self, out: *mut u8, cap: usize) -> i32 {
        let n = self.used;
        if n > cap { return -1; }
        if n > 0 {
            copy(self.bytes.as_ptr(), out, n);
            anomaly_awslc_OPENSSL_cleanse(self.bytes.as_mut_ptr().cast(), n);
            self.used = 0;
        }
        n as i32
    }
}

// One exclusive SSL owner. No Rust reference or callback outlives the SSL.
struct Inbox { messages: [Buffer<65536>; 4], keys: [[Buffer<48>; 2]; 4] }

unsafe fn inbox(ssl: Ptr) -> *mut Inbox { anomaly_awslc_SSL_get_ex_data(ssl, 0).cast() }

unsafe extern "C" fn secret<const WRITE: bool>(ssl: Ptr, level: i32, cipher: Ptr, p: *const u8, n: usize) -> i32 {
    let Some(pair) = (*inbox(ssl)).keys.get_mut(level as usize) else { return 0 };
    let slot = &mut pair[WRITE as usize];
    if slot.used != 0 { return 0; }
    slot.suite = anomaly_awslc_SSL_CIPHER_get_protocol_id(cipher);
    slot.append(p, n)
}
unsafe extern "C" fn data(ssl: Ptr, level: i32, p: *const u8, n: usize) -> i32 {
    let Some(slot) = (*inbox(ssl)).messages.get_mut(level as usize) else { return 0 };
    slot.append(p, n)
}
extern "C" fn flush(_: Ptr) -> i32 { 1 }
extern "C" fn alert(_: Ptr, _: i32, _: u8) -> i32 { 1 }
static METHODS: Methods = Methods { read: secret::<false>, write: secret::<true>, data, flush, alert };

#[no_mangle]
pub unsafe extern "C" fn ul_quic_bind(ssl: Ptr) -> i32 {
    let p = anomaly_awslc_OPENSSL_zalloc(size_of::<Inbox>());
    if p.is_null() { return 0; }
    if anomaly_awslc_SSL_set_quic_method(ssl, &METHODS) == 1 &&
       anomaly_awslc_SSL_set_ex_data(ssl, 0, p) == 1 { return 1; }
    anomaly_awslc_OPENSSL_clear_free(p, size_of::<Inbox>());
    0
}

#[no_mangle]
pub unsafe extern "C" fn ul_quic_unbind(ssl: Ptr) {
    let p = anomaly_awslc_SSL_get_ex_data(ssl, 0);
    anomaly_awslc_SSL_set_ex_data(ssl, 0, ptr::null_mut());
    anomaly_awslc_OPENSSL_clear_free(p, size_of::<Inbox>());
}

#[no_mangle]
pub unsafe extern "C" fn ul_quic_take(ssl: Ptr, level: u32, kind: u32, suite: *mut u16, out: *mut u8, cap: usize) -> i32 {
    let p = inbox(ssl);
    if p.is_null() || level > 3 || kind > 2 { return -1; }
    if kind == 2 { return (*p).messages[level as usize].drain(out, cap); }
    let slot = &mut (*p).keys[level as usize][kind as usize];
    *suite = slot.suite;
    slot.drain(out, cap)
}

#[no_mangle]
pub unsafe extern "C" fn ul_tls_peer(ssl: Ptr, params: u32, out: *mut u8, cap: usize) -> i32 {
    let mut p = ptr::null();
    let mut n = 0;
    if params != 0 {
        anomaly_awslc_SSL_get_peer_quic_transport_params(ssl, &mut p, &mut n);
    } else {
        let mut len = 0;
        anomaly_awslc_SSL_get0_alpn_selected(ssl, &mut p, &mut len);
        n = len as usize;
    }
    if n == 0 { return 0; }
    if n > cap || p.is_null() { return -1; }
    copy(p, out, n);
    n as i32
}

unsafe extern "C" fn select(_: Ptr, out: *mut *const u8, len: *mut u8, input: *const u8, n: u32, arg: Ptr) -> i32 {
    let mut p = input;
    let mut left = n as usize;
    while left > 0 {
        let size = *p as usize;
        if size == 0 || size >= left { return 2; }
        if size == 2 && *p.add(1) == b'h' && *p.add(2) == *arg.cast::<u8>() {
            *out = p.add(1);
            *len = 2;
            return 0;
        }
        left -= size + 1;
        p = p.add(size + 1);
    }
    2
}

#[no_mangle]
pub unsafe extern "C" fn ul_tls_select(ctx: Ptr, protocol: u8) {
    let which: &'static u8 = if protocol == b'3' { &b'3' } else { &b'2' };
    anomaly_awslc_SSL_CTX_set_alpn_select_cb(ctx, select, ptr::from_ref(which).cast_mut().cast());
}
