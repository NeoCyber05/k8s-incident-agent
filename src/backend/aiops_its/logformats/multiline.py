"""Group physical log lines into records before detection and preview.

The shipper must merge with the same first-line pattern (see snippets.py);
otherwise Loki stores continuation lines as separate entries and the
runtime parser never sees the record the preview showed.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Optional

DEFAULT_MAX_LINES = 200

# Tried in order. No ``{n}`` quantifiers so the pattern is reusable verbatim
# in shipper configs and RE2.
FIRST_LINE_CANDIDATES: tuple[str, ...] = (
    r"^\d\d\d\d-\d\d-\d\d[T ]\d\d:\d\d:\d\d",
    r"^\[\d\d\d\d-\d\d-\d\d[T ]\d\d:\d\d:\d\d",
    r"^\d\d\d\d/\d\d/\d\d \d\d:\d\d:\d\d",
    r"^[A-Z][a-z][a-z] [ 0-9]\d \d\d:\d\d:\d\d",
    r"^\[(TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\]",
    r"^(TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\b",
)
CONTINUATION_RE = re.compile(
    r"^([ \t]+|at |Caused by:|Traceback \(most recent call last\):|File \"|\.\.\. \d+ more)"
)


def infer_first_line_pattern(lines: Sequence[str]) -> Optional[str]:
    """Pattern that marks the first line of each record, or None for single-line logs."""
    content = [line for line in lines if line.strip()]
    if not content or not any(CONTINUATION_RE.match(line) for line in content):
        return None
    for candidate in FIRST_LINE_CANDIDATES:
        compiled = re.compile(candidate)
        if not compiled.match(content[0]):
            continue
        if any(compiled.match(line) for line in content if CONTINUATION_RE.match(line)):
            continue
        return candidate
    return None


def merge_records(
    lines: Sequence[str],
    first_line_pattern: Optional[str],
    max_lines: int = DEFAULT_MAX_LINES,
) -> list[str]:
    """Join continuation lines onto the preceding first line; blank lines are dropped."""
    cleaned = [line.rstrip("\r") for line in lines if line.strip()]
    if first_line_pattern is None:
        return cleaned
    compiled = re.compile(first_line_pattern)
    records: list[list[str]] = []
    for line in cleaned:
        if compiled.match(line) or not records or len(records[-1]) >= max_lines:
            records.append([line])
        else:
            records[-1].append(line)
    return ["\n".join(record) for record in records]
