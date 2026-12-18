import pytest

from k8s_incident_agent.logformats.detect import DetectResult, detect, suggest_llm
from k8s_incident_agent.logformats.multiline import infer_first_line_pattern, merge_records
from k8s_incident_agent.logformats.safety import check_expression
from k8s_incident_agent.logformats.templates import default_query_templates
from k8s_incident_agent.rca.log_profiles import profile_from_mapping

NGINX = '192.168.1.1 - - [11/Oct/2026:10:00:01 +0700] "GET /api/health HTTP/1.1" 503 512 "-" "curl/8.0"'
CLF = '127.0.0.1 - frank [10/Oct/2000:13:55:36 -0700] "GET /apache_pb.gif HTTP/1.0" 200 2326'
SYSLOG_5424 = "<165>1 2026-10-11T10:00:01Z host app 123 ID47 - Service started"
SYSLOG_3164 = "<34>Oct 11 22:14:15 mymachine su[230]: 'su root' failed"
SYSLOG_FILE = "Oct 11 22:14:15 mymachine sshd[1]: Accepted publickey"
JSON_LINE = '{"timestamp":"2026-10-11T10:00:00Z","level":"error","msg":"db timeout","service":"x"}'
LOGFMT = 'ts=2026-10-11T10:00:00Z level=warn msg="slow query" duration=2s'
SPRING = [
    "2026-10-11 10:00:01.123 ERROR 1 --- [main] c.e.PaymentService : Payment failed",
    "\tat com.example.PaymentService.pay(PaymentService.java:42)",
    "2026-10-11 10:00:02.000  INFO 1 --- [main] c.e.PaymentService : Retry ok",
]


def as_profile(result: DetectResult):
    mapping = {
        "log_type": "draft",
        "parser": result.parser,
        "field_mapping": result.field_mapping,
        "severity_mapping": result.severity_mapping,
        "query_templates": default_query_templates(result.parser, result.parser_expression),
    }
    if result.parser_expression is not None:
        mapping["parser_expression"] = result.parser_expression
    return profile_from_mapping(mapping)


@pytest.mark.parametrize(
    "records,detector_id",
    [
        ([NGINX], "http_combined"),
        ([CLF], "http_common"),
        ([SYSLOG_5424], "syslog_rfc5424"),
        ([SYSLOG_3164, SYSLOG_FILE], "syslog_rfc3164"),
        ([JSON_LINE], "json"),
        ([LOGFMT], "logfmt"),
        (merge_records(SPRING, infer_first_line_pattern(SPRING)), "timestamp_level_message"),
    ],
)
def test_best_candidate_per_format(records, detector_id):
    results = detect(records)
    assert results[0].detector_id == detector_id
    assert results[0].match_ratio == 1.0
    assert results[-1].detector_id == "raw"
    assert not suggest_llm(results)


@pytest.mark.parametrize(
    "record,severity",
    [(NGINX, "ERROR"), (SYSLOG_5424, "INFO"), (SYSLOG_3164, "ERROR"), (JSON_LINE, "ERROR"), (LOGFMT, "WARN")],
)
def test_detected_profile_maps_severity(record, severity):
    assert as_profile(detect([record])[0]).parse(record)["severity"] == severity


def test_spring_record_message_spans_lines():
    records = merge_records(SPRING, infer_first_line_pattern(SPRING))
    parsed = as_profile(detect(records)[0]).parse(records[0])
    assert parsed["severity"] == "ERROR"
    assert "PaymentService.java:42" in parsed["message"]


def test_json_is_not_reported_as_logfmt_and_nginx_not_as_timestamp_level():
    json_ids = {result.detector_id for result in detect([JSON_LINE])}
    assert "logfmt" not in json_ids
    nginx_ids = {result.detector_id for result in detect([NGINX])}
    assert "timestamp_level_message" not in nginx_ids


def test_partial_match_suggests_llm():
    results = detect([NGINX, NGINX, NGINX, "garbage line"])
    assert results[0].match_ratio == 0.75
    assert suggest_llm(results)


def test_unknown_format_only_returns_raw_and_suggests_llm():
    results = detect(["@@ weird ## format"])
    assert [result.detector_id for result in results] == ["raw"]
    assert suggest_llm(results)


def test_empty_records_detect_nothing():
    assert detect([]) == []


@pytest.mark.parametrize("record", [NGINX, CLF, SYSLOG_5424, SYSLOG_3164, JSON_LINE, LOGFMT, SPRING[0]])
def test_every_detected_profile_is_valid_and_safe(record):
    for result in detect([record]):
        if result.parser_expression:
            check_expression(result.parser_expression)
        as_profile(result)
