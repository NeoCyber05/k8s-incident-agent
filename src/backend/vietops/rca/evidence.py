from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any, Dict, List, Optional
import httpx

from vietops.alerts.domain import AlertRecord
from vietops.platform_kernel.config import settings
from vietops.platform_kernel.observability import get_logger
from vietops.rca.log_profiles import (
    LogProfileRegistry,
    default_log_profiles_path,
    load_log_profiles,
)

logger = get_logger("vietops.rca.evidence")

# Patterns to redact
SENSITIVE_PATTERNS = [
    re.compile(r"(?i)\bbearer\s+[^\s,\"'}]+"),
    re.compile(
        r"(?i)(?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
        r"private[_-]?key|authorization|apikey|api[_-]?key)\s*[:=]\s*"
        r"(?:\"[^\"]*\"|'[^']*'|[^,;}]+)"
    ),
]
JSON_QUOTED_SECRET_PATTERN = re.compile(
    r"(?i)([\"'](?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|authorization|apikey|api[_-]?key)[\"']\s*:\s*[\"'])(?:\\.|[^\"\\])*?([\"'])"
)

MAX_LOG_EXCERPT_BYTES = 2048  # 2 KiB
MAX_TOTAL_LOG_BYTES = 20480  # 20 KiB


def load_configured_log_profiles() -> LogProfileRegistry:
    configured_path = getattr(settings, "LOG_PROFILES_PATH", None)
    path = configured_path if isinstance(configured_path, str) and configured_path.strip() else default_log_profiles_path()
    return load_log_profiles(path)


def sanitize_identifier(value: str) -> str:
    """Strictly sanitize identifier for PromQL/LogQL interpolation."""
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "_", value.strip())
    return re.sub(r"_+", "_", cleaned).strip("_")


def redact_sensitive_text(text: str) -> str:
    """Redact sensitive tokens, passwords and secrets."""
    redacted = JSON_QUOTED_SECRET_PATTERN.sub(r"\1[REDACTED]\2", text)
    for pattern in SENSITIVE_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def _bounded_utf8(text: str, limit: int, suffix: str = "... [TRUNCATED]") -> str:
    """Keep a text value within a byte limit, including its truncation marker."""
    if len(text.encode("utf-8")) <= limit:
        return text
    suffix_bytes = suffix.encode("utf-8")
    if len(suffix_bytes) >= limit:
        return suffix_bytes[:limit].decode("utf-8", errors="ignore")
    prefix = text.encode("utf-8")[: limit - len(suffix_bytes)].decode("utf-8", errors="ignore")
    return prefix + suffix


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=str).encode("utf-8"))


def _fit_json_string(value: Any, encoded_limit: int) -> str:
    """Fit a string by characters based on its encoded JSON size."""
    text = str(value or "")
    if _json_bytes(text) <= encoded_limit:
        return text
    suffix = "... [TRUNCATED]"
    if _json_bytes(suffix) > encoded_limit:
        return ""
    low, high = 0, len(text)
    best = suffix
    while low <= high:
        midpoint = (low + high) // 2
        candidate = text[:midpoint] + suffix
        if _json_bytes(candidate) <= encoded_limit:
            best = candidate
            low = midpoint + 1
        else:
            high = midpoint - 1
    return best


_SENSITIVE_ATTRIBUTE_KEY_RE = re.compile(
    r"(?i)(password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|authorization|apikey|api[_-]?key)"
)


def _redact_semantic(value: Any, key: Optional[str] = None) -> Any:
    if key and _SENSITIVE_ATTRIBUTE_KEY_RE.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        return {str(child_key): _redact_semantic(child_value, str(child_key)) for child_key, child_value in value.items()}
    if isinstance(value, list):
        return [_redact_semantic(child_value) for child_value in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def _fit_semantic(canonical: Dict[str, Any]) -> Dict[str, Any]:
    """Bound the persisted semantic representation as well as its excerpt line."""
    safe = _redact_semantic(canonical)
    if _json_bytes(safe) <= MAX_LOG_EXCERPT_BYTES:
        return safe

    # Preserve every canonical key while shrinking values before JSON
    # serialization. This avoids producing invalid JSON by slicing bytes.
    for message_limit in (1024, 768, 512, 256, 128, 64, 32):
        bounded = {
            "timestamp": _fit_json_string(safe.get("timestamp"), 128),
            "severity": _fit_json_string(safe.get("severity") or "INFO", 48),
            "message": _fit_json_string(safe.get("message"), message_limit),
            "event_type": _fit_json_string(safe.get("event_type") or "unknown", 128),
            "service": _fit_json_string(safe.get("service"), 128),
            "environment": _fit_json_string(safe.get("environment"), 128),
            "attributes": {"truncated": True},
        }
        if _json_bytes(bounded) <= MAX_LOG_EXCERPT_BYTES:
            return bounded

    # The fixed canonical keys above are small enough for the configured
    # limit, but retain a final defensive fallback if that limit changes.
    return {
        "timestamp": "",
        "severity": "INFO",
        "message": "[TRUNCATED]",
        "event_type": "unknown",
        "service": "",
        "environment": "",
        "attributes": {"truncated": True},
    }


def _build_bounded_semantic_excerpt(
    parsed_logs: List[Dict[str, Any]],
) -> tuple[str, List[Dict[str, Any]]]:
    lines: List[str] = []
    bounded_logs: List[Dict[str, Any]] = []
    total_bytes = 0
    for canonical in parsed_logs:
        safe = _fit_semantic(canonical)
        line = json.dumps(safe, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)
        line_bytes = len(line.encode("utf-8"))
        separator_bytes = 1 if lines else 0
        if total_bytes + separator_bytes + line_bytes > MAX_TOTAL_LOG_BYTES:
            marker = "... [LOG EXCERPT LIMIT REACHED]"
            marker_bytes = len(marker.encode("utf-8"))
            if total_bytes + (1 if lines else 0) + marker_bytes <= MAX_TOTAL_LOG_BYTES:
                lines.append(marker)
            break
        lines.append(line)
        bounded_logs.append(safe)
        total_bytes += separator_bytes + line_bytes
    return "\n".join(lines), bounded_logs


def _bound_redacted_excerpt(text: Any) -> str:
    source = str(text or "")
    if not source:
        return ""
    lines: List[str] = []
    total_bytes = 0
    for source_line in source.splitlines():
        line = _bounded_utf8(redact_sensitive_text(source_line), MAX_LOG_EXCERPT_BYTES)
        line_bytes = len(line.encode("utf-8"))
        separator_bytes = 1 if lines else 0
        if total_bytes + separator_bytes + line_bytes > MAX_TOTAL_LOG_BYTES:
            marker = "... [LOG EXCERPT LIMIT REACHED]"
            if total_bytes + (1 if lines else 0) + len(marker.encode("utf-8")) <= MAX_TOTAL_LOG_BYTES:
                lines.append(marker)
            break
        lines.append(line)
        total_bytes += separator_bytes + line_bytes
    return "\n".join(lines)


def _sanitize_container(value: Any, depth: int = 0, key: Optional[str] = None) -> Any:
    """Redact and cap collector-controlled metadata before persistence/LLM use."""
    if depth > 4:
        return "[TRUNCATED]"
    if key and _SENSITIVE_ATTRIBUTE_KEY_RE.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        return _bounded_utf8(redact_sensitive_text(value), 4096)
    if isinstance(value, dict):
        return {
            _bounded_utf8(str(child_key), 128): _sanitize_container(
                child_value, depth + 1, str(child_key)
            )
            for child_key, child_value in list(value.items())[:100]
        }
    if isinstance(value, list):
        return [_sanitize_container(child_value, depth + 1) for child_value in value[:100]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def sanitize_evidence_item(item: "EvidenceItem") -> "EvidenceItem":
    """Apply evidence limits again at the service boundary.

    Collector implementations are replaceable, so the persistence boundary
    must not rely on the Loki client having enforced these limits.
    """
    original_excerpt = str(item.redacted_excerpt or "")
    if str(item.type).upper() == "LOG":
        parsed = [value for value in (item.parsed or []) if isinstance(value, dict)]
        if parsed:
            item.redacted_excerpt, item.parsed = _build_bounded_semantic_excerpt(parsed)
        else:
            item.redacted_excerpt = _bound_redacted_excerpt(item.redacted_excerpt)
            item.parsed = []
    else:
        item.redacted_excerpt = _bounded_utf8(
            redact_sensitive_text(str(item.redacted_excerpt or "")),
            MAX_TOTAL_LOG_BYTES,
        )
    safe_parameters = _sanitize_container(item.parameters or {})
    safe_metadata = _sanitize_container(item.metadata or {})
    item.parameters = safe_parameters if isinstance(safe_parameters, dict) else {}
    item.metadata = safe_metadata if isinstance(safe_metadata, dict) else {}
    if item.redacted_excerpt != original_excerpt:
        item.checksum = hashlib.sha256(item.redacted_excerpt.encode("utf-8")).hexdigest()
    return item


def _loki_timestamp(value: Any) -> Optional[datetime]:
    try:
        timestamp_ns = int(value)
        return datetime.fromtimestamp(timestamp_ns / 1e9, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@dataclass
class EvidenceItem:
    id: str
    type: str  # "METRIC" | "LOG"
    query_template_id: str
    parameters: Dict[str, Any]
    time_range: Dict[str, Any]
    checksum: str
    redacted_excerpt: str
    freshness: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    parsed: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def semantic(self) -> List[Dict[str, Any]]:
        """Compatibility-friendly name for the canonical parsed log values."""
        return self.parsed


@dataclass
class EvidenceBundle:
    alert_id: str
    window: Dict[str, Any]
    items: List[EvidenceItem] = field(default_factory=list)
    unavailable_sources: List[str] = field(default_factory=list)

    def serialized_text(self) -> str:
        lines = [f"--- EVIDENCE BUNDLE FOR ALERT {self.alert_id} ---"]
        if self.unavailable_sources:
            lines.append(f"UNAVAILABLE SOURCES: {', '.join(self.unavailable_sources)}")

        for item in self.items:
            profile_metadata = f" | Profile: {item.metadata}" if item.metadata else ""
            lines.append(
                f"[{item.id}] Type: {item.type} | Template: {item.query_template_id}{profile_metadata}\n"
                f"Time Range: {item.time_range.get('start')} -> {item.time_range.get('end')}\n"
                f"Content:\n{item.redacted_excerpt}\n"
            )
        return "\n".join(lines)


class PrometheusEvidenceClient:
    def __init__(self, base_url: Optional[str] = None):
        self.base_url = (base_url or settings.PROMETHEUS_URL).rstrip("/")

    async def query(self, template_id: str, params: Dict[str, str], start: datetime, end: datetime) -> List[EvidenceItem]:
        service = sanitize_identifier(params.get("service", "sample-service"))

        if template_id == "http_requests_5xx_rate":
            query_expr = f'sum(rate(http_requests_total{{service="{service}",status=~"5.."}}[1m]))'
        elif template_id == "http_request_p95_latency":
            query_expr = f'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{service="{service}"}}[1m])))'
        else:
            query_expr = f'sum(rate(http_requests_total{{service="{service}"}}[1m]))'

        url = f"{self.base_url}/api/v1/query_range"
        request_params = {
            "query": query_expr,
            "start": str(int(start.timestamp())),
            "end": str(int(end.timestamp())),
            "step": "15s",
        }

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=request_params)
            resp.raise_for_status()
            data = resp.json()

        results = data.get("data", {}).get("result", [])
        results_with_observations = [result for result in results if result.get("values")]
        if not results_with_observations:
            return []

        excerpt_lines = []
        for r in results_with_observations:
            metric_labels = r.get("metric", {})
            values = r.get("values", [])
            latest_val = values[-1][1]
            excerpt_lines.append(f"Metric: {metric_labels} | Latest Value: {latest_val} req/s or sec")

        excerpt = "\n".join(excerpt_lines) if excerpt_lines else "No metric data found in range"
        checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()

        return [
            EvidenceItem(
                id=f"ev-metric-{template_id}",
                type="METRIC",
                query_template_id=template_id,
                parameters={"service": service, "query": query_expr},
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum=checksum,
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
            )
        ]


class LokiEvidenceClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        registry: Optional[LogProfileRegistry] = None,
    ):
        self.base_url = (base_url or settings.LOKI_URL).rstrip("/")
        self.registry = registry or load_configured_log_profiles()

    async def query(
        self,
        template_id: str,
        params: Dict[str, str],
        start: datetime,
        end: datetime,
        log_type: Optional[str] = None,
    ) -> List[EvidenceItem]:
        requested_log_type = log_type or params.get("log_type") or "raw_text"
        label_params = {
            key: value
            for key, value in params.items()
            if key in {"service", "environment", "host", "source", "region"}
        }
        label_params.setdefault("service", "sample-service")
        label_params.setdefault("environment", getattr(settings, "ENVIRONMENT", "development"))
        profile = self.registry.resolve(requested_log_type)
        safe_label_params = self.registry.sanitize_label_parameters(
            requested_log_type,
            label_params,
        )

        # ``errors`` was accepted by the old direct client API.  Keep that
        # spelling as an adapter while all actual queries remain profile-owned.
        render_template_id = template_id
        if render_template_id == "errors" and render_template_id not in profile.query_templates:
            render_template_id = "error_logs"
        query_expr = self.registry.render_query(
            requested_log_type,
            render_template_id,
            safe_label_params,
        )

        url = f"{self.base_url}/loki/api/v1/query_range"
        request_params = {
            "query": query_expr,
            "start": str(int(start.timestamp() * 1e9)),
            "end": str(int(end.timestamp() * 1e9)),
            "limit": 20,
        }

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=request_params)
            resp.raise_for_status()
            data = resp.json()

        streams = data.get("data", {}).get("result", [])
        parsed_logs: List[Dict[str, Any]] = []

        for stream in streams:
            stream_labels = stream.get("stream", {}) or {}
            values = stream.get("values", [])
            for val in values:
                if not isinstance(val, (list, tuple)) or len(val) < 2:
                    continue
                raw_log = val[1]
                raw_log = raw_log if isinstance(raw_log, str) else str(raw_log)
                canonical = profile.parse(
                    raw_log,
                    timestamp=_loki_timestamp(val[0]),
                    labels={**label_params, **stream_labels},
                )
                parsed_logs.append(canonical)

        excerpt, parsed_logs = _build_bounded_semantic_excerpt(parsed_logs)
        if not excerpt:
            return []

        checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
        resolution_metadata = dict(profile.metadata)
        parameters: Dict[str, Any] = {
            **safe_label_params,
            "requested_log_type": requested_log_type,
            "profile_log_type": profile.log_type,
            "fallback": bool(profile.metadata.get("fallback", False)),
            "query": query_expr,
        }

        return [
            EvidenceItem(
                id=f"ev-log-{template_id}",
                type="LOG",
                query_template_id=template_id,
                parameters=parameters,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum=checksum,
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed_logs,
                metadata=resolution_metadata,
            )
        ]


class EvidenceCollector:
    def __init__(
        self,
        prom_client: Optional[Any] = None,
        loki_client: Optional[Any] = None,
        registry: Optional[LogProfileRegistry] = None,
        service_defaults: Optional[Dict[str, str]] = None,
    ):
        self.prom_client = prom_client or PrometheusEvidenceClient()
        self.registry = registry or load_configured_log_profiles()
        self.service_defaults = dict(service_defaults or {})
        self.loki_client = loki_client or LokiEvidenceClient(registry=self.registry)
        if isinstance(self.loki_client, LokiEvidenceClient):
            self.loki_client.registry = self.registry

    def _select_log_type(self, alert: AlertRecord) -> str:
        requested = alert.labels.get("log_type")
        if requested:
            return requested
        requested = self.service_defaults.get(alert.service)
        if requested:
            return requested
        requested = self.registry.default_for_service(alert.service)
        return requested or "raw_text"

    def _annotate_log_items(self, items: List[EvidenceItem], requested_log_type: str) -> None:
        resolution = self.registry.resolve(requested_log_type)
        for item in items:
            if getattr(item, "type", None) != "LOG":
                continue
            item.parameters = {
                **getattr(item, "parameters", {}),
                "log_type": resolution.log_type,
                "requested_log_type": requested_log_type,
                "profile_log_type": resolution.log_type,
                "fallback": bool(resolution.metadata.get("fallback", False)),
            }
            item.metadata = {
                **getattr(item, "metadata", {}),
                **resolution.metadata,
            }

    async def collect(self, alert: AlertRecord) -> EvidenceBundle:
        now = datetime.now(timezone.utc)
        start_time = alert.starts_at - timedelta(minutes=10)
        end_time = (alert.ends_at or now) + timedelta(minutes=2)

        window = {
            "start": start_time.isoformat(),
            "end": end_time.isoformat(),
        }

        bundle = EvidenceBundle(alert_id=alert.id, window=window)
        params = {"service": alert.service, "environment": alert.environment}
        requested_log_type = self._select_log_type(alert)

        # Determine queries by alert name
        if alert.alert_name == "HighRequestLatency":
            prom_templates = ["http_request_p95_latency"]
            loki_templates = ["timeout_logs"]
        else:
            prom_templates = ["http_requests_5xx_rate"]
            loki_templates = ["error_logs"]

        # Collect Prometheus
        for t_id in prom_templates:
            try:
                items = await self.prom_client.query(t_id, params, start_time, end_time)
                bundle.items.extend(items)
            except Exception as ex:
                logger.warning(f"Prometheus query failed for {t_id}: {ex}")
                if "PROMETHEUS" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("PROMETHEUS")

        # Collect Loki
        for t_id in loki_templates:
            try:
                try:
                    items = await self.loki_client.query(
                        t_id,
                        params,
                        start_time,
                        end_time,
                        log_type=requested_log_type,
                    )
                except TypeError as ex:
                    # Existing test doubles and integrations use the original
                    # four-argument query contract.
                    if "log_type" not in str(ex):
                        raise
                    items = await self.loki_client.query(t_id, params, start_time, end_time)
                self._annotate_log_items(items, requested_log_type)
                bundle.items.extend(items)
            except Exception as ex:
                logger.warning(f"Loki query failed for {t_id}: {ex}")
                if "LOKI" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("LOKI")

        return bundle
