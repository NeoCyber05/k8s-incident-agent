import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Generic, Optional, Protocol, TypeVar
import litellm
from pydantic import BaseModel

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.llm.runtime import LlmConnection, resolve_llm_for
from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, ResolvedLlm
from k8s_incident_agent.llm.execution import record_attempt, record_response
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.metrics import record_llm_usage
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.evidence import EvidenceBundle
from k8s_incident_agent.rca.prompts import SYSTEM_PROMPT, build_user_prompt
from k8s_incident_agent.rca.schemas import RcaAnalysisResult

logger = get_logger("k8s_incident_agent.rca.providers")

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class StructuredCompletion(Generic[T]):
    value: T
    input_tokens: int
    output_tokens: int


class StructuredLlmProvider(Protocol):
    async def complete_structured(
        self,
        *,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float,
        timeout_seconds: float,
    ) -> StructuredCompletion[T]: ...


class LlmProvider(Protocol):
    async def analyze(self, alert: AlertRecord, bundle: EvidenceBundle, feedback: Optional[str] = None) -> RcaAnalysisResult:
        ...


class FakeLlmProvider:
    def __init__(self, response_payload: Dict[str, Any]):
        self.response_payload = response_payload
        self.calls = 0

    async def analyze(self, alert: AlertRecord, bundle: EvidenceBundle, feedback: Optional[str] = None) -> RcaAnalysisResult:
        self.calls += 1
        if isinstance(self.response_payload, dict):
            return RcaAnalysisResult.model_validate(self.response_payload)
        raise ValueError("Invalid fake payload configured")


class FakeStructuredProvider:
    """Mock structured LLM provider for unit tests."""

    def __init__(
        self,
        confidence: float = 0.8,
        summary: str = "Test structured finding",
        canned_responses: Optional[Dict[Any, Any]] = None,
        invalid_citations: bool = False,
    ):
        self.confidence = confidence
        self.summary = summary
        self.canned_responses = canned_responses or {}
        self.invalid_citations = invalid_citations
        self.services: list[str] = []
        self.calls = 0

    async def complete_structured(
        self,
        *,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float,
        timeout_seconds: float,
    ) -> StructuredCompletion[T]:
        self.calls += 1

        if response_model in self.canned_responses:
            val = self.canned_responses[response_model]
            if isinstance(val, dict):
                return StructuredCompletion(value=response_model.model_validate(val), input_tokens=100, output_tokens=50)
            return StructuredCompletion(value=val, input_tokens=100, output_tokens=50)

        # Inspect messages for service name and allowed evidence IDs
        service_name = "unknown"
        extracted_evidence_ids: list[str] = []
        for msg in messages:
            content = msg.get("content", "")
            if "Service under investigation:" in content:
                for line in content.splitlines():
                    if "Service under investigation:" in line:
                        service_name = line.split(":", 1)[1].strip()
                        break
            elif "Primary Candidate Service:" in content:
                for line in content.splitlines():
                    if "Primary Candidate Service:" in line:
                        service_name = line.split(":", 1)[1].strip()
                        break
            elif "Top Candidates for Analysis:" in content:
                for line in content.splitlines():
                    if "Top Candidates for Analysis:" in line:
                        cands = line.split(":", 1)[1].strip().split(",")
                        if cands:
                            service_name = cands[0].strip()
                        break

            # Extract evidence IDs in prompt
            import re
            for match in re.findall(r'"(ev-[a-zA-Z0-9_\-]+)"', content):
                if not match.startswith("ev-gala-localization-") and not match.startswith("ev-invalid-"):
                    if match not in extracted_evidence_ids:
                        extracted_evidence_ids.append(match)

        if service_name != "unknown":
            self.services.append(service_name)

        valid_evidence = extracted_evidence_ids[:2] or [f"ev-metric-{service_name}"]

        model_name = response_model.__name__
        if model_name == "InvestigatorOutput":
            evidence_ids = ["ev-invalid-citation-999"] if self.invalid_citations else valid_evidence
            data = {
                "service": service_name,
                "confidence": self.confidence,
                "evidence_summary": f"Evidence summary for {service_name}",
                "causal_hypothesis": f"Root cause is within {service_name}",
                "supporting_evidence_ids": evidence_ids,
                "counter_evidence_ids": [],
                "missing_information": [],
                "next_neighbor_ids": [],
            }
            return StructuredCompletion(
                value=response_model.model_validate(data),
                input_tokens=100,
                output_tokens=50,
            )

        if model_name == "InvestigatorDecision":
            evidence_ids = ["ev-invalid-citation-999"] if self.invalid_citations else valid_evidence
            data = {
                "kind": "conclude",
                "rationale": f"Concluding on {service_name}",
                "conclusion": {
                    "service": service_name,
                    "confidence": self.confidence,
                    "evidence_summary": f"Evidence summary for {service_name}",
                    "causal_hypothesis": f"Root cause is within {service_name}",
                    "supporting_evidence_ids": evidence_ids,
                    "counter_evidence_ids": [],
                    "missing_information": [],
                    "next_neighbor_ids": [],
                },
            }
            return StructuredCompletion(
                value=response_model.model_validate(data),
                input_tokens=100,
                output_tokens=50,
            )

        if model_name == "SynthesisOutput":
            evidence_ids = ["ev-invalid-citation-999"] if self.invalid_citations else valid_evidence
            data = {
                "summary": self.summary[:500],
                "root_cause_services": [service_name] if service_name != "unknown" else ["geo"],
                "confidence": self.confidence,
                "supporting_evidence_ids": evidence_ids,
                "counter_evidence_ids": [],
            }
            return StructuredCompletion(
                value=response_model.model_validate(data),
                input_tokens=150,
                output_tokens=80,
            )

        if model_name == "DirectSynthesisOutput":
            evidence_ids = ["ev-invalid-citation-999"] if self.invalid_citations else valid_evidence
            data = {
                "summary": self.summary[:500],
                "root_causes": [
                    {
                        "rank": 1,
                        "service": service_name if service_name != "unknown" else "geo",
                        "title": f"Root cause in service {service_name}",
                        "explanation": f"Observed abnormal telemetry in {service_name}",
                        "confidence": self.confidence,
                        "evidence_ids": evidence_ids,
                        "causal_chain": [
                            {
                                "from_node": service_name,
                                "to_node": "frontend",
                                "mechanism": "Propagated latency degradation",
                                "evidence_ids": evidence_ids,
                            }
                        ] if service_name != "frontend" else [],
                    }
                ],
                "suggested_actions": [
                    {
                        "priority": 1,
                        "action": f"Restart service {service_name}",
                        "reason": f"Remediate failure in {service_name}",
                        "risk": "LOW",
                    }
                ],
                "overall_confidence": self.confidence,
            }
            return StructuredCompletion(
                value=response_model.model_validate(data),
                input_tokens=200,
                output_tokens=100,
            )

        if model_name == "RemediationOutput":
            data = {
                "suggested_actions": [f"Restart service {service_name}"],
            }
            return StructuredCompletion(
                value=response_model.model_validate(data),
                input_tokens=100,
                output_tokens=40,
            )

        # Fallback empty model validation
        return StructuredCompletion(
            value=response_model.model_validate({}),
            input_tokens=50,
            output_tokens=20,
        )


UsageCallback = Callable[[str, int, int, float], None]  # (model, input_tokens, output_tokens, seconds)


class LiteLlmProvider:
    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        on_usage: Optional[UsageCallback] = None,
        *,
        resolved: ResolvedLlm | None = None,
    ):
        # None = follow the operator-selected connection (LLM settings page).
        self.model_override = model
        self.last_model: Optional[str] = None
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.on_usage = on_usage
        self.resolved = resolved
        self.execution_snapshot: LlmExecutionSnapshot | None = resolved.snapshot if resolved else None

    @property
    def model(self) -> str:
        """Model recorded on RCA runs: the one actually called, else the pinned/env one."""
        return self.last_model or (self.resolved.snapshot.requested_model if self.resolved else None) or self.model_override or settings.LLM_MODEL

    async def _completion(self, **kwargs: Any) -> tuple[Any, int, int]:
        """One metered LiteLLM call: tokens and latency go to /metrics and the optional callback."""
        connection: LlmConnection
        if self.resolved is not None:
            connection = self.resolved.connection
        else:
            connection = await resolve_llm_for(
                model=self.model_override, api_key=self.api_key, base_url=self.base_url
            )
        self.last_model = connection.model
        kwargs.setdefault("timeout", self.timeout or connection.timeout_seconds)
        started = time.perf_counter()
        self.execution_snapshot = record_attempt(self.execution_snapshot)
        response = await litellm.acompletion(**connection.completion_kwargs(), **kwargs)
        response_model = getattr(response, "model", None)
        self.execution_snapshot = record_response(
            self.execution_snapshot, str(response_model) if response_model else None
        )
        elapsed = time.perf_counter() - started
        usage = getattr(response, "usage", None)
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
        record_llm_usage(connection.model, input_tokens, output_tokens, elapsed)
        if self.on_usage is not None:
            self.on_usage(connection.model, input_tokens, output_tokens, elapsed)
        return response, input_tokens, output_tokens

    async def analyze(self, alert: AlertRecord, bundle: EvidenceBundle, feedback: Optional[str] = None) -> RcaAnalysisResult:
        user_prompt = build_user_prompt(alert, bundle)
        if feedback:
            user_prompt += f"\n\nIMPORTANT PREVIOUS ATTEMPT FEEDBACK:\n{feedback}\nPlease fix the schema errors and ensure all cited evidence IDs exist."

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        logger.info(f"Calling LiteLLM for alert {alert.id}...")
        response, _, _ = await self._completion(
            messages=messages,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or ""
        if not content.strip():
            reasoning = getattr(response.choices[0].message, "reasoning_content", "") or ""
            content = reasoning

        try:
            # Extract JSON block if wrapped in markdown
            import re
            m = re.search(r"\{.*\}", content, re.DOTALL)
            json_str = m.group(0) if m else content
            data = json.loads(json_str)
            if isinstance(data, dict):
                # Sanitize summary
                summary = str(data.get("summary") or "Chẩn đoán nguyên nhân sự cố.")
                if len(summary) > 500:
                    summary = summary[:495] + "..."
                data["summary"] = summary

                # Sanitize suggested_actions
                sanitized_actions = []
                for idx, act in enumerate(data.get("suggested_actions") or [], start=1):
                    if not isinstance(act, dict):
                        continue
                    p = act.get("priority", idx)
                    try:
                        priority = max(1, int(p))
                    except Exception:
                        priority = idx
                    action_text = str(act.get("action") or f"Kiểm tra {alert.service}")[:295]
                    reason_text = str(act.get("reason") or "Khắc phục sự cố cảnh báo")
                    risk = str(act.get("risk") or "LOW").upper()
                    if risk not in ("LOW", "MEDIUM", "HIGH"):
                        risk = "LOW"
                    sanitized_actions.append({
                        "priority": priority,
                        "action": action_text,
                        "reason": reason_text,
                        "risk": risk,
                    })
                data["suggested_actions"] = sanitized_actions[:5]

                # Sanitize confidence
                conf = data.get("overall_confidence", 0.8)
                try:
                    data["overall_confidence"] = min(max(float(conf), 0.0), 1.0)
                except Exception:
                    data["overall_confidence"] = 0.8

                # Sanitize root_causes
                valid_ev_ids = [item.id for item in bundle.items] if bundle and bundle.items else [f"ev-{alert.id}"]
                sanitized_rcs = []
                for idx, rc in enumerate(data.get("root_causes") or [], start=1):
                    if not isinstance(rc, dict):
                        continue
                    r = rc.get("rank", idx)
                    try:
                        rank = max(1, int(r))
                    except Exception:
                        rank = idx
                    title = str(rc.get("title") or f"Sự cố tại {alert.service}")[:195]
                    explanation = str(rc.get("explanation") or f"Quan sát thấy cảnh báo bất thường.")
                    rc_conf = rc.get("confidence", 0.8)
                    try:
                        rc_confidence = min(max(float(rc_conf), 0.0), 1.0)
                    except Exception:
                        rc_confidence = 0.8

                    raw_eids = rc.get("evidence_ids")
                    eids = [str(e) for e in raw_eids] if isinstance(raw_eids, list) and raw_eids else [valid_ev_ids[0]]

                    links = []
                    for lk in rc.get("causal_chain") or []:
                        if isinstance(lk, dict):
                            links.append({
                                "from_node": str(lk.get("from_node") or "upstream")[:125],
                                "to_node": str(lk.get("to_node") or "downstream")[:125],
                                "mechanism": str(lk.get("mechanism") or "Lan truyền lỗi")[:295],
                                "evidence_ids": [str(e) for e in lk.get("evidence_ids", [])] if isinstance(lk.get("evidence_ids"), list) else [],
                            })

                    sanitized_rcs.append({
                        "rank": rank,
                        "title": title,
                        "explanation": explanation,
                        "confidence": rc_confidence,
                        "evidence_ids": eids,
                        "service": str(rc.get("service") or alert.service)[:125],
                        "causal_chain": links[:10],
                    })

                for idx, rc in enumerate(sanitized_rcs, start=1):
                    rc["rank"] = idx

                if not sanitized_rcs:
                    sanitized_rcs = [{
                        "rank": 1,
                        "title": f"Nguyên nhân gốc tại {alert.service}",
                        "explanation": f"Cảnh báo {alert.alert_name} kích hoạt.",
                        "confidence": 0.8,
                        "evidence_ids": [valid_ev_ids[0]],
                        "service": alert.service,
                        "causal_chain": [],
                    }]
                data["root_causes"] = sanitized_rcs

                return RcaAnalysisResult.model_validate(data)
        except Exception as parse_err:
            logger.warning(f"Failed to parse or validate LLM response: {parse_err}")

        return RcaAnalysisResult.model_validate_json(content)

    async def complete_structured(
        self,
        *,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float,
        timeout_seconds: float,
    ) -> StructuredCompletion[T]:
        response, input_tokens, output_tokens = await self._completion(
            messages=messages,
            timeout=timeout_seconds,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        value = response_model.model_validate_json(content)
        return StructuredCompletion(
            value=value,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
