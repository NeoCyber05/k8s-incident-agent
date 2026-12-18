import re

import pytest

from k8s_incident_agent.logformats.templates import (
    TemplateEmbeddingError,
    default_query_templates,
    loki_safe_expression,
)
from k8s_incident_agent.rca.log_profiles import profile_from_mapping

EQUIVALENCE_CASES = [
    (r"^(?P<ts>\d{4}-\d{2}-\d{2}) (?P<msg>.*)$", ["2026-10-11 hello", "26-10-11 x"]),
    (r"^(?P<code>[0-9]{3,})$", ["12345", "12"]),
    (r"^(?P<v>a{1,3})b$", ["aab", "aaaab", "b"]),
    (r"^(?P<v>a{,2})b$", ["aab", "b", "aaab"]),
    (r"^(?P<p>\{[a-z;]+\});(?P<rest>.*)$", ["{ab;c};tail", "ab;c"]),
    (r"^(?P<x>(ab){2})$", ["abab", "ab"]),
    (r"^(?P<m>(?s:.*))$", ["line one\n\tat two"]),
    (r"^(?P<lvl>(?i:info|warn))\x3b", ["WARN;", "info;"]),
]


@pytest.mark.parametrize("expression,samples", EQUIVALENCE_CASES)
def test_rewritten_expression_matches_identically(expression, samples):
    rewritten = loki_safe_expression(expression)
    assert not set("{};") & set(rewritten)
    for sample in samples:
        original = re.search(expression, sample)
        converted = re.search(rewritten, sample)
        assert (original is None) == (converted is None), sample
        if original:
            assert original.groupdict() == converted.groupdict()


@pytest.mark.parametrize(
    "expression,message",
    [
        ("a`b", "backtick"),
        (r"(?P<a>x){2}", "named group"),
        (r"a{40}", "above"),
        (r"a{2,3}?", "lazy"),
        (r"\u0041", "not supported"),
    ],
)
def test_unembeddable_expressions_are_rejected(expression, message):
    with pytest.raises(TemplateEmbeddingError, match=message):
        loki_safe_expression(expression)


@pytest.mark.parametrize(
    "parser,expression",
    [
        ("json", None),
        ("logfmt", None),
        ("raw", None),
        ("regexp", r"^(?P<ts>\d{4}-\d\d) (?P<level>[A-Z]+);(?P<message>(?s:.*))$"),
    ],
)
def test_generated_templates_pass_registry_validation(parser, expression):
    templates = default_query_templates(parser, expression)
    assert set(templates) == {"error_logs", "timeout_logs"}
    mapping = {"log_type": "draft", "parser": parser, "field_mapping": {}, "query_templates": templates}
    if expression:
        mapping["parser_expression"] = expression
        mapping["field_mapping"] = {"timestamp": "ts", "severity": "level", "message": "message"}
    profile = profile_from_mapping(mapping)
    rendered = profile.render_template("error_logs", {"service": "svc", "environment": "dev"})
    assert 'log_type="draft"' in rendered


def test_pattern_expression_with_braces_is_rejected():
    with pytest.raises(TemplateEmbeddingError):
        default_query_templates("pattern", "<ts> {x} <msg>")


def test_regexp_requires_expression():
    with pytest.raises(TemplateEmbeddingError, match="required"):
        default_query_templates("regexp", None)
