"""Target allowlists, actor scopes, and constrained lab-command policy."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
import shlex

import yaml
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.domain import ActionDefinition, TargetRef

APPROVE_SCOPE = "actions:approve"
SCOPE_MISSING = "SCOPE_MISSING"
TARGET_NOT_ALLOWED = "TARGET_NOT_ALLOWED"
COMMAND_REJECTED = "COMMAND_REJECTED"

_FORBIDDEN_COMMAND_CHARS = frozenset("|&;`$><\n\r\t")
_ALLOWED_KUBECTL_VERBS = frozenset({"get", "logs", "describe", "top"})
_NAMESPACED_RESOURCES = frozenset(
    {
        "pod",
        "pods",
        "po",
        "deployment",
        "deployments",
        "deploy",
        "statefulset",
        "statefulsets",
        "sts",
        "service",
        "services",
        "svc",
        "configmap",
        "configmaps",
        "cm",
        "replicaset",
        "replicasets",
        "rs",
        "endpoint",
        "endpoints",
        "ep",
        "event",
        "events",
        "ev",
        "job",
        "jobs",
        "cronjob",
        "cronjobs",
        "cj",
    }
)
_CLUSTER_SCOPED_RESOURCES = frozenset(
    {
        "node",
        "nodes",
        "no",
        "namespace",
        "namespaces",
        "ns",
        "clusterrole",
        "clusterroles",
        "clusterrolebinding",
        "clusterrolebindings",
        "persistentvolume",
        "persistentvolumes",
        "pv",
        "storageclass",
        "storageclasses",
        "sc",
        "priorityclass",
        "priorityclasses",
        "pc",
        "runtimeclass",
        "runtimeclasses",
        "csinode",
        "csinodes",
        "csidriver",
        "csidrivers",
        "volumeattachment",
        "volumeattachments",
        "customresourcedefinition",
        "customresourcedefinitions",
        "crd",
        "crds",
        "mutatingwebhookconfiguration",
        "mutatingwebhookconfigurations",
        "validatingwebhookconfiguration",
        "validatingwebhookconfigurations",
        "apiservice",
        "apiservices",
        "certificatesigningrequest",
        "certificatesigningrequests",
        "csr",
    }
)
_KUBECTL_FLAGS_WITH_VALUE = frozenset(
    {
        "-n",
        "--namespace",
        "-c",
        "--container",
        "-o",
        "--output",
        "--tail",
        "-l",
        "--selector",
        "--limit-bytes",
        "--since",
        "--since-time",
    }
)
_KUBECTL_BOOL_FLAGS = frozenset({"--timestamps"})
_BROAD_DELETE_PROGRAMS = frozenset({"rm", "rmdir"})


class TargetAllowlist(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=128)
    cluster: str = Field(min_length=1, max_length=128)
    namespaces: tuple[str, ...] = Field(min_length=1)
    resource_kinds: tuple[str, ...] = Field(min_length=1)
    actions: tuple[str, ...] = Field(min_length=1)


class _TargetsDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    targets: tuple[TargetAllowlist, ...] = Field(min_length=1)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str | None = None
    reason: str | None = None


def _allow() -> PolicyDecision:
    return PolicyDecision(allowed=True)


def _deny(code: str, reason: str) -> PolicyDecision:
    return PolicyDecision(allowed=False, code=code, reason=reason)


def default_targets_path() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "config" / "actions" / "targets.yaml"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("config/actions/targets.yaml was not found")


def load_target_allowlist(path: str | Path | None = None) -> tuple[TargetAllowlist, ...]:
    config_path = Path(path) if path is not None else default_targets_path()
    try:
        document = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{config_path}: {exc}") from exc
    parsed = _TargetsDocument.model_validate(document)
    seen: set[str] = set()
    for target in parsed.targets:
        if target.id in seen:
            raise ValueError(f"{config_path}: duplicate target id {target.id!r}")
        seen.add(target.id)
    return parsed.targets


class ActionPolicy:
    def __init__(
        self,
        targets: Sequence[TargetAllowlist] | None = None,
        *,
        config_path: str | Path | None = None,
    ) -> None:
        self._targets = (
            tuple(targets) if targets is not None else load_target_allowlist(config_path)
        )

    def evaluate(
        self,
        definition: ActionDefinition,
        target: TargetRef,
        actor_scopes: Iterable[str],
    ) -> PolicyDecision:
        if not self._target_allows(definition, target):
            return _deny(
                TARGET_NOT_ALLOWED,
                "target cluster, namespace, kind, or action is not allowlisted",
            )
        scopes = set(actor_scopes)
        execute_scope = definition.required_authorization_scope
        if APPROVE_SCOPE not in scopes and execute_scope not in scopes:
            return _deny(
                SCOPE_MISSING,
                "actor requires actions:approve or the action execute scope",
            )
        return _allow()

    def validate_lab_command(
        self, command: str, *, session_namespace: str | None = None
    ) -> PolicyDecision:
        if not command or not command.strip():
            return _deny(COMMAND_REJECTED, "command is empty")
        if any(char in _FORBIDDEN_COMMAND_CHARS for char in command):
            return _deny(COMMAND_REJECTED, "command contains forbidden metacharacters")
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            return _deny(COMMAND_REJECTED, "command could not be parsed")
        if not tokens:
            return _deny(COMMAND_REJECTED, "command is empty")
        program = Path(tokens[0]).name.lower()
        if program.endswith(".exe"):
            program = program[:-4]
        if program in _BROAD_DELETE_PROGRAMS:
            return _deny(COMMAND_REJECTED, "broad delete commands are not allowed")
        if program != "kubectl":
            return _deny(COMMAND_REJECTED, f"program {program!r} is not allowlisted")
        return _validate_kubectl(tokens[1:], session_namespace=session_namespace)

    def _target_allows(self, definition: ActionDefinition, target: TargetRef) -> bool:
        constrained_kinds = definition.target_constraints.get("resource_kinds")
        if constrained_kinds and target.resource_kind not in constrained_kinds:
            return False
        return any(
            record.cluster == target.cluster
            and target.namespace in record.namespaces
            and target.resource_kind in record.resource_kinds
            and definition.name in record.actions
            for record in self._targets
        )


def _validate_kubectl(
    tokens: Sequence[str], *, session_namespace: str | None
) -> PolicyDecision:
    namespace: str | None = None
    positionals: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in {"-A", "--all-namespaces"}:
            return _deny(COMMAND_REJECTED, "all-namespaces queries are not allowed")
        if token.startswith("--") and "=" in token:
            name, value = token.split("=", 1)
            if name == "--namespace":
                namespace = value
                index += 1
                continue
            if name not in _KUBECTL_FLAGS_WITH_VALUE:
                return _deny(COMMAND_REJECTED, f"flag {name!r} is not allowlisted")
            index += 1
            continue
        if token in _KUBECTL_BOOL_FLAGS:
            index += 1
            continue
        if token in _KUBECTL_FLAGS_WITH_VALUE:
            if index + 1 >= len(tokens):
                return _deny(COMMAND_REJECTED, f"flag {token!r} is missing a value")
            if token in {"-n", "--namespace"}:
                namespace = tokens[index + 1]
            index += 2
            continue
        if token.startswith("-"):
            return _deny(COMMAND_REJECTED, f"flag {token!r} is not allowlisted")
        positionals.append(token)
        index += 1

    if not positionals:
        return _deny(COMMAND_REJECTED, "kubectl command is missing a verb")
    verb = positionals[0]
    if verb not in _ALLOWED_KUBECTL_VERBS:
        return _deny(COMMAND_REJECTED, f"kubectl verb {verb!r} is not allowlisted")

    resource: str | None
    if verb == "logs":
        resource = "pod"
        if len(positionals) < 2:
            return _deny(COMMAND_REJECTED, "kubectl logs requires a pod name")
    else:
        if len(positionals) < 2:
            return _deny(COMMAND_REJECTED, f"kubectl {verb} requires a resource")
        resource = positionals[1].lower()

    resource_kinds = _resource_kinds(resource)
    if not resource_kinds:
        return _deny(COMMAND_REJECTED, "kubectl command is missing a resource type")
    type_tokens = _resource_type_tokens(resource)
    scoped_type = next(
        (token for token in type_tokens if token in _CLUSTER_SCOPED_RESOURCES),
        None,
    )
    if scoped_type is not None:
        return _deny(
            COMMAND_REJECTED,
            f"cluster-scoped resource {scoped_type!r} is not allowed",
        )
    disallowed = next(
        (kind for kind in resource_kinds if kind not in _NAMESPACED_RESOURCES),
        None,
    )
    if disallowed is not None:
        return _deny(
            COMMAND_REJECTED,
            f"resource type {disallowed!r} is not an allowlisted namespaced resource",
        )
    if not namespace:
        return _deny(COMMAND_REJECTED, "namespaced kubectl commands require -n/--namespace")
    if session_namespace is None:
        return _deny(
            COMMAND_REJECTED,
            "namespaced kubectl commands require a benchmark session namespace",
        )
    if namespace != session_namespace:
        return _deny(
            COMMAND_REJECTED,
            "command namespace does not match the benchmark session namespace",
        )
    return _allow()


def _resource_kinds(resource: str) -> list[str]:
    kinds: list[str] = []
    for comma_part in resource.split(","):
        type_spec = comma_part.strip().lower()
        if not type_spec:
            continue
        kind = type_spec.split("/", 1)[0].split(".", 1)[0]
        if kind:
            kinds.append(kind)
    return kinds


def _resource_type_tokens(resource: str) -> list[str]:
    tokens: list[str] = []
    for comma_part in resource.split(","):
        for slash_part in comma_part.split("/"):
            for piece in slash_part.split("."):
                piece = piece.strip().lower()
                if piece:
                    tokens.append(piece)
    return tokens
