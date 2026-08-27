import json
from typing import Any, Dict, Optional, Protocol
import litellm

from vietops.alerts.domain import AlertRecord
from vietops.platform_kernel.config import settings
from vietops.platform_kernel.observability import get_logger
from vietops.rca.evidence import EvidenceBundle
from vietops.rca.prompts import SYSTEM_PROMPT, build_user_prompt
from vietops.rca.schemas import RcaAnalysisResult

logger = get_logger("vietops.rca.providers")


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


class LiteLlmProvider:
    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        self.model = model or settings.LLM_MODEL
        self.api_key = api_key or settings.LLM_API_KEY
        self.base_url = base_url or settings.LLM_BASE_URL
        self.timeout = timeout or settings.LLM_TIMEOUT_SECONDS

    async def analyze(self, alert: AlertRecord, bundle: EvidenceBundle, feedback: Optional[str] = None) -> RcaAnalysisResult:
        user_prompt = build_user_prompt(alert, bundle)
        if feedback:
            user_prompt += f"\n\nIMPORTANT PREVIOUS ATTEMPT FEEDBACK:\n{feedback}\nPlease fix the schema errors and ensure all cited evidence IDs exist."

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        logger.info(f"Calling LiteLLM model {self.model} for alert {alert.id}...")
        response = await litellm.acompletion(
            model=self.model,
            messages=messages,
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.timeout,
            response_format={"type": "json_object"},
        )

        content = response.choices[0].message.content
        return RcaAnalysisResult.model_validate_json(content)
