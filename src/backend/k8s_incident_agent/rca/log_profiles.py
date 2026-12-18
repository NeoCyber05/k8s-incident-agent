"""Configuration-driven parsing and querying for Loki log profiles.

Profiles are intentionally small and declarative.  They select a parser and
an allow-listed query template, while the registry owns the fallback and
parameter-sanitisation rules used by the evidence collector.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
from typing import Any, Dict, Optional, Pattern

import yaml


SEMANTIC_FIELDS = frozenset({"timestamp", "severity", "message", "event_type"})
PARSERS = frozenset({"json", "logfmt", "regexp", "pattern", "raw"})
BOUNDED_LABEL_PARAMS = frozenset({"service", "environment", "host", "source", "region"})

# Template ids are configuration-owned identifiers, not user input. The
# rendered query remains guarded by placeholder, parser-pipeline, label and
# character validation below, so adding a new evidence intent is a config
# change rather than a Python code change.

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOG_TYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_FORMAT_SPEC_RE = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*[!:][^{}]*\}")
_LOGFMT_TOKEN_RE = re.compile(
    r"(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)=(?P<value>\"(?:\\.|[^\"])*\"|'(?:\\.|[^'])*'|\S+)"
)
_RAW_JSON_SECRET_RE = re.compile(
    r"(?i)([\"'](?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|authorization|apikey|api[_-]?key)[\"']\s*:\s*[\"'])(?:\\.|[^\"\\])*?([\"'])"
)
_RAW_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)((?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|authorization|apikey|api[_-]?key)\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;}\"']+)"
)
_RAW_BEARER_RE = re.compile(r"(?i)\bbearer\s+[^\s,\"'}]+")
_STATIC_LOG_TYPE_SELECTOR_RE = re.compile(
    r"(?:\{|,)\s*log_type\s*=\s*[\"']([^\"']+)[\"']"
)
_PIPELINE_MARKERS = {
    "json": "| json",
    "logfmt": "| logfmt",
    "regexp": "| regexp",
    "pattern": "| pattern",
    # Loki has no raw parser. line_format with the current line is the
    # explicit no-op pipeline for the raw profile.
    "raw": "| line_format `{{ __line__ }}`",
}


class LogProfileConfigurationError(ValueError):
    """Raised when the log profile file cannot be safely loaded."""


# A shorter alias is useful to callers that already use ``ConfigError`` for
# startup validation, while the descriptive name remains the public one.
LogProfileConfigError = LogProfileConfigurationError


class LogProfileQueryError(ValueError):
    """Raised when a caller requests a query outside the profile policy."""


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "unhashable key",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key ({key!r})",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def _configuration_error(message: str, path: Optional[Path] = None) -> LogProfileConfigurationError:
    prefix = f"Invalid log profile configuration{f' {path}' if path else ''}"
    return LogProfileConfigurationError(f"{prefix}: {message}")


def _sanitize_label_value(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise LogProfileQueryError(f"Query parameter {name!r} must be a string")
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", value.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        raise LogProfileQueryError(f"Query parameter {name!r} is empty after sanitization")
    return cleaned


def _normalise_timestamp(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()

    text = str(value).strip()
    if not text:
        return None
    iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
    parsed: Optional[datetime] = None
    try:
        parsed = datetime.fromisoformat(iso_text)
    except ValueError:
        for format_string in ("%d/%b/%Y:%H:%M:%S %z", "%d/%b/%Y:%H:%M:%S"):
            try:
                parsed = datetime.strptime(text, format_string)
                break
            except ValueError:
                continue

    if parsed is None:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    result = parsed.isoformat()
    if text.endswith("Z") and result.endswith("+00:00"):
        return result[:-6] + "Z"
    return result


def _get_value(data: Mapping[str, Any], path: str) -> Any:
    if path in data:
        return data[path]
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _parse_logfmt(raw_line: str) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    try:
        tokens = shlex.split(raw_line)
    except ValueError:
        tokens = []
    for token in tokens:
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        if _IDENTIFIER_RE.match(key) or re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*$", key):
            values[key] = value

    # shlex treats an unquoted message containing spaces as separate tokens;
    # the regex pass preserves the common key="multi word value" form.
    for match in _LOGFMT_TOKEN_RE.finditer(raw_line):
        value = match.group("value")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            try:
                value = shlex.split(value)[0]
            except (ValueError, IndexError):
                value = value[1:-1]
        values[match.group("key")] = value
    return values


def _redact_raw_text(raw_line: str) -> str:
    redacted = _RAW_BEARER_RE.sub("[REDACTED]", raw_line)
    redacted = _RAW_JSON_SECRET_RE.sub(r"\1[REDACTED]\2", redacted)
    return _RAW_KEY_VALUE_SECRET_RE.sub(r"\1[REDACTED]", redacted)


_PATTERN_TOKEN_RE = re.compile(r"<([A-Za-z_][A-Za-z0-9_]*)>")
_RE2_UNSUPPORTED_PATTERNS = (
    (re.compile(r"\(\?(?:[:=!]|<[=!])"), "lookaround or non-capturing groups"),
    (re.compile(r"\(\?<[^=!][^>]*>"), "Python named-group syntax"),
    (re.compile(r"\(\?P="), "named backreferences"),
    (re.compile(r"\\(?:[1-9][0-9]*|g<[^>]+>|k<[^>]+>)"), "backreferences"),
    (re.compile(r"\(\?\("), "conditional groups"),
    (re.compile(r"\(\?>"), "atomic groups"),
    (re.compile(r"(?<!\\)\+\+|(?<!\\)\*\+|(?<!\\)\?\+"), "possessive quantifiers"),
    (re.compile(r"\\[AZz]"), "Python-only anchors"),
)


def _validate_re2_expression(expression: str, log_type: str) -> None:
    for unsupported, description in _RE2_UNSUPPORTED_PATTERNS:
        if unsupported.search(expression):
            raise _configuration_error(
                f"profile {log_type!r} parser_expression uses RE2-incompatible {description}"
            )


def _compile_pattern_expression(expression: str, log_type: str) -> tuple[Pattern[str], set[str]]:
    """Compile Loki's `<name>` pattern syntax into a safe local matcher."""
    matches = list(_PATTERN_TOKEN_RE.finditer(expression))
    named_groups = [match.group(1) for match in matches if match.group(1) != "_"]
    if not named_groups:
        raise _configuration_error(
            f"profile {log_type!r} pattern expression must contain a named capture"
        )
    if len(named_groups) != len(set(named_groups)):
        raise _configuration_error(f"profile {log_type!r} pattern expression has duplicate captures")

    regex_parts = ["^"]
    cursor = 0
    previous_was_capture = False
    for match in matches:
        literal = expression[cursor : match.start()]
        if previous_was_capture and not literal:
            raise _configuration_error(
                f"profile {log_type!r} pattern expression has adjacent captures"
            )
        regex_parts.append(re.escape(literal))
        group_name = match.group(1)
        regex_parts.append(".*?" if group_name == "_" else f"(?P<{group_name}>.*?)")
        previous_was_capture = True
        cursor = match.end()
    regex_parts.extend([re.escape(expression[cursor:]), "$"])
    try:
        compiled = re.compile("".join(regex_parts), re.DOTALL)
    except re.error as exc:
        raise _configuration_error(
            f"profile {log_type!r} has invalid pattern expression: {exc}"
        ) from exc
    return compiled, set(named_groups)


def _normalise_templates(raw_templates: Any, log_type: str) -> Dict[str, str]:
    if isinstance(raw_templates, Mapping):
        entries = list(raw_templates.items())
    elif isinstance(raw_templates, list):
        entries = []
        for entry in raw_templates:
            if not isinstance(entry, Mapping):
                raise _configuration_error(
                    f"profile {log_type!r} query_templates entries must be mappings"
                )
            template_id = entry.get("id")
            template = entry.get("query", entry.get("template", entry.get("expression")))
            if template_id is None or template is None:
                raise _configuration_error(
                    f"profile {log_type!r} query_templates entries require id and query"
                )
            entries.append((template_id, template))
    else:
        raise _configuration_error(f"profile {log_type!r} query_templates must be a mapping or list")

    templates: Dict[str, str] = {}
    for template_id, template in entries:
        if not isinstance(template_id, str) or not _IDENTIFIER_RE.fullmatch(template_id):
            raise _configuration_error(f"profile {log_type!r} has an invalid query template id")
        if template_id in templates:
            raise _configuration_error(f"profile {log_type!r} has duplicate query template {template_id!r}")
        if not isinstance(template, str) or not template.strip():
            raise _configuration_error(f"profile {log_type!r} query template {template_id!r} is empty")

        # Keep double braces intact because Loki's line_format uses Go
        # templates (for example, {{.}} for the current line).
        normalized = template
        if ";" in normalized or any(ord(char) < 32 and char not in "\t" for char in normalized):
            raise _configuration_error(
                f"profile {log_type!r} query template {template_id!r} contains unsafe characters"
            )
        if _FORMAT_SPEC_RE.search(normalized):
            raise _configuration_error(
                f"profile {log_type!r} query template {template_id!r} uses an unsafe placeholder"
            )
        for placeholder in re.findall(r"\{([^{}]*)\}", normalized):
            if _IDENTIFIER_RE.fullmatch(placeholder or ""):
                if placeholder not in BOUNDED_LABEL_PARAMS and placeholder != "log_type":
                    raise _configuration_error(
                        f"profile {log_type!r} query template {template_id!r} has unrecognized placeholder {placeholder!r}"
                    )
            elif placeholder.strip() == "__line__" and "{{ __line__ }}" in normalized:
                continue
            elif "=" not in placeholder:
                raise _configuration_error(
                    f"profile {log_type!r} query template {template_id!r} has an unsafe placeholder"
                )
        if not re.search(r"(?:\{|,)\s*log_type\s*=", normalized):
            raise _configuration_error(
                f"profile {log_type!r} query template {template_id!r} must select the log_type label"
            )
        static_selector = _STATIC_LOG_TYPE_SELECTOR_RE.search(normalized)
        if static_selector and static_selector.group(1) not in {log_type, "{log_type}"}:
            raise _configuration_error(
                f"profile {log_type!r} query template {template_id!r} has a mismatched static log_type selector"
            )
        if not static_selector and "{log_type}" not in normalized:
            raise _configuration_error(
                f"profile {log_type!r} query template {template_id!r} must bind the selected log_type"
            )
        templates[template_id] = normalized

    if not templates:
        raise _configuration_error(f"profile {log_type!r} must define at least one query template")
    return templates


MAX_MULTILINE_LINES = 500
MAX_MULTILINE_PATTERN_CHARS = 2048


@dataclass(frozen=True)
class MultilineSpec:
    """How a shipper groups physical lines into one record before Loki stores it."""

    first_line_pattern: str
    max_lines: int = 200

    def __post_init__(self) -> None:
        pattern = self.first_line_pattern
        if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_MULTILINE_PATTERN_CHARS:
            raise _configuration_error(
                "multiline.first_line_pattern must be a non-empty string of at most "
                f"{MAX_MULTILINE_PATTERN_CHARS} characters"
            )
        _validate_re2_expression(pattern, "multiline")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise _configuration_error(f"multiline.first_line_pattern is invalid: {exc}") from exc
        max_lines = self.max_lines
        if isinstance(max_lines, bool) or not isinstance(max_lines, int) or not 1 <= max_lines <= MAX_MULTILINE_LINES:
            raise _configuration_error(
                f"multiline.max_lines must be an integer between 1 and {MAX_MULTILINE_LINES}"
            )

    @classmethod
    def from_mapping(cls, raw: Any) -> "MultilineSpec":
        if not isinstance(raw, Mapping):
            raise _configuration_error("multiline must be a mapping")
        unknown = set(raw) - {"first_line_pattern", "max_lines"}
        if unknown:
            raise _configuration_error(f"multiline has unrecognized fields: {sorted(unknown)}")
        return cls(first_line_pattern=raw.get("first_line_pattern"), max_lines=raw.get("max_lines", 200))

    def as_dict(self) -> Dict[str, Any]:
        return {"first_line_pattern": self.first_line_pattern, "max_lines": self.max_lines}


@dataclass(frozen=True)
class LogProfile:
    """One validated log parser and its profile-owned Loki queries."""

    log_type: str
    parser: str
    field_mapping: Dict[str, str] = field(default_factory=dict)
    query_templates: Dict[str, str] = field(default_factory=dict)
    parser_expression: Optional[str] = None
    severity_mapping: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict, compare=False)
    multiline: Optional[MultilineSpec] = None
    _compiled_expression: Optional[Pattern[str]] = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.log_type, str) or not _LOG_TYPE_RE.fullmatch(self.log_type):
            raise _configuration_error(f"invalid log_type {self.log_type!r}")
        if not isinstance(self.parser, str) or self.parser not in PARSERS:
            raise _configuration_error(
                f"profile {self.log_type!r} has unknown parser {self.parser!r}; expected one of {sorted(PARSERS)}"
            )
        if not isinstance(self.field_mapping, Mapping):
            raise _configuration_error(f"profile {self.log_type!r} field_mapping must be a mapping")
        mapping = dict(self.field_mapping)
        for semantic_name, source_name in mapping.items():
            if semantic_name not in SEMANTIC_FIELDS:
                raise _configuration_error(
                    f"profile {self.log_type!r} maps unsupported semantic field {semantic_name!r}"
                )
            if not isinstance(source_name, str) or not source_name.strip():
                raise _configuration_error(
                    f"profile {self.log_type!r} mapping for {semantic_name!r} must name a source field"
                )
        object.__setattr__(self, "field_mapping", mapping)

        if self.parser in {"regexp", "pattern"}:
            if not isinstance(self.parser_expression, str) or not self.parser_expression:
                raise _configuration_error(
                    f"profile {self.log_type!r} parser_expression is required for parser {self.parser!r}"
                )
            if self.parser == "pattern":
                compiled, parser_groups = _compile_pattern_expression(
                    self.parser_expression, self.log_type
                )
            else:
                _validate_re2_expression(self.parser_expression, self.log_type)
                try:
                    compiled = re.compile(self.parser_expression)
                except re.error as exc:
                    raise _configuration_error(
                        f"profile {self.log_type!r} has invalid parser_expression: {exc}"
                    ) from exc
                parser_groups = set(compiled.groupindex)
                if not parser_groups:
                    raise _configuration_error(
                        f"profile {self.log_type!r} parser_expression must contain named groups"
                    )
            for semantic_name, source_name in mapping.items():
                source_group = source_name.split(".", 1)[0]
                if source_group not in parser_groups:
                    raise _configuration_error(
                        f"profile {self.log_type!r} field_mapping source {source_name!r} "
                        f"is not a named parser group"
                    )
            object.__setattr__(self, "_compiled_expression", compiled)
        elif self.parser_expression is not None:
            raise _configuration_error(
                f"profile {self.log_type!r} parser_expression is only valid for regexp or pattern"
            )

        if not isinstance(self.severity_mapping, Mapping):
            raise _configuration_error(f"profile {self.log_type!r} severity_mapping must be a mapping")
        severity_mapping: Dict[str, str] = {}
        for source_value, canonical_value in self.severity_mapping.items():
            if not isinstance(source_value, str) or not isinstance(canonical_value, str):
                raise _configuration_error(f"profile {self.log_type!r} severity_mapping values must be strings")
            if not source_value.strip() or not canonical_value.strip():
                raise _configuration_error(f"profile {self.log_type!r} severity_mapping cannot contain empty values")
            if source_value.casefold() in severity_mapping:
                raise _configuration_error(
                    f"profile {self.log_type!r} has duplicate severity mapping key {source_value!r}"
                )
            severity_mapping[source_value.casefold()] = canonical_value.upper()
        object.__setattr__(self, "severity_mapping", severity_mapping)

        if not isinstance(self.query_templates, Mapping):
            raise _configuration_error(f"profile {self.log_type!r} query_templates must be a mapping")
        templates = _normalise_templates(self.query_templates, self.log_type)
        pipeline_marker = _PIPELINE_MARKERS[self.parser]
        for template_id, template in templates.items():
            if pipeline_marker not in template:
                raise _configuration_error(
                    f"profile {self.log_type!r} query template {template_id!r} must include "
                    f"the {self.parser!r} parser pipeline"
                )
        object.__setattr__(self, "query_templates", templates)
        if self.multiline is not None and not isinstance(self.multiline, MultilineSpec):
            object.__setattr__(self, "multiline", MultilineSpec.from_mapping(self.multiline))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    def extract(self, raw_line: str) -> Optional[Dict[str, Any]]:
        """Parser output for one line, or None when the line does not match this parser."""
        raw_text = raw_line if isinstance(raw_line, str) else str(raw_line)
        if self.parser == "json":
            try:
                decoded = json.loads(raw_text)
            except (TypeError, json.JSONDecodeError):
                return None
            return dict(decoded) if isinstance(decoded, Mapping) else None
        if self.parser == "logfmt":
            return _parse_logfmt(raw_text) or None
        if self.parser in {"regexp", "pattern"}:
            expression = self._compiled_expression
            match = expression.search(raw_text) if expression else None
            return match.groupdict() if match else None
        return {}

    def parse(
        self,
        raw_line: str,
        timestamp: Any = None,
        labels: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Parse one Loki line into the stable semantic log shape."""
        raw_text = raw_line if isinstance(raw_line, str) else str(raw_line)
        stream_labels = dict(labels or {})
        parsed: Dict[str, Any] = self.extract(raw_text) or {}

        def semantic_value(name: str) -> Any:
            source_name = self.field_mapping.get(name)
            return _get_value(parsed, source_name) if source_name else None

        timestamp_value = semantic_value("timestamp")
        if timestamp_value is None:
            timestamp_value = timestamp

        severity_value = semantic_value("severity")
        if severity_value is None:
            severity = "INFO"
        else:
            severity_text = str(severity_value)
            severity = self.severity_mapping.get(severity_text.casefold(), severity_text.upper())

        message_value = semantic_value("message")
        if message_value is None:
            message_value = raw_text
        if self.parser == "raw":
            message_value = _redact_raw_text(str(message_value))

        event_type_value = semantic_value("event_type")
        if event_type_value is None:
            event_type_value = "unknown"

        service = stream_labels.get("service")
        if service is None:
            service = parsed.get("service", "")
        environment = stream_labels.get("environment")
        if environment is None:
            environment = parsed.get("environment", "")

        mapped_sources = {
            source_name.split(".", 1)[0]
            for semantic_name, source_name in self.field_mapping.items()
            if semantic_name in {"timestamp", "message"} and isinstance(source_name, str)
        }
        attributes: Dict[str, Any] = {}
        for key, value in parsed.items():
            if key in mapped_sources or key in {"service", "environment"}:
                continue
            attributes[key] = value
        for key, value in stream_labels.items():
            if key not in {"service", "environment"}:
                attributes.setdefault(key, value)

        return {
            "timestamp": _normalise_timestamp(timestamp_value),
            "severity": str(severity).upper(),
            "message": str(message_value),
            "event_type": str(event_type_value),
            "service": str(service),
            "environment": str(environment),
            "attributes": attributes,
        }

    def render_query(
        self,
        template_id: str,
        params: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Render one profile-owned query using bounded label values."""
        return self.render_template(template_id, params)

    def render_template(self, template_id: str, params: Optional[Mapping[str, Any]] = None) -> str:
        if template_id not in self.query_templates:
            raise LogProfileQueryError(
                f"Query template {template_id!r} is not allow-listed for profile {self.log_type!r}"
            )
        values = dict(params or {})
        unknown_params = set(values) - BOUNDED_LABEL_PARAMS - {"log_type"}
        if unknown_params:
            raise LogProfileQueryError(
                f"Only bounded label parameters may be used in LogQL: {sorted(unknown_params)}"
            )
        if "log_type" in values and values["log_type"] != self.log_type:
            raise LogProfileQueryError("log_type is controlled by the selected profile")
        values["log_type"] = self.log_type

        template = self.query_templates[template_id]
        static_selector = _STATIC_LOG_TYPE_SELECTOR_RE.search(template)
        if static_selector and static_selector.group(1) not in {self.log_type, "{log_type}"}:
            raise LogProfileQueryError("Query template has a mismatched static log_type selector")
        if not static_selector and "{log_type}" not in template:
            raise LogProfileQueryError("Query template must bind the selected log_type")
        placeholders = set(_PLACEHOLDER_RE.findall(template))
        for placeholder in placeholders:
            if placeholder not in values:
                raise LogProfileQueryError(
                    f"Missing bounded label parameter {placeholder!r} for query template {template_id!r}"
                )
            values[placeholder] = _sanitize_label_value(values[placeholder], placeholder)
        rendered = _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)
        if not re.search(r"(?:\{|,)\s*log_type\s*=", rendered):
            raise LogProfileQueryError("Rendered LogQL must include a log_type selector")
        return rendered

    def with_resolution_metadata(self, requested_log_type: str, fallback: bool) -> "LogProfile":
        return replace(
            self,
            metadata={
                "requested_log_type": requested_log_type,
                "profile_log_type": self.log_type,
                "fallback": fallback,
            },
        )

    @property
    def fallback(self) -> bool:
        return bool(self.metadata.get("fallback", False))

    @property
    def requested_log_type(self) -> str:
        return str(self.metadata.get("requested_log_type", self.log_type))


@dataclass(frozen=True)
class LogProfileRegistry:
    """Validated profile collection with explicit unknown-type fallback."""

    profiles: Dict[str, LogProfile]
    service_defaults: Dict[str, str] = field(default_factory=dict)
    default_log_type: str = "raw_text"

    def __post_init__(self) -> None:
        profile_map: Dict[str, LogProfile] = {}
        for profile in (self.profiles.values() if isinstance(self.profiles, Mapping) else self.profiles):
            if not isinstance(profile, LogProfile):
                raise LogProfileConfigurationError("Registry profiles must contain LogProfile objects")
            if profile.log_type in profile_map:
                raise _configuration_error(f"duplicate profile log_type {profile.log_type!r}")
            profile_map[profile.log_type] = profile
        if "raw_text" not in profile_map:
            raise _configuration_error("an explicit raw_text fallback profile is required")
        if self.default_log_type not in profile_map:
            raise _configuration_error(f"default_log_type {self.default_log_type!r} is not defined")
        defaults: Dict[str, str] = {}
        for service, log_type in dict(self.service_defaults or {}).items():
            if not isinstance(service, str) or not isinstance(log_type, str):
                raise _configuration_error("service_defaults must map strings to profile log types")
            if log_type not in profile_map:
                raise _configuration_error(
                    f"service default {service!r} refers to unknown profile {log_type!r}"
                )
            defaults[service] = log_type
        object.__setattr__(self, "profiles", profile_map)
        object.__setattr__(self, "service_defaults", defaults)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "LogProfileRegistry":
        return load_log_profiles(path)

    @classmethod
    def merged(
        cls,
        builtin: "LogProfileRegistry",
        custom: Iterable[LogProfile],
        service_bindings: Mapping[str, str],
    ) -> "LogProfileRegistry":
        """Built-in profiles plus operator profiles; built-ins and their service defaults win."""
        profiles = dict(builtin.profiles)
        for profile in custom:
            if profile.log_type in builtin.profiles:
                raise _configuration_error(
                    f"custom profile {profile.log_type!r} collides with a built-in profile"
                )
            if profile.log_type in profiles:
                raise _configuration_error(f"duplicate custom profile {profile.log_type!r}")
            profiles[profile.log_type] = profile
        service_defaults = dict(service_bindings)
        service_defaults.update(builtin.service_defaults)
        return cls(
            profiles=profiles,
            service_defaults=service_defaults,
            default_log_type=builtin.default_log_type,
        )

    def get(self, log_type: str) -> Optional[LogProfile]:
        return self.profiles.get(log_type)

    def resolve(self, log_type: Optional[str]) -> LogProfile:
        requested = str(log_type).strip() if log_type is not None else ""
        if not requested:
            requested = self.default_log_type
        profile = self.profiles.get(requested)
        if profile is None:
            return self.profiles["raw_text"].with_resolution_metadata(requested, fallback=True)
        return profile.with_resolution_metadata(requested, fallback=False)

    def default_for_service(self, service: str) -> Optional[str]:
        return self.service_defaults.get(service)

    def sanitize_label_parameters(
        self,
        log_type: str,
        params: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, str]:
        """Return only bounded, sanitized label values for evidence metadata.

        Query rendering already sanitizes values for interpolation.  Keeping
        this operation public lets callers persist the exact same safe values
        alongside the rendered query instead of retaining the raw labels.
        """
        values = dict(params or {})
        unknown_params = set(values) - BOUNDED_LABEL_PARAMS - {"log_type"}
        if unknown_params:
            raise LogProfileQueryError(
                f"Only bounded label parameters may be used in LogQL: {sorted(unknown_params)}"
            )

        profile = self.resolve(log_type)
        if "log_type" in values and values["log_type"] != profile.log_type:
            raise LogProfileQueryError("log_type is controlled by the selected profile")

        sanitized = {
            name: _sanitize_label_value(value, name)
            for name, value in values.items()
            if name != "log_type"
        }
        sanitized["log_type"] = profile.log_type
        return sanitized

    def render_query(
        self,
        log_type: str,
        template_id: Optional[str] = None,
        params: Optional[Mapping[str, Any]] = None,
    ) -> str:
        # Convenience form: render_query(template_id, params) uses raw_text.
        if isinstance(template_id, Mapping) and params is None:
            params = template_id
            template_id = log_type
            log_type = self.default_log_type
        if template_id is None:
            raise LogProfileQueryError("A query template id is required")
        profile = self.resolve(log_type)
        return profile.render_template(template_id, params)


def _profile_from_mapping(raw_profile: Any) -> LogProfile:
    if not isinstance(raw_profile, Mapping):
        raise _configuration_error("each profile must be a mapping")
    allowed_keys = {
        "log_type",
        "parser",
        "parser_expression",
        "field_mapping",
        "severity_mapping",
        "query_templates",
        "multiline",
    }
    unknown_keys = set(raw_profile) - allowed_keys
    if unknown_keys:
        raise _configuration_error(f"profile has unrecognized fields: {sorted(unknown_keys)}")
    required_keys = {"log_type", "parser", "field_mapping", "query_templates"}
    missing_keys = required_keys - set(raw_profile)
    if missing_keys:
        raise _configuration_error(f"profile is missing required fields: {sorted(missing_keys)}")

    log_type = raw_profile["log_type"]
    if not isinstance(log_type, str):
        raise _configuration_error("profile log_type must be a string")
    templates = _normalise_templates(raw_profile["query_templates"], log_type)
    return LogProfile(
        log_type=log_type,
        parser=raw_profile["parser"],
        field_mapping=raw_profile["field_mapping"],
        query_templates=templates,
        parser_expression=raw_profile.get("parser_expression"),
        severity_mapping=raw_profile.get("severity_mapping", {}),
        multiline=raw_profile.get("multiline"),
    )


def load_log_profiles(path: str | Path) -> LogProfileRegistry:
    """Load and fully validate a YAML profile registry."""
    profile_path = Path(path)
    try:
        with profile_path.open("r", encoding="utf-8") as stream:
            document = yaml.load(stream, Loader=_UniqueKeyLoader)
    except OSError as exc:
        raise _configuration_error(str(exc), profile_path) from exc
    except yaml.YAMLError as exc:
        raise _configuration_error(str(exc), profile_path) from exc

    if not isinstance(document, Mapping):
        raise _configuration_error("root document must be a mapping", profile_path)
    allowed_root_keys = {"profiles", "service_defaults", "default_log_type"}
    unknown_root_keys = set(document) - allowed_root_keys
    if unknown_root_keys:
        raise _configuration_error(f"root has unrecognized fields: {sorted(unknown_root_keys)}", profile_path)
    if "profiles" not in document:
        raise _configuration_error("root is missing required field 'profiles'", profile_path)

    raw_profiles = document["profiles"]
    profile_entries: list[Any]
    if isinstance(raw_profiles, Mapping):
        profile_entries = []
        for key, value in raw_profiles.items():
            if not isinstance(value, Mapping):
                raise _configuration_error(f"profile {key!r} must be a mapping", profile_path)
            profile_data = dict(value)
            if "log_type" in profile_data and profile_data["log_type"] != key:
                raise _configuration_error(
                    f"profile key {key!r} does not match log_type {profile_data['log_type']!r}", profile_path
                )
            profile_data["log_type"] = key
            profile_entries.append(profile_data)
    elif isinstance(raw_profiles, list):
        profile_entries = raw_profiles
    else:
        raise _configuration_error("profiles must be a list or mapping", profile_path)

    profiles: Dict[str, LogProfile] = {}
    for raw_profile in profile_entries:
        profile = _profile_from_mapping(raw_profile)
        if profile.log_type in profiles:
            raise _configuration_error(f"duplicate profile log_type {profile.log_type!r}", profile_path)
        profiles[profile.log_type] = profile

    service_defaults = document.get("service_defaults", {})
    if not isinstance(service_defaults, Mapping):
        raise _configuration_error("service_defaults must be a mapping", profile_path)
    default_log_type = document.get("default_log_type", "raw_text")
    if not isinstance(default_log_type, str):
        raise _configuration_error("default_log_type must be a string", profile_path)
    try:
        return LogProfileRegistry(
            profiles=profiles,
            service_defaults=service_defaults,
            default_log_type=default_log_type,
        )
    except LogProfileConfigurationError as exc:
        raise _configuration_error(str(exc), profile_path) from exc


def default_log_profiles_path() -> Path:
    module_path = Path(__file__).resolve()
    repo_candidate = module_path.parents[4] / "config" / "log_profiles.yaml"
    if repo_candidate.exists():
        return repo_candidate
    cwd_candidate = Path.cwd() / "config" / "log_profiles.yaml"
    if cwd_candidate.exists():
        return cwd_candidate
    return repo_candidate


def configured_log_profiles_path() -> Path:
    """LOG_PROFILES_PATH when set, else the repository default."""
    from k8s_incident_agent.platform_kernel.config import settings

    configured = getattr(settings, "LOG_PROFILES_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return default_log_profiles_path()


def profile_from_mapping(raw_profile: Any) -> LogProfile:
    """Validate one profile mapping (a YAML entry or the profile fields of a stored document)."""
    return _profile_from_mapping(raw_profile)


def redact_raw_text(raw_line: str) -> str:
    return _redact_raw_text(raw_line)


def parse_logfmt(raw_line: str) -> Dict[str, Any]:
    return _parse_logfmt(raw_line)


def sanitize_label_value(value: Any, name: str) -> str:
    return _sanitize_label_value(value, name)
