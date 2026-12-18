from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.evidence import (
    EvidenceItem,
    LokiEvidenceClient,
    MAX_LOG_EXCERPT_BYTES,
    MAX_TOTAL_LOG_BYTES,
    _fit_semantic,
    redact_sensitive_text,
    sanitize_evidence_item,
)
from k8s_incident_agent.rca.log_profiles import (
    LogProfile,
    LogProfileConfigurationError,
    LogProfileQueryError,
    default_log_profiles_path,
    load_log_profiles,
)
from k8s_incident_agent.apps.rca_worker import RcaWorker


def test_initial_profiles_parse_canonical_shapes():
    registry = load_log_profiles(default_log_profiles_path())

    application = registry.get("application_json").parse(
        json.dumps(
            {
                "timestamp": "2026-08-26T10:01:00Z",
                "level": "error",
                "service": "payload-service",
                "environment": "payload-environment",
                "message": "Database connection timeout",
                "request_id": "request-1",
                "trace_id": "trace-1",
                "error_type": "database.error",
            }
        ),
        labels={"service": "label-service", "environment": "development"},
    )
    assert application["timestamp"] == "2026-08-26T10:01:00Z"
    assert application["severity"] == "ERROR"
    assert application["service"] == "label-service"
    assert application["environment"] == "development"
    assert application["event_type"] == "database.error"
    assert application["attributes"]["request_id"] == "request-1"
    assert application["attributes"]["trace_id"] == "trace-1"
    assert application["attributes"]["error_type"] == "database.error"

    nginx = registry.get("nginx_access").parse(
        '192.0.2.1 - - [26/Aug/2026:10:01:00 +0000] "GET /health HTTP/1.1" 500 123',
        labels={"service": "web", "environment": "production"},
    )
    assert nginx["severity"] == "ERROR"
    assert nginx["service"] == "web"
    assert nginx["message"] == "GET /health HTTP/1.1"
    assert nginx["timestamp"] == "2026-08-26T10:01:00+00:00"
    assert nginx["attributes"]["status"] == "500"

    raw = registry.get("raw_text").parse("not JSON", timestamp=datetime(2026, 8, 26, tzinfo=timezone.utc))
    assert raw["message"] == "not JSON"
    assert raw["event_type"] == "unknown"


def test_unknown_type_is_explicit_raw_fallback():
    registry = load_log_profiles(default_log_profiles_path())
    resolved = registry.resolve("made_up_format")

    assert resolved.log_type == "raw_text"
    assert resolved.metadata == {
        "requested_log_type": "made_up_format",
        "profile_log_type": "raw_text",
        "fallback": True,
    }
    assert resolved.parse('{"level":"ERROR","message":"must stay raw"}')['message'].startswith("{")


def test_query_templates_are_profile_owned_and_bounded():
    registry = load_log_profiles(default_log_profiles_path())
    query = registry.render_query(
        "application_json",
        "error_logs",
        {"service": "sample service", "environment": "development"},
    )
    assert 'log_type="application_json"' in query
    assert 'service="sample_service"' in query
    assert "sample service" not in query

    with pytest.raises(LogProfileQueryError):
        registry.render_query("application_json", "error_logs", {"query": "{app}"})
    with pytest.raises(LogProfileQueryError):
        registry.render_query("application_json", "not_a_template", {"service": "app"})

    nginx_query = registry.render_query(
        "nginx_access",
        "error_logs",
        {"service": "web", "environment": "production"},
    )
    raw_query = registry.render_query(
        "raw_text",
        "error_logs",
        {"service": "web", "environment": "production"},
    )
    assert "| regexp" in nginx_query
    assert "| line_format `{{ __line__ }}`" in raw_query


def test_pattern_parser_uses_loki_capture_syntax():
    profile = LogProfile(
        log_type="pattern_logs",
        parser="pattern",
        parser_expression='<timestamp> <level> <_> msg="<message>"',
        field_mapping={
            "timestamp": "timestamp",
            "severity": "level",
            "message": "message",
        },
        query_templates={
            "error_logs": '{service="{service}", environment="{environment}", log_type="{log_type}"} | pattern `<timestamp> <level> <_> msg="<message>"` |~ "ERROR"'
        },
    )

    parsed = profile.parse(
        '2026-08-27T07:00:00Z ERROR request=1 msg="database timeout"',
        labels={"service": "app", "environment": "development"},
    )
    assert parsed["timestamp"] == "2026-08-27T07:00:00Z"
    assert parsed["severity"] == "ERROR"
    assert parsed["message"] == "database timeout"


def test_re2_incompatible_regex_is_rejected():
    with pytest.raises(LogProfileConfigurationError, match="RE2-incompatible"):
        LogProfile(
            log_type="bad_regexp",
            parser="regexp",
            parser_expression=r"(?=(?P<message>.*))",
            field_mapping={"message": "message"},
            query_templates={
                "error_logs": '{service="{service}", environment="{environment}", log_type="{log_type}"} | regexp `(?P<message>.*)`'
            },
        )


@pytest.mark.parametrize(
    "yaml_text",
    [
        '''profiles:
  - log_type: raw_text
    parser: yaml
    field_mapping: {}
    query_templates: {error_logs: '{log_type="raw_text"}'}
''',
        '''profiles:
  - log_type: raw_text
    parser: raw
    field_mapping: {}
    query_templates: {error_logs: '{service="{query}", log_type="raw_text"}'}
''',
        '''profiles:
  - log_type: raw_text
    parser: raw
    field_mapping: {}
    query_templates: {}
  - log_type: raw_text
    parser: raw
    field_mapping: {}
    query_templates: {error_logs: '{log_type="raw_text"}'}
''',
    ],
)
def test_invalid_profile_configuration_is_rejected(tmp_path: Path, yaml_text: str):
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(LogProfileConfigurationError):
        load_log_profiles(path)


class LokiResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "data": {
                "result": [
                    {
                        "stream": {
                            "service": "sample-service",
                            "environment": "development",
                            "log_type": "application_json",
                        },
                        "values": [
                            [
                                "1787738460000000000",
                                json.dumps(
                                    {
                                        "timestamp": "2026-08-26T10:01:00Z",
                                        "level": "ERROR",
                                        "message": "token=secret-value",
                                        "request_id": "request-1",
                                    }
                                ),
                            ]
                        ],
                    }
                ]
            }
        }


class LokiClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def get(self, url, params):
        self.params = params
        return LokiResponse()


@pytest.mark.asyncio
async def test_loki_client_renders_and_parses_profile(monkeypatch):
    monkeypatch.setattr("k8s_incident_agent.rca.evidence.httpx.AsyncClient", lambda **kwargs: LokiClient())
    registry = load_log_profiles(default_log_profiles_path())
    client = LokiEvidenceClient(registry=registry)
    start = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)
    item = (await client.query("error_logs", {"service": "sample-service", "environment": "development"}, start, start, log_type="application_json"))[0]

    assert item.metadata["profile_log_type"] == "application_json"
    assert item.parsed[0]["severity"] == "ERROR"
    assert item.parsed[0]["attributes"]["request_id"] == "request-1"
    assert "secret-value" not in item.redacted_excerpt
    assert "[REDACTED]" in item.redacted_excerpt
    assert 'log_type="application_json"' in item.parameters["query"]


@pytest.mark.asyncio
async def test_loki_client_persists_sanitized_label_parameters(monkeypatch):
    monkeypatch.setattr("k8s_incident_agent.rca.evidence.httpx.AsyncClient", lambda **kwargs: LokiClient())
    client = LokiEvidenceClient(registry=load_log_profiles(default_log_profiles_path()))
    start = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)

    item = (
        await client.query(
            "error_logs",
            {"service": "sample service", "environment": "dev/prod"},
            start,
            start,
            log_type="application_json",
        )
    )[0]

    assert item.parameters["service"] == "sample_service"
    assert item.parameters["environment"] == "dev_prod"


class NginxLokiResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "data": {
                "result": [
                    {
                        "stream": {
                            "service": "web",
                            "environment": "production",
                            "log_type": "nginx_access",
                        },
                        "values": [
                            [
                                "1787738460000000000",
                                '192.0.2.10 - - [27/Aug/2026:07:00:00 +0000] "GET /health HTTP/1.1" 500 123',
                            ]
                        ],
                    }
                ]
            }
        }


class NginxLokiClient(LokiClient):
    async def get(self, url, params):
        self.params = params
        return NginxLokiResponse()


@pytest.mark.asyncio
async def test_loki_client_uses_nginx_profile(monkeypatch):
    monkeypatch.setattr("k8s_incident_agent.rca.evidence.httpx.AsyncClient", lambda **kwargs: NginxLokiClient())
    client = LokiEvidenceClient(registry=load_log_profiles(default_log_profiles_path()))
    start = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)
    item = (await client.query("error_logs", {"service": "web", "environment": "production"}, start, start, log_type="nginx_access"))[0]

    assert item.parsed[0]["severity"] == "ERROR"
    assert item.parsed[0]["message"] == "GET /health HTTP/1.1"
    assert "| regexp" in item.parameters["query"]


@pytest.mark.asyncio
async def test_loki_client_unknown_type_uses_raw_fallback(monkeypatch):
    monkeypatch.setattr("k8s_incident_agent.rca.evidence.httpx.AsyncClient", lambda **kwargs: LokiClient())
    client = LokiEvidenceClient(registry=load_log_profiles(default_log_profiles_path()))
    start = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)
    item = (await client.query("error_logs", {"service": "web", "environment": "production"}, start, start, log_type="vendor_json"))[0]

    assert item.metadata["requested_log_type"] == "vendor_json"
    assert item.metadata["profile_log_type"] == "raw_text"
    assert item.metadata["fallback"] is True
    assert item.parsed[0]["message"].startswith("{")
    assert 'log_type="raw_text"' in item.parameters["query"]


def test_raw_quoted_secret_is_redacted_at_both_boundaries():
    registry = load_log_profiles(default_log_profiles_path())
    raw = registry.get("raw_text").parse('{"token":"secret-value","message":"safe"}')
    assert "secret-value" not in raw["message"]
    item = EvidenceItem(
        id="ev-raw-secret",
        type="LOG",
        query_template_id="error_logs",
        parameters={},
        time_range={},
        checksum="checksum",
        redacted_excerpt=raw["message"],
        parsed=[raw],
    )
    sanitize_evidence_item(item)

    assert "secret-value" not in item.redacted_excerpt
    assert "secret-value" not in json.dumps(item.parsed)
    assert "[REDACTED]" in item.redacted_excerpt


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ('{"access_token":"access+/=secret"}', "access+/=secret"),
        ('refresh_token: refresh+/=secret', "refresh+/=secret"),
        ('client_secret="client+/=secret"', "client+/=secret"),
        ('private_key: private+/=secret', "private+/=secret"),
        ('authorization: Bearer abc+/=secret', "abc+/=secret"),
        ('Bearer abc+/=secret', "abc+/=secret"),
    ],
)
def test_common_credential_forms_are_redacted(text, secret):
    assert secret not in redact_sensitive_text(text)


def test_long_unicode_semantic_excerpt_is_valid_bounded_json():
    canonical = {
        "timestamp": "2026-08-27T07:00:00Z",
        "severity": "ERROR",
        "message": "数据库错误 " * 2000,
        "event_type": "database.error",
        "service": "sample-service",
        "environment": "development",
        "attributes": {"trace_id": "т" * 2000},
    }
    bounded = _fit_semantic(canonical)
    encoded = json.dumps(bounded, ensure_ascii=True, sort_keys=True, separators=(",", ":"))

    assert len(encoded.encode("utf-8")) <= MAX_LOG_EXCERPT_BYTES
    assert json.loads(encoded) == bounded
    assert set(bounded) == {
        "timestamp",
        "severity",
        "message",
        "event_type",
        "service",
        "environment",
        "attributes",
    }


def test_invalid_profile_prevents_default_worker_startup(tmp_path: Path, monkeypatch):
    invalid_path = tmp_path / "invalid-startup.yaml"
    invalid_path.write_text(
        "profiles:\n"
        "  - log_type: raw_text\n"
        "    parser: regexp\n"
        "    field_mapping: {}\n"
        "    query_templates: {error_logs: '{log_type=\"raw_text\"}'}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "LOG_PROFILES_PATH", str(invalid_path))

    with pytest.raises(LogProfileConfigurationError, match="parser_expression"):
        RcaWorker()


def test_alloy_and_compose_define_bounded_log_sources():
    repo_root = Path(__file__).parents[3]
    alloy = (repo_root / "infra" / "local" / "alloy" / "config.alloy").read_text(encoding="utf-8")
    compose = (repo_root / "infra" / "local" / "compose.yaml").read_text(encoding="utf-8")
    assert "otelcol.receiver.otlp" in alloy
    assert "loki.source.docker" in alloy
    assert "loki.source.file" in alloy
    assert "log_type" in alloy
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in compose
    assert "k8s_incident_agent_log_type: application_json" in compose


def test_evidence_limits_are_byte_based():
    assert MAX_LOG_EXCERPT_BYTES == 2 * 1024
    assert MAX_TOTAL_LOG_BYTES == 20 * 1024
