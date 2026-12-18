from pathlib import Path

import pytest

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.log_profiles import (
    LogProfileConfigurationError,
    LogProfileRegistry,
    MultilineSpec,
    configured_log_profiles_path,
    default_log_profiles_path,
    load_log_profiles,
    profile_from_mapping,
)

REGEXP = r"^(?P<timestamp>\S+ \S+) (?P<level>[A-Z]+) (?P<message>(?s:.*))$"
REGEXP_TEMPLATE = (
    '{service="{service}", log_type="{log_type}"} | regexp '
    "`^(?P<timestamp>\\S+ \\S+) (?P<level>[A-Z]+) (?P<message>(?s:.*))$`"
)
RAW_TEMPLATES = {"error_logs": '{service="{service}", log_type="{log_type}"} | line_format `{{ __line__ }}`'}


def regexp_profile(log_type="spring_app", multiline=None):
    mapping = {
        "log_type": log_type,
        "parser": "regexp",
        "parser_expression": REGEXP,
        "field_mapping": {"timestamp": "timestamp", "severity": "level", "message": "message"},
        "query_templates": {"error_logs": REGEXP_TEMPLATE},
    }
    if multiline is not None:
        mapping["multiline"] = multiline
    return profile_from_mapping(mapping)


def raw_profile():
    return profile_from_mapping(
        {"log_type": "raw_text", "parser": "raw", "field_mapping": {}, "query_templates": RAW_TEMPLATES}
    )


def test_multiline_mapping_is_validated_and_kept():
    profile = regexp_profile(multiline={"first_line_pattern": r"^\d\d\d\d-", "max_lines": 50})
    assert isinstance(profile.multiline, MultilineSpec)
    assert profile.multiline.as_dict() == {"first_line_pattern": r"^\d\d\d\d-", "max_lines": 50}


@pytest.mark.parametrize("max_lines", [0, 501, True, "10"])
def test_multiline_rejects_out_of_range_max_lines(max_lines):
    with pytest.raises(LogProfileConfigurationError, match="max_lines"):
        regexp_profile(multiline={"first_line_pattern": r"^\d", "max_lines": max_lines})


def test_multiline_rejects_re2_incompatible_pattern():
    with pytest.raises(LogProfileConfigurationError, match="RE2-incompatible"):
        regexp_profile(multiline={"first_line_pattern": r"^(?=2026)"})


def test_multiline_rejects_unknown_fields():
    with pytest.raises(LogProfileConfigurationError, match="unrecognized"):
        regexp_profile(multiline={"first_line_pattern": r"^\d", "flush": 1})


def test_extract_returns_groups_or_none_and_parse_keeps_multiline_message():
    profile = regexp_profile()
    record = "2026-10-11 10:00:01.123 ERROR boom\n\tat com.example.Pay.run(Pay.java:42)"
    assert profile.extract(record)["level"] == "ERROR"
    assert profile.extract("not a log line") is None
    parsed = profile.parse(record)
    assert parsed["severity"] == "ERROR"
    assert parsed["message"].endswith("Pay.java:42)")
    assert profile.parse("not a log line")["severity"] == "INFO"


def test_extract_for_json_logfmt_and_raw():
    builtin = load_log_profiles(default_log_profiles_path())
    assert builtin.get("application_json").extract('{"level":"error"}') == {"level": "error"}
    assert builtin.get("application_json").extract("plain text") is None
    assert builtin.get("go_logfmt").extract("level=warn msg=slow") == {"level": "warn", "msg": "slow"}
    assert builtin.get("go_logfmt").extract("plain") is None
    assert builtin.get("raw_text").extract("anything") == {}


def test_merged_adds_custom_profile_and_binding_without_touching_builtin():
    builtin = load_log_profiles(default_log_profiles_path())
    merged = LogProfileRegistry.merged(builtin, [regexp_profile()], {"payment-service": "spring_app"})
    assert merged.get("spring_app") is not None
    assert merged.default_for_service("payment-service") == "spring_app"
    assert builtin.get("spring_app") is None
    assert merged.get("application_json") is builtin.get("application_json")


def test_merged_rejects_collision_with_builtin():
    builtin = load_log_profiles(default_log_profiles_path())
    with pytest.raises(LogProfileConfigurationError, match="built-in"):
        LogProfileRegistry.merged(builtin, [regexp_profile("application_json")], {})


def test_merged_keeps_yaml_service_defaults_ahead_of_custom_bindings():
    builtin = LogProfileRegistry(profiles={"raw_text": raw_profile()}, service_defaults={"svc": "raw_text"})
    merged = LogProfileRegistry.merged(builtin, [regexp_profile()], {"svc": "spring_app", "other": "spring_app"})
    assert merged.default_for_service("svc") == "raw_text"
    assert merged.default_for_service("other") == "spring_app"


def test_configured_path_follows_setting(tmp_path: Path, monkeypatch):
    target = tmp_path / "profiles.yaml"
    monkeypatch.setattr(settings, "LOG_PROFILES_PATH", str(target))
    assert configured_log_profiles_path() == target
    monkeypatch.setattr(settings, "LOG_PROFILES_PATH", None)
    assert configured_log_profiles_path() == default_log_profiles_path()
