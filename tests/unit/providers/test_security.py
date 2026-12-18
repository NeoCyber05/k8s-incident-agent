import base64

import pytest

from k8s_incident_agent.providers.security import (
    Aes256GcmCipher,
    SecretDecryptionError,
    UnknownKeyVersionError,
)


def test_aes_256_gcm_round_trip_is_versioned_and_metadata_is_redacted() -> None:
    cipher = Aes256GcmCipher(keys={"v7": b"k" * 32}, active_key_version="v7")

    encrypted = cipher.encrypt(b"database-password", associated_data=b"connection:42")

    assert encrypted.key_version == "v7"
    assert encrypted.algorithm == "AES-256-GCM"
    assert base64.b64decode(encrypted.nonce_b64) != b"\x00" * 12
    assert b"database-password" not in base64.b64decode(encrypted.ciphertext_b64)
    assert cipher.decrypt(encrypted, associated_data=b"connection:42") == b"database-password"
    assert "ciphertext_b64" not in repr(encrypted)
    assert "nonce_b64" not in repr(encrypted)


def test_aes_256_gcm_rejects_wrong_key_size() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        Aes256GcmCipher(keys={"v1": b"short"}, active_key_version="v1")


def test_aes_256_gcm_fails_closed_for_tampering_and_wrong_aad() -> None:
    cipher = Aes256GcmCipher(keys={"v1": b"a" * 32}, active_key_version="v1")
    encrypted = cipher.encrypt(b"secret", associated_data=b"connection:1")

    with pytest.raises(SecretDecryptionError, match="could not be decrypted"):
        cipher.decrypt(encrypted, associated_data=b"connection:2")

    raw_ciphertext = bytearray(base64.b64decode(encrypted.ciphertext_b64))
    raw_ciphertext[0] ^= 1
    tampered = encrypted.model_copy(
        update={"ciphertext_b64": base64.b64encode(raw_ciphertext).decode("ascii")}
    )
    with pytest.raises(SecretDecryptionError, match="could not be decrypted"):
        cipher.decrypt(tampered, associated_data=b"connection:1")


def test_decryption_resolves_the_payload_key_version() -> None:
    encryptor = Aes256GcmCipher(keys={"v1": b"a" * 32}, active_key_version="v1")
    encrypted = encryptor.encrypt(b"secret")
    rotated = Aes256GcmCipher(
        keys={"v1": b"a" * 32, "v2": b"b" * 32},
        active_key_version="v2",
    )

    assert rotated.decrypt(encrypted) == b"secret"
    with pytest.raises(UnknownKeyVersionError, match="v1"):
        Aes256GcmCipher(keys={"v2": b"b" * 32}, active_key_version="v2").decrypt(
            encrypted
        )

