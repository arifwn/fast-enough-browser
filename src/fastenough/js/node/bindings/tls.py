"""``internalBinding('tls')``: TLS with :mod:`ssl`, without sockets.

A connection is an ``SSLObject`` between two ``MemoryBIO``. JS feeds it the
bytes that came from the transport (:func:`feed`), asks for the handshake or
for plaintext, and takes the bytes to send (:func:`take`). Nothing here
touches a socket or calls into JS, so every function returns a plain value.

A function that can fail returns the failure as a JSON string
``{"code", "message", "library", "reason", "verify"}``, which JS turns into
Node's error. No message holds key material.

Certificate checks are OpenSSL's: with ``verify`` ``'required'`` the
handshake fails on a bad chain. ``ssl`` cannot say what is wrong with a chain
it did not check, so :func:`verify` (for ``rejectUnauthorized: false``) runs
the chain the server sent through a second, private handshake with
verification on, in which this module plays a TLS 1.2 server up to its
``Certificate`` message. That needs no key, and the answer is OpenSSL's own.

Names are never checked here: ``checkServerIdentity`` in JS does that, as in
Node.
"""

from __future__ import annotations

import _ssl
import base64
import collections
import hashlib
import json
import os
import re
import secrets
import ssl
import tempfile
import warnings
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_READ_SIZE = 64 * 1024
#: Sessions kept for resumption, newest last.
_SESSIONS = 100
#: A ``ClientHello`` longer than this is left to OpenSSL.
_HELLO_LIMIT = 128 * 1024

_VERSIONS = {
    "TLSv1": "TLSv1",
    "TLSv1.1": "TLSv1_1",
    "TLSv1.2": "TLSv1_2",
    "TLSv1.3": "TLSv1_3",
}

#: ``X509_V_ERR_*``, the codes Node gives a certificate that does not verify.
_VERIFY_CODES = {
    2: "UNABLE_TO_GET_ISSUER_CERT",
    3: "UNABLE_TO_GET_CRL",
    4: "UNABLE_TO_DECRYPT_CERT_SIGNATURE",
    5: "UNABLE_TO_DECRYPT_CRL_SIGNATURE",
    6: "UNABLE_TO_DECODE_ISSUER_PUBLIC_KEY",
    7: "CERT_SIGNATURE_FAILURE",
    8: "CRL_SIGNATURE_FAILURE",
    9: "CERT_NOT_YET_VALID",
    10: "CERT_HAS_EXPIRED",
    11: "CRL_NOT_YET_VALID",
    12: "CRL_HAS_EXPIRED",
    13: "ERROR_IN_CERT_NOT_BEFORE_FIELD",
    14: "ERROR_IN_CERT_NOT_AFTER_FIELD",
    15: "ERROR_IN_CRL_LAST_UPDATE_FIELD",
    16: "ERROR_IN_CRL_NEXT_UPDATE_FIELD",
    17: "OUT_OF_MEM",
    18: "DEPTH_ZERO_SELF_SIGNED_CERT",
    19: "SELF_SIGNED_CERT_IN_CHAIN",
    20: "UNABLE_TO_GET_ISSUER_CERT_LOCALLY",
    21: "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
    22: "CERT_CHAIN_TOO_LONG",
    23: "CERT_REVOKED",
    24: "INVALID_CA",
    25: "PATH_LENGTH_EXCEEDED",
    26: "INVALID_PURPOSE",
    27: "CERT_UNTRUSTED",
    28: "CERT_REJECTED",
    62: "HOSTNAME_MISMATCH",
}


def _error(
    code: str,
    message: str,
    library: str | None = None,
    reason: str | None = None,
    *,
    verify: bool = False,
) -> str:
    return json.dumps(
        {
            "code": code,
            "message": message,
            "library": library,
            "reason": reason,
            "verify": verify,
        }
    )


def _verify_error(number: int, message: str, obj: ssl.SSLObject | None) -> str:
    # OpenSSL stops at the first failure; Node reads on and reports the last,
    # which for a leaf that came alone is that nothing vouches for it.
    if number == 20 and obj is not None and _sent(obj) == 1:
        number, message = 21, "unable to verify the first certificate"
    return _error(_VERIFY_CODES.get(number, "UNSPECIFIED"), message, verify=True)


def _sent(obj: ssl.SSLObject) -> int:
    """How many certificates the peer sent."""
    try:
        return len(obj._sslobj.get_unverified_chain() or [])
    except (ssl.SSLError, ValueError, AttributeError):
        return 0


def _ssl_error(error: Exception, obj: ssl.SSLObject | None = None) -> str:
    """What JS is told of an exception of :mod:`ssl`."""
    if isinstance(error, ssl.SSLCertVerificationError):
        return _verify_error(error.verify_code, error.verify_message, obj)
    text = str(error.args[-1] if error.args else error)
    match = re.fullmatch(r"(?:\[[^\]]*\] )?(.*?)(?: \(_ssl\.c:\d+\))?", text, re.DOTALL)
    reason = match[1] if match else text
    name = getattr(error, "reason", None)
    if name == "KEY_VALUES_MISMATCH":
        library = "x509 certificate routines"
        return _error(
            "ERR_OSSL_X509_KEY_VALUES_MISMATCH",
            f"error:05800074:{library}::key values mismatch",
            library,
            "key values mismatch",
        )
    if "No cipher can be selected" in reason:
        return _error(
            "ERR_SSL_NO_CIPHER_MATCH",
            "error:0A0000B9:SSL routines::no cipher match",
            "SSL routines",
            "no cipher match",
        )
    if name is None and not isinstance(error, ssl.SSLError):
        return _error("ERR_TLS_FAILED", reason)
    # Node names a code after OpenSSL's text for the reason.
    code = "ERR_SSL_" + reason.upper().replace(" ", "_")
    return _error(code, f"SSL routines::{reason}", "SSL routines", reason)


def _pem_error(reason: str) -> str:
    if reason == "no start line":
        return _error(
            "ERR_OSSL_PEM_NO_START_LINE",
            "error:0480006C:PEM routines::no start line",
            "PEM routines",
            reason,
        )
    if reason == "bad decrypt":
        return _error(
            "ERR_OSSL_BAD_DECRYPT",
            "error:1C800064:Provider routines::bad decrypt",
            "Provider routines",
            reason,
        )
    if reason == "unsupported":
        return _error(
            "ERR_OSSL_UNSUPPORTED",
            "error:1E08010C:DECODER routines::unsupported",
            "DECODER routines",
            reason,
        )
    return _error("ERR_OSSL_PEM_BAD_BASE64_DECODE", f"PEM routines::{reason}")


# Certificates -----------------------------------------------------------------


def _der(data: bytes, offset: int) -> tuple[int, int, int]:
    """The tag, start of the contents and end of the DER value at ``offset``."""
    tag = data[offset]
    length = data[offset + 1]
    offset += 2
    if length & 0x80:
        size = length & 0x7F
        length = int.from_bytes(data[offset : offset + size], "big")
        offset += size
    if offset + length > len(data):
        raise ValueError("truncated DER")
    return tag, offset, offset + length


def _children(data: bytes, start: int, end: int) -> list[tuple[int, int, int, int]]:
    """``(tag, header start, contents start, end)`` of the values inside."""
    found = []
    while start < end:
        tag, inner, stop = _der(data, start)
        found.append((tag, start, inner, stop))
        start = stop
    return found


def _oid(data: bytes) -> str:
    numbers = []
    value = 0
    for byte in data:
        value = value << 7 | (byte & 0x7F)
        if not byte & 0x80:
            numbers.append(value)
            value = 0
    if not numbers:
        return ""
    first = min(numbers[0] // 40, 2)
    return ".".join(map(str, [first, numbers[0] - 40 * first, *numbers[1:]]))


_NAMES = {
    "2.5.4.3": "CN",
    "2.5.4.4": "SN",
    "2.5.4.5": "serialNumber",
    "2.5.4.6": "C",
    "2.5.4.7": "L",
    "2.5.4.8": "ST",
    "2.5.4.9": "street",
    "2.5.4.10": "O",
    "2.5.4.11": "OU",
    "2.5.4.12": "title",
    "2.5.4.15": "businessCategory",
    "2.5.4.17": "postalCode",
    "2.5.4.42": "GN",
    "2.5.4.97": "organizationIdentifier",
    "1.2.840.113549.1.9.1": "emailAddress",
    "0.9.2342.19200300.100.1.25": "DC",
    "0.9.2342.19200300.100.1.1": "UID",
    "1.3.6.1.4.1.311.60.2.1.1": "jurisdictionL",
    "1.3.6.1.4.1.311.60.2.1.2": "jurisdictionST",
    "1.3.6.1.4.1.311.60.2.1.3": "jurisdictionC",
}

_CURVES = {
    "1.2.840.10045.3.1.7": ("prime256v1", "P-256", 256),
    "1.3.132.0.34": ("secp384r1", "P-384", 384),
    "1.3.132.0.35": ("secp521r1", "P-521", 521),
    "1.3.132.0.33": ("secp224r1", "P-224", 224),
    "1.3.132.0.10": ("secp256k1", None, 256),
}

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def _text(data: bytes, tag: int) -> str:
    if tag == 0x1E:  # BMPString
        return data.decode("utf-16-be", "replace")
    if tag == 0x1C:  # UniversalString
        return data.decode("utf-32-be", "replace")
    if tag == 0x14:  # T61String
        return data.decode("latin-1")
    return data.decode("utf-8", "replace")


def _name(data: bytes, start: int, end: int) -> list[list[str]]:
    pairs = []
    for _, _, inner, stop in _children(data, start, end):
        for _, _, first, last in _children(data, inner, stop):
            parts = _children(data, first, last)
            oid = _oid(data[parts[0][2] : parts[0][3]])
            tag, _, value, value_end = parts[1]
            pairs.append([_NAMES.get(oid, oid), _text(data[value:value_end], tag)])
    return pairs


def _time(data: bytes, tag: int) -> str:
    text = data.decode("ascii", "replace").rstrip("Z")
    if tag == 0x17:  # UTCTime
        text = ("20" if int(text[:2]) < 50 else "19") + text
    month = _MONTHS[int(text[4:6]) - 1]
    clock = f"{text[8:10]}:{text[10:12]}:{text[12:14] or '00'}"
    return f"{month} {int(text[6:8]):>2} {clock} {text[:4]} GMT"


def _alt_value(value: str) -> str:
    """A name of a subject alternative name, quoted if it could be read as
    more than itself (as Node does), so that no name can pose as a list.
    """
    if re.search(r"""["'\\,\x00-\x1f\x7f-\U0010ffff]""", value):
        return json.dumps(value)
    return value


def _address(raw: bytes) -> str:
    if len(raw) == 4:
        return ".".join(map(str, raw))
    if len(raw) == 16:
        return ":".join(
            f"{int.from_bytes(raw[i : i + 2], 'big'):X}" for i in range(0, 16, 2)
        )
    return "<invalid>"


def _general_name(data: bytes, tag: int, start: int, end: int) -> str:
    raw = data[start:end]
    if tag == 0x82:
        return "DNS:" + _alt_value(raw.decode("latin-1"))
    if tag == 0x87:
        return "IP Address:" + _address(raw)
    if tag == 0x81:
        return "email:" + _alt_value(raw.decode("latin-1"))
    if tag == 0x86:
        return "URI:" + _alt_value(raw.decode("latin-1"))
    if tag == 0x88:
        return "Registered ID:" + _oid(raw)
    if tag == 0xA4:
        _, inner, stop = _der(data, start)
        pairs = _name(data, inner, stop)
        return "DirName:" + _alt_value("/".join(f"{k}={v}" for k, v in pairs))
    return "othername:<unsupported>"


def _fingerprint(data: bytes) -> str:
    return ":".join(f"{byte:02X}" for byte in data)


def _base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _certificate(data: bytes) -> dict[str, Any]:
    """The fields of Node's certificate object, from DER."""
    _, inner, _ = _der(data, 0)
    _, body, body_end = _der(data, inner)
    fields = _children(data, body, body_end)
    if fields[0][0] == 0xA0:  # the version
        fields = fields[1:]
    serial, _, issuer, validity, subject, public, *rest = fields
    found: dict[str, Any] = {
        "subject": _name(data, subject[2], subject[3]),
        "issuer": _name(data, issuer[2], issuer[3]),
        "serialNumber": data[serial[2] : serial[3]].lstrip(b"\0").hex().upper() or "0",
        "selfIssued": data[issuer[1] : issuer[3]] == data[subject[1] : subject[3]],
        "ca": False,
        "raw": _base64(data),
    }
    times = _children(data, validity[2], validity[3])
    found["valid_from"] = _time(data[times[0][2] : times[0][3]], times[0][0])
    found["valid_to"] = _time(data[times[1][2] : times[1][3]], times[1][0])
    for field, hasher in (
        ("fingerprint", hashlib.sha1),
        ("fingerprint256", hashlib.sha256),
        ("fingerprint512", hashlib.sha512),
    ):
        found[field] = _fingerprint(hasher(data).digest())

    algorithm, key = _children(data, public[2], public[3])
    parts = _children(data, algorithm[2], algorithm[3])
    kind = _oid(data[parts[0][2] : parts[0][3]])
    bits = data[key[2] + 1 : key[3]]  # after the count of unused bits
    if kind == "1.2.840.113549.1.1.1":
        _, first, last = _der(bits, 0)
        numbers = _children(bits, first, last)
        modulus = int.from_bytes(bits[numbers[0][2] : numbers[0][3]], "big")
        exponent = int.from_bytes(bits[numbers[1][2] : numbers[1][3]], "big")
        found["modulus"] = f"{modulus:X}"
        found["exponent"] = hex(exponent)
        found["bits"] = modulus.bit_length()
        found["pubkey"] = _base64(data[public[1] : public[3]])
    elif kind == "1.2.840.10045.2.1" and len(parts) > 1:
        curve = _CURVES.get(_oid(data[parts[1][2] : parts[1][3]]))
        if curve:
            found["asn1Curve"], found["nistCurve"], found["bits"] = curve
        found["pubkey"] = _base64(bits)

    for field in rest:
        if field[0] != 0xA3:  # the extensions
            continue
        _, first, last = _der(data, field[2])
        for _, _, start, stop in _children(data, first, last):
            items = _children(data, start, stop)
            oid = _oid(data[items[0][2] : items[0][3]])
            _, _, value, _ = items[-1]  # the OCTET STRING
            _, content, content_end = _der(data, value)
            if oid == "2.5.29.19":
                for tag_, _, at, _ in _children(data, content, content_end):
                    if tag_ == 0x01:
                        found["ca"] = data[at] != 0
            elif oid == "2.5.29.37":
                found["ext_key_usage"] = [
                    _oid(data[a:b])
                    for _, _, a, b in _children(data, content, content_end)
                ]
            elif oid == "2.5.29.17":
                found["subjectaltname"] = ", ".join(
                    _general_name(data, t, a, b)
                    for t, _, a, b in _children(data, content, content_end)
                )
            elif oid == "1.3.6.1.5.5.7.1.1":
                access: dict[str, list[str]] = {}
                for _, _, a, b in _children(data, content, content_end):
                    pair = _children(data, a, b)
                    method = _oid(data[pair[0][2] : pair[0][3]])
                    method = {
                        "1.3.6.1.5.5.7.48.1": "OCSP",
                        "1.3.6.1.5.5.7.48.2": "CA Issuers",
                    }.get(method, method)
                    where = pair[1]
                    text = _general_name(data, where[0], where[2], where[3])
                    kind_, _, name = text.partition(":")
                    access.setdefault(f"{method} - {kind_}", []).append(name)
                found["infoAccess"] = access
    return found


def _describe(der: bytes) -> dict[str, Any]:
    try:
        return _certificate(der)
    except (ValueError, IndexError):
        # OpenSSL took it but the fields could not be read: say what is sure.
        return {"subject": [], "issuer": [], "raw": _base64(der)}


def _pem_certificates(text: str) -> list[bytes]:
    found = []
    for block in re.findall(
        r"-----BEGIN (?:TRUSTED |X509 )?CERTIFICATE-----(.*?)-----END", text, re.DOTALL
    ):
        try:
            found.append(base64.b64decode("".join(block.split())))
        except ValueError:
            continue
    return found


# ClientHello ------------------------------------------------------------------


def _client_hello(data: bytes) -> dict[str, Any] | bool | None:
    """The server name and protocols a ``ClientHello`` asks for; ``None``
    while it is incomplete, ``False`` if these bytes are not one.
    """
    if len(data) > _HELLO_LIMIT:
        return False
    message = bytearray()
    offset = 0
    while True:
        if len(message) >= 4:
            if message[0] != 1:
                return False
            length = int.from_bytes(message[1:4], "big")
            if len(message) >= 4 + length:
                break
        if len(data) > offset and data[offset] != 22:
            return False
        if len(data) < offset + 5:
            return None
        size = int.from_bytes(data[offset + 3 : offset + 5], "big")
        if not size:
            return False
        if len(data) < offset + 5 + size:
            return None
        message += data[offset + 5 : offset + 5 + size]
        offset += 5 + size
    hello = bytes(message[4 : 4 + length])
    result: dict[str, Any] = {"servername": None, "alpn": []}
    try:
        at = 34  # version and random
        at += 1 + hello[at]  # session id
        at += 2 + int.from_bytes(hello[at : at + 2], "big")  # cipher suites
        at += 1 + hello[at]  # compression methods
        end = at + 2 + int.from_bytes(hello[at : at + 2], "big")
        at += 2
        while at + 4 <= end:
            kind = int.from_bytes(hello[at : at + 2], "big")
            size = int.from_bytes(hello[at + 2 : at + 4], "big")
            body = hello[at + 4 : at + 4 + size]
            at += 4 + size
            if kind == 0 and len(body) > 5 and body[2] == 0:
                length = int.from_bytes(body[3:5], "big")
                result["servername"] = body[5 : 5 + length].decode("latin-1")
            elif kind == 16:
                index = 2
                while index < len(body):
                    length = body[index]
                    name = body[index + 1 : index + 1 + length]
                    result["alpn"].append(name.decode("latin-1"))
                    index += 1 + length
    except IndexError:
        return False
    return result


# Contexts and connections -----------------------------------------------------


class _Context:
    __slots__ = ("alpn", "context", "leaf", "number", "probe", "server", "spec")

    def __init__(self, number: int, spec: dict[str, Any]) -> None:
        self.number = number
        self.spec = spec
        self.server: bool = spec["server"]
        self.alpn: list[str] = spec["alpn"]
        self.leaf: bytes | None = None
        self.probe: ssl.SSLContext | None = None
        self.context: ssl.SSLContext


class _Connection:
    __slots__ = ("context", "incoming", "object", "outgoing", "seen", "server")

    def __init__(self, context: _Context, obj: ssl.SSLObject, *bios: Any) -> None:
        self.context = context
        self.object = obj
        self.incoming, self.outgoing = bios
        self.server = context.server
        #: The id of the last session handed to JS.
        self.seen: bytes | None = None


class _Failed(Exception):
    """A configuration that cannot be used; its argument is the JSON."""


def _private_files(*texts: str) -> tuple[str, list[str]]:
    """``texts`` in files only this user can read, in a directory of their own."""
    directory = tempfile.mkdtemp(prefix="fastenough-tls-")
    paths = []
    try:
        for index, text in enumerate(texts):
            path = os.path.join(directory, str(index))
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            descriptor = os.open(path, flags, 0o600)
            paths.append(path)
            with open(descriptor, "wb") as file:
                file.write(text.encode("utf-8", "surrogateescape"))
    except BaseException:
        _remove(directory, paths)
        raise
    return directory, paths


def _remove(directory: str, paths: list[str]) -> None:
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        os.rmdir(directory)
    except OSError:
        pass


def _load_chain(
    context: ssl.SSLContext, cert: str, key: str, passphrase: str | None
) -> None:
    directory, paths = _private_files(cert, key)
    try:
        # Always a callback: without one OpenSSL asks on the terminal.
        secret = (passphrase or "").encode("utf-8", "surrogateescape")
        context.load_cert_chain(paths[0], paths[1], password=lambda: secret)
    except (ssl.SSLError, ValueError, OSError) as error:
        if "ENCRYPTED" in key and getattr(error, "reason", None) is None:
            raise _Failed(_pem_error("bad decrypt")) from None
        if str(error).startswith("[SSL] PEM lib"):
            raise _Failed(_pem_error("unsupported")) from None
        raise _Failed(_ssl_error(error)) from None
    finally:
        _remove(directory, paths)


def _build(spec: dict[str, Any], *, probe: bool = False) -> ssl.SSLContext:
    server = spec["server"]
    protocol = ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
    context = ssl.SSLContext(protocol)
    context.check_hostname = False
    verify = "required" if probe else spec["verify"]
    context.verify_mode = {
        "none": ssl.CERT_NONE,
        "optional": ssl.CERT_OPTIONAL,
        "required": ssl.CERT_REQUIRED,
    }[verify]
    if spec["ca"] is None:
        purpose = ssl.Purpose.CLIENT_AUTH if server else ssl.Purpose.SERVER_AUTH
        context.load_default_certs(purpose)
        if spec["extra"]:
            try:
                context.load_verify_locations(cafile=spec["extra"])
            except (ssl.SSLError, OSError):
                pass  # JS has warned
    elif "-----BEGIN" in spec["ca"]:
        try:
            context.load_verify_locations(cadata=spec["ca"])
        except (ssl.SSLError, ValueError) as error:
            raise _Failed(_ssl_error(error)) from None
    if spec["crl"]:
        directory, paths = _private_files(spec["crl"])
        try:
            context.load_verify_locations(cafile=paths[0])
        except (ssl.SSLError, OSError) as error:
            raise _Failed(_ssl_error(error)) from None
        finally:
            _remove(directory, paths)
        context.verify_flags |= ssl.VERIFY_CRL_CHECK_CHAIN
    with warnings.catch_warnings():
        # Old protocol versions are the program's choice to ask for.
        warnings.simplefilter("ignore", DeprecationWarning)
        context.minimum_version = getattr(ssl.TLSVersion, _VERSIONS[spec["min"]])
        context.maximum_version = getattr(ssl.TLSVersion, _VERSIONS[spec["max"]])
        if probe:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.maximum_version = ssl.TLSVersion.TLSv1_2
            return context
    if any("-----BEGIN" not in cert for cert in spec["certs"]):
        raise _Failed(_pem_error("no start line"))
    if any("-----BEGIN" not in key for key, _ in spec["keys"]):
        raise _Failed(_pem_error("unsupported"))
    for cert, (key, passphrase) in zip(spec["certs"], spec["keys"], strict=False):
        _load_chain(context, cert, key, passphrase)
    ciphers = spec["ciphers"]
    if ciphers is not None:
        # ``ssl`` cannot choose the TLS 1.3 suites.
        older = [
            name for name in ciphers.split(":") if name and not name.startswith("TLS_")
        ]
        if older:
            try:
                context.set_ciphers(":".join(older))
            except ssl.SSLError as error:
                raise _Failed(_ssl_error(error)) from None
        elif ciphers:
            context.minimum_version = ssl.TLSVersion.TLSv1_3
        else:
            raise _Failed(_ssl_error(ssl.SSLError("No cipher can be selected.")))
    if spec["ecdh"] is not None:
        try:
            context.set_ecdh_curve(spec["ecdh"])
        except (ValueError, ssl.SSLError):
            raise _Failed(
                _error("ERR_CRYPTO_OPERATION_FAILED", "Failed to set ECDH curve")
            ) from None
    context.options |= spec["options"]
    if spec["honor"]:
        context.options |= ssl.OP_CIPHER_SERVER_PREFERENCE
    if spec["alpn"]:
        context.set_alpn_protocols(spec["alpn"])
    return context


def _probe(context: ssl.SSLContext, chain: list[bytes], leaf: dict[str, Any]) -> None:
    """Check ``chain`` as ``context`` would check a server's: raises
    ``SSLCertVerificationError`` if it does not verify.
    """
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = context.wrap_bio(incoming, outgoing)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    # ECDHE with AES-128-GCM, signed by the kind of key the certificate has.
    suite = b"\xc0\x2f" if "modulus" in leaf else b"\xc0\x2b"
    hello = (
        b"\x03\x03" + os.urandom(32) + b"\x00" + suite + b"\x00"
        b"\x00\x05\xff\x01\x00\x01\x00"  # secure renegotiation
    )
    entries = b"".join(len(der).to_bytes(3, "big") + der for der in chain)
    messages = b""
    for kind, body in ((2, hello), (11, len(entries).to_bytes(3, "big") + entries)):
        messages += bytes([kind]) + len(body).to_bytes(3, "big") + body
    for start in range(0, len(messages), 16000):
        part = messages[start : start + 16000]
        incoming.write(b"\x16\x03\x03" + len(part).to_bytes(2, "big") + part)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        return  # the chain was accepted, and it waits for more


def _chain(obj: ssl.SSLObject, verified: bool) -> list[bytes]:
    """The DER certificates of the peer, the leaf first."""
    leaf = obj.getpeercert(binary_form=True)
    if leaf is None:
        return []
    inner = obj._sslobj  # public methods for these came with Python 3.13
    found = inner.get_verified_chain() if verified else None
    found = found or inner.get_unverified_chain()
    chain = [item.public_bytes(_ssl.ENCODING_DER) for item in found or []]
    if not chain or chain[0] != leaf:
        chain.insert(0, leaf)
    return chain


class _State:
    """The contexts, connections and sessions of one runtime."""

    def __init__(self) -> None:
        self.contexts: dict[int, _Context] = {}
        self.by_key: dict[str, int] = {}
        self.connections: dict[int, _Connection] = {}
        #: Token to ``(session, context number, JSON of the verification)``.
        self.sessions: collections.OrderedDict[str, list[Any]] = (
            collections.OrderedDict()
        )
        self.last = 0

    def context(self, text: str) -> int:
        key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        found = self.by_key.get(key)
        if found is not None:
            return found
        spec = json.loads(text)
        self.last += 1
        entry = _Context(self.last, spec)
        entry.context = _build(spec)
        certs = _pem_certificates(spec["certs"][0]) if spec["certs"] else []
        entry.leaf = certs[0] if certs else None
        self.contexts[entry.number] = entry
        self.by_key[key] = entry.number
        return entry.number


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    state = _State()
    connections = state.connections

    def context(text: Any) -> Any:
        try:
            return float(state.context(str(text)))
        except _Failed as failed:
            return failed.args[0]
        except (ssl.SSLError, ValueError, OSError) as error:
            return _ssl_error(error)

    def open_(number: Any, servername: Any, token: Any) -> Any:
        entry = state.contexts[int(number)]
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        session = None
        saved = state.sessions.get(token) if isinstance(token, str) else None
        if saved is not None and saved[1] == entry.number:
            session = saved[0]
        name = None
        if not entry.server and isinstance(servername, str) and servername:
            name = servername
        try:
            try:
                obj = entry.context.wrap_bio(
                    incoming,
                    outgoing,
                    server_side=entry.server,
                    server_hostname=name,
                    session=session,
                )
            except (ValueError, UnicodeError, TypeError):
                # A name ``ssl`` will not send, such as ``.example``.
                obj = entry.context.wrap_bio(incoming, outgoing, session=session)
        except (ssl.SSLError, ValueError) as error:
            return _ssl_error(error)
        state.last += 1
        connections[state.last] = _Connection(entry, obj, incoming, outgoing)
        return float(state.last)

    def feed(number: Any, data: Any) -> None:
        connection = connections.get(int(number))
        if connection is None:
            return
        if data is js.Undefined:
            connection.incoming.write_eof()
        elif not connection.incoming.eof:
            connection.incoming.write(realm.buffer_view(data))

    def handshake(number: Any) -> Any:
        """``true`` when done, ``false`` when it needs more, or an error."""
        connection = connections.get(int(number))
        if connection is None:
            return False
        try:
            connection.object.do_handshake()
        except ssl.SSLWantReadError:
            return False
        except ssl.SSLEOFError:
            return _error("ECONNRESET", "")
        except (ssl.SSLError, ValueError, OSError) as error:
            return _ssl_error(error, connection.object)
        return True

    def read(number: Any) -> Any:
        """The plaintext there is, ``true`` once the peer has closed, an
        error, or ``undefined``. What came before an end or an error is given
        first.
        """
        connection = connections.get(int(number))
        if connection is None:
            return js.Undefined
        data = bytearray()
        ending: Any = js.Undefined
        obj = connection.object
        while True:
            try:
                chunk = obj.read(_READ_SIZE)
            except ssl.SSLWantReadError:
                break
            except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                ending = True
                break
            except (ssl.SSLError, ValueError, OSError) as error:
                ending = _ssl_error(error)
                break
            if not chunk:
                ending = True
                break
            data += chunk
        if data:
            # An error is kept by OpenSSL and comes again at the next read.
            return realm.create_array_buffer(bytes(data))
        return ending

    def write(number: Any, data: Any) -> Any:
        connection = connections.get(int(number))
        if connection is None:
            return js.Undefined
        view = realm.buffer_view(data)
        try:
            sent = 0
            while sent < len(view):
                sent += connection.object.write(view[sent:])
        except (ssl.SSLError, ValueError, OSError) as error:
            return _ssl_error(error)
        return js.Undefined

    def take(number: Any) -> Any:
        connection = connections.get(int(number))
        if connection is None or not connection.outgoing.pending:
            return js.Undefined
        return realm.create_array_buffer(connection.outgoing.read())

    def shutdown(number: Any) -> None:
        """Queue ``close_notify``."""
        connection = connections.get(int(number))
        if connection is None:
            return
        try:
            connection.object.unwrap()
        except (ssl.SSLError, ValueError, OSError):
            pass  # it waits for the peer's, which `read` will see

    def free(number: Any) -> None:
        connections.pop(int(number), None)

    def alert(number: Any, description: Any) -> Any:
        """A fatal alert as it goes before any key is agreed."""
        return realm.create_array_buffer(
            bytes([21, 3, 3, 0, 2, 2, int(description) & 255])
        )

    def hello(data: Any) -> Any:
        found = _client_hello(bytes(realm.buffer_view(data)))
        if found is None:
            return js.Undefined
        if found is False:
            return False
        return json.dumps(found)

    def info(number: Any) -> Any:
        connection = connections.get(int(number))
        if connection is None:
            return js.Undefined
        obj = connection.object
        cipher = obj.cipher()
        found = None
        if cipher is not None:
            name = cipher[0]
            entry = next(
                (
                    item
                    for item in connection.context.context.get_ciphers()
                    if item["name"] == name
                ),
                None,
            )
            found = [name, entry["protocol"] if entry else cipher[1]]
        return json.dumps(
            {
                "protocol": obj.version(),
                "cipher": found,
                "alpn": obj.selected_alpn_protocol(),
                "reused": bool(obj.session_reused),
            }
        )

    def certificates(number: Any) -> str:
        connection = connections.get(int(number))
        if connection is None:
            return "[]"
        context = connection.context
        verified = context.spec["verify"] != "none"
        try:
            chain = _chain(connection.object, verified)
            # A resumed session, or a chain that was not checked, may stop at
            # the leaf.
        except (ssl.SSLError, ValueError, AttributeError):
            return "[]"
        return json.dumps([_describe(der) for der in chain])

    def own(number: Any) -> str:
        entry = state.contexts[int(number)]
        return json.dumps(None if entry.leaf is None else _describe(entry.leaf))

    def verify(number: Any) -> Any:
        """What is wrong with the chain of a connection that did not check it,
        or ``undefined``.
        """
        connection = connections.get(int(number))
        if connection is None:
            return js.Undefined
        entry = connection.context
        try:
            chain = _chain(connection.object, False)
            if not chain:
                return _error(
                    "UNABLE_TO_GET_ISSUER_CERT",
                    "unable to get issuer certificate",
                    verify=True,
                )
            if entry.probe is None:
                entry.probe = _build(entry.spec, probe=True)
            _probe(entry.probe, chain, _describe(chain[0]))
        except _Failed as failed:
            return failed.args[0]
        except ssl.SSLCertVerificationError as error:
            number_, message = error.verify_code, error.verify_message
            return _verify_error(number_, message, connection.object)
        except (ssl.SSLError, ValueError, OSError, AttributeError):
            # Whatever else goes wrong, the chain has not been verified.
            return _error("UNSPECIFIED", "unspecified certificate error", verify=True)
        return js.Undefined

    def session(number: Any, verification: Any) -> Any:
        """A token for a session not seen on this connection, or ``undefined``."""
        connection = connections.get(int(number))
        if connection is None:
            return js.Undefined
        found = connection.object.session
        if found is None or not (found.has_ticket or found.id):
            return js.Undefined
        mark = found.id + bytes(found.has_ticket)
        if mark == connection.seen:
            return js.Undefined
        connection.seen = mark
        token = "fastenough-tls-session:" + secrets.token_hex(16)
        error = verification if isinstance(verification, str) else None
        state.sessions[token] = [found, connection.context.number, error]
        while len(state.sessions) > _SESSIONS:
            state.sessions.popitem(last=False)
        return token

    def verification_of(token: Any) -> Any:
        saved = state.sessions.get(token) if isinstance(token, str) else None
        if saved is None or saved[2] is None:
            return js.Undefined
        return saved[2]

    def ciphers() -> str:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.set_ciphers("DEFAULT")  # OpenSSL's list, not Python's shorter one
        names = {item["name"] for item in context.get_ciphers()}
        return json.dumps(sorted(name.lower() for name in names))

    def roots() -> str:
        found = ssl.create_default_context().get_ca_certs(binary_form=True)
        return json.dumps([ssl.DER_cert_to_PEM_cert(der) for der in found])

    def check_extra(path: Any) -> Any:
        """Why ``NODE_EXTRA_CA_CERTS`` cannot be loaded, or ``undefined``."""
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(
                cafile=str(path)
            )
        except OSError as error:
            return error.strerror or str(error)
        return js.Undefined

    binding: Any = realm.evaluate_script("({})")
    for function, js_name in (
        (context, "context"),
        (open_, "open"),
        (feed, "feed"),
        (handshake, "handshake"),
        (read, "read"),
        (write, "write"),
        (take, "take"),
        (shutdown, "shutdown"),
        (free, "free"),
        (alert, "alert"),
        (hello, "hello"),
        (info, "info"),
        (certificates, "certificates"),
        (own, "own"),
        (verify, "verify"),
        (session, "session"),
        (verification_of, "verificationOf"),
        (ciphers, "ciphers"),
        (roots, "roots"),
        (check_extra, "checkExtra"),
    ):
        binding.set(js_name, realm.host_function(function, js_name, 0))
    return binding
