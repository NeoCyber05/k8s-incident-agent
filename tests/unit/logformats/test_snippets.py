import json
import shlex

import pytest
import yaml

from k8s_incident_agent.logformats.snippets import SNIPPET_TARGETS, render_snippets
from k8s_incident_agent.rca.log_profiles import LogProfileQueryError, profile_from_mapping

TEMPLATES = {"error_logs": '{service="{service}", log_type="{log_type}"} | json'}
FIRST_LINE = r"^\d\d\d\d-\d\d-\d\d"


def profile(multiline=True):
    mapping = {"log_type": "spring_app", "parser": "json", "field_mapping": {}, "query_templates": TEMPLATES}
    if multiline:
        mapping["multiline"] = {"first_line_pattern": FIRST_LINE, "max_lines": 120}
    return profile_from_mapping(mapping)


def render(multiline=True, **kwargs):
    options = {"service": "payment service!", "environment": "production",
               "loki_push_url": "http://loki.example:3100/loki/api/v1/push",
               "otlp_http_url": "http://alloy.example:4318"}
    options.update(kwargs)
    return render_snippets(profile(multiline), **options)


def test_all_targets_rendered():
    assert set(render()) == set(SNIPPET_TARGETS)


def test_alloy_has_multiline_stage_labels_and_escaped_pattern():
    alloy = render()["alloy"]
    assert 'firstline = "^\\\\d\\\\d\\\\d\\\\d-\\\\d\\\\d-\\\\d\\\\d"' in alloy
    assert "max_lines = 120" in alloy
    assert 'service = "payment_service",' in alloy
    assert 'log_type = "spring_app",' in alloy
    assert 'loki.process "spring_app_payment_service"' in alloy
    assert 'url = "http://loki.example:3100/loki/api/v1/push"' in alloy


def test_otel_collector_yaml_is_valid_and_keeps_raw_pattern():
    config = yaml.safe_load(render()["otel_collector"])
    receiver = config["receivers"]["filelog/spring_app_payment_service"]
    assert receiver["multiline"]["line_start_pattern"] == FIRST_LINE
    actions = {item["key"]: item["value"] for item in config["processors"]["attributes/spring_app_payment_service"]["actions"]}
    assert actions["log_type"] == "spring_app" and actions["service"] == "payment_service"
    assert config["exporters"]["otlphttp/k8s_incident_agent"]["endpoint"] == "http://alloy.example:4318"


def test_fluent_bit_multiline_parser_and_https_port():
    fluent = render(loki_push_url="https://logs.example/loki/api/v1/push")["fluent_bit"]
    assert "[MULTILINE_PARSER]" in fluent
    assert f'"/{FIRST_LINE}/"' in fluent
    assert "port    443" in fluent and "tls     on" in fluent
    assert "labels  service=payment_service, environment=production, log_type=spring_app" in fluent


def test_curl_body_carries_labels():
    command = render()["curl"].split("\n", 1)[1].replace("\\\n", " ")
    arguments = shlex.split(command)
    body = json.loads(arguments[arguments.index("--data-raw") + 1])
    assert body["streams"][0]["stream"] == {"service": "payment_service", "environment": "production", "log_type": "spring_app"}
    assert "Gom các dòng" in render()["curl"]


def test_without_multiline_no_merge_configuration():
    snippets = render(multiline=False)
    assert "stage.multiline" not in snippets["alloy"]
    assert "MULTILINE_PARSER" not in snippets["fluent_bit"]
    assert "multiline" not in yaml.safe_load(snippets["otel_collector"])["receivers"]["filelog/spring_app_payment_service"]


def test_empty_service_is_rejected():
    with pytest.raises(LogProfileQueryError):
        render(service="!!!")
