from datetime import datetime, timezone
import hashlib
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import EvidenceCollector, EvidenceItem, sanitize_evidence_item
from k8s_incident_agent.rca.miner import (
    DrainPatternMiner,
    LogPatternAnalyzer,
    PatternCatalog,
    PatternClassification,
    PatternNovelty,
    PatternRecord,
)


def test_drain_pattern_miner_masks_dynamic_variables():
    miner = DrainPatternMiner()

    # 1. IP address and port
    msg1 = "Connection failed to 192.168.1.105:5432 after 3 retries"
    template1 = miner.mine(msg1)
    assert template1 == "Connection failed to <*> after <*> retries"

    # 2. UUID
    msg2 = "User session 550e8400-e29b-41d4-a716-446655440000 expired"
    template2 = miner.mine(msg2)
    assert template2 == "User session <*> expired"

    # 3. Hex / memory addresses / hashes
    msg3 = "Segmentation fault at address 0x7fff5fbff8b0, commit 6fa459ea0721bca981"
    template3 = miner.mine(msg3)
    assert template3 == "Segmentation fault at address <*>, commit <*>"

    # 4. ISO Timestamps
    msg4 = "Task started at 2026-09-04T08:24:34Z successfully"
    template4 = miner.mine(msg4)
    assert template4 == "Task started at <*> successfully"

    # 5. URLs and paths
    msg5 = "Failed request to https://api.internal/v1/checkout/1234 from /var/log/app.log"
    template5 = miner.mine(msg5)
    assert template5 == "Failed request to <*> from <*>"

    # 6. Latencies and durations
    msg6 = "Query completed in 450ms with 42 rows"
    template6 = miner.mine(msg6)
    assert template6 == "Query completed in <*> with <*> rows"

    # 7. Consecutive wildcards collapse
    msg7 = "Error code 500 502 at 10.0.0.1 10.0.0.2"
    template7 = miner.mine(msg7)
    assert template7 == "Error code <*> at <*>"


def test_pattern_id_is_deterministic():
    miner = DrainPatternMiner()
    t1 = "Database connection pool exhausted"
    t2 = "Database connection pool exhausted"
    assert miner.pattern_id(t1) == miner.pattern_id(t2)
    assert miner.pattern_id(t1).startswith("pat-")


def test_pattern_catalog_identifies_novel_pattern():
    catalog = PatternCatalog()
    service = "order-service"
    template = "Unexpected EOF reading from socket <*>"
    pat_id = "pat-sock-eof"

    eval1 = catalog.evaluate(
        service=service,
        pattern_id=pat_id,
        template=template,
        count=5,
        window_minutes=10.0,
    )

    assert eval1.novelty == PatternNovelty.NOVEL
    assert eval1.classification == PatternClassification.NEW_PATTERN
    assert eval1.is_spike is False
    assert eval1.z_score == 0.0
    assert eval1.count == 5


def test_pattern_catalog_identifies_frequency_spike():
    now = datetime(2026, 9, 4, 10, 0, 0, tzinfo=timezone.utc)
    service = "payments-api"
    pat_id = "pat-gw-timeout"
    template = "Payment gateway timeout after <*>"

    # Pre-seed baseline: normal rate = 2.0 req/min, spread = 0.5
    existing_record = PatternRecord(
        pattern_id=pat_id,
        template=template,
        service=service,
        first_seen="2026-08-01T00:00:00Z",
        last_seen="2026-09-01T00:00:00Z",
        total_count=1000,
        baseline_rate=2.0,
        baseline_spread=0.5,
        known=True,
    )
    catalog = PatternCatalog(patterns={service: {pat_id: existing_record}})

    # Case A: Normal rate (15 occurrences in 10 minutes = 1.5/min -> within baseline)
    eval_normal = catalog.evaluate(
        service=service,
        pattern_id=pat_id,
        template=template,
        count=15,
        window_minutes=10.0,
        now=now,
    )
    assert eval_normal.novelty == PatternNovelty.KNOWN
    assert eval_normal.classification == PatternClassification.NORMAL
    assert eval_normal.is_spike is False

    # Case B: Spike (60 occurrences in 10 minutes = 6.0/min -> Z = (6.0 - 2.0) / 0.5 = 8.0 >= 3.0)
    eval_spike = catalog.evaluate(
        service=service,
        pattern_id=pat_id,
        template=template,
        count=60,
        window_minutes=10.0,
        now=now,
    )
    assert eval_spike.novelty == PatternNovelty.KNOWN
    assert eval_spike.classification == PatternClassification.SPIKE
    assert eval_spike.is_spike is True
    assert eval_spike.z_score >= 3.0


def test_pattern_catalog_frequency_floor_guard():
    service = "auth-service"
    pat_id = "pat-auth-fail"
    template = "Authentication failed for user <*>"

    existing_record = PatternRecord(
        pattern_id=pat_id,
        template=template,
        service=service,
        first_seen="2026-08-01T00:00:00Z",
        last_seen="2026-09-01T00:00:00Z",
        total_count=10,
        baseline_rate=0.01,
        baseline_spread=0.01,
        known=True,
    )
    catalog = PatternCatalog(
        patterns={service: {pat_id: existing_record}},
        frequency_floor=3,
    )

    # Count is 2 (< floor 3): must NOT trigger spike even if rate ratio is huge
    evaluation = catalog.evaluate(
        service=service,
        pattern_id=pat_id,
        template=template,
        count=2,
        window_minutes=1.0,
    )
    assert evaluation.is_spike is False
    assert evaluation.classification == PatternClassification.NORMAL


def test_pattern_catalog_outlier_resistant_learning():
    service = "search-service"
    pat_id = "pat-search-err"
    template = "Elasticsearch index unavailable: <*>"

    initial_baseline = 1.0
    record = PatternRecord(
        pattern_id=pat_id,
        template=template,
        service=service,
        first_seen="2026-08-01T00:00:00Z",
        last_seen="2026-09-01T00:00:00Z",
        total_count=50,
        baseline_rate=initial_baseline,
        baseline_spread=0.2,
        known=True,
    )
    catalog = PatternCatalog(patterns={service: {pat_id: record}})

    # Huge spike: 200 occurrences in 2 mins = 100/min
    catalog.evaluate(
        service=service,
        pattern_id=pat_id,
        template=template,
        count=200,
        window_minutes=2.0,
    )

    # Baseline rate should NOT have absorbed the massive spike
    updated_record = catalog.get_pattern(service, pat_id)
    assert updated_record.baseline_rate == initial_baseline


def test_log_pattern_analyzer_enriches_evidence_item():
    analyzer = LogPatternAnalyzer(catalog=PatternCatalog())

    raw_item = EvidenceItem(
        id="ev-log-test",
        type="LOG",
        query_template_id="error_logs",
        parameters={"service": "user-service"},
        time_range={"start": "2026-09-04T10:00:00Z", "end": "2026-09-04T10:12:00Z"},
        checksum="initial-chk",
        redacted_excerpt="",
        parsed=[
            {"timestamp": "2026-09-04T10:01:00Z", "severity": "ERROR", "message": "Failed to connect to db 10.0.1.5:5432 after 3 retries"},
            {"timestamp": "2026-09-04T10:02:00Z", "severity": "ERROR", "message": "Failed to connect to db 10.0.1.9:5432 after 3 retries"},
            {"timestamp": "2026-09-04T10:03:00Z", "severity": "INFO", "message": "Health check ping received from 127.0.0.1"},
        ],
    )

    evaluations = analyzer.analyze_evidence_item(raw_item, service="user-service", window_minutes=12.0)

    assert len(evaluations) == 2  # 2 distinct templates
    assert raw_item.metadata["pattern_analysis"]["total_patterns"] == 2
    assert raw_item.metadata["pattern_analysis"]["new_patterns_count"] == 2

    # Check that the analysis header is prepended to redacted_excerpt
    assert "=== PATTERN NOVELTY & SPIKE ANALYSIS ===" in raw_item.redacted_excerpt
    assert "[NEW_PATTERN]" in raw_item.redacted_excerpt
    assert raw_item.checksum != "initial-chk"

    # Verify sanitize_evidence_item preserves the pattern analysis header
    sanitized = sanitize_evidence_item(raw_item)
    assert "=== PATTERN NOVELTY & SPIKE ANALYSIS ===" in sanitized.redacted_excerpt
    assert "[NEW_PATTERN]" in sanitized.redacted_excerpt


@pytest.fixture
def fixtures_dir():
    from pathlib import Path
    return Path(__file__).parent.parent.parent / "fixtures"


@pytest.mark.asyncio
async def test_evidence_collector_enriches_log_items_with_pattern_analysis(fixtures_dir):
    from tests.unit.rca.test_evidence_profiles import FakeLokiClient, FakePrometheusClient

    prom_client = FakePrometheusClient(fixtures_dir / "prometheus" / "high_error_rate.json")
    loki_client = FakeLokiClient(fixtures_dir / "loki" / "connection_timeout.json")

    alert = AlertRecord.raise_alert(
        fingerprint="fp-test-1",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc),
    )

    collector = EvidenceCollector(prom_client=prom_client, loki_client=loki_client)
    bundle = await collector.collect(alert)

    log_items = [i for i in bundle.items if i.type == "LOG"]
    assert len(log_items) == 1
    item = log_items[0]

    # Check pattern analysis metadata
    assert "pattern_analysis" in item.metadata
    analysis = item.metadata["pattern_analysis"]
    assert analysis["total_patterns"] >= 1
    assert "evaluations" in analysis

    # Check excerpt has pattern analysis header and secrets remain redacted
    assert "=== PATTERN NOVELTY & SPIKE ANALYSIS ===" in item.redacted_excerpt
    assert "secret-value-12345" not in item.redacted_excerpt
    assert "[REDACTED]" in item.redacted_excerpt
