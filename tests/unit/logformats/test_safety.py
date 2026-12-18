import pytest

from k8s_incident_agent.logformats.safety import (
    MAX_EXPRESSION_CHARS,
    MAX_RECORD_BYTES,
    MAX_RECORDS,
    MAX_SAMPLE_BYTES,
    RateLimiter,
    SampleTooLargeError,
    UnsafeExpressionError,
    bound_records,
    check_expression,
    check_sample_size,
)


def test_sample_size_limit_counts_utf8_bytes():
    check_sample_size("a" * MAX_SAMPLE_BYTES)
    with pytest.raises(SampleTooLargeError):
        check_sample_size("a" * (MAX_SAMPLE_BYTES + 1))
    with pytest.raises(SampleTooLargeError):
        check_sample_size("é" * (MAX_SAMPLE_BYTES // 2 + 1))


def test_bound_records_caps_count_and_record_size():
    records, truncated = bound_records(["x"] * (MAX_RECORDS + 10))
    assert len(records) == MAX_RECORDS and truncated
    records, truncated = bound_records(["é" * MAX_RECORD_BYTES])
    assert len(records[0].encode("utf-8")) <= MAX_RECORD_BYTES and truncated
    assert bound_records(["ok"]) == (["ok"], False)


@pytest.mark.parametrize("expression", [r"(a+)+$", r"(.*)*", r"^(?P<p>(\w+\.)+)$", r"((ab)*c)+"])
def test_nested_unbounded_quantifiers_are_rejected(expression):
    with pytest.raises(UnsafeExpressionError, match="nested"):
        check_expression(expression)


@pytest.mark.parametrize(
    "expression",
    [
        r"^(?P<message>(?s:.*))$",
        r"^(?P<x>(a|aa)*)$",
        r"^(?P<ts>\d+)( \[(?P<pid>\d+)\])? (?P<msg>.*)$",
        r"^(a{1,3})+$",
    ],
)
def test_safe_expressions_pass(expression):
    check_expression(expression)


def test_overlong_and_invalid_expressions_are_rejected():
    with pytest.raises(UnsafeExpressionError, match="at most"):
        check_expression("a" * (MAX_EXPRESSION_CHARS + 1))
    with pytest.raises(UnsafeExpressionError, match="invalid"):
        check_expression("(")


def test_rate_limiter_refills_over_time():
    now = [0.0]
    limiter = RateLimiter(per_minute=2, clock=lambda: now[0])
    assert limiter.acquire("ip") is None
    assert limiter.acquire("ip") is None
    retry_after = limiter.acquire("ip")
    assert retry_after == pytest.approx(30.0)
    assert limiter.acquire("other") is None
    now[0] = 30.0
    assert limiter.acquire("ip") is None
