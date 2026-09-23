"""Exact alias resolution into target-scoped canonical service keys."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from .models import ServiceKey


@dataclass(frozen=True)
class IdentityResolution:
    service: ServiceKey | None
    ambiguous: bool = False
    reason: str | None = None


class CanonicalIdentityResolver:
    """Resolve known service names and aliases without fuzzy matching."""

    def __init__(
        self,
        *,
        target_id: str,
        environment: str,
        namespace: str,
        aliases: Mapping[str, str | Iterable[str]] | None = None,
        service_names: Iterable[str] = (),
    ) -> None:
        self.target_id = self._required_scope_value(target_id, "target_id")
        self.environment = self._required_scope_value(environment, "environment")
        self.namespace = self._required_scope_value(namespace, "namespace")

        canonical_names = {self._required_scope_value(name, "service_name") for name in service_names}
        alias_targets: dict[str, tuple[str, ...]] = {}
        for raw_alias, raw_targets in (aliases or {}).items():
            alias = self._normalize(raw_alias)
            if not alias:
                raise ValueError("aliases must not contain blank names")
            targets = (raw_targets,) if isinstance(raw_targets, str) else tuple(raw_targets)
            names = tuple(sorted({self._required_scope_value(name, "service_name") for name in targets}))
            if not names:
                raise ValueError("each alias must map to at least one canonical service name")
            alias_targets[alias] = tuple(sorted(set(alias_targets.get(alias, ()) + names)))
            canonical_names.update(names)

        candidates: dict[str, set[str]] = {}
        for canonical_name in canonical_names:
            candidates.setdefault(self._normalize(canonical_name), set()).add(canonical_name)
        for normalized_alias, targets in alias_targets.items():
            candidates.setdefault(normalized_alias, set()).update(targets)
        self._candidates = {
            name: tuple(sorted(target_names)) for name, target_names in candidates.items()
        }

    def resolve(self, service_name: str) -> IdentityResolution:
        normalized = self._normalize(service_name)
        if not normalized:
            return IdentityResolution(None, reason="empty_service_name")

        candidates = self._candidates.get(normalized, ())
        if not candidates:
            return IdentityResolution(None, reason="unknown_service")
        if len(candidates) > 1:
            return IdentityResolution(None, ambiguous=True, reason="ambiguous_service_identity")

        return IdentityResolution(
            ServiceKey(
                target_id=self.target_id,
                environment=self.environment,
                namespace=self.namespace,
                service_name=candidates[0],
            )
        )

    @staticmethod
    def _normalize(value: object) -> str:
        return str(value or "").strip().casefold()

    @staticmethod
    def _required_scope_value(value: str, field_name: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError(f"{field_name} must not be blank")
        return normalized


__all__ = ["CanonicalIdentityResolver", "IdentityResolution"]
