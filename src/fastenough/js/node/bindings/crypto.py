"""``internalBinding('crypto')``: the byte work of ``node:crypto``, with the
standard library's ``hashlib``, ``hmac``, ``secrets`` and ``os.urandom``. Names, argument checks and
errors are the JS's (``lib/internal/crypto/``).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

#: ``hashlib``'s name of each digest, and the other names Node (OpenSSL) has
#: for it, all lowercase: OpenSSL's lookup ignores ASCII case.
_ALIASES = {
    "blake2b": "blake2b512 blake2b-512",
    "blake2s": "blake2s256 blake2s-256",
    "md5": "md5 rsa-md5 md5withrsaencryption ssl3-md5 1.2.840.113549.2.5",
    "md5-sha1": "md5-sha1",
    "ripemd160": "ripemd160 ripemd-160 ripemd rmd160 rsa-ripemd160 ripemd160withrsa",
    "sha1": "sha1 sha-1 rsa-sha1 rsa-sha1-2 sha1withrsaencryption ssl3-sha1 dss1"
    " 1.3.14.3.2.26",
    "sm3": "sm3 rsa-sm3 sm3withrsaencryption",
}
_OID = "2.16.840.1.101.3.4.2."
for _bits, _arc in (("224", "4"), ("256", "1"), ("384", "2"), ("512", "3")):
    _ALIASES[f"sha{_bits}"] = (
        f"sha{_bits} sha-{_bits} sha2-{_bits} rsa-sha{_bits}"
        f" sha{_bits}withrsaencryption {_OID}{_arc}"
    )
for _bits, _arc in (("224", "5"), ("256", "6")):
    _ALIASES[f"sha512_{_bits}"] = (
        f"sha512-{_bits} sha-512/{_bits} sha2-512/{_bits} rsa-sha512/{_bits}"
        f" sha512-{_bits}withrsaencryption {_OID}{_arc}"
    )
for _bits, _arc in (("224", "7"), ("256", "8"), ("384", "9"), ("512", "10")):
    _ALIASES[f"sha3_{_bits}"] = (
        f"sha3-{_bits} rsa-sha3-{_bits}"
        f" id-rsassa-pkcs1-v1_5-with-sha3-{_bits} {_OID}{_arc}"
    )
_ALIASES["shake_128"] = f"shake128 shake-128 {_OID}11"
_ALIASES["shake_256"] = f"shake256 shake-256 {_OID}12"

_NAMES = {
    alias: name for name, aliases in _ALIASES.items() for alias in aliases.split()
}

#: Names OpenSSL knows and Node cannot use either.
_UNSUPPORTED = frozenset(("md4", "rsa-md4", "mdc2", "rsa-mdc2", "whirlpool"))

#: What Node's ``getHashes()`` lists, in its order; those ``hashlib`` has.
_LISTED = """
RSA-MD5 RSA-RIPEMD160 RSA-SHA1 RSA-SHA1-2 RSA-SHA224 RSA-SHA256 RSA-SHA3-224
RSA-SHA3-256 RSA-SHA3-384 RSA-SHA3-512 RSA-SHA384 RSA-SHA512 RSA-SHA512/224
RSA-SHA512/256 RSA-SM3 blake2b-512 blake2b512 blake2s-256 blake2s256
id-rsassa-pkcs1-v1_5-with-sha3-224 id-rsassa-pkcs1-v1_5-with-sha3-256
id-rsassa-pkcs1-v1_5-with-sha3-384 id-rsassa-pkcs1-v1_5-with-sha3-512 md5
md5-sha1 md5WithRSAEncryption ripemd ripemd-160 ripemd160 ripemd160WithRSA
rmd160 sha-1 sha-224 sha-256 sha-384 sha-512 sha-512/224 sha-512/256 sha1
sha1WithRSAEncryption sha2-224 sha2-256 sha2-384 sha2-512 sha2-512/224
sha2-512/256 sha224 sha224WithRSAEncryption sha256 sha256WithRSAEncryption
sha3-224 sha3-256 sha3-384 sha3-512 sha384 sha384WithRSAEncryption sha512
sha512-224 sha512-224WithRSAEncryption sha512-256 sha512-256WithRSAEncryption
sha512WithRSAEncryption shake-128 shake-256 shake128 shake256 sm3
sm3WithRSAEncryption ssl3-md5 ssl3-sha1
""".split()  # noqa: SIM905

#: The longest XOF output ``hashlib`` makes.
_MAX_XOF = 2**29 - 1
#: The longest derived key made here: more would only run out of memory.
_MAX_DERIVED = 2**30
#: ``hashlib.scrypt`` takes its memory limit as a C int.
_MAX_SCRYPT_MEMORY = 2**31 - 1


def _hkdf(name: str, key: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    """HKDF (RFC 5869)."""
    size = hashlib.new(name).digest_size
    extracted = hmac.digest(salt or bytes(size), key, name)
    output = bytearray()
    block = b""
    for counter in range(1, (length + size - 1) // size + 1):
        block = hmac.digest(extracted, block + info + bytes((counter,)), name)
        output += block
    return bytes(output[:length])


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    make_handle = realm.evaluate_script(
        "(update, digest, copy, size) => ({ update, digest, copy, size })"
    )
    make_list = realm.evaluate_script("(...items) => items")

    def bytes_of(value: Any) -> Any:
        try:
            return realm.buffer_view(value)
        except TypeError:  # detached: no bytes
            return b""

    def handle(state: Any) -> Any:
        def update(data: Any) -> None:
            state.update(bytes_of(data))

        def digest(length: Any) -> js.Object:
            if state.digest_size:
                return realm.create_array_buffer(state.digest())
            if length > _MAX_XOF:
                raise js.RangeError("Array buffer allocation failed")
            return realm.create_array_buffer(state.digest(int(length)))

        def copy() -> Any:
            return handle(state.copy())

        return realm.call(
            make_handle,
            None,
            realm.host_function(update, "update", 1),
            realm.host_function(digest, "digest", 1),
            realm.host_function(copy, "copy", 0),
            float(state.digest_size),
        )

    def resolve(name: Any) -> Any:
        """The ``hashlib`` name, ``""`` for a digest nobody here can use,
        ``undefined`` for a name that is no digest.
        """
        text = str(name)
        if not text.isascii():
            return js.Undefined
        text = text.lower()
        if text in _UNSUPPORTED:
            return ""
        found = _NAMES.get(text)
        if found is None or found not in hashlib.algorithms_available:
            return js.Undefined
        return found

    def hashes() -> Any:
        names = [name for name in _LISTED if resolve(name) not in ("", js.Undefined)]
        return realm.call(make_list, None, *names)

    def create_hash(name: Any) -> Any:
        return handle(hashlib.new(str(name)))

    def create_hmac(name: Any, key: Any) -> Any:
        return handle(hmac.new(bytes(bytes_of(key)), digestmod=str(name)))

    def random_fill(view: Any, offset: Any, size: Any) -> None:
        start, count = int(offset), int(size)
        if count:
            bytes_of(view)[start : start + count] = os.urandom(count)

    def random_below(limit: Any) -> float:
        return float(secrets.randbelow(int(limit)))

    def timing_safe_equal(first: Any, second: Any) -> bool:
        return hmac.compare_digest(bytes_of(first), bytes_of(second))

    def derived(length: Any) -> int:
        count = int(length)
        if count > _MAX_DERIVED:
            raise js.RangeError("Array buffer allocation failed")
        return count

    def pbkdf2(
        name: Any, password: Any, salt: Any, iterations: Any, length: Any
    ) -> js.Object:
        key = hashlib.pbkdf2_hmac(
            str(name),
            bytes(bytes_of(password)),
            bytes(bytes_of(salt)),
            int(iterations),
            derived(length),
        )
        return realm.create_array_buffer(key)

    def scrypt(
        password: Any, salt: Any, n: Any, r: Any, p: Any, length: Any
    ) -> js.Object:
        count = derived(length)
        if not count:
            return realm.create_array_buffer(b"")
        # What OpenSSL counts; the JS checked it against ``maxmem``.
        needed = 128 * int(r) * (int(n) + int(p) + 2)
        if needed > _MAX_SCRYPT_MEMORY:
            raise js.RangeError("Array buffer allocation failed")
        key = hashlib.scrypt(
            bytes(bytes_of(password)),
            salt=bytes(bytes_of(salt)),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=needed,
            dklen=count,
        )
        return realm.create_array_buffer(key)

    def hkdf(name: Any, key: Any, salt: Any, info: Any, length: Any) -> js.Object:
        output = _hkdf(
            str(name),
            bytes(bytes_of(key)),
            bytes(bytes_of(salt)),
            bytes(bytes_of(info)),
            int(length),
        )
        return realm.create_array_buffer(output)

    for name, function, length in (
        ("randomFill", random_fill, 3),
        ("randomBelow", random_below, 1),
        ("timingSafeEqual", timing_safe_equal, 2),
        ("pbkdf2", pbkdf2, 5),
        ("scrypt", scrypt, 6),
        ("hkdf", hkdf, 5),
        ("resolve", resolve, 1),
        ("getHashes", hashes, 0),
        ("createHash", create_hash, 1),
        ("createHmac", create_hmac, 2),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding
