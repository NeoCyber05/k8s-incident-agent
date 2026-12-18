"""Deterministic alert-to-incident correlation policy and keys."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping


def _escape_correlation_part(val: str) -> str:
    """Percent-encode colons in correlation key segments to preserve ':' delimiters."""
    return val.replace("%", "%25").replace(":", "%3A")


@dataclass(frozen=True)
class CorrelationInput:
    """Normalized alert input attributes required for deterministic incident correlation."""

    fingerprint: str
    target_id: str | None = None
    labels: Mapping[str, Any] = field(default_factory=dict)
    alertmanager_group_key: str | None = None
    # Physical scope (e.g. ITS site) resolved from field topology by the caller.
    topology_scope: str | None = None

    def __post_init__(self) -> None:
        if not self.fingerprint or not self.fingerprint.strip():
            raise ValueError("fingerprint cannot be empty or blank")

    def without_label(self, key: str) -> CorrelationInput:
        new_labels = {k: v for k, v in self.labels.items() if k != key}
        return replace(self, labels=new_labels)

    def without_labels(self, *keys: str) -> CorrelationInput:
        key_set = set(keys)
        new_labels = {k: v for k, v in self.labels.items() if k not in key_set}
        return replace(self, labels=new_labels)


class IncidentCorrelationPolicy:
    """Deterministic correlation rules adhering to priority:

    1. explicit upstream incident_id label -> external:{target}:{incident_id}
    2. AIOpsLab benchmark_run_id -> lab:{target}:{benchmark_run_id}
    3. Field topology scope (ITS module) -> topology:{target}:{scope}
    4. Alertmanager groupKey (if operator-enabled) -> alertmanager:{target}:{groupKey}
    5. Alert fingerprint -> fingerprint:{target}:{fingerprint}
    """

    def __init__(self, use_alertmanager_group_key: bool = False) -> None:
        self.use_alertmanager_group_key = use_alertmanager_group_key

    def key_for(self, input_data: CorrelationInput) -> str:
        fp = input_data.fingerprint.strip()
        if not fp:
            raise ValueError("fingerprint cannot be empty or blank")

        raw_target = (input_data.target_id or "").strip()
        target_segment = _escape_correlation_part(raw_target) if raw_target else "none"

        labels = input_data.labels or {}

        # 1. Upstream incident_id
        incident_id = labels.get("incident_id")
        if incident_id is not None and str(incident_id).strip():
            val = _escape_correlation_part(str(incident_id).strip())
            return f"external:{target_segment}:{val}"

        # 2. AIOpsLab benchmark_run_id
        benchmark_run_id = labels.get("benchmark_run_id")
        if benchmark_run_id is not None and str(benchmark_run_id).strip():
            val = _escape_correlation_part(str(benchmark_run_id).strip())
            return f"lab:{target_segment}:{val}"

        # 3. Field topology scope: alerts behind the same physical site share
        #    one incident so upstream causes and downstream symptoms converge.
        if input_data.topology_scope is not None and str(input_data.topology_scope).strip():
            val = _escape_correlation_part(str(input_data.topology_scope).strip())
            return f"topology:{target_segment}:{val}"

        # 4. Alertmanager groupKey (only if enabled)
        if self.use_alertmanager_group_key and input_data.alertmanager_group_key is not None:
            group_key = str(input_data.alertmanager_group_key).strip()
            if group_key:
                val = _escape_correlation_part(group_key)
                return f"alertmanager:{target_segment}:{val}"

        # 5. Fallback to alert fingerprint
        val = _escape_correlation_part(fp)
        return f"fingerprint:{target_segment}:{val}"
