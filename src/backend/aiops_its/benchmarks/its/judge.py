"""Grade agent reasoning with ground truth visible only to the judge.

The CLI must choose a judge model different from the agent model to avoid
self-preference bias. Tests can inject a completion without calling a provider.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
import json
from typing import Any

from aiops_its.benchmarks.its.models import BenchmarkCase, JudgeScore, TaskPrediction

CRITERIA: tuple[str, ...] = (
    "task_completion", "data_retrieval_accuracy", "result_verification", "agent_sequence",
    "clarity_justification", "hallucination_check",
)
MAX_TRAJECTORY_CHARS = 12000

PROMPT = """You grade an AIOps agent that investigated an incident on a road-traffic IoT network.
Ground truth (hidden from the agent): {truth}
Agent tool trajectory (t = seconds after fault onset): {trajectory}
Agent findings: {findings}
Agent reasoning: {reasoning}

Score each criterion from 1 (worst) to 10 (best):
- task_completion: gathered enough evidence to support its conclusion
- data_retrieval_accuracy: queried the relevant devices, metrics and time ranges
- result_verification: conclusion consistent with device physics and the observed data
- agent_sequence: investigation followed the dependency graph (power/uplink/switch before blaming a device)
- clarity_justification: reasoning cites concrete observed values
- hallucination_check: 10 = every claimed device state is backed by a tool result; 1 = states invented
Reply with only JSON: {{"scores": {{criterion: integer}}, "rationale": "one paragraph"}}"""


class LlmJudge:
    def __init__(
        self, model: str, *, completion: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        if completion is None:
            import litellm

            completion = litellm.acompletion
        self.model = model
        self._completion = completion

    async def score(
        self,
        case: BenchmarkCase,
        prediction: TaskPrediction,
        trajectory: Sequence[dict[str, Any]],
    ) -> JudgeScore | None:
        truth = {
            "roots": [
                {"node": root.node, "layer": root.layer, "fault_type": root.fault_type}
                for root in case.roots
            ],
            "mitigation": vars(case.mitigation) if case.mitigation else None,
            "family": case.family,
        }
        prompt = PROMPT.format(
            truth=json.dumps(truth),
            trajectory=json.dumps(list(trajectory), default=str)[:MAX_TRAJECTORY_CHARS],
            findings=json.dumps([vars(finding) for finding in prediction.findings]),
            reasoning=prediction.reasoning or "",
        )
        response = await self._completion(
            model=self.model, messages=[{"role": "user", "content": prompt}], temperature=0.0,
        )
        try:
            content = response.choices[0].message.content
        except (AttributeError, IndexError, TypeError):
            return None
        return self._parse(content)

    def _parse(self, text: str | None) -> JudgeScore | None:
        if not isinstance(text, str):
            return None
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start:end + 1])
            raw = data["scores"]
            scores = {criterion: min(10, max(1, int(raw[criterion]))) for criterion in CRITERIA}
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OverflowError):
            return None
        return JudgeScore(
            scores=scores, overall=sum(scores.values()) / len(scores),
            rationale=str(data.get("rationale", "")), model=self.model,
        )
