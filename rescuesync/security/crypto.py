"""
AES-256-GCM encryption for RescueSync sensitive data.

Why GCM (not CBC):
  - Authenticated encryption: guarantees both confidentiality AND integrity
  - If data is tampered with in transit, decryption fails loudly
  - Produces a 16-byte authentication tag alongside the ciphertext
  - Parallelisable (important for encrypting many controller payloads at once)

Used for:
  - GPS position data in audit logs (GDPR)
  - Refresh tokens at rest
  - NTCIP/OCIT payload encryption in production mode
  - Sensitive config values (controller credentials)
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
from dataclasses import dataclass


# ── Key derivation ────────────────────────────────────────────────

def derive_key(secret: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    """
    Derive a 32-byte AES-256 key from a secret string using PBKDF2-SHA256.
    Returns (key, salt). Store the salt alongside encrypted data.
    """
    if salt is None:
        salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac(
        hash_name="sha256",
        password=secret.encode(),
        salt=salt,
        iterations=100_000,   # OWASP minimum for PBKDF2-SHA256
        dklen=32,             # 256 bits
    )
    return key, salt


# ── AES-256-GCM ───────────────────────────────────────────────────

@dataclass
class EncryptedPayload:
    """
    Self-contained encrypted blob.
    Format on wire: [salt:16][nonce:12][tag:16][ciphertext:N]
    All fields base64url-encoded when serialised as string.
    """
    salt:       bytes   # PBKDF2 salt (16 bytes)
    nonce:      bytes   # GCM nonce / IV (12 bytes, never reuse!)
    tag:        bytes   # GCM authentication tag (16 bytes)
    ciphertext: bytes   # encrypted payload

    def to_bytes(self) -> bytes:
        """Pack into binary: salt(16) + nonce(12) + tag(16) + ciphertext"""
        return self.salt + self.nonce + self.tag + self.ciphertext

    def to_b64(self) -> str:
        """Encode as base64url string for JSON/storage."""
        return base64.urlsafe_b64encode(self.to_bytes()).decode()

    @classmethod
    def from_bytes(cls, data: bytes) -> "EncryptedPayload":
        if len(data) < 44:
            raise ValueError("Payload too short to be a valid EncryptedPayload")
        return cls(
            salt=data[:16],
            nonce=data[16:28],
            tag=data[28:44],
            ciphertext=data[44:],
        )

    @classmethod
    def from_b64(cls, s: str) -> "EncryptedPayload":
        return cls.from_bytes(base64.urlsafe_b64decode(s))


class AESCipher:
    """AES-256-GCM encryption/decryption."""

    def __init__(self, secret: str):
        self._secret = secret

    def encrypt(self, plaintext: str | bytes) -> EncryptedPayload:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if isinstance(plaintext, str):
            plaintext = plaintext.encode()

        key, salt = derive_key(self._secret)
        nonce = os.urandom(12)   # 96-bit nonce — never reuse with same key

        aesgcm = AESGCM(key)
        # encrypt returns ciphertext + tag appended
        ct_with_tag = aesgcm.encrypt(nonce, plaintext, associated_data=None)
        ciphertext = ct_with_tag[:-16]
        tag = ct_with_tag[-16:]

        return EncryptedPayload(salt=salt, nonce=nonce, tag=tag, ciphertext=ciphertext)

    def decrypt(self, payload: EncryptedPayload) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key, _ = derive_key(self._secret, salt=payload.salt)
        aesgcm = AESGCM(key)

        # Reconstruct ct_with_tag
        ct_with_tag = payload.ciphertext + payload.tag
        try:
            return aesgcm.decrypt(payload.nonce, ct_with_tag, associated_data=None)
        except Exception:
            raise ValueError("Decryption failed — data may be corrupted or tampered")

    def encrypt_str(self, plaintext: str) -> str:
        """Convenience: encrypt string → base64 string."""
        return self.encrypt(plaintext).to_b64()

    def decrypt_str(self, b64_payload: str) -> str:
        """Convenience: base64 string → decrypted string."""
        payload = EncryptedPayload.from_b64(b64_payload)
        return self.decrypt(payload).decode()


# ── Position anonymisation (GDPR) ────────────────────────────────

def anonymise_position(row: int, col: int, salt: str = "") -> str:
    """
    Irreversibly hash a grid position for GDPR-compliant logging.
    Result is a short hex string — not reversible back to coordinates.
    """
    raw = f"{row},{col},{salt}".encode()
    return hashlib.sha256(raw).hexdigest()[:12]


def hash_vehicle_id(vehicle_id: str, pepper: str = "") -> str:
    """One-way hash of a vehicle ID for public-facing logs."""
    raw = f"{vehicle_id}{pepper}".encode()
    return "veh-" + hashlib.sha256(raw).hexdigest()[:8]


# ── Secure token generation ───────────────────────────────────────

def generate_api_key() -> str:
    """Generate a cryptographically secure API key."""
    raw = os.urandom(32)
    return "rsk_" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


# ── Singleton cipher (uses SECRET_KEY from env) ───────────────────

import os as _os

_cipher: AESCipher | None = None

def get_cipher() -> AESCipher:
    global _cipher
    if _cipher is None:
        secret = _os.environ.get("RESCUESYNC_SECRET_KEY", "dev-secret-change-in-production-32chars!")
        _cipher = AESCipher(secret)
    return _cipher
