"""Topology-aware alert inhibition (adapted from Ongrid's BuiltinInhibitor).

Ongrid suppresses notifications of child incidents when a covering parent
incident is firing. Here the "covers" relation is resolved on the ITS
dependency graph instead of hard-coded dedupe keys, and roles are recomputed
from the full set of active alerts so the outcome does not depend on the
order in which Alertmanager delivers parent and child alerts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

from aiops_its.its.topology import Topology
from aiops_its.platform_kernel.config import settings

Role = Literal["root", "symptom"]
Relation = Literal["ancestor_of"]


class InhibitionConfigurationError(ValueError):
    """Raised when the ITS inhibition rule file is invalid."""


@dataclass(frozen=True)
class InhibitionRule:
    name: str
    source_alerts: frozenset[str]
    target_alerts: frozenset[str]
    relation: Relation = "ancestor_of"


@dataclass(frozen=True)
class ScopedAlert:
    """An alert inside one topology scope, as seen by the policy."""

    alert_id: str
    alert_name: str
    node_id: str | None
    starts_at: datetime
    active: bool = True


@dataclass(frozen=True)
class InhibitionDecision:
    role: Role
    cause_alert_id: str | None = None
    rule: str | None = None
    reason: str | None = None


ROOT = InhibitionDecision(role="root")


class TopologyInhibitionPolicy:
    def __init__(self, topology: Topology, rules: Iterable[InhibitionRule]) -> None:
        self.topology = topology
        self.rules = tuple(rules)

    @property
    def cause_alert_names(self) -> frozenset[str]:
        return frozenset(name for rule in self.rules for name in rule.source_alerts)

    def assign_roles(self, alerts: Iterable[ScopedAlert]) -> dict[str, InhibitionDecision]:
        """Decide ROOT/SYMPTOM for every active alert in a scope.

        Inactive alerts (recently resolved causes) may act as a source so a
        symptom is not promoted the instant its cause clears; they never get a
        role themselves.
        """
        items = list(alerts)
        return {
            alert.alert_id: self.evaluate(alert, items)
            for alert in items
            if alert.active
        }

    def evaluate(self, alert: ScopedAlert, scope: Iterable[ScopedAlert]) -> InhibitionDecision:
        if alert.node_id is None or alert.node_id not in self.topology:
            return ROOT
        candidates: list[tuple[int, datetime, str, ScopedAlert, InhibitionRule]] = []
        for source in scope:
            if source.alert_id == alert.alert_id or source.node_id is None:
                continue
            if source.node_id not in self.topology:
                continue
            for rule in self.rules:
                if alert.alert_name not in rule.target_alerts:
                    continue
                if source.alert_name not in rule.source_alerts:
                    continue
                if not self._related(rule, source.node_id, alert.node_id):
                    continue
                # Prefer the most upstream cause, then the earliest one.
                candidates.append(
                    (self.topology.depth(source.node_id), source.starts_at, source.alert_id, source, rule)
                )
        if not candidates:
            return ROOT
        _, _, _, cause, rule = min(candidates, key=lambda item: (item[0], item[1], item[2]))
        return InhibitionDecision(
            role="symptom",
            cause_alert_id=cause.alert_id,
            rule=rule.name,
            reason=(
                f"{alert.alert_name} on {alert.node_id} is explained by "
                f"{cause.alert_name} on upstream {cause.node_id} (rule {rule.name})"
            ),
        )

    def _related(self, rule: InhibitionRule, source_node: str, target_node: str) -> bool:
        if rule.relation == "ancestor_of":
            return self.topology.is_ancestor(source_node, target_node)
        return False


def parse_inhibition_rules(document: Any) -> tuple[InhibitionRule, ...]:
    if not isinstance(document, Mapping):
        raise InhibitionConfigurationError("inhibition document must be a mapping")
    raw_rules = document.get("rules") or []
    if not isinstance(raw_rules, list):
        raise InhibitionConfigurationError("rules must be a list")
    rules: list[InhibitionRule] = []
    names: set[str] = set()
    for index, raw in enumerate(raw_rules):
        if not isinstance(raw, Mapping):
            raise InhibitionConfigurationError(f"rules[{index}] must be a mapping")
        name = str(raw.get("name") or "").strip()
        if not name or name in names:
            raise InhibitionConfigurationError(f"rules[{index}] needs a unique name")
        names.add(name)
        sources = frozenset(str(item) for item in raw.get("source_alerts") or [])
        targets = frozenset(str(item) for item in raw.get("target_alerts") or [])
        if not sources or not targets:
            raise InhibitionConfigurationError(f"rule {name} needs source_alerts and target_alerts")
        if sources & targets:
            raise InhibitionConfigurationError(f"rule {name} lists an alert as both source and target")
        relation = str(raw.get("relation") or "ancestor_of")
        if relation != "ancestor_of":
            raise InhibitionConfigurationError(f"rule {name} has unsupported relation {relation!r}")
        rules.append(InhibitionRule(name=name, source_alerts=sources, target_alerts=targets))
    return tuple(rules)


def load_inhibition_rules(path: str | Path) -> tuple[InhibitionRule, ...]:
    rules_path = Path(path)
    try:
        with rules_path.open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise InhibitionConfigurationError(f"Invalid ITS inhibition rules {rules_path}: {exc}") from exc
    return parse_inhibition_rules(document)


def default_inhibition_rules_path() -> Path:
    configured = getattr(settings, "ITS_INHIBITION_RULES_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return Path(__file__).resolve().parents[4] / "config" / "its_inhibition.yaml"


@lru_cache(maxsize=4)
def _cached_rules(path: str) -> tuple[InhibitionRule, ...]:
    return load_inhibition_rules(path)


def load_configured_inhibition_rules() -> tuple[InhibitionRule, ...]:
    return _cached_rules(str(default_inhibition_rules_path()))
