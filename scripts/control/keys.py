"""Offline envelopes. Give the custodian only the worker's public identity."""

from __future__ import annotations

import hashlib
import json
import secrets

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox
from nacl.secret import SecretBox
from nacl.signing import SigningKey, VerifyKey

from scripts.core.contracts import ContractError
from scripts.core.scope import canonical


def fresh_key() -> str:
    """Generate a private seed for external custody, never a command-line argument."""
    return secrets.token_hex(32)


def _derive(key: str, purpose: bytes) -> bytes:
    material = bytes.fromhex(key)
    if len(material) != 32:
        raise ContractError("INVALID_KEY", "Expected a 32-byte private key")
    return hashlib.blake2b(b"paper-desk-v1/" + purpose, key=material, digest_size=32).digest()


def storage_key(key: str) -> SecretBox:
    return SecretBox(_derive(key, b"storage"))


def identity(key: str) -> str:
    verify = SigningKey(_derive(key, b"sign")).verify_key
    encrypt = PrivateKey(_derive(key, b"box")).public_key
    return (bytes(verify) + bytes(encrypt)).hex()


def check_identity(public: str) -> None:
    if (
        not isinstance(public, str)
        or len(public) != 128
        or any(c not in "0123456789abcdef" for c in public)
    ):
        raise ContractError("INVALID_IDENTITY", "Expected signing and encryption public keys")
    try:
        SealedBox(PublicKey(bytes.fromhex(public[64:]))).encrypt(b"")
    except CryptoError as exc:
        raise ContractError("INVALID_IDENTITY", "Invalid encryption key") from exc


def seal(key: str, recipient: str, body: dict) -> dict:
    check_identity(recipient)
    sender = identity(key)
    raw = canonical(dict(version=1, sender=sender, recipient=recipient, body=body))
    signed = SigningKey(_derive(key, b"sign")).sign(raw)
    return {
        "sender": sender,
        "packet": SealedBox(PublicKey(bytes.fromhex(recipient[64:]))).encrypt(signed).hex(),
    }


def unseal(key: str, expected: str, envelope: dict) -> dict:
    """Always compare against an enrolled peer. Envelopes carry no authority themselves."""
    try:
        if set(envelope) != {"sender", "packet"} or envelope["sender"] != expected:
            raise ValueError
        decoded = SealedBox(PrivateKey(_derive(key, b"box"))).decrypt(bytes.fromhex(envelope["packet"]))
        msg = json.loads(VerifyKey(bytes.fromhex(expected[:64])).verify(decoded))
        if (
            msg["recipient"] != identity(key)
            or msg["version"] != 1
            or msg["sender"] != expected
            or not isinstance(msg["body"], dict)
        ):
            raise ValueError
        return msg["body"]
    except (KeyError, TypeError, ValueError, CryptoError, AttributeError) as exc:
        raise ContractError("DENIED", "Invalid or misdirected message") from exc
