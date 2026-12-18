"""Preview a profile draft against sample records with the runtime parser.

Validation runs in-process (it only compiles). Matching runs in a spawned
worker pool so an expression that backtracks catastrophically is killed
after the timeout instead of blocking the API. Killing terminates the whole
pool; previews in flight at that moment also fail with a timeout.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import multiprocessing
from multiprocessing.pool import Pool
import threading
from typing import Any, Optional, Sequence

from k8s_incident_agent.logformats.detect import DetectResult
from k8s_incident_agent.logformats.safety import check_expression
from k8s_incident_agent.logformats.templates import default_query_templates
from k8s_incident_agent.rca.log_profiles import LogProfile, profile_from_mapping

PREVIEW_TIMEOUT_SECONDS = 2.0
PREVIEW_PROCESSES = 2
SEMANTIC_KEYS = ("timestamp", "severity", "message", "event_type")


class PreviewTimeoutError(ValueError):
    """Matching the samples exceeded the time budget."""


@dataclass(frozen=True)
class ProfileDraft:
    log_type: str
    parser: str
    parser_expression: Optional[str] = None
    field_mapping: dict[str, str] = field(default_factory=dict)
    severity_mapping: dict[str, str] = field(default_factory=dict)
    multiline: Optional[dict[str, Any]] = None
    query_templates: Optional[dict[str, str]] = None

    @classmethod
    def from_detect_result(
        cls, result: DetectResult, log_type: str, multiline: Optional[dict[str, Any]] = None
    ) -> "ProfileDraft":
        return cls(
            log_type=log_type,
            parser=result.parser,
            parser_expression=result.parser_expression,
            field_mapping=dict(result.field_mapping),
            severity_mapping=dict(result.severity_mapping),
            multiline=multiline,
        )

    def to_mapping(self) -> dict[str, Any]:
        """Profile mapping with generated templates; screens expressions first."""
        first_line = (self.multiline or {}).get("first_line_pattern")
        for expression in (self.parser_expression, first_line):
            if expression:
                check_expression(expression)
        templates = (
            dict(self.query_templates)
            if self.query_templates
            else default_query_templates(self.parser, self.parser_expression)
        )
        mapping: dict[str, Any] = {
            "log_type": self.log_type,
            "parser": self.parser,
            "field_mapping": dict(self.field_mapping),
            "severity_mapping": dict(self.severity_mapping),
            "query_templates": templates,
        }
        if self.parser_expression is not None:
            mapping["parser_expression"] = self.parser_expression
        if self.multiline:
            mapping["multiline"] = dict(self.multiline)
        return mapping


def build_profile(draft: ProfileDraft) -> LogProfile:
    """Validate a draft exactly as the registry would; raises ValueError subclasses."""
    return profile_from_mapping(draft.to_mapping())


@dataclass(frozen=True)
class PreviewRow:
    index: int
    matched: bool
    fields: dict[str, Any]
    semantic: dict[str, Any]


@dataclass(frozen=True)
class PreviewResult:
    match_ratio: float
    rows: list[PreviewRow]
    failed_indexes: list[int]
    query_templates: dict[str, str]


def _noop() -> None:
    return None


def _match_records(mapping: dict[str, Any], records: list[str]) -> list[tuple[bool, dict, dict]]:
    """Worker entry point; rebuilds the profile so only plain data crosses the process boundary."""
    profile = profile_from_mapping(mapping)
    rows = []
    for record in records:
        fields = profile.extract(record)
        semantic = profile.parse(record)
        rows.append((fields is not None, fields or {}, {key: semantic[key] for key in SEMANTIC_KEYS}))
    return rows


_pool: Optional[Pool] = None
_pool_lock = threading.Lock()


def _get_pool() -> Pool:
    """Create the pool on first use and wait for a worker, so start-up never eats the timeout."""
    global _pool
    with _pool_lock:
        if _pool is None:
            pool = multiprocessing.get_context("spawn").Pool(processes=PREVIEW_PROCESSES)
            pool.apply(_noop)
            _pool = pool
        return _pool


def _discard_pool(pool: Pool) -> None:
    global _pool
    with _pool_lock:
        if _pool is pool:
            _pool = None
    pool.terminate()


def shutdown_preview_pool() -> None:
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.terminate()


async def run_preview(
    draft: ProfileDraft,
    records: Sequence[str],
    timeout: float = PREVIEW_TIMEOUT_SECONDS,
) -> PreviewResult:
    mapping = draft.to_mapping()
    profile_from_mapping(mapping)
    pool = await asyncio.to_thread(_get_pool)
    pending = pool.apply_async(_match_records, (mapping, list(records)))
    try:
        raw_rows = await asyncio.to_thread(pending.get, timeout)
    except multiprocessing.TimeoutError as exc:
        await asyncio.to_thread(_discard_pool, pool)
        raise PreviewTimeoutError(
            f"parser_expression took longer than {timeout:g}s on the samples; "
            "simplify it (avoid ambiguous repetition such as (a|aa)*)"
        ) from exc
    rows = [
        PreviewRow(index, matched, fields, semantic)
        for index, (matched, fields, semantic) in enumerate(raw_rows)
    ]
    failed = [row.index for row in rows if not row.matched]
    ratio = (len(rows) - len(failed)) / len(rows) if rows else 0.0
    return PreviewResult(ratio, rows, failed, mapping["query_templates"])
