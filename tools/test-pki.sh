#!/bin/bash
# Only for loopback tests. A fresh private CA and DNS server identity.
set -euo pipefail
umask 077
mkdir -p "$1"
cd "$1"
cat >local.cnf <<'CONF'
[req]
distinguished_name=dn
prompt=no
[dn]
CN=localhost
[signer]
basicConstraints=critical,CA:TRUE
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
[server]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost
CONF
for name in ca other leaf; do
    openssl ecparam -name prime256v1 -genkey -noout -out "$name.key"
done
for name in ca other; do
    openssl req -config local.cnf -x509 -new -key "$name.key" -days 2 -sha256 -subj "/CN=WebTransport $name test only" -extensions signer -out "$name.crt"
done
openssl req -config local.cnf -new -key leaf.key -out leaf.csr
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -set_serial 12 -days 1 -sha256 -extfile local.cnf -extensions server -out leaf.crt 2>issue.log
openssl verify -CAfile ca.crt leaf.crt
