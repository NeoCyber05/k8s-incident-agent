"""Small, runtime-neutral contracts for agent findings."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentFinding:
    """A specialist observation that can be audited back to evidence IDs."""

    agent: str
    summary: str
    evidence_ids: tuple[str, ...] = ()
    confidence: float = 0.0
    limitations: tuple[str, ...] = ()
    attributes: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
