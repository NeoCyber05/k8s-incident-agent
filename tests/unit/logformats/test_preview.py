import pytest

from k8s_incident_agent.logformats.detect import detect
from k8s_incident_agent.logformats.preview import (
    PreviewTimeoutError,
    ProfileDraft,
    build_profile,
    run_preview,
    shutdown_preview_pool,
)
from k8s_incident_agent.logformats.safety import UnsafeExpressionError
from k8s_incident_agent.rca.log_profiles import LogProfileConfigurationError

SPRING_RECORD = "2026-10-11 10:00:01.123 ERROR 1 --- [main] Pay : failed\n\tat com.example.Pay.run(Pay.java:42)"


@pytest.fixture(autouse=True, scope="module")
def _pool():
    yield
    shutdown_preview_pool()


def spring_draft() -> ProfileDraft:
    return ProfileDraft.from_detect_result(
        detect([SPRING_RECORD])[0],
        "spring_app",
        multiline={"first_line_pattern": r"^\d\d\d\d-\d\d-\d\d", "max_lines": 200},
    )


async def test_preview_reports_rows_semantics_and_templates():
    result = await run_preview(spring_draft(), [SPRING_RECORD, "garbage"])
    assert result.match_ratio == 0.5
    assert result.failed_indexes == [1]
    first = result.rows[0]
    assert first.matched and first.fields["level"] == "ERROR"
    assert first.semantic["severity"] == "ERROR"
    assert "Pay.java:42" in first.semantic["message"]
    assert set(result.query_templates) == {"error_logs", "timeout_logs"}


def test_build_profile_rejects_nested_quantifiers():
    draft = ProfileDraft(log_type="bad", parser="regexp", parser_expression=r"^(?P<message>(a+)+)$",
                         field_mapping={"message": "message"})
    with pytest.raises(UnsafeExpressionError):
        build_profile(draft)


def test_build_profile_rejects_mapping_to_missing_group():
    draft = ProfileDraft(log_type="bad", parser="regexp", parser_expression=r"^(?P<message>.*)$",
                         field_mapping={"severity": "level"})
    with pytest.raises(LogProfileConfigurationError, match="named parser group"):
        build_profile(draft)


async def test_catastrophic_backtracking_is_killed_and_pool_recovers():
    draft = ProfileDraft(log_type="slow", parser="regexp", parser_expression=r"^(?P<message>(a|aa)*)$",
                         field_mapping={"message": "message"})
    with pytest.raises(PreviewTimeoutError):
        await run_preview(draft, ["a" * 64 + "b"], timeout=1.0)
    result = await run_preview(spring_draft(), [SPRING_RECORD])
    assert result.match_ratio == 1.0
