"""LLM fallback that proposes a parser_expression for unrecognised logs.

Only runs on explicit operator request. At most MAX_LLM_RECORDS records are
sent, redacted again server-side. The answer is treated as untrusted input:
strict JSON, RE2 screen, nested-quantifier screen and a timed preview,
exactly like an operator-typed expression.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
import json
from typing import Any, Optional

import litellm

from k8s_incident_agent.llm.runtime import resolve_llm_for
from k8s_incident_agent.logformats.detect import DetectResult
from k8s_incident_agent.logformats.preview import ProfileDraft, run_preview
from k8s_incident_agent.logformats.safety import MAX_LLM_RECORDS
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.log_profiles import redact_raw_text

SYSTEM_PROMPT = """You write one regular expression that parses every log record given.
Rules:
- Python and RE2 compatible. Named groups use the (?P<name>...) syntax with lowercase snake_case names.
- Capture timestamp and level when present, and the rest of the record as message. When records span several lines use (?P<message>(?s:.*)).
- Do not use lookahead, lookbehind, backreferences, non-capturing groups "(?:", atomic or possessive groups, or nested quantifiers such as (a+)+.
- Anchor with ^ and $.
Reply with JSON only: {"parser_expression": "...", "field_mapping": {"timestamp": "<group>", "severity": "<group>", "message": "<group>"}}
field_mapping keys may only be timestamp, severity, message, event_type and must name groups of the expression."""

Completion = Callable[..., Awaitable[Any]]


class LlmInferenceError(RuntimeError):
    """The LLM provider could not be reached or failed."""


class LlmOutputError(ValueError):
    """The LLM answer is not a usable parser."""


async def llm_target() -> dict[str, Any]:
    """Which provider/model the wizard would send samples to (shown in the consent warning)."""
    connection = await resolve_llm_for()
    configured = connection.source != "environment" or settings.LLM_API_KEY not in ("", "fake-key")
    return {"configured": configured, "provider": connection.provider, "model": connection.model}


def _parse_answer(content: Any) -> tuple[str, dict[str, str]]:
    try:
        data = json.loads(content)
    except (TypeError, ValueError) as exc:
        raise LlmOutputError("AI answer is not valid JSON") from exc
    if not isinstance(data, dict):
        raise LlmOutputError("AI answer is not valid JSON object")
    expression = data.get("parser_expression")
    mapping = data.get("field_mapping")
    if not isinstance(expression, str) or not expression:
        raise LlmOutputError("AI answer has no parser_expression string")
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        raise LlmOutputError("AI answer field_mapping must map strings to strings")
    return expression, mapping


async def infer_with_llm(records: Sequence[str], completion: Optional[Completion] = None) -> DetectResult:
    sample = [redact_raw_text(record) for record in records[:MAX_LLM_RECORDS]]
    connection = await resolve_llm_for()
    call = completion or litellm.acompletion
    user_prompt = "Log records, separated by lines containing only ---:\n" + "\n---\n".join(sample)
    try:
        response = await call(
            **connection.completion_kwargs(),
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
            response_format={"type": "json_object"},
            timeout=connection.timeout_seconds,
        )
        content = response.choices[0].message.content
    except Exception as exc:  # provider SDKs raise many unrelated types
        raise LlmInferenceError(f"LLM provider failed: {type(exc).__name__}") from exc
    expression, mapping = _parse_answer(content)
    draft = ProfileDraft(log_type="llm_candidate", parser="regexp", parser_expression=expression, field_mapping=mapping)
    try:
        preview = await run_preview(draft, list(records))
    except ValueError as exc:
        raise LlmOutputError(f"AI regex rejected: {exc}") from exc
    return DetectResult("llm", "regexp", expression, dict(mapping), {}, preview.match_ratio)
