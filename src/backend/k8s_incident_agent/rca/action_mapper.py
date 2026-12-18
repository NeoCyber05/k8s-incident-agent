"""Map RCA suggested actions to registered executable action references."""

from __future__ import annotations

from typing import Any, Mapping

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.registry import ActionNotRegistered, ActionRegistry, build_default_action_registry


class ActionMapper:
    def __init__(self, registry: ActionRegistry | None = None) -> None:
        self.registry = registry or build_default_action_registry()

    def map(self, suggestion: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        mapped = {
            key: suggestion[key]
            for key in ("action", "reason", "risk", "priority")
            if key in suggestion
        }
        tool = suggestion.get("tool")
        if not isinstance(tool, Mapping) or "name" not in tool:
            return mapped
        try:
            definition = self.registry.get(str(tool["name"]))
            arguments = definition.arguments_schema.model_validate(dict(tool.get("arguments") or {}))
            target = _target_from_context(context or {}, tool)
        except (ActionNotRegistered, Exception):
            return mapped
        mapped["executable_action"] = {
            "name": definition.name,
            "version": definition.version,
            "target": target.model_dump(mode="json"),
            "arguments": arguments.model_dump(),
        }
        return mapped


def _target_from_context(context: Mapping[str, Any], tool: Mapping[str, Any]) -> TargetRef:
    raw = tool.get("target") if isinstance(tool.get("target"), Mapping) else context
    return TargetRef(
        cluster=str(raw.get("cluster") or context.get("cluster") or "primary"),
        namespace=str(raw.get("namespace") or context.get("namespace") or "default"),
        resource_kind=str(raw.get("resource_kind") or context.get("resource_kind") or "Deployment"),
        resource_name=str(raw.get("resource_name") or context.get("resource_name") or context.get("workload") or "unknown"),
        resource_uid=raw.get("resource_uid") if isinstance(raw.get("resource_uid"), str) else None,
    )
