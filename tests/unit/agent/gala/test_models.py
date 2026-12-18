from datetime import datetime, timezone
from typing import get_type_hints

import pytest

from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    DiagnosticBundle,
    EdgeObservation,
    IncidentSnapshot,
    InvestigatorOutput,
    ModalityRanking,
    RemediationOutput,
    ServiceKey,
    SynthesisOutput,
)


def test_diagnostic_bundle_json_dump_serializes_immutable_mappings() -> None:
    bundle = DiagnosticBundle(
        service=ServiceKey("target", "benchmark", "namespace", "checkout"),
        window={"start": "2026-09-23T00:00:00+00:00", "end": "2026-09-23T00:10:00+00:00"},
        omitted_counts={"logs": 2, "trace_spans": 1},
    )

    payload = bundle.model_dump(mode="json")

    assert type(payload["window"]) is dict
    assert payload["window"] == {
        "end": "2026-09-23T00:10:00+00:00",
        "start": "2026-09-23T00:00:00+00:00",
    }
    assert type(payload["omitted_counts"]) is dict
    assert payload["omitted_counts"] == {"logs": 2, "trace_spans": 1}
    with pytest.raises(TypeError):
        bundle.window["start"] = "changed"
    with pytest.raises(TypeError):
        bundle.omitted_counts["logs"] = 0


def test_edge_collections_have_input_order_independent_canonical_order() -> None:
    caller = ServiceKey("target", "benchmark", "namespace", "frontend")
    callee = ServiceKey("target", "benchmark", "namespace", "checkout")
    observed_at = datetime(2026, 9, 23, tzinfo=timezone.utc)

    def edge(
        *,
        call_count: int = 3,
        error_count: int = 0,
        latency_ms: tuple[float, ...] = (1.0,),
        evidence_ids: tuple[str, ...] = ("ev-base",),
        propagates_failure: bool = False,
        causal_claim_allowed: bool = False,
    ) -> EdgeObservation:
        return EdgeObservation(
            caller=caller,
            callee=callee,
            source="istio",
            observed_at=observed_at,
            call_count=call_count,
            error_count=error_count,
            latency_ms=latency_ms,
            evidence_ids=evidence_ids,
            propagates_failure=propagates_failure,
            causal_claim_allowed=causal_claim_allowed,
        )

    observations = (
        edge(),
        edge(call_count=4),
        edge(error_count=1),
        edge(latency_ms=(2.0,)),
        edge(evidence_ids=("ev-other",)),
        edge(propagates_failure=True),
        edge(causal_claim_allowed=True),
    )

    def canonical_collections(edges: tuple[EdgeObservation, ...]) -> tuple[object, ...]:
        graph = DependencyGraph(
            edges=edges,
            traversable_edges=edges,
            context_edges=edges,
        )
        snapshot = IncidentSnapshot(
            snapshot_id="snapshot-1",
            alert_id="alert-1",
            target_id="target",
            environment="benchmark",
            namespace="namespace",
            window_start=observed_at,
            window_end=observed_at,
            tau=None,
            metrics=(),
            logs=(),
            traces=(),
            registry_dependencies=edges,
            base_evidence_ids=(),
            unavailable_sources=(),
        )
        bundle = DiagnosticBundle(service=caller, edges=edges)
        return (
            graph.edges,
            graph.traversable_edges,
            graph.context_edges,
            snapshot.registry_dependencies,
            bundle.edges,
        )

    assert canonical_collections(observations) == canonical_collections(tuple(reversed(observations)))


def test_structured_output_collections_are_immutable_and_dump_as_json_arrays() -> None:
    outputs = (
        (
            InvestigatorOutput(
                service="checkout",
                confidence=0.8,
                evidence_summary="error rate increased",
                causal_hypothesis="dependency failure",
                supporting_evidence_ids=["ev-1"],
                counter_evidence_ids=[],
                missing_information=[],
                next_neighbor_ids=["database"],
            ),
            (
                "supporting_evidence_ids",
                "counter_evidence_ids",
                "missing_information",
                "next_neighbor_ids",
            ),
        ),
        (
            SynthesisOutput(
                summary="checkout is degraded",
                root_cause_services=["checkout"],
                confidence=0.8,
                supporting_evidence_ids=["ev-1"],
                counter_evidence_ids=[],
            ),
            ("root_cause_services", "supporting_evidence_ids", "counter_evidence_ids"),
        ),
        (
            RemediationOutput(suggested_actions=["check database health"]),
            ("suggested_actions",),
        ),
    )

    for output, collection_fields in outputs:
        payload = output.model_dump(mode="json")
        schema = output.model_json_schema()["properties"]
        for field_name in collection_fields:
            assert get_type_hints(type(output))[field_name] == list[str]
            values = getattr(output, field_name)
            assert isinstance(values, list)
            with pytest.raises(TypeError):
                values.append("after-validation")
            assert type(payload[field_name]) is list
            assert schema[field_name]["type"] == "array"

    mutable_operations = (
        lambda values: values.append("mutation"),
        lambda values: values.clear(),
        lambda values: values.extend(["mutation"]),
        lambda values: values.insert(0, "mutation"),
        lambda values: values.pop(),
        lambda values: values.remove("ev-1"),
        lambda values: values.reverse(),
        lambda values: values.sort(),
        lambda values: values.__setitem__(0, "mutation"),
        lambda values: values.__delitem__(0),
        lambda values: values.__iadd__(["mutation"]),
        lambda values: values.__imul__(2),
    )
    for operation in mutable_operations:
        with pytest.raises(TypeError):
            operation(outputs[0][0].supporting_evidence_ids)


def test_nested_ranking_metadata_is_deeply_copied_and_frozen() -> None:
    source = {
        "nested": {
            "labels": ["before"],
            "records": [{"name": "first"}],
        }
    }
    ranking = ModalityRanking("baro", "ok", (), metadata=source)

    source["nested"]["labels"].append("after")
    source["nested"]["records"][0]["name"] = "changed"

    assert ranking.metadata["nested"]["labels"] == ("before",)
    assert ranking.metadata["nested"]["records"][0]["name"] == "first"
    with pytest.raises(TypeError):
        ranking.metadata["nested"]["new"] = "value"
    with pytest.raises(AttributeError):
        ranking.metadata["nested"]["labels"].append("mutation")
    with pytest.raises(TypeError):
        ranking.metadata["nested"]["records"][0]["name"] = "mutation"
