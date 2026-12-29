#!/bin/sh
# Remakes the certificates and keys of the TLS tests with openssl (3.4 or
# later, for -not_before). Every key here is for tests only: it is public,
# never use it for anything else. Everything is valid for 100 years except
# `expired`, which ran out in 2021.
#
#   ca          the test root
#   server      localhost and 127.0.0.1, signed by ca
#   client      a client certificate, signed by ca
#   expired     as server, out of date
#   othername   for other.example only, signed by ca
#   selfsigned  localhost, signed by itself
#   ec          an ECDSA server certificate, signed by ca
#   inter       an intermediate CA signed by ca; chain is its server
#               certificate followed by it
#   server-key-encrypted  server's key, passphrase "test-only"
set -eu
cd "$(dirname "$0")"
work=$(mktemp -d)

rsa() { openssl genrsa -out "$1-key.testpem" 2048 2>/dev/null; }

# issue NAME CA SUBJECT EXTENSIONS [DATES...]
issue() {
    name=$1 ca=$2 subject=$3 ext=$4
    shift 4
    printf '%s\n' "$ext" 'subjectKeyIdentifier=hash' 'authorityKeyIdentifier=keyid' |
        tr ';' '\n' > "$work/ext"
    openssl req -new -key "$name-key.testpem" -subj "$subject" -out "$work/csr"
    openssl x509 -req -in "$work/csr" -CA "$ca-cert.testpem" \
        -CAkey "$ca-key.testpem" -CAcreateserial -CAserial "$work/serial" \
        -sha256 -extfile "$work/ext" "$@" -out "$name-cert.testpem" 2>/dev/null
}

selfsign() {
    name=$1 subject=$2
    shift 2
    openssl req -x509 -new -key "$name-key.testpem" -subj "$subject" \
        -sha256 -days 36500 "$@" -out "$name-cert.testpem"
}

names='subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1'
server="basicConstraints=CA:FALSE;keyUsage=digitalSignature,keyEncipherment;extendedKeyUsage=serverAuth;$names"

rsa ca
selfsign ca '/C=ID/O=fastenough tests/CN=Test CA' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign'
rsa server
issue server ca '/C=ID/O=fastenough tests/OU=server/CN=localhost' "$server" -days 36500
rsa client
issue client ca '/O=fastenough tests/CN=Test Client' \
    'basicConstraints=CA:FALSE;extendedKeyUsage=clientAuth' -days 36500
rsa expired
issue expired ca '/CN=localhost' "$server" \
    -not_before 20200101000000Z -not_after 20210101000000Z
rsa othername
issue othername ca '/CN=other.example' \
    'basicConstraints=CA:FALSE;subjectAltName=DNS:other.example,DNS:*.wild.example' -days 36500
rsa selfsigned
selfsign selfsigned '/CN=localhost' -addext "$names"
openssl ecparam -name prime256v1 -genkey -noout -out ec-key.testpem
issue ec ca '/CN=localhost' "$server" -days 36500
rsa inter
issue inter ca '/CN=Test Intermediate' \
    'basicConstraints=critical,CA:TRUE;keyUsage=critical,keyCertSign' -days 36500
rsa chain
issue chain inter '/CN=localhost' "$server" -days 36500
cat inter-cert.testpem >> chain-cert.testpem
openssl pkey -in server-key.testpem -aes256 -passout pass:test-only \
    -out server-key-encrypted.testpem
