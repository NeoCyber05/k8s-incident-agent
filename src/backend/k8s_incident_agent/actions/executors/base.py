"""Shared executor contracts and output redaction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from k8s_incident_agent.actions.domain import TargetRef, _jsonable

_REDACT_KEYS = {
    "authorization",
    "token",
    "access_token",
    "refresh_token",
    "password",
    "secret",
    "client_secret",
    "private_key",
    "kubeconfig",
    "api_key",
    "apikey",
    "bearer",
}


class ExecutorRejected(ValueError):
    """The executor refused the request before mutating any resource."""


class ExecutorError(RuntimeError):
    """The executor attempted an operation and could not complete it."""


@dataclass(frozen=True)
class ExecutorRequest:
    action_name: str
    action_version: str = "1"
    target: TargetRef | None = None
    arguments: Mapping[str, Any] = field(default_factory=dict)
    preconditions: Mapping[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 30.0
    session_namespace: str | None = None
    session_capabilities: tuple[str, ...] = ()
    target_id: str | None = None


@dataclass(frozen=True)
class ExecutorResult:
    changed: bool
    identity: Mapping[str, Any] = field(default_factory=dict)
    generation: int | None = None
    changed_fields: Mapping[str, Any] = field(default_factory=dict)
    resource_version_before: str | None = None
    resource_version_after: str | None = None
    output: Mapping[str, Any] = field(default_factory=dict)


class ActionExecutor(Protocol):
    async def execute(self, request: ExecutorRequest) -> ExecutorResult: ...


def redact_executor_output(value: Any, *, key: str | None = None) -> Any:
    if key is not None and _is_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {
            str(child_key): redact_executor_output(child, key=str(child_key))
            for child_key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_executor_output(item) for item in value]
    return _jsonable(value)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(token in normalized for token in _REDACT_KEYS)


def bounded_identity(
    *,
    kind: str,
    name: str,
    namespace: str,
    uid: str | None = None,
) -> dict[str, str]:
    identity = {"kind": kind, "name": name, "namespace": namespace}
    if uid:
        identity["uid"] = uid
    return identity
