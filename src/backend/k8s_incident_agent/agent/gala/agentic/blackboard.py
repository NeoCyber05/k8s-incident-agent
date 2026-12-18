"""Live shared investigation memory (blackboard M) for concurrent GALA+ agents.

All agents run on one asyncio event loop and no method awaits, so every
method is atomic with respect to the other agents.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Iterable

from k8s_incident_agent.rca.evidence import EvidenceItem

from ..config import GalaConfig
from ..models import InvestigationFinding, InvestigationMemory, ServiceKey


def inconclusive_finding(service: ServiceKey, reason: str) -> InvestigationFinding:
    """Finding for a visited service the agent could not conclude on (no evidence, no next neighbors)."""
    text = f"Inconclusive: {reason}"
    return InvestigationFinding(
        service=service,
        confidence=0.0,
        evidence_summary=text,
        causal_hypothesis=text,
        missing_information=(reason,),
    )


class InvestigationBlackboard:
    def __init__(self, config: GalaConfig) -> None:
        self._config = config
        self._claims: dict[ServiceKey, str] = {}
        self._findings: list[InvestigationFinding] = []
        self._evidence: dict[str, EvidenceItem] = {}
        self._evidence_ids: set[str] = set()
        self._flags: set[str] = set()
        self.input_tokens = 0
        self.output_tokens = 0

    def claim(self, service: ServiceKey, owner: str) -> bool:
        """Reserve a service for one agent; False if already taken or the node budget is spent."""
        if service in self._claims:
            return False
        if len(self._claims) >= self._config.max_investigated_nodes:
            self._flags.add("max_investigated_nodes_reached")
            return False
        self._claims[service] = owner
        return True

    def is_claimed(self, service: ServiceKey) -> bool:
        return service in self._claims

    def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    @property
    def budget_exhausted(self) -> bool:
        return self.input_tokens + self.output_tokens >= self._config.max_total_tokens

    def add_evidence(self, items: Iterable[EvidenceItem]) -> None:
        for item in items:
            self._evidence.setdefault(item.id, item)

    def add_evidence_ids(self, ids: Iterable[str]) -> None:
        self._evidence_ids.update(ids)

    @property
    def evidence_items(self) -> list[EvidenceItem]:
        return list(self._evidence.values())

    @property
    def runbook_evidence_ids(self) -> set[str]:
        return {eid for eid, item in self._evidence.items() if item.type == "RUNBOOK"}

    def record(self, finding: InvestigationFinding) -> None:
        self._findings.append(dataclasses.replace(finding, rank=len(self._findings) + 1))

    def flag(self, name: str) -> None:
        self._flags.add(name)

    def close_open_claims(self, owner: str, reason: str) -> None:
        """Give every service `owner` claimed but never concluded an inconclusive finding."""
        concluded = {f.service for f in self._findings}
        for service, claimant in list(self._claims.items()):
            if claimant == owner and service not in concluded:
                self.record(inconclusive_finding(service, reason))

    def summary(self) -> dict[str, Any]:
        """Compact view of M for agent prompts."""
        concluded = {f.service for f in self._findings}
        return {
            "findings": [
                {
                    "service": f.service.service_name,
                    "confidence": f.confidence,
                    "causal_hypothesis": f.causal_hypothesis,
                    "supporting_evidence_ids": list(f.supporting_evidence_ids),
                    "counter_evidence_ids": list(f.counter_evidence_ids),
                }
                for f in self._findings
            ],
            "in_progress": [
                {"service": service.service_name, "agent": owner}
                for service, owner in self._claims.items()
                if service not in concluded
            ],
        }

    def to_memory(self) -> InvestigationMemory:
        evidence_ids = set(self._evidence) | self._evidence_ids
        for finding in self._findings:
            evidence_ids.update(finding.supporting_evidence_ids)
            evidence_ids.update(finding.counter_evidence_ids)
        # Runbook IDs stay in evidence_items / runbook_evidence_ids but are never citable root-cause evidence.
        evidence_ids -= self.runbook_evidence_ids
        flags = set(self._flags)
        if self.budget_exhausted:
            flags.add("token_budget_exceeded")
        return InvestigationMemory(
            findings=tuple(self._findings),
            evaluated_services=tuple(self._claims),
            evidence_ids=tuple(evidence_ids),
            quality_flags=tuple(flags),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )
