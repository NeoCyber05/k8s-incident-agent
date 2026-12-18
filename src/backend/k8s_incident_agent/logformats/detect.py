"""Deterministic log-format detectors.

Each detector is a pure function over merged records. Expressions avoid
``{n}`` quantifiers and ``(?:`` groups: they must pass the RE2 screen in
rca/log_profiles.py and embed in LogQL unchanged.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
import json
import re
from typing import Any, Optional

from k8s_incident_agent.rca.log_profiles import parse_logfmt

LLM_SUGGESTION_THRESHOLD = 0.8

TIMESTAMP_KEYS = ("timestamp", "@timestamp", "time", "ts", "datetime", "date")
SEVERITY_KEYS = ("level", "severity", "lvl", "levelname", "loglevel")
MESSAGE_KEYS = ("message", "msg", "log", "text")
EVENT_KEYS = ("event_type", "event", "error_type", "type")

LEVEL_SEVERITY = {
    "trace": "DEBUG",
    "debug": "DEBUG",
    "info": "INFO",
    "notice": "INFO",
    "warn": "WARN",
    "warning": "WARN",
    "err": "ERROR",
    "error": "ERROR",
    "crit": "ERROR",
    "critical": "ERROR",
    "fatal": "ERROR",
    "panic": "ERROR",
}
_SYSLOG_LEVELS = ("ERROR", "ERROR", "ERROR", "ERROR", "WARN", "INFO", "INFO", "DEBUG")


def http_status_severity() -> dict[str, str]:
    return {
        str(code): "ERROR" if code >= 500 else "WARN" if code >= 400 else "INFO"
        for code in range(100, 600)
    }


def syslog_priority_severity() -> dict[str, str]:
    """PRI = facility * 8 + severity; map every PRI to the canonical level of its severity."""
    return {str(pri): _SYSLOG_LEVELS[pri % 8] for pri in range(192)}


@dataclass(frozen=True)
class DetectResult:
    detector_id: str
    parser: str
    parser_expression: Optional[str]
    field_mapping: dict[str, str]
    severity_mapping: dict[str, str] = field(default_factory=dict)
    match_ratio: float = 0.0


RAW_RESULT = DetectResult("raw", "raw", None, {}, {}, 1.0)


@dataclass(frozen=True)
class _RegexFormat:
    detector_id: str
    expression: str
    field_mapping: dict[str, str]
    severity_mapping: dict[str, str]


_HTTP_MAPPING = {"timestamp": "timestamp", "severity": "status", "message": "request"}
_SYSLOG_MAPPING = {"timestamp": "timestamp", "severity": "pri", "message": "message"}

_REGEX_FORMATS: tuple[_RegexFormat, ...] = (
    _RegexFormat(
        "syslog_rfc5424",
        r"^<(?P<pri>\d\d?\d?)>1 (?P<timestamp>\S+) (?P<host>\S+) (?P<app>\S+) (?P<procid>\S+) "
        r"(?P<msgid>\S+) (?P<structured_data>-|\[.*?\]) ?(?P<message>(?s:.*))$",
        _SYSLOG_MAPPING,
        syslog_priority_severity(),
    ),
    _RegexFormat(
        "syslog_rfc3164",
        r"^(<(?P<pri>\d\d?\d?)>)?(?P<timestamp>[A-Z][a-z][a-z] [ 0-9]\d \d\d:\d\d:\d\d) "
        r"(?P<host>\S+) (?P<tag>[^:\[ ]+)(\[(?P<pid>\d+)\])?: (?P<message>(?s:.*))$",
        _SYSLOG_MAPPING,
        syslog_priority_severity(),
    ),
    _RegexFormat(
        "http_combined",
        r'^(?P<remote_addr>\S+) \S+ (?P<remote_user>\S+) \[(?P<timestamp>[^\]]+)\] '
        r'"(?P<request>[^"]*)" (?P<status>\d\d\d) (?P<body_bytes>\d+|-) '
        r'"(?P<referer>[^"]*)" "(?P<user_agent>[^"]*)"(?P<extra>.*)$',
        _HTTP_MAPPING,
        http_status_severity(),
    ),
    _RegexFormat(
        "http_common",
        r'^(?P<remote_addr>\S+) \S+ (?P<remote_user>\S+) \[(?P<timestamp>[^\]]+)\] '
        r'"(?P<request>[^"]*)" (?P<status>\d\d\d) (?P<body_bytes>\d+|-)$',
        _HTTP_MAPPING,
        http_status_severity(),
    ),
    _RegexFormat(
        "timestamp_level_message",
        r"^\[?(?P<timestamp>\d\d\d\d-\d\d-\d\d[T ]\d\d:\d\d:\d\d([.,]\d+)?(Z|[+-]\d\d:?\d\d)?)\]? +"
        r"\[?(?P<level>(?i:TRACE|DEBUG|INFO|NOTICE|WARNING|WARN|ERROR|ERR|FATAL|CRITICAL|CRIT))\]?:? +"
        r"(?P<message>(?s:.*))$",
        {"timestamp": "timestamp", "severity": "level", "message": "message"},
        LEVEL_SEVERITY,
    ),
)
_COMPILED = {fmt.detector_id: re.compile(fmt.expression) for fmt in _REGEX_FORMATS}

_LOGFMT_PAIR_RE = re.compile(
    r"""[A-Za-z_][A-Za-z0-9_.-]*=("(\\.|[^"\\])*"|'(\\.|[^'\\])*'|[^\s"']*)"""
)


def _guess_mapping(objects: Sequence[dict[str, Any]]) -> dict[str, str]:
    """First candidate key present in at least half of the parsed records, per semantic field."""
    threshold = max(1, (len(objects) + 1) // 2)
    mapping: dict[str, str] = {}
    for semantic, keys in (
        ("timestamp", TIMESTAMP_KEYS),
        ("severity", SEVERITY_KEYS),
        ("message", MESSAGE_KEYS),
        ("event_type", EVENT_KEYS),
    ):
        for key in keys:
            if sum(1 for item in objects if key in item) >= threshold:
                mapping[semantic] = key
                break
    return mapping


def _structured_result(detector_id: str, objects: list[dict[str, Any]], total: int) -> Optional[DetectResult]:
    if not objects:
        return None
    mapping = _guess_mapping(objects)
    severity = dict(LEVEL_SEVERITY) if "severity" in mapping else {}
    return DetectResult(detector_id, detector_id, None, mapping, severity, len(objects) / total)


def _detect_json(records: Sequence[str]) -> Optional[DetectResult]:
    objects: list[dict[str, Any]] = []
    for record in records:
        try:
            value = json.loads(record)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            objects.append(value)
    return _structured_result("json", objects, len(records))


def _is_logfmt(record: str) -> bool:
    text = record.strip()
    if not text or text.startswith("{"):
        return False
    pairs = len(_LOGFMT_PAIR_RE.findall(text))
    return pairs >= 2 and not _LOGFMT_PAIR_RE.sub("", text).strip()


def _detect_logfmt(records: Sequence[str]) -> Optional[DetectResult]:
    objects = [parse_logfmt(record) for record in records if _is_logfmt(record)]
    return _structured_result("logfmt", objects, len(records))


def _detect_regex(fmt: _RegexFormat, records: Sequence[str]) -> Optional[DetectResult]:
    compiled = _COMPILED[fmt.detector_id]
    matched = sum(1 for record in records if compiled.search(record))
    if not matched:
        return None
    return DetectResult(
        fmt.detector_id,
        "regexp",
        fmt.expression,
        dict(fmt.field_mapping),
        dict(fmt.severity_mapping),
        matched / len(records),
    )


_DETECTORS: tuple[Callable[[Sequence[str]], Optional[DetectResult]], ...] = (
    _detect_json,
    _detect_logfmt,
    *(partial(_detect_regex, fmt) for fmt in _REGEX_FORMATS),
)


def detect(records: Sequence[str]) -> list[DetectResult]:
    """Candidates by match ratio (ties keep detector order), always ending with raw."""
    if not records:
        return []
    found: list[tuple[int, DetectResult]] = []
    for position, detector in enumerate(_DETECTORS):
        result = detector(records)
        if result is not None:
            found.append((position, result))
    found.sort(key=lambda item: (-item[1].match_ratio, item[0]))
    return [result for _, result in found] + [RAW_RESULT]


def suggest_llm(results: Sequence[DetectResult]) -> bool:
    best = next((result for result in results if result.detector_id != "raw"), None)
    return best is None or best.match_ratio < LLM_SUGGESTION_THRESHOLD
