"""Safe AIOpsLab action protocol handling.

AIOpsLab expects one fenced action per ``get_action`` response. This module
parses that small language with ``ast`` and ``literal_eval``; it never uses
``eval`` and never imports production tools or executes benchmark actions.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
import re
from collections.abc import Mapping
from typing import Any


class BenchmarkProtocolError(ValueError):
    """Raised when an adapter response violates the benchmark contract."""


_ACTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FENCED_BLOCK_RE = re.compile(r"```(?:python|py)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_ALWAYS_APPROVAL_ACTIONS = frozenset({"exec_shell", "submit"})
_READ_ACTIONS = frozenset(
    {
        "get_logs",
        "get_metrics",
        "get_traces",
        "get_available_actions",
        "get_microservice_operations",
    }
)
_DETECTION_VALUES = frozenset({"Yes", "No"})
_ANALYSIS_SYSTEM_LEVELS = frozenset(
    {"Hardware", "Operating System", "Virtualization", "Application"}
)
_ANALYSIS_FAULT_TYPES = frozenset(
    {
        "Misconfiguration",
        "Code Defect",
        "Authentication Issue",
        "Network/Storage Issue",
        "Operation Error",
        "Dependency Problem",
    }
)


@dataclass(frozen=True)
class ActionCapability:
    name: str
    requires_write: bool = False
    requires_approval: bool = False
    description: str = ""


@dataclass(frozen=True)
class BenchmarkActionClassification:
    requires_approval: bool
    allowed: bool = True
    code: str | None = None


@dataclass(frozen=True)
class BenchmarkAction:
    name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    requires_write: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _ACTION_NAME_RE.fullmatch(self.name):
            raise BenchmarkProtocolError(f"Invalid benchmark action name: {self.name!r}")
        if not isinstance(self.args, tuple):
            object.__setattr__(self, "args", tuple(self.args))
        if not isinstance(self.kwargs, dict):
            object.__setattr__(self, "kwargs", dict(self.kwargs))

    def render_call(self) -> str:
        arguments = [*(repr(value) for value in self.args)]
        arguments.extend(f"{key}={value!r}" for key, value in self.kwargs.items())
        return f"{self.name}({', '.join(arguments)})"


@dataclass(frozen=True)
class BenchmarkCapabilities:
    actions: dict[str, ActionCapability] = field(default_factory=dict)
    allow_write: bool = False

    @classmethod
    def from_advertised(
        cls,
        available_actions: Mapping[str, Any] | list[str] | tuple[str, ...] | set[str],
        *,
        allow_write: bool = False,
    ) -> "BenchmarkCapabilities":
        if isinstance(available_actions, Mapping):
            entries = available_actions.items()
        else:
            entries = ((name, {}) for name in available_actions)

        capabilities: dict[str, ActionCapability] = {}
        for name, raw_spec in entries:
            if not isinstance(name, str) or not _ACTION_NAME_RE.fullmatch(name):
                raise BenchmarkProtocolError(f"Invalid advertised action name: {name!r}")
            spec = raw_spec if isinstance(raw_spec, Mapping) else {}
            description = (
                str(raw_spec)
                if isinstance(raw_spec, str)
                else str(spec.get("description", ""))
            )
            requires_write = bool(
                spec.get("requires_write", spec.get("write", spec.get("mutates", False)))
            )
            capabilities[name] = ActionCapability(
                name=name,
                requires_write=requires_write,
                requires_approval=_requires_approval(name, spec),
                description=description,
            )
        return cls(actions=capabilities, allow_write=allow_write)

    def validate(self, action: BenchmarkAction) -> BenchmarkAction:
        capability = self.actions.get(action.name)
        if capability is None:
            raise BenchmarkProtocolError(
                f"Action {action.name!r} is not advertised by the current AIOpsLab task"
            )
        if capability.requires_write and not self.allow_write:
            raise BenchmarkProtocolError(
                f"Benchmark write action {action.name!r} is disabled for this adapter"
            )
        return replace(
            action,
            requires_write=capability.requires_write,
        )


def _requires_approval(name: str, spec: Mapping[str, Any]) -> bool:
    action_type = str(spec.get("action_type") or spec.get("type") or "").lower()
    if name in _ALWAYS_APPROVAL_ACTIONS or action_type in {"write", "submit"}:
        return True
    if action_type == "read" or spec.get("read") is True or name in _READ_ACTIONS:
        return False
    if name.startswith("get_"):
        return False
    return True


def classify_benchmark_action(
    family: str,
    action: BenchmarkAction,
    *,
    advertised_components: list[str] | tuple[str, ...] | set[str] | None = None,
    verified: bool = False,
) -> BenchmarkActionClassification:
    if action.name in _ALWAYS_APPROVAL_ACTIONS or action.requires_write:
        requires_approval = True
    else:
        requires_approval = _requires_approval(action.name, {})
    if action.name != "submit":
        return BenchmarkActionClassification(requires_approval=requires_approval)
    if family not in {"detection", "localization", "analysis", "mitigation"}:
        return BenchmarkActionClassification(requires_approval=True)
    _validate_submission(
        family, action, advertised_components=advertised_components, verified=verified
    )
    return BenchmarkActionClassification(requires_approval=True)


def _validate_submission(
    family: str,
    action: BenchmarkAction,
    *,
    advertised_components: list[str] | tuple[str, ...] | set[str] | None,
    verified: bool,
) -> None:
    if family == "detection":
        if len(action.args) != 1 or action.kwargs or action.args[0] not in _DETECTION_VALUES:
            raise BenchmarkProtocolError("detection submit requires exactly 'Yes' or 'No'")
        return
    if family == "localization":
        if len(action.args) != 1 or action.kwargs or not isinstance(action.args[0], list):
            raise BenchmarkProtocolError("localization submit requires a list of component names")
        allowed = set(advertised_components or ())
        unknown = [item for item in action.args[0] if item not in allowed]
        if not action.args[0] or unknown:
            raise BenchmarkProtocolError("localization submit contains unknown component names")
        return
    if family == "analysis":
        payload = action.args[0] if len(action.args) == 1 else action.kwargs
        if not isinstance(payload, dict):
            raise BenchmarkProtocolError("analysis submit requires system_level and fault_type")
        if payload.get("system_level") not in _ANALYSIS_SYSTEM_LEVELS:
            raise BenchmarkProtocolError("analysis submit has an invalid system_level")
        if payload.get("fault_type") not in _ANALYSIS_FAULT_TYPES:
            raise BenchmarkProtocolError("analysis submit has an invalid fault_type")
        return
    if family == "mitigation":
        if action.args or action.kwargs:
            raise BenchmarkProtocolError("mitigation submit does not take parameters")
        if not verified:
            raise BenchmarkProtocolError("mitigation submit requires observed verification")
        return
    raise BenchmarkProtocolError(f"unsupported benchmark task family {family!r}")


def _literal(node: ast.AST, field_name: str) -> Any:
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError) as exc:
        raise BenchmarkProtocolError(f"Action {field_name} must be a literal value") from exc
    if isinstance(value, (str, int, float, bool, type(None), list, tuple, dict)):
        return value
    raise BenchmarkProtocolError(f"Action {field_name} contains an unsupported value")


def parse_fenced_action(
    response: str,
    capabilities: BenchmarkCapabilities | None = None,
) -> BenchmarkAction:
    """Parse exactly one fenced function-call action from an agent response."""
    if not isinstance(response, str):
        raise BenchmarkProtocolError("Benchmark response must be a string")
    blocks = _FENCED_BLOCK_RE.findall(response)
    if len(blocks) != 1:
        raise BenchmarkProtocolError("Benchmark response must contain exactly one fenced code block")

    try:
        module = ast.parse(blocks[0].strip(), mode="exec")
    except SyntaxError as exc:
        raise BenchmarkProtocolError(f"Invalid benchmark action syntax: {exc.msg}") from exc
    if len(module.body) != 1 or not isinstance(module.body[0], ast.Expr):
        raise BenchmarkProtocolError("The fenced block must contain exactly one action call")
    call = module.body[0].value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
        raise BenchmarkProtocolError("The fenced block must contain one simple action call")
    if any(keyword.arg is None for keyword in call.keywords):
        raise BenchmarkProtocolError("**kwargs are not allowed in benchmark actions")

    action = BenchmarkAction(
        name=call.func.id,
        args=tuple(_literal(node, "argument") for node in call.args),
        kwargs={
            keyword.arg: _literal(keyword.value, f"keyword {keyword.arg}")
            for keyword in call.keywords
        },
    )
    return capabilities.validate(action) if capabilities is not None else action


def format_fenced_action(action: BenchmarkAction) -> str:
    """Render the exact one-block response expected by AIOpsLab."""
    return f"```\n{action.render_call()}\n```"
