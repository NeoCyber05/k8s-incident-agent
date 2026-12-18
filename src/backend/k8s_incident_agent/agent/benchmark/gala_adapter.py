"""Translate AIOpsLab metric exports into the deterministic GALA+ localizers."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Sequence

import pandas as pd

from k8s_incident_agent.agent.benchmark.protocol import BenchmarkAction
from k8s_incident_agent.agent.gala.baro import BaroAdapter
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.fcadl import FcAdlLocalizer
from k8s_incident_agent.agent.gala.fusion import fuse_rankings
from k8s_incident_agent.agent.gala.models import (
    IncidentSnapshot, MetricPoint, MetricSeries, ModalityRanking, ModalityScore, ServiceKey,
)
from k8s_incident_agent.agent.gala.topology import TopologyBuilder
from k8s_incident_agent.detection.service import FCADLDetector
from k8s_incident_agent.detection.schemas import FCADLConfig


_EXPORT_NAME = re.compile(r"metric_\d{8}_\d{6}$")
_EXPORT_IN_OBSERVATION = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/])[^\r\n'\"<>]*?metric_\d{8}_\d{6}")
_METRICS = (
    "container_memory_working_set_bytes",
    "container_cpu_load_average_10s",
    "container_threads",
)


def _export_path(observation: str, export_root: Path) -> Path:
    match = _EXPORT_IN_OBSERVATION.search(observation)
    if match is None:
        raise ValueError("AIOpsLab metric export path was absent from observation")
    path = Path(match.group(0)).resolve()
    root = export_root.resolve()
    if path.parent != root or not _EXPORT_NAME.fullmatch(path.name) or not path.is_dir():
        raise ValueError("metric export must be a current directory inside metrics_output")
    return path


def load_metric_snapshot(
    observation: str,
    *,
    namespace: str,
    advertised: Sequence[str],
    export_root: Path | None = None,
) -> tuple[IncidentSnapshot, pd.DataFrame]:
    """Read a bounded set of AIOpsLab CSV files into native GALA+ metric series."""
    root = export_root or Path.cwd() / "metrics_output"
    directory = _export_path(observation, root)
    target = "hotel-reservation" if namespace == "test-hotel-reservation" else "social-network"
    known = tuple(sorted(set(advertised), key=len, reverse=True))
    points: dict[tuple[str, str], dict[int, float]] = {}

    for metric in _METRICS:
        file = directory / "container" / f"kpi_{metric}.csv"
        if not file.is_file():
            continue
        with file.open(newline="", encoding="utf-8") as handle:
            for row_number, row in enumerate(csv.DictReader(handle)):
                if row_number >= 100_000:
                    raise ValueError("metric export exceeds the row limit")
                pod = str(row.get("cmdb_id") or "").rsplit(".", 1)[-1]
                service = next((name for name in known if pod == name or pod.startswith(name + "-")), None)
                if service is None:
                    continue
                try:
                    stamp = int(float(row["timestamp"]))
                    value = float(row["value"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not pd.notna(value):
                    continue
                points.setdefault((service, metric), {})[stamp] = value

    if not points:
        raise ValueError("metric export contains no series for advertised services")

    metric_series: list[MetricSeries] = []
    frame_columns: dict[str, dict[int, float]] = {}
    all_stamps: set[int] = set()
    for (service, metric), values in sorted(points.items()):
        key = ServiceKey(target, "benchmark", namespace, service)
        series_id = f"{service}:{metric}"
        frame_columns[series_id] = values
        all_stamps.update(values)
        metric_series.append(MetricSeries(
            series_id=series_id,
            service=key,
            metric_name=metric,
            labels=(("service", service), ("__name__", metric)),
            points=tuple(MetricPoint(datetime.fromtimestamp(ts, timezone.utc), value)
                         for ts, value in sorted(values.items())),
            evidence_id=f"aiopslab-export:{directory.name}:{series_id}",
        ))

    frame = pd.DataFrame.from_dict(frame_columns).sort_index().ffill().bfill()
    frame = frame.dropna(axis=1, how="all")
    snapshot = IncidentSnapshot(
        snapshot_id=f"aiopslab:{directory.name}", alert_id=directory.name,
        target_id=target, environment="benchmark", namespace=namespace,
        window_start=datetime.fromtimestamp(min(all_stamps), timezone.utc),
        window_end=datetime.fromtimestamp(max(all_stamps), timezone.utc),
        tau=None, metrics=tuple(metric_series), logs=(), traces=(),
        registry_dependencies=(), base_evidence_ids=(), unavailable_sources=("logs", "traces"),
    )
    return snapshot, frame


def fcadl_detects(frame: pd.DataFrame) -> bool:
    if len(frame) < 5 or frame.shape[1] < 2:
        raise ValueError("metric export has insufficient samples for FC-ADL")
    window_size = max(5, min(15, len(frame) // 3))
    return FCADLDetector().detect_dataframe(frame, config=FCADLConfig(window_size=window_size)).has_anomaly


class GalaBenchmarkDecision:
    """Use metric fusion to detect/localize and inspect ranked deployment drift."""

    def __init__(self, *, export_root: Path | None = None) -> None:
        self.export_root = export_root or Path.cwd() / "metrics_output"
        self._candidate: str | None = None
        self._repair_image: str | None = None

    @staticmethod
    def _image_changes(deployment: dict[str, Any]) -> dict[str, str]:
        """Compare current images with the deployment's applied configuration."""
        raw_baseline = (deployment.get("metadata") or {}).get("annotations", {}).get(
            "kubectl.kubernetes.io/last-applied-configuration"
        )
        if not raw_baseline:
            raise ValueError("deployment has no applied configuration baseline")
        baseline = json.loads(raw_baseline)
        current_containers = deployment["spec"]["template"]["spec"]["containers"]
        baseline_containers = baseline["spec"]["template"]["spec"]["containers"]
        current = {item["name"]: item.get("image") for item in current_containers}
        expected = {item["name"]: item.get("image") for item in baseline_containers}
        if not set(current) & set(expected):
            raise ValueError("deployment has no containers matching applied configuration")
        return {name: image for name, image in expected.items()
                if name in current and current[name] != image and isinstance(image, str)}

    def _observed_image_drift(self, observation: str, advertised: Sequence[str]) -> tuple[str, dict[str, str]]:
        start = observation.find("{")
        if start < 0:
            raise ValueError("deployment observation does not contain JSON")
        listing, _ = json.JSONDecoder().raw_decode(observation[start:])
        if not isinstance(listing, dict) or not isinstance(listing.get("items"), list):
            raise ValueError("deployment observation must contain an items list")
        known = set(advertised)
        changed: list[tuple[str, dict[str, str]]] = []
        for deployment in listing["items"]:
            if not isinstance(deployment, dict):
                continue
            name = (deployment.get("metadata") or {}).get("name")
            if name not in known or not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+", name):
                continue
            try:
                changes = self._image_changes(deployment)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
            if changes:
                changed.append((name, changes))
        if len(changed) != 1:
            raise ValueError(f"expected one observed advertised deployment with image drift, found {len(changed)}")
        self._candidate = changed[0][0]
        return changed[0]

    @staticmethod
    def _coverage(snapshot: IncidentSnapshot) -> ModalityRanking:
        """Flag service scrape loss relative to peers in the same export window."""
        counts: dict[ServiceKey, int] = {}
        evidence: dict[ServiceKey, set[str]] = {}
        for series in snapshot.metrics:
            counts[series.service] = max(counts.get(series.service, 0), len(series.points))
            evidence.setdefault(series.service, set()).add(series.evidence_id)
        reference = max(counts.values(), default=0)
        if reference < 10 or len(counts) < 2:
            return ModalityRanking(modality="coverage", status="insufficient_data", items=(),
                                   reason="too few samples or peer services for scrape coverage")
        affected = sorted(
            ((1 - count / reference, service) for service, count in counts.items()
             if count >= 2 and count / reference < 0.4),
            key=lambda item: (-item[0], item[1]),
        )
        items = tuple(ModalityScore(service=service, score=deficit, rank=rank,
                                    evidence_ids=tuple(sorted(evidence[service])),
                                    features={"scrape_coverage_deficit": deficit})
                      for rank, (deficit, service) in enumerate(affected, start=1))
        return ModalityRanking(modality="coverage", status="ok" if items else "insufficient_data",
                               items=items, reason=None if items else "no large scrape coverage drop")

    def _rank(self, snapshot: IncidentSnapshot):
        config = GalaConfig()
        graph = TopologyBuilder(config).build(snapshot)
        return fuse_rankings(
            [FcAdlLocalizer(config).localize(snapshot, graph), BaroAdapter(config).rank(snapshot),
             self._coverage(snapshot)],
            config,
        )

    async def __call__(self, observation: str, state: dict[str, Any]) -> BenchmarkAction:
        family = str(state.get("task_family") or "")
        if family not in {"detection", "localization", "analysis", "mitigation"}:
            raise ValueError(f"GALA+ metric benchmark adapter does not support {family}")
        available = state.get("available_actions") or {}
        namespace = str(state.get("namespace") or "")
        step = int(state.get("step") or 0)
        if family == "mitigation" and step == 4:
            if self._candidate is None or "successfully rolled out" not in observation.lower():
                raise ValueError("mitigation rollout was not observed as successful")
            return BenchmarkAction("submit")
        if family == "mitigation" and step == 3:
            if self._candidate is None or "image updated" not in observation.lower():
                raise ValueError("image update was not confirmed by AIOpsLab")
            return BenchmarkAction("exec_shell", args=(
                f"kubectl rollout status deployment/{self._candidate} -n {namespace} --timeout=60s",
            ))
        if family == "mitigation" and step == 2:
            candidate, changes = self._observed_image_drift(
                observation, tuple(state.get("advertised_components") or ()))
            container, image = sorted(changes.items())[0]
            if not re.fullmatch(r"[a-z0-9-]+", container) or not re.fullmatch(r"[A-Za-z0-9./:_@-]+", image):
                raise ValueError("applied container image is unsafe for shell action")
            self._repair_image = image
            return BenchmarkAction("exec_shell", args=(
                f"kubectl set image deployment/{candidate} {container}={image} -n {namespace}",
            ))
        if family == "analysis" and step == 2:
            self._observed_image_drift(observation, tuple(state.get("advertised_components") or ()))
            return BenchmarkAction("submit", args=({
                "system_level": "Application", "fault_type": "Misconfiguration",
            },))
        if step == 0:
            if "get_metrics" not in available:
                raise ValueError("AIOpsLab task did not advertise get_metrics")
            return BenchmarkAction("get_metrics", args=(namespace,))

        snapshot, frame = load_metric_snapshot(
            observation, namespace=namespace,
            advertised=tuple(state.get("advertised_components") or ()),
            export_root=self.export_root,
        )
        if family == "detection":
            has_anomaly = fcadl_detects(frame) or self._coverage(snapshot).status == "ok"
            return BenchmarkAction("submit", args=("Yes" if has_anomaly else "No",))

        ranking = self._rank(snapshot)
        if ranking.status != "ok" or not ranking.top_candidates:
            raise ValueError(f"GALA+ localization insufficient data: {ranking.reason}")
        advertised = set(state.get("advertised_components") or ())
        candidates = [candidate.service.service_name for candidate in ranking.top_candidates
                      if candidate.service.service_name in advertised]
        if not candidates:
            raise ValueError("GALA+ localization returned no advertised service")
        if family in {"analysis", "mitigation"}:
            if "exec_shell" not in available:
                raise ValueError("deployment inspection needs an advertised exec_shell action")
            if not re.fullmatch(r"[a-z0-9-]+", namespace):
                raise ValueError("invalid namespace for deployment inspection")
            self._candidate = candidates[0]
            if not re.fullmatch(r"[a-z0-9-]+", self._candidate):
                raise ValueError("invalid service name for deployment inspection")
            return BenchmarkAction("exec_shell", args=(
                f"kubectl get deployments -n {namespace} -o json",
            ))
        return BenchmarkAction("submit", args=(candidates[:1],))
