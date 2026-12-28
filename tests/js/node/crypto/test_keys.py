"""Secret keys against Node 26.15.0 (``keys_cases.js``), and the functions of
``crypto`` that js.node does not have, which say so.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "crypto"
EXPECTED = json.loads((DATA / "keys_cases.json").read_text("utf-8"))

#: ``Object.keys(require('crypto'))`` in Node 26.15.0, without ``constants``,
#: ``webcrypto``, ``subtle`` and ``fips``.
NODE_FUNCTIONS = """
argon2 argon2Sync checkPrime checkPrimeSync createCipheriv createDecipheriv
createDiffieHellman createDiffieHellmanGroup createECDH createHash createHmac
createMac createPrivateKey createPublicKey createSecretKey createSign
createVerify diffieHellman generatePrime generatePrimeSync getCiphers
getCipherInfo getCurves getDiffieHellman getHashes getMacs hkdf hkdfSync
parsePKCS12 pbkdf2 pbkdf2Sync generateKeyPair generateKeyPairSync generateKey
generateKeySync privateDecrypt privateEncrypt publicDecrypt publicEncrypt
randomBytes randomFill randomFillSync randomInt randomUUID randomUUIDv7
scrypt scryptSync sign setEngine timingSafeEqual getFips setFips verify hash
encapsulate decapsulate Certificate Cipheriv Decipheriv DiffieHellman
DiffieHellmanGroup ECDH Hash Hmac KeyObject Sign Verify X509Certificate
secureHeapUsed getRandomValues
""".split()  # noqa: SIM905


@pytest.mark.parametrize("case", EXPECTED)
def test_case(node_cases, case):
    expected, got = node_cases("keys")
    assert got[case] == expected[case]


def test_every_function_of_node_is_there(run_program, tmp_path):
    program = tmp_path / "main.mjs"
    program.write_text(
        "import crypto, { createSign, X509Certificate } from 'node:crypto';\n"
        f"const names = {json.dumps(NODE_FUNCTIONS)};\n"
        "const missing = names.filter((n) => typeof crypto[n] !== 'function');\n"
        "const messages = [];\n"
        "for (const make of [() => createSign('sha256'),\n"
        "    () => new X509Certificate(''), () => crypto.generateKeyPair(),\n"
        "    () => crypto.KeyObject.from({})]) {\n"
        "  try { make(); } catch (e) { messages.push([e.code, e.message]); }\n"
        "}\n"
        "console.log(JSON.stringify([missing, messages, createSign.name,\n"
        "  Object.keys(crypto.constants), crypto.getCiphers(), crypto.subtle]));\n",
        "utf-8",
    )
    status, out, err = run_program(program)
    assert (status, err) == (0, "")
    missing, messages, name, constants, ciphers, subtle = json.loads(out)
    assert missing == []
    assert messages == [
        [
            "ERR_NOT_SUPPORTED_YET",
            f"crypto.{what}() is not supported yet by fastenough.js",
        ]
        for what in (
            "createSign",
            "X509Certificate",
            "generateKeyPair",
            "KeyObject.from",
        )
    ]
    assert (name, constants, ciphers, subtle) == ("createSign", [], [], None)
