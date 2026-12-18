"""Shipper configuration that sends logs with the labels a profile expects.

Values come from the stored profile and from sanitized label values only;
every snippet is assembled from fixed templates, never from raw user text.
"""

from __future__ import annotations

import json
import re
import shlex
from typing import Optional
from urllib.parse import urlsplit

import yaml

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.log_profiles import LogProfile, sanitize_label_value

SNIPPET_TARGETS = ("alloy", "otel_collector", "fluent_bit", "curl")


def render_snippets(
    profile: LogProfile,
    *,
    service: str,
    environment: str,
    loki_push_url: Optional[str] = None,
    otlp_http_url: Optional[str] = None,
) -> dict[str, str]:
    labels = {
        "service": sanitize_label_value(service, "service"),
        "environment": sanitize_label_value(environment, "environment"),
        "log_type": profile.log_type,
    }
    push_url = loki_push_url or settings.LOG_INGEST_LOKI_PUSH_URL
    otlp_url = otlp_http_url or settings.LOG_INGEST_OTLP_HTTP_URL
    component = re.sub(r"[^A-Za-z0-9_]", "_", f"{profile.log_type}_{labels['service']}")
    log_path = f"/var/log/{labels['service']}/*.log"
    return {
        "alloy": _alloy(profile, labels, component, log_path, push_url),
        "otel_collector": _otel(profile, labels, component, log_path, otlp_url),
        "fluent_bit": _fluent_bit(profile, labels, component, log_path, push_url),
        "curl": _curl(profile, labels, push_url),
    }


def _alloy_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _alloy(profile: LogProfile, labels: dict[str, str], component: str, log_path: str, push_url: str) -> str:
    lines = [
        f"// k8s-incident-agent: gửi log {labels['service']} với log_type={profile.log_type}. Sửa __path__ cho đúng vị trí file log.",
        f'local.file_match "{component}" {{',
        f'  path_targets = [{{"__path__" = {_alloy_string(log_path)}}}]',
        "}",
        "",
        f'loki.source.file "{component}" {{',
        f"  targets    = local.file_match.{component}.targets",
        f"  forward_to = [loki.process.{component}.receiver]",
        "}",
        "",
        f'loki.process "{component}" {{',
    ]
    if profile.multiline is not None:
        lines += [
            "  stage.multiline {",
            f"    firstline = {_alloy_string(profile.multiline.first_line_pattern)}",
            f"    max_lines = {profile.multiline.max_lines}",
            "  }",
            "",
        ]
    lines += [
        "  stage.static_labels {",
        "    values = {",
        *(f"      {key} = {_alloy_string(value)}," for key, value in labels.items()),
        "    }",
        "  }",
        "",
        "  forward_to = [loki.write.k8s_incident_agent.receiver]",
        "}",
        "",
        'loki.write "k8s_incident_agent" {',
        "  endpoint {",
        f"    url = {_alloy_string(push_url)}",
        "  }",
        "}",
    ]
    return "\n".join(lines) + "\n"


def _otel(profile: LogProfile, labels: dict[str, str], component: str, log_path: str, otlp_url: str) -> str:
    receiver: dict[str, object] = {"include": [log_path]}
    if profile.multiline is not None:
        receiver["multiline"] = {"line_start_pattern": profile.multiline.first_line_pattern}
    actions = [{"key": key, "value": value, "action": "upsert"} for key, value in labels.items()]
    actions.append({"key": "loki.attribute.labels", "value": "service, environment, log_type", "action": "upsert"})
    config = {
        "receivers": {f"filelog/{component}": receiver},
        "processors": {f"attributes/{component}": {"actions": actions}},
        "exporters": {"otlphttp/k8s_incident_agent": {"endpoint": otlp_url}},
        "service": {
            "pipelines": {
                f"logs/{component}": {
                    "receivers": [f"filelog/{component}"],
                    "processors": [f"attributes/{component}"],
                    "exporters": ["otlphttp/k8s_incident_agent"],
                }
            }
        },
    }
    header = (
        f"# k8s-incident-agent: OpenTelemetry Collector gửi log {labels['service']} "
        f"(log_type={profile.log_type}) tới OTLP HTTP của Alloy.\n"
    )
    return header + yaml.safe_dump(config, sort_keys=False, allow_unicode=True)


def _fluent_bit(profile: LogProfile, labels: dict[str, str], component: str, log_path: str, push_url: str) -> str:
    parts = urlsplit(push_url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    sections: list[str] = []
    if profile.multiline is not None:
        start = profile.multiline.first_line_pattern
        continuation = "^(?!" + start.removeprefix("^") + ")"
        sections.append(
            "\n".join(
                [
                    "# parsers.conf",
                    "[MULTILINE_PARSER]",
                    f"    name          {component}_multiline",
                    "    type          regex",
                    "    flush_timeout 1000",
                    f'    rule          "start_state"  "/{start}/"  "cont"',
                    f'    rule          "cont"         "/{continuation}/"  "cont"',
                ]
            )
        )
    input_lines = [
        "# fluent-bit.conf",
        "[INPUT]",
        "    name              tail",
        f"    path              {log_path}",
        f"    tag               {component}",
    ]
    if profile.multiline is not None:
        input_lines.append(f"    multiline.parser  {component}_multiline")
    sections.append("\n".join(input_lines))
    output_lines = [
        "[OUTPUT]",
        "    name    loki",
        f"    match   {component}",
        f"    host    {parts.hostname or 'localhost'}",
        f"    port    {port}",
        f"    uri     {parts.path or '/loki/api/v1/push'}",
    ]
    if parts.scheme == "https":
        output_lines.append("    tls     on")
    output_lines.append("    labels  " + ", ".join(f"{key}={value}" for key, value in labels.items()))
    sections.append("\n".join(output_lines))
    return "\n\n".join(sections) + "\n"


def _curl(profile: LogProfile, labels: dict[str, str], push_url: str) -> str:
    body = {"streams": [{"stream": labels, "values": [["1760169600000000000", "<một bản ghi log>"]]}]}
    if profile.multiline is not None:
        note = (
            "# Mỗi phần tử values là [timestamp nanosecond, một bản ghi]. Gom các dòng tiếp nối "
            f"(dòng đầu khớp {profile.multiline.first_line_pattern}) thành một bản ghi trước khi push.\n"
        )
    else:
        note = "# Mỗi phần tử values là [timestamp nanosecond, một dòng log].\n"
    payload = json.dumps(body, ensure_ascii=False)
    return (
        note
        + f"curl -sS -X POST {shlex.quote(push_url)} \\\n"
        + "  -H 'Content-Type: application/json' \\\n"
        + f"  --data-raw {shlex.quote(payload)}\n"
    )
