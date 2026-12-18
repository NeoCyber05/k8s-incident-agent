"""Encrypt the UI-supplied LLM API key at rest with the shared AES-256-GCM cipher."""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.providers.security import Aes256GcmCipher, EncryptedPayload

_ASSOCIATED_DATA = b"k8s-incident-agent:llm_settings:api_key"
_LOCAL_KEY_VERSION = "local-v1"
_ENV_KEY_VERSION = "env-v1"


class LlmSecretKeyError(ValueError):
    """LLM_SECRET_KEY is set but is not base64 for exactly 32 bytes."""


def _cipher() -> Aes256GcmCipher:
    # The derived key keeps local/dev setups working without extra config, and
    # stays readable after LLM_SECRET_KEY is introduced (new saves use env-v1).
    keys = {
        _LOCAL_KEY_VERSION: hashlib.sha256(
            f"k8s-incident-agent-llm:{settings.INTEGRATIONS_ADMIN_TOKEN}".encode("utf-8")
        ).digest()
    }
    active = _LOCAL_KEY_VERSION
    raw = settings.LLM_SECRET_KEY.strip()
    if raw:
        try:
            key = base64.b64decode(raw, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise LlmSecretKeyError("LLM_SECRET_KEY must be base64") from exc
        if len(key) != 32:
            raise LlmSecretKeyError("LLM_SECRET_KEY must decode to exactly 32 bytes")
        keys[_ENV_KEY_VERSION] = key
        active = _ENV_KEY_VERSION
    return Aes256GcmCipher(keys=keys, active_key_version=active)


def encrypt_api_key(api_key: str) -> dict[str, Any]:
    payload = _cipher().encrypt(api_key.encode("utf-8"), associated_data=_ASSOCIATED_DATA)
    return payload.model_dump()


def decrypt_api_key(stored: dict[str, Any]) -> str:
    payload = EncryptedPayload.model_validate(stored)
    return _cipher().decrypt(payload, associated_data=_ASSOCIATED_DATA).decode("utf-8")


def api_key_hint(api_key: str) -> str:
    """Last four characters only, e.g. ``sk-…a1b2``."""
    tail = api_key[-4:] if len(api_key) > 8 else ""
    prefix = "sk-" if api_key.startswith("sk-") else ""
    return f"{prefix}…{tail}"
