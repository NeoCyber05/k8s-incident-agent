"""Allow-listed built-in provider catalogue for the v1 marketplace.

The runner executes signed bundles in production.  These descriptors are the
small, deterministic catalogue seed used by bootstrap and contract tests; they
do not contain credentials or network client state.
"""

from __future__ import annotations

from k8s_incident_agent.providers.contracts import ProviderCapability
from k8s_incident_agent.providers.schemas import ProviderManifest


BUILTIN_PROVIDER_IDS = ("prometheus", "loki", "telegram", "oncall-webhook")


def builtin_manifest(provider_id: str, *, version: str = "1.0.0") -> ProviderManifest:
    capabilities = {
        "prometheus": frozenset({ProviderCapability.HEALTH_CHECK, ProviderCapability.METRICS_QUERY_RANGE}),
        "loki": frozenset({ProviderCapability.HEALTH_CHECK, ProviderCapability.LOGS_QUERY_RANGE}),
        "telegram": frozenset({ProviderCapability.HEALTH_CHECK, ProviderCapability.NOTIFY_TELEGRAM_SEND}),
        "oncall-webhook": frozenset({ProviderCapability.HEALTH_CHECK, ProviderCapability.NOTIFY_ONCALL_SEND}),
    }
    display_names = {
        "prometheus": "Prometheus",
        "loki": "Loki",
        "telegram": "Telegram",
        "oncall-webhook": "On-call webhook",
    }
    schemas = {
        "prometheus": {"type": "object", "properties": {"base_url": {"type": "string", "format": "uri"}}, "required": ["base_url"]},
        "loki": {"type": "object", "properties": {"base_url": {"type": "string", "format": "uri"}}, "required": ["base_url"]},
        "telegram": {"type": "object", "properties": {"chat_id": {"type": "string"}}, "required": ["chat_id"]},
        "oncall-webhook": {"type": "object", "properties": {"url": {"type": "string", "format": "uri"}}, "required": ["url"]},
    }
    if provider_id not in capabilities:
        raise KeyError(f"unknown built-in provider: {provider_id}")
    return ProviderManifest(
        provider_id=provider_id,
        display_name=display_names[provider_id],
        version=version,
        protocol_version="v1",
        artifact_digest="sha256:" + ("0" * 64),
        artifact_signature="bootstrap-catalogue-only",
        dependency_lock={},
        capabilities=capabilities[provider_id],
        configuration_schema=schemas[provider_id],
        secret_fields=frozenset(
            ("bot_token",)
            if provider_id == "telegram"
            else (("token",) if provider_id == "oncall-webhook" else ())
        ),
    )


def builtin_manifests() -> tuple[ProviderManifest, ...]:
    return tuple(builtin_manifest(provider_id) for provider_id in BUILTIN_PROVIDER_IDS)
