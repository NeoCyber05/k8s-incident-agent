"""Authenticated encryption for provider connection secrets."""

from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Mapping
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, field_validator


class EncryptedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    algorithm: Literal["AES-256-GCM"] = "AES-256-GCM"
    key_version: str = Field(min_length=1, max_length=64)
    nonce_b64: str = Field(repr=False)
    ciphertext_b64: str = Field(repr=False)

    @field_validator("nonce_b64")
    @classmethod
    def nonce_must_be_twelve_bytes(cls, value: str) -> str:
        if len(_decode_base64(value, "nonce_b64")) != 12:
            raise ValueError("nonce_b64 must encode a 12-byte nonce")
        return value

    @field_validator("ciphertext_b64")
    @classmethod
    def ciphertext_must_include_authentication_tag(cls, value: str) -> str:
        if len(_decode_base64(value, "ciphertext_b64")) < 16:
            raise ValueError("ciphertext_b64 must include a 16-byte authentication tag")
        return value

    def redacted_metadata(self) -> dict[str, str | int]:
        return {
            "algorithm": self.algorithm,
            "key_version": self.key_version,
            "ciphertext_bytes": len(_decode_base64(self.ciphertext_b64, "ciphertext_b64")),
        }


def _decode_base64(value: str, field_name: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError(f"{field_name} must be valid base64") from exc


class SecretDecryptionError(ValueError):
    """Ciphertext authentication failed without exposing secret material."""


class UnknownKeyVersionError(KeyError):
    """The key referenced by a payload is not available."""


class Aes256GcmCipher:
    """Encrypt/decrypt bytes using versioned 256-bit AES-GCM keys."""

    def __init__(self, *, keys: Mapping[str, bytes], active_key_version: str) -> None:
        copied_keys = dict(keys)
        if not active_key_version or active_key_version not in copied_keys:
            raise UnknownKeyVersionError(active_key_version)
        for version, key in copied_keys.items():
            if not version:
                raise ValueError("key version must not be blank")
            if not isinstance(key, bytes) or len(key) != 32:
                raise ValueError(f"AES-256-GCM key {version!r} must be exactly 32 bytes")
        self._keys = copied_keys
        self.active_key_version = active_key_version

    def encrypt(
        self,
        plaintext: bytes,
        *,
        associated_data: bytes | None = None,
    ) -> EncryptedPayload:
        if not isinstance(plaintext, bytes):
            raise TypeError("plaintext must be bytes")
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._keys[self.active_key_version]).encrypt(
            nonce,
            plaintext,
            associated_data,
        )
        return EncryptedPayload(
            key_version=self.active_key_version,
            nonce_b64=base64.b64encode(nonce).decode("ascii"),
            ciphertext_b64=base64.b64encode(ciphertext).decode("ascii"),
        )

    def decrypt(
        self,
        payload: EncryptedPayload,
        *,
        associated_data: bytes | None = None,
    ) -> bytes:
        key = self._keys.get(payload.key_version)
        if key is None:
            raise UnknownKeyVersionError(payload.key_version)
        try:
            return AESGCM(key).decrypt(
                _decode_base64(payload.nonce_b64, "nonce_b64"),
                _decode_base64(payload.ciphertext_b64, "ciphertext_b64"),
                associated_data,
            )
        except (InvalidTag, ValueError) as exc:
            raise SecretDecryptionError("encrypted provider secret could not be decrypted") from exc

