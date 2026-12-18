"""Input limits, ReDoS screening and rate limiting for the log-format wizard.

The static screen only rejects nested unbounded quantifiers. Other
pathological shapes, such as overlapping alternation under a repeat, are
caught by the preview's hard timeout (preview.py), and a profile that
exceeds it cannot be saved.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import re
import threading
import time
from typing import Any, Optional

try:  # Python 3.11+
    from re import _constants as _sre_constants
    from re import _parser as _sre_parser
except ImportError:  # pragma: no cover - Python 3.10
    import sre_constants as _sre_constants  # type: ignore[no-redef]
    import sre_parse as _sre_parser  # type: ignore[no-redef]

MAX_SAMPLE_BYTES = 64 * 1024
MAX_RECORDS = 50
MAX_RECORD_BYTES = 8 * 1024
MAX_EXPRESSION_CHARS = 2048
MAX_LLM_RECORDS = 10

_REPEAT_OPS = frozenset(
    getattr(_sre_constants, name)
    for name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
    if hasattr(_sre_constants, name)
)
_MAXREPEAT = _sre_constants.MAXREPEAT


class SampleTooLargeError(ValueError):
    """The submitted sample exceeds MAX_SAMPLE_BYTES."""


class UnsafeExpressionError(ValueError):
    """The expression is invalid or can backtrack catastrophically."""


def check_sample_size(text: str) -> None:
    size = len(text.encode("utf-8"))
    if size > MAX_SAMPLE_BYTES:
        raise SampleTooLargeError(f"sample is {size} bytes; the limit is {MAX_SAMPLE_BYTES} bytes")


def bound_records(records: Sequence[str]) -> tuple[list[str], bool]:
    """At most MAX_RECORDS records of at most MAX_RECORD_BYTES each; flag any truncation."""
    truncated = len(records) > MAX_RECORDS
    bounded: list[str] = []
    for record in records[:MAX_RECORDS]:
        encoded = record.encode("utf-8")
        if len(encoded) > MAX_RECORD_BYTES:
            record = encoded[:MAX_RECORD_BYTES].decode("utf-8", errors="ignore")
            truncated = True
        bounded.append(record)
    return bounded, truncated


def check_expression(expression: str) -> None:
    if len(expression) > MAX_EXPRESSION_CHARS:
        raise UnsafeExpressionError(f"expression must be at most {MAX_EXPRESSION_CHARS} characters")
    try:
        parsed = _sre_parser.parse(expression)
    except re.error as exc:
        raise UnsafeExpressionError(f"invalid regular expression: {exc}") from exc
    if _has_nested_unbounded(parsed, inside_unbounded=False):
        raise UnsafeExpressionError(
            "nested unbounded quantifiers such as (a+)+ can backtrack catastrophically; "
            "make the inner or outer repetition bounded or unambiguous"
        )


def _children(op: Any, av: Any) -> list[Any]:
    if op in _REPEAT_OPS:
        return [av[2]]
    if op == _sre_constants.SUBPATTERN:
        return [av[-1]]
    if op == _sre_constants.BRANCH:
        return list(av[1])
    if op in (_sre_constants.ASSERT, _sre_constants.ASSERT_NOT):
        return [av[1]]
    if op == getattr(_sre_constants, "ATOMIC_GROUP", None):
        return [av]
    return []


def _has_nested_unbounded(items: Any, inside_unbounded: bool) -> bool:
    for op, av in items:
        unbounded = op in _REPEAT_OPS and av[1] == _MAXREPEAT
        if unbounded and inside_unbounded:
            return True
        for child in _children(op, av):
            if _has_nested_unbounded(child, inside_unbounded or unbounded):
                return True
    return False


class RateLimiter:
    """Token bucket per client key. In-process, so each API replica limits independently."""

    _PRUNE_ABOVE = 10_000

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.capacity = float(per_minute)
        self.refill_per_second = per_minute / 60.0
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str) -> Optional[float]:
        """Take one token. None when allowed, else seconds until the next token."""
        now = self._clock()
        with self._lock:
            tokens, updated = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - updated) * self.refill_per_second)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                self._prune(now)
                return None
            self._buckets[key] = (tokens, now)
            return (1.0 - tokens) / self.refill_per_second

    def _prune(self, now: float) -> None:
        if len(self._buckets) <= self._PRUNE_ABOVE:
            return
        full_after = self.capacity / self.refill_per_second
        for key, (_, updated) in list(self._buckets.items()):
            if now - updated >= full_after:
                del self._buckets[key]
