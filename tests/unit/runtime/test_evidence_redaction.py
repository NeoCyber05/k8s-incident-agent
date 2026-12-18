"""Unit tests for recursive sensitive key redaction and evidence hygiene."""

import pytest
from k8s_incident_agent.aiopslab_runtime.session_models import redact_secrets


def test_redact_secrets_cleans_sensitive_keys():
    raw_evidence = {
        "timestamp": "2026-09-14T05:30:00Z",
        "application_id": "hotel-reservation",
        "api_key": "secret-abc-123",
        "admin_password": "super-password",
        "auth_token": "bearer-jwt-token",
        "nested": {
            "kubeconfig": "apiVersion: v1\nclusters: ...",
            "safe_metric": 42.5,
            "credentials": {"user": "admin", "password": "nested-password"},
        },
        "items": [
            {"token": "item-token-1"},
            {"safe_val": "ok"},
        ],
    }

    clean = redact_secrets(raw_evidence)

    assert clean["application_id"] == "hotel-reservation"
    assert clean["api_key"] == "[REDACTED]"
    assert clean["admin_password"] == "[REDACTED]"
    assert clean["auth_token"] == "[REDACTED]"
    assert clean["nested"]["kubeconfig"] == "[REDACTED]"
    assert clean["nested"]["safe_metric"] == 42.5
    assert clean["nested"]["credentials"]["password"] == "[REDACTED]"
    assert clean["items"][0]["token"] == "[REDACTED]"
    assert clean["items"][1]["safe_val"] == "ok"


def test_redact_secrets_cleans_string_tokens():
    raw_str_list = [
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
        "kind: config",
        "Normal log message",
    ]
    cleaned = redact_secrets(raw_str_list)
    assert cleaned[0] == "[REDACTED]"
    assert cleaned[1] == "[REDACTED]"
    assert cleaned[2] == "Normal log message"
