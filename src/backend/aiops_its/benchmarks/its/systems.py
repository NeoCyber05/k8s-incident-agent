"""The three systems compared by the benchmark, replayed on one alert stream.

All systems see alerts in the order they fired and decide on arrival whether
to notify, the way Alertmanager and the aiops-its webhook do in production.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
import re
from typing import Protocol

from aiops_its.benchmarks.its.models import AIOPS, BASELINE, RULE_BASED, FiredAlert, SystemVerdict
from aiops_its.its.inhibition import InhibitionRule, ScopedAlert, TopologyInhibitionPolicy
from aiops_its.its.topology import Topology

EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
GLOBAL_SCOPE = "__global__"
CAUSE_GRACE_S = 120.0

DEVICE_SYMPTOMS = frozenset({"ITSCameraOffline", "ITSDeviceOffline", "ITSCameraFrameDrop"})
DEVICE_AND_SWITCH = DEVICE_SYMPTOMS | {"ITSSwitchDown"}

# Static Alertmanager-style inhibit_rules: (source alerts, target alerts, equal labels).
STATIC_INHIBIT_RULES: tuple[tuple[frozenset[str], frozenset[str], tuple[str, ...]], ...] = (
    (frozenset({"ITSCabinetPowerFailure"}), DEVICE_AND_SWITCH, ("cabinet_id",)),
    (frozenset({"ITSUplinkDown"}), DEVICE_AND_SWITCH, ("site",)),
    (frozenset({"ITSSwitchDown"}), DEVICE_SYMPTOMS, ("cabinet_id",)),
)

STATIC_PRIORITY: dict[str, int] = {
    "ITSCabinetPowerFailure": 0,
    "ITSCabinetUpsExhaustionPredicted": 0,
    "ITSUplinkDown": 1,
    "ITSSwitchDown": 2,
    "ITSCabinetOverheatingCritical": 3,
    "ITSCabinetOverheating": 3,
    "ITSCabinetOverheatPredicted": 3,
    "ITSCameraOffline": 4,
    "ITSDeviceOffline": 4,
    "ITSDeviceMetricCritical": 5,
    "ITSCameraFrameDrop": 5,
    "ITSDeviceMetricWarning": 6,
    "ITSCameraLensDegradationPredicted": 6,
}


class CorrelationSystem(Protocol):
    name: str

    def evaluate(self, alerts: Sequence[FiredAlert]) -> SystemVerdict: ...


def fired_order(alerts: Iterable[FiredAlert]) -> list[FiredAlert]:
    return sorted(alerts, key=lambda alert: (alert.fired_at, alert.alert_id))


def rank_by_site(alerts: Iterable[FiredAlert]) -> dict[str, tuple[str, ...]]:
    ranking: dict[str, list[str]] = {}
    for alert in alerts:
        if alert.node_id is None or alert.site is None:
            continue
        nodes = ranking.setdefault(alert.site, [])
        if alert.node_id not in nodes:
            nodes.append(alert.node_id)
    return {site: tuple(nodes) for site, nodes in ranking.items()}


def _scope(alert: FiredAlert) -> str:
    return alert.site or GLOBAL_SCOPE


def _active_at(alerts: Sequence[FiredAlert], t: float) -> list[FiredAlert]:
    return [a for a in alerts if a.fired_at <= t and (a.resolved_at is None or a.resolved_at > t)]


def _notified_nodes(alerts: Iterable[FiredAlert]) -> tuple[str, ...]:
    nodes: list[str] = []
    for alert in alerts:
        if alert.node_id and alert.node_id not in nodes:
            nodes.append(alert.node_id)
    return tuple(nodes)


def nodes_mentioned(texts: Iterable[str], topology: Topology, site: str | None = None) -> tuple[str, ...]:
    """Topology node IDs in order of first mention (used to rank free-text RCA answers)."""
    ids = sorted(
        (node.id for node in topology.nodes() if node.kind != "site" and (site is None or node.site_id == site)),
        key=len,
        reverse=True,
    )
    if not ids:
        return ()
    pattern = re.compile(r"(?<![A-Za-z0-9-])(" + "|".join(map(re.escape, ids)) + r")(?![A-Za-z0-9-])")
    found: list[str] = []
    for text in texts:
        for match in pattern.finditer(text or ""):
            if match.group(1) not in found:
                found.append(match.group(1))
    return tuple(found)


class BaselineAlertmanager:
    """Every firing alert is its own notification and its own page; no correlation."""

    name = BASELINE

    def __init__(self, topology: Topology) -> None:
        self.topology = topology

    def evaluate(self, alerts: Sequence[FiredAlert]) -> SystemVerdict:
        ordered = fired_order(alerts)
        return SystemVerdict(
            system=self.name,
            notifications=len(ordered),
            notified_alert_ids=tuple(alert.alert_id for alert in ordered),
            notified_nodes=_notified_nodes(ordered),
            incidents=len(ordered),
            symptoms=0,
            ranking=rank_by_site(ordered),
            detected_at=ordered[0].fired_at if ordered else None,
        )


class RuleBasedCorrelation:
    """Static label-equality inhibition + group_by site, no dependency graph."""

    name = RULE_BASED

    def __init__(self, topology: Topology) -> None:
        self.topology = topology

    @staticmethod
    def _inhibited(alert: FiredAlert, active: Sequence[FiredAlert]) -> bool:
        for sources, targets, equal in STATIC_INHIBIT_RULES:
            if alert.name not in targets:
                continue
            for source in active:
                if source.alert_id == alert.alert_id or source.name not in sources:
                    continue
                if all(source.labels.get(key) and source.labels.get(key) == alert.labels.get(key) for key in equal):
                    return True
        return False

    def evaluate(self, alerts: Sequence[FiredAlert]) -> SystemVerdict:
        ordered = fired_order(alerts)
        notified: list[FiredAlert] = []
        suppressed: list[FiredAlert] = []
        for alert in ordered:
            (suppressed if self._inhibited(alert, _active_at(ordered, alert.fired_at)) else notified).append(alert)
        by_priority = sorted(notified, key=lambda a: (STATIC_PRIORITY.get(a.name, 7), a.fired_at, a.alert_id))
        ranking = rank_by_site([*by_priority, *suppressed])
        return SystemVerdict(
            system=self.name,
            notifications=len(notified),
            notified_alert_ids=tuple(alert.alert_id for alert in notified),
            notified_nodes=_notified_nodes(notified),
            incidents=len({_scope(alert) for alert in notified}),
            symptoms=len(suppressed),
            symptom_nodes=_notified_nodes(suppressed),
            ranking=ranking,
            detected_at=notified[0].fired_at if notified else None,
        )


class AiopsTopologySystem:
    """Production TopologyInhibitionPolicy replayed in arrival order; one incident per site scope."""

    name = AIOPS

    def __init__(self, topology: Topology, rules: Sequence[InhibitionRule]) -> None:
        self.topology = topology
        self.policy = TopologyInhibitionPolicy(topology, rules)

    def _scoped(self, alert: FiredAlert, *, active: bool = True) -> ScopedAlert:
        return ScopedAlert(
            alert_id=alert.alert_id,
            alert_name=alert.name,
            node_id=alert.node_id,
            starts_at=EPOCH + timedelta(seconds=alert.active_at),
            active=active,
        )

    def _scope_at(self, ordered: Sequence[FiredAlert], t: float) -> list[ScopedAlert]:
        causes = self.policy.cause_alert_names
        scope = []
        for alert in ordered:
            if alert.fired_at > t:
                continue
            if alert.resolved_at is None or alert.resolved_at > t:
                scope.append(self._scoped(alert))
            elif alert.name in causes and t - alert.resolved_at <= CAUSE_GRACE_S:
                scope.append(self._scoped(alert, active=False))
        return scope

    def evaluate(self, alerts: Sequence[FiredAlert]) -> SystemVerdict:
        ordered = fired_order(alerts)
        notified: list[FiredAlert] = []
        for alert in ordered:
            roles = self.policy.assign_roles(self._scope_at(ordered, alert.fired_at))
            decision = roles.get(alert.alert_id)
            if decision is not None and decision.role != "root":
                continue
            # A node already paged by a still-active root alert is not paged a
            # second time for a different, unrelated root alert on that same
            # node (e.g. a power-failure alert and a predicted UPS-exhaustion
            # alert firing together); it remains one notification per node.
            already_paged = alert.node_id is not None and any(
                sent.node_id == alert.node_id and (sent.resolved_at is None or sent.resolved_at > alert.fired_at)
                for sent in notified
            )
            if not already_paged:
                notified.append(alert)
        final = self.policy.assign_roles([self._scoped(alert) for alert in ordered])
        by_id = {alert.alert_id: alert for alert in ordered}
        roots = [by_id[i] for i, d in final.items() if d.role == "root"]
        symptoms = [by_id[i] for i, d in final.items() if d.role == "symptom"]
        causes = [by_id[d.cause_alert_id] for d in final.values() if d.role == "symptom" and d.cause_alert_id in by_id]

        def depth(alert: FiredAlert) -> int:
            return self.topology.depth(alert.node_id) if alert.node_id in self.topology else 99

        ranking = rank_by_site(
            [
                *sorted(roots, key=lambda a: (depth(a), a.active_at, a.alert_id)),
                *sorted(causes, key=lambda a: (depth(a), a.active_at, a.alert_id)),
                *sorted(symptoms, key=lambda a: (depth(a), a.active_at, a.alert_id)),
            ]
        )
        return SystemVerdict(
            system=self.name,
            notifications=len(notified),
            notified_alert_ids=tuple(alert.alert_id for alert in notified),
            notified_nodes=_notified_nodes(notified),
            incidents=len({_scope(alert) for alert in ordered}),
            symptoms=len(symptoms),
            symptom_nodes=_notified_nodes(symptoms),
            ranking=ranking,
            detected_at=notified[0].fired_at if notified else None,
        )


def build_systems(topology: Topology, rules: Sequence[InhibitionRule]) -> list[CorrelationSystem]:
    return [BaselineAlertmanager(topology), RuleBasedCorrelation(topology), AiopsTopologySystem(topology, rules)]


def reference_systems(topology: Topology) -> list[CorrelationSystem]:
    """Systems replayed on a captured live alert stream (aiops-its is measured directly there)."""
    return [BaselineAlertmanager(topology), RuleBasedCorrelation(topology)]


def merge_rankings(primary: Mapping[str, tuple[str, ...]], fallback: Mapping[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    merged = {site: tuple(nodes) for site, nodes in fallback.items()}
    merged.update({site: tuple(nodes) for site, nodes in primary.items() if nodes})
    return merged
