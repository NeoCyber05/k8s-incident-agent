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


@dataclass(frozen=True)
class ActionCapability:
    name: str
    requires_write: bool = False
    description: str = ""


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
            requires_write = bool(
                spec.get("requires_write", spec.get("write", spec.get("mutates", False)))
            )
            capabilities[name] = ActionCapability(
                name=name,
                requires_write=requires_write,
                description=str(spec.get("description", "")),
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
        return replace(action, requires_write=capability.requires_write)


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
