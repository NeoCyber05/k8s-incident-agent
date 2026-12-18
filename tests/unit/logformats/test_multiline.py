from k8s_incident_agent.logformats.multiline import infer_first_line_pattern, merge_records

SPRING = """2026-10-11 10:00:01.123 ERROR 1 --- [main] c.e.PaymentService : Payment failed
java.lang.IllegalStateException: boom
\tat com.example.PaymentService.pay(PaymentService.java:42)
\tat com.example.Api.handle(Api.java:10)
Caused by: java.io.IOException: timeout
\t... 2 more
2026-10-11 10:00:02.000  INFO 1 --- [main] c.e.PaymentService : Retry ok""".splitlines()

PYTHON = """2026-10-11 10:00:01,123 ERROR app: request failed
Traceback (most recent call last):
  File "app.py", line 3, in <module>
ValueError: boom
2026-10-11 10:00:02,000 INFO app: ok""".splitlines()

SYSLOG = """Oct 11 22:14:15 host app[1]: crash
    at frame one
Oct 11 22:14:16 host app[1]: recovered""".splitlines()

NGINX = [
    '1.2.3.4 - - [11/Oct/2026:10:00:01 +0700] "GET / HTTP/1.1" 200 5 "-" "curl"',
    '1.2.3.5 - - [11/Oct/2026:10:00:02 +0700] "GET /x HTTP/1.1" 404 5 "-" "curl"',
]


def test_spring_stacktrace_is_grouped_by_timestamp():
    pattern = infer_first_line_pattern(SPRING)
    assert pattern is not None
    records = merge_records(SPRING, pattern)
    assert len(records) == 2
    assert records[0].count("\n") == 5
    assert records[1].endswith("Retry ok")


def test_python_traceback_keeps_exception_line_in_record():
    records = merge_records(PYTHON, infer_first_line_pattern(PYTHON))
    assert len(records) == 2
    assert records[0].endswith("ValueError: boom")


def test_syslog_timestamp_starts_records():
    records = merge_records(SYSLOG, infer_first_line_pattern(SYSLOG))
    assert len(records) == 2


def test_single_line_logs_have_no_multiline_pattern():
    assert infer_first_line_pattern(NGINX) is None
    assert merge_records(NGINX, None) == NGINX


def test_merge_respects_max_lines_and_skips_blank_lines():
    lines = ["2026-10-11 10:00:00 INFO start"] + ["\tat frame"] * 5 + ["", "2026-10-11 10:00:01 INFO next"]
    records = merge_records(lines, r"^\d\d\d\d-\d\d-\d\d", max_lines=3)
    assert [record.count("\n") + 1 for record in records] == [3, 3, 1]


def test_continuation_before_any_first_line_starts_its_own_record():
    records = merge_records(["\tat orphan", "2026-10-11 10:00:00 INFO a"], r"^\d\d\d\d-")
    assert records == ["\tat orphan", "2026-10-11 10:00:00 INFO a"]
