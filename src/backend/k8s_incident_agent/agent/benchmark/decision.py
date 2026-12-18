"""LLM decision function for the AIOpsLab benchmark adapter.

The function returns one fenced action string. The adapter graph parses and
validates it against the advertised capability set. Ground-truth answers never
enter the prompt.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from k8s_incident_agent.agent.benchmark.protocol import (
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    parse_fenced_action,
)
from k8s_incident_agent.agent.benchmark.state import BenchmarkGraphState
from k8s_incident_agent.platform_kernel.config import settings

CompleteFn = Callable[..., Awaitable[str]]

_HISTORY_TURNS = 8
_OBSERVATION_CHARS = 4000
_SKILL_CHARS = 2000


def _observe_skill_text() -> str:
    current = Path(__file__).resolve()
    for parent in current.parents:
        candidate = parent / "skills" / "aiopslab-observe" / "SKILL.md"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")[:_SKILL_CHARS]
    return ""


def _mitigate_skill_text() -> str:
    current = Path(__file__).resolve()
    for parent in current.parents:
        candidate = parent / "skills" / "aiopslab-mitigate" / "SKILL.md"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")[:_SKILL_CHARS]
    return ""


class LiteLlmBenchmarkDecision:
    """Turn an observation plus benchmark state into one fenced AIOpsLab action."""

    def __init__(
        self,
        complete: CompleteFn | None = None,
        *,
        timeout: float = 60.0,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self._complete = complete
        self.timeout = timeout
        self.model = model or settings.LLM_MODEL
        self.api_key = api_key or settings.LLM_API_KEY
        self.base_url = base_url or settings.LLM_BASE_URL

    @staticmethod
    def build_system_prompt(state: Mapping[str, Any] | BenchmarkGraphState) -> str:
        available = state.get("available_actions") or {}
        action_lines = []
        for name, spec in available.items():
            description = ""
            if isinstance(spec, Mapping):
                description = str(spec.get("description") or "")
            elif isinstance(spec, str):
                description = spec
            action_lines.append(f"- {name}: {description}".rstrip(": "))
        components = [str(item) for item in state.get("advertised_components") or [] if item]
        allow_write = bool(state.get("allow_write"))
        skill = str(state.get("skill_catalog") or "").strip()
        parts = [
            "You are the VietOps agent solving an AIOpsLab problem.",
            "Reply with exactly one markdown fenced API call and nothing else.",
            "Example:",
            "```",
            "get_logs('geo', 'test-hotel-reservation')",
            "```",
            "Do not invent telemetry. Empty observations are not a diagnosis.",
            "Use only advertised actions listed below.",
        ]
        if not allow_write:
            parts.append("Write actions are disabled.")
        problem_desc = str(state.get("problem_desc") or "").strip()
        instructions = str(state.get("instructions") or "").strip()
        if problem_desc:
            parts.extend(["", "Problem:", problem_desc])
        if instructions:
            parts.extend(["", "Instructions:", instructions])
        namespace = str(state.get("namespace") or "").strip()
        if namespace:
            parts.append(f"Namespace: {namespace}")
        if components:
            parts.append("Known components: " + ", ".join(components))
        family = str(state.get("task_family") or "").strip()
        if family:
            parts.append(f"Task family: {family}")
        if family == "mitigation":
            parts.extend([
                "",
                "Mitigation instructions:",
                "- Inspect the issue using read actions or kubectl commands via exec_shell.",
                "- Remediate the issue using exec_shell (e.g. kubectl patch, kubectl set image, etc.).",
                "- Once the fix is applied and verified, call submit() with no arguments.",
                "- Do not call submit() before executing at least one remediation exec_shell command.",
            ])
        if action_lines:
            parts.extend(["", "Advertised actions:", *action_lines])
        if skill:
            playbook_name = "Mitigate playbook:" if family == "mitigation" else "Observe playbook:"
            parts.extend(["", playbook_name, skill])
        return "\n".join(parts)

    async def __call__(self, observation: str, state: BenchmarkGraphState | Mapping[str, Any]) -> str:
        merged = dict(state)
        if not merged.get("skill_catalog"):
            family = str(merged.get("task_family") or "")
            skill = _mitigate_skill_text() if family == "mitigation" else _observe_skill_text()
            if not bool(merged.get("allow_write")):
                skill = "\n".join(
                    line for line in skill.splitlines() if "exec_shell" not in line.lower()
                )
            merged["skill_catalog"] = skill
        capabilities = BenchmarkCapabilities.from_advertised(
            merged.get("available_actions") or {},
            allow_write=bool(merged.get("allow_write")),
        )
        messages = self._messages(observation, merged)
        text = await self._complete_once(messages)
        try:
            parse_fenced_action(text, capabilities)
            return text
        except (BenchmarkProtocolError, ValueError, TypeError):
            retry_messages = [
                *messages,
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "Respond with exactly one fenced API call.",
                },
            ]
            retry = await self._complete_once(retry_messages)
            parse_fenced_action(retry, capabilities)
            return retry

    def _messages(
        self,
        observation: str,
        state: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        history_lines: list[str] = []
        history = list(state.get("history") or [])[-_HISTORY_TURNS:]
        for item in history:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("action_name") or item.get("action") or "")
            prior = str(item.get("observation") or "")[:_OBSERVATION_CHARS]
            history_lines.append(f"prior action: {name}\nprior observation: {prior}")
        user = observation[:_OBSERVATION_CHARS]
        if history_lines:
            user = "\n\n".join([*history_lines, "Current observation:", user])
        return [
            {"role": "system", "content": self.build_system_prompt(state)},
            {"role": "user", "content": user},
        ]

    async def _complete_once(self, messages: list[dict[str, str]]) -> str:
        if self._complete is not None:
            return str(await self._complete(messages))
        import litellm

        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "api_key": self.api_key,
            "timeout": self.timeout,
        }
        if self.base_url:
            request["base_url"] = self.base_url
        response = await litellm.acompletion(**request)
        content = response.choices[0].message.content
        return str(content or "")
