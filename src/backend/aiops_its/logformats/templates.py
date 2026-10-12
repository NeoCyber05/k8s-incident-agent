"""Profile-owned LogQL templates generated from a parser draft.

The registry's template validator reads ``{...}`` as a placeholder and
rejects ``;``. A regular expression is therefore rewritten into an
equivalent form without braces or semicolons before it is embedded in a
``| regexp`` stage: bounded quantifiers are expanded and literal braces and
semicolons become ``\\x7b`` / ``\\x7d`` / ``\\x3b`` escapes. The profile
keeps the original expression for local parsing.
"""

from __future__ import annotations

import re
from typing import Optional

SELECTOR = '{service="{service}", environment="{environment}", log_type="{log_type}"}'
ERROR_FILTER = '|~ "(?i)error|exception"'
TIMEOUT_FILTER = '|~ "(?i)timeout|latency"'
RAW_PIPELINE = "| line_format `{{ __line__ }}`"
MAX_EXPANDED_REPEAT = 32

_QUANTIFIER_RE = re.compile(r"\{(\d*)(,?)(\d*)\}")
_LITERAL_ESCAPES = {"{": r"\x7b", "}": r"\x7d", ";": r"\x3b"}


class TemplateEmbeddingError(ValueError):
    """The expression cannot be embedded in a LogQL template."""


def default_query_templates(parser: str, parser_expression: Optional[str]) -> dict[str, str]:
    pipeline = _pipeline(parser, parser_expression)
    return {
        "error_logs": f"{SELECTOR} {pipeline} {ERROR_FILTER}",
        "timeout_logs": f"{SELECTOR} {pipeline} {TIMEOUT_FILTER}",
    }


def _pipeline(parser: str, expression: Optional[str]) -> str:
    if parser == "json":
        return "| json"
    if parser == "logfmt":
        return "| logfmt"
    if parser == "raw":
        return RAW_PIPELINE
    if parser in {"regexp", "pattern"}:
        if not expression:
            raise TemplateEmbeddingError(f"parser_expression is required for parser {parser!r}")
        if parser == "pattern":
            if any(char in expression for char in "{};`"):
                raise TemplateEmbeddingError(
                    "pattern expressions cannot contain braces, semicolons or backticks"
                )
            return f"| pattern `{expression}`"
        return f"| regexp `{loki_safe_expression(expression)}`"
    raise TemplateEmbeddingError(f"unknown parser {parser!r}")


def loki_safe_expression(expression: str) -> str:
    """Rewrite a valid regular expression so it embeds safely in a LogQL template."""
    if "`" in expression:
        raise TemplateEmbeddingError("parser_expression cannot contain a backtick")
    body, _ = _sequence(expression, 0, depth=0)
    return body


def _sequence(expr: str, index: int, depth: int) -> tuple[str, int]:
    pieces: list[str] = []
    while index < len(expr):
        char = expr[index]
        if char == ")":
            if depth == 0:
                raise TemplateEmbeddingError("unbalanced parenthesis")
            return "".join(pieces), index
        if char == "\\":
            piece, index = _escape(expr, index)
        elif char == "[":
            piece, index = _char_class(expr, index)
        elif char == "(":
            header_end = _group_header_end(expr, index)
            inner, close = _sequence(expr, header_end, depth + 1)
            if close >= len(expr):
                raise TemplateEmbeddingError("unbalanced parenthesis")
            piece, index = expr[index:header_end] + inner + ")", close + 1
        elif char == "{":
            match = _QUANTIFIER_RE.match(expr, index)
            if match and (match.group(1) or match.group(3)) and pieces and pieces[-1] != "|":
                pieces[-1] = _expand(pieces[-1], match)
                index = match.end()
                if index < len(expr) and expr[index] in "?+":
                    raise TemplateEmbeddingError(
                        "lazy or possessive bounded quantifiers are not supported in LogQL templates"
                    )
                continue
            piece, index = _LITERAL_ESCAPES["{"], index + 1
        elif char in "};":
            piece, index = _LITERAL_ESCAPES[char], index + 1
        elif char in "*+?" and pieces:
            pieces[-1] += char
            index += 1
            continue
        else:
            piece, index = char, index + 1
        pieces.append(piece)
    if depth:
        raise TemplateEmbeddingError("unbalanced parenthesis")
    return "".join(pieces), index


def _escape(expr: str, index: int) -> tuple[str, int]:
    if index + 1 >= len(expr):
        raise TemplateEmbeddingError("dangling backslash")
    letter = expr[index + 1]
    if letter in _LITERAL_ESCAPES:
        return _LITERAL_ESCAPES[letter], index + 2
    if letter in "uUN":
        raise TemplateEmbeddingError(f"\\{letter} escapes are not supported by Loki (RE2); use \\xHH")
    end = index + (4 if letter == "x" else 2)
    return expr[index:end], end


def _char_class(expr: str, index: int) -> tuple[str, int]:
    pieces = ["["]
    cursor = index + 1
    if cursor < len(expr) and expr[cursor] == "^":
        pieces.append("^")
        cursor += 1
    if cursor < len(expr) and expr[cursor] == "]":
        pieces.append("\\]")
        cursor += 1
    while cursor < len(expr):
        char = expr[cursor]
        if char == "]":
            pieces.append("]")
            return "".join(pieces), cursor + 1
        if char == "\\":
            piece, cursor = _escape(expr, cursor)
        elif char in _LITERAL_ESCAPES:
            piece, cursor = _LITERAL_ESCAPES[char], cursor + 1
        else:
            piece, cursor = char, cursor + 1
        pieces.append(piece)
    raise TemplateEmbeddingError("unterminated character class")


def _group_header_end(expr: str, index: int) -> int:
    if not expr.startswith("(?", index):
        return index + 1
    if expr.startswith("(?P<", index):
        close = expr.find(">", index)
        if close < 0:
            raise TemplateEmbeddingError("unterminated group name")
        return close + 1
    cursor = index + 2
    while cursor < len(expr) and (expr[cursor].isalpha() or expr[cursor] == "-"):
        cursor += 1
    if cursor < len(expr) and expr[cursor] == ":":
        return cursor + 1
    return cursor


def _expand(atom: str, match: re.Match[str]) -> str:
    if "(?P<" in atom:
        raise TemplateEmbeddingError("a named group cannot be repeated with a bounded quantifier")
    low_text, comma, high_text = match.groups()
    low = int(low_text or 0)
    high: Optional[int] = None if comma and not high_text else int(high_text or low_text)
    if low > MAX_EXPANDED_REPEAT or (high is not None and high > MAX_EXPANDED_REPEAT):
        raise TemplateEmbeddingError(
            f"bounded quantifiers above {MAX_EXPANDED_REPEAT} cannot be embedded in LogQL"
        )
    if high is not None and high < low:
        raise TemplateEmbeddingError("invalid quantifier range")
    repeated = atom * low
    if high is None:
        return repeated + atom + "*"
    return repeated + (atom + "?") * (high - low)
