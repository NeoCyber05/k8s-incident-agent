from __future__ import annotations

import pytest

from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
from k8s_incident_agent.slo.evaluator import evaluate_application, overall_state
from k8s_incident_agent.telemetry.prometheus import PrometheusQueryError

APP = load_configured_application_catalog().get("hotel-reservation")
NOW = 1_000_000


class FakePrometheus:
    """Prometheus vector/matrix responses with actual evaluation timestamps."""

    def __init__(self, errors=None, latency_good=None, error_series=(), latency_series=()):
        self.errors = errors or {}
        self.latency_good = latency_good or {}
        self.error_series = list(error_series)
        self.latency_series = list(latency_series)
        self.queries: list[str] = []
        self.range_queries: list[tuple[str, float, float, str]] = []

    async def query(self, expression: str):
        self.queries.append(expression)
        table = self.latency_good if "<= bool" in expression else self.errors
        for window, value in table.items():
            if f"[{window}" in expression:
                return [] if value is None else [{"metric": {"service": "frontend"}, "value": [NOW, str(value)]}]
        return []

    async def query_range(self, expression: str, start: float, end: float, step: str = "15s"):
        self.range_queries.append((expression, start, end, step))
        values = self.latency_series if "duration" in expression else self.error_series
        return [{"metric": {"service": "frontend"}, "values": [[start + i * 300, str(v)] for i, v in enumerate(values)]}] if values else []


def healthy(**kwargs):
    return FakePrometheus(errors={"24h": 0.001, "5m": 0.0, "1h": 0.002}, latency_good={"24h": 0.99, "5m": 1.0, "1h": 0.98}, **kwargs)


async def test_healthy_application_meets_both_objectives() -> None:
    prom = healthy(error_series=[0.0, 0.01], latency_series=[0.12, 0.2])
    result = await evaluate_application(APP, prom, now=NOW)
    availability, latency = result.objectives
    assert result.state == "met"
    assert result.service_name == "frontend"
    assert availability.attained == pytest.approx(0.999)
    assert availability.budget_remaining == pytest.approx(0.9)
    assert availability.burn_rate_long == pytest.approx(0.2)
    assert availability.series[:2] == pytest.approx([1.0, 0.99])
    assert availability.series[2:] == [None] * 11
    assert latency.threshold_ms == 300
    assert latency.objective == 0.95
    assert latency.budget_remaining == pytest.approx(0.8)
    assert latency.series[:2] == pytest.approx([120.0, 200.0])
    assert result.reason  # Available samples cannot certify full 24h coverage.


async def test_queries_measure_only_the_catalog_entry_service_and_exclude_invalid_latency() -> None:
    prom = healthy()
    await evaluate_application(APP, prom, now=NOW)
    selector = '{application="hotel-reservation",namespace="test-hotel-reservation",telemetry_source="aiopslab-cluster",service="frontend"}'
    assert all(selector in q for q in prom.queries)
    assert all(selector in q[0] for q in prom.range_queries)
    latency_queries = [q for q in prom.queries if "<= bool" in q]
    assert all(">= 0" in q and "< +Inf" in q and "<= bool 0.3" in q for q in latency_queries)
    assert any("[24h:1m]" in q for q in latency_queries)
    assert all((start, end, step) == (996_400, 1_000_000, "300s") for _, start, end, step in prom.range_queries)


async def test_fractional_evaluation_time_matches_prometheus_integer_query_bounds() -> None:
    prom = healthy(error_series=[0.1] * 13, latency_series=[0.2] * 13)
    result = await evaluate_application(APP, prom, now=NOW + 0.75)
    assert result.objectives[0].series == [0.9] * 13
    assert result.objectives[1].series == [200.0] * 13
    assert all((start, end) == (996_400, 1_000_000) for _, start, end, _ in prom.range_queries)


async def test_attainment_below_objective_is_breached_with_negative_budget() -> None:
    prom = FakePrometheus(errors={"24h": 0.02, "5m": 0.02, "1h": 0.02}, latency_good={"24h": 1, "5m": 1, "1h": 1})
    result = await evaluate_application(APP, prom, now=NOW)
    assert result.state == "breached"
    assert result.objectives[0].state == "breached"
    assert result.objectives[0].budget_remaining == pytest.approx(-1.0)


async def test_fast_burn_flags_risk_before_budget_is_spent() -> None:
    prom = FakePrometheus(errors={"24h": 0.005, "5m": 0.03, "1h": 0.01}, latency_good={"24h": 1, "5m": 1, "1h": 1})
    result = await evaluate_application(APP, prom, now=NOW)
    availability = result.objectives[0]
    assert availability.budget_remaining == pytest.approx(0.5)
    assert availability.burn_rate_short == pytest.approx(3.0)
    assert availability.state == result.state == "at_risk"


async def test_low_budget_flags_risk_without_fast_burn() -> None:
    result = await evaluate_application(APP, FakePrometheus(errors={"24h": 0.009, "5m": 0, "1h": 0}), now=NOW)
    assert result.objectives[0].budget_remaining == pytest.approx(0.1)
    assert result.state == "at_risk"


async def test_missing_samples_are_no_data_not_zero() -> None:
    result = await evaluate_application(APP, FakePrometheus(), now=NOW)
    assert result.state == "no_data"
    assert all(o.state == "no_data" and o.attained is None and o.series == [] for o in result.objectives)
    assert result.reason


async def test_partial_objectives_keep_worst_known_state_and_explain_uncertainty() -> None:
    result = await evaluate_application(APP, FakePrometheus(errors={"24h": 0}), now=NOW)
    assert result.state == "met"
    assert result.objectives[1].attained is None
    assert result.objectives[0].burn_rate_short is None
    assert result.reason


@pytest.mark.parametrize("value", ["NaN", "+Inf", "-Inf", "oops", -0.1, 1.01, True, None])
async def test_invalid_ratios_never_produce_attainment_or_budget(value: object) -> None:
    result = await evaluate_application(APP, FakePrometheus(errors={"24h": value}, latency_good={"24h": value}), now=NOW)
    assert result.state == "no_data"
    assert all(o.attained is None and o.budget_remaining is None for o in result.objectives)


@pytest.mark.parametrize("result", [None, {}, "oops", [None], [{"value": []}], [{"value": [NOW]}], [{"value": [NOW, "1", "extra"]}]])
async def test_malformed_vectors_are_no_data(result: object) -> None:
    class Malformed(FakePrometheus):
        async def query(self, expression: str):
            return result
    observed = await evaluate_application(APP, Malformed(), now=NOW)
    assert observed.state == "no_data"


async def test_multiple_label_series_are_ambiguous_not_arbitrary_first() -> None:
    class Ambiguous(FakePrometheus):
        async def query(self, expression: str):
            return [{"metric": {"cluster": "one"}, "value": [NOW, "0"]}, {"metric": {"cluster": "two"}, "value": [NOW, "1"]}]
        async def query_range(self, expression: str, start: float, end: float, step: str):
            return [{"metric": {"cluster": c}, "values": [[end, "0"]]} for c in ("one", "two")]
    result = await evaluate_application(APP, Ambiguous(), now=NOW)
    assert result.state == "no_data"
    assert all(o.series == [] for o in result.objectives)
    assert result.reason


async def test_history_preserves_gaps_rejects_stale_and_invalid_points() -> None:
    class Gapped(FakePrometheus):
        async def query_range(self, expression: str, start: float, end: float, step: str):
            return [{"metric": {}, "values": [[start - 300, "0.5"], [start, "0.1"], [start + 600, "NaN"], [start + 900, "-0.1"], [start + 1200, "oops"], [end, "0.2"], [end + 300, "0.5"]]}]
    result = await evaluate_application(APP, Gapped(), now=NOW)
    availability, latency = result.objectives
    assert availability.series == [0.9] + [None] * 11 + [0.8]
    assert latency.series == [100.0] + [None] * 11 + [200.0]


async def test_duplicate_history_timestamps_are_unknown() -> None:
    class Duplicate(FakePrometheus):
        async def query_range(self, expression: str, start: float, end: float, step: str):
            return [{"metric": {}, "values": [[end, "0"], [end, "1"]]}]
    result = await evaluate_application(APP, Duplicate(), now=NOW)
    assert all(o.series == [None] * 13 for o in result.objectives)


async def test_latency_conversion_overflow_stays_unknown_and_json_safe() -> None:
    result = await evaluate_application(APP, healthy(latency_series=[1e308]), now=NOW)
    assert result.objectives[1].series == [None] * 13


@pytest.mark.parametrize("values", [None, "oops", {}, [None], [[NOW]], [["oops", "0"]], [[NOW, "0", "extra"]]])
async def test_malformed_history_does_not_crash_or_fabricate_observations(values: object) -> None:
    class Malformed(FakePrometheus):
        async def query_range(self, expression: str, start: float, end: float, step: str):
            return [{"metric": {}, "values": values}]
    result = await evaluate_application(APP, Malformed(), now=NOW)
    assert all(not any(v is not None for v in o.series) for o in result.objectives)


async def test_prometheus_failure_is_no_data_without_leaking_exception_text() -> None:
    class Failing(FakePrometheus):
        async def query(self, expression: str):
            raise PrometheusQueryError("http://username:secret@localhost/connection refused")
    result = await evaluate_application(APP, Failing(), now=NOW)
    assert result.state == "no_data" and result.objectives == []
    assert "Prometheus" in result.reason and "secret" not in result.reason


def test_overall_state_is_worst_known_state() -> None:
    assert overall_state(["met", "no_data"]) == "met"
    assert overall_state(["met", "at_risk", "breached"]) == "breached"
    assert overall_state([]) == "no_data"


class TrafficWindowPrometheus(FakePrometheus):
    """Fixed response fixtures for guarded versus raw error queries.

    These fixtures test the evaluator/query boundary, not PromQL execution.
    Real-engine guard semantics were independently probed by the coordinator.
    """

    def __init__(self, observed_ratio, raw_ratio, observed_history):
        super().__init__()
        self.observed_ratio = observed_ratio
        self.raw_ratio = raw_ratio
        self.observed_history = observed_history

    @staticmethod
    def _guarded(expression: str) -> bool:
        return "app:http_requests:rate1m" in expression and " > 0)" in expression and " < +Inf)" in expression

    async def query(self, expression: str):
        self.queries.append(expression)
        if "duration" in expression:
            return []
        ratio = self.observed_ratio if self._guarded(expression) else self.raw_ratio
        return [] if ratio is None else [{"metric": {"service": "frontend"}, "value": [NOW, str(ratio)]}]

    async def query_range(self, expression: str, start: float, end: float, step: str):
        self.range_queries.append((expression, start, end, step))
        if "duration" in expression:
            return []
        values = self.observed_history if self._guarded(expression) else [(0, self.raw_ratio), (3600, self.raw_ratio)]
        return [{"metric": {"service": "frontend"}, "values": [[start + offset, str(value)] for offset, value in values]}] if values else []


@pytest.mark.parametrize("traffic_case,raw_ratio", [("idle", 0), ("absent", 0.2)])
async def test_unobserved_traffic_does_not_certify_availability(traffic_case: str, raw_ratio: float) -> None:
    # Each case has no guarded ratio observations, even though the canonical
    # recording rule's fallback can otherwise supply a zero-error sample.
    result = await evaluate_application(APP, TrafficWindowPrometheus(None, raw_ratio, []), now=NOW)
    availability = result.objectives[0]
    assert availability.state == result.state == "no_data", traffic_case
    assert availability.attained is None
    assert availability.budget_remaining is None
    assert availability.burn_rate_short is availability.burn_rate_long is None
    assert availability.series == []


async def test_idle_zero_errors_do_not_dilute_active_error_observations() -> None:
    # Equal-length active/idle intervals: real engine probe observed 0.2 only
    # in active intervals. The unfiltered average is 0.1 due to idle zeros.
    result = await evaluate_application(APP, TrafficWindowPrometheus(0.2, 0.1, [(0, 0.2), (3600, 0.2)]), now=NOW)
    availability = result.objectives[0]
    assert availability.attained == pytest.approx(0.8)
    assert availability.budget_remaining == pytest.approx(-19)
    assert availability.burn_rate_short == pytest.approx(20)
    assert availability.burn_rate_long == pytest.approx(20)
    assert availability.state == "breached"
    assert availability.series == [0.8] + [None] * 11 + [0.8]


async def test_positive_traffic_zero_errors_is_known_full_availability() -> None:
    result = await evaluate_application(APP, TrafficWindowPrometheus(0, 0, [(0, 0), (3600, 0)]), now=NOW)
    availability = result.objectives[0]
    assert availability.state == "met"
    assert availability.attained == 1
    assert availability.budget_remaining == 1
    assert availability.burn_rate_short == availability.burn_rate_long == 0
    assert availability.series == [1] + [None] * 11 + [1]


async def test_traffic_guard_is_historical_and_uses_identical_gateway_labels_for_errors_and_traffic() -> None:
    prom = TrafficWindowPrometheus(0, 0, [])
    await evaluate_application(APP, prom, now=NOW)
    labels = '{application="hotel-reservation",namespace="test-hotel-reservation",telemetry_source="aiopslab-cluster",service="frontend"}'
    errors = "app:http_errors:ratio1m" + labels
    traffic = "app:http_requests:rate1m" + labels
    observed = f"({errors} and ({traffic} > 0) and ({traffic} < +Inf))"
    availability_queries = [q for q in prom.queries if "app:http_errors:ratio1m" in q]
    assert availability_queries == [f"avg_over_time({observed}[24h:15s])", f"avg_over_time({observed}[5m:15s])", f"avg_over_time({observed}[1h:15s])"]
    assert prom.range_queries[0] == (observed, 996_400, 1_000_000, "300s")
