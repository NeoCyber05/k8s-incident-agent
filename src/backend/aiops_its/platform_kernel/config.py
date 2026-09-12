import re

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENVIRONMENT: str = "development"
    DATABASE_URL: str = "postgresql+asyncpg://aiops_its:aiops_its_secret@localhost:5432/aiops_its"
    DATABASE_SYNC_URL: str = "postgresql://aiops_its:aiops_its_secret@localhost:5432/aiops_its"

    PROMETHEUS_URL: str = "http://localhost:9090"
    LOKI_URL: str = "http://localhost:3100"
    LOG_PROFILES_PATH: str | None = None
    LOG_PATTERNS_PATH: str | None = None
    LAB_SUITES_PATH: str | None = None
    LAB_APPLICATIONS_PATH: str | None = None
    TELEMETRY_SOURCES_PATH: str | None = None
    METRIC_QUERIES_PATH: str | None = None
    SERVICE_CATALOG_PATH: str | None = None
    SIGNAL_FAMILIES_PATH: str | None = None
    RCA_USE_LANGGRAPH: bool = False
    AGENT_SKILL_ACTIVATION: bool = False
    AGENT_SKILLS_ROOT: str | None = None
    AGENT_SKILL_POLICY_PATH: str | None = None
    INTEGRATION_MARKETPLACE_ENABLED: bool = False
    PROVIDER_GATEWAY_ENABLED: bool = False
    PROVIDER_RUNNER_TOKEN: str = "aiops-its-provider-runner-local"

    WEBHOOK_SECRET: str = "aiops-its-webhook-secret-local"
    INTEGRATIONS_ADMIN_TOKEN: str = "aiops-its-integrations-admin-local"
    ACTIONS_OPERATOR_TOKEN: str = "aiops-its-actions-operator-local"
    ACTION_RUNNER_TOKEN: str = "aiops-its-action-runner-local"
    ACTION_RUNNER_URL: str = "http://aiops-its-action-runner:8020"
    SAMPLE_SERVICE_URL: str = "http://sample-service:8000"
    AIOPSLAB_RUNTIME_URL: str = "http://aiopslab-runtime:1818"

    # LLM Settings (LiteLLM provider agnostic)
    LLM_API_KEY: str = "fake-key"
    LLM_MODEL: str = "gemini/gemini-2.0-flash"
    LLM_BASE_URL: str | None = None
    LLM_TIMEOUT_SECONDS: float = 30.0

    # Telegram Settings
    TELEGRAM_BOT_TOKEN: str = "fake-bot-token"
    TELEGRAM_CHAT_ID: str = "fake-chat-id"
    TELEGRAM_API_BASE_URL: str = "https://api.telegram.org"
    TELEGRAM_WEBHOOK_URL: str | None = None
    TELEGRAM_WEBHOOK_SECRET: str = ""
    TELEGRAM_ALLOWED_CHAT_IDS: str = ""
    TELEGRAM_ALLOWED_USER_IDS: str = ""
    TELEGRAM_CHAT_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    TELEGRAM_CHAT_POLL_INTERVAL_SECONDS: float = Field(default=1.0, gt=0, le=60)

    @field_validator("TELEGRAM_ALLOWED_CHAT_IDS", "TELEGRAM_ALLOWED_USER_IDS")
    @classmethod
    def validate_telegram_id_list(cls, value: str) -> str:
        try:
            cls._parse_telegram_ids(value)
        except ValueError as exc:
            raise ValueError("Telegram allowlists must contain comma-separated numeric IDs") from exc
        return value

    @field_validator("TELEGRAM_WEBHOOK_SECRET")
    @classmethod
    def validate_telegram_webhook_secret(cls, value: str) -> str:
        if value and not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value):
            raise ValueError("Telegram webhook secret contains unsupported characters")
        return value

    @field_validator("TELEGRAM_WEBHOOK_URL")
    @classmethod
    def validate_telegram_webhook_url(cls, value: str | None) -> str | None:
        if value and not value.startswith("https://"):
            raise ValueError("Telegram webhook URL must use HTTPS")
        return value

    @staticmethod
    def _parse_telegram_ids(value: str) -> frozenset[int]:
        return frozenset(int(item.strip()) for item in value.split(",") if item.strip())

    @property
    def telegram_allowed_chat_ids(self) -> frozenset[int]:
        return self._parse_telegram_ids(self.TELEGRAM_ALLOWED_CHAT_IDS)

    @property
    def telegram_allowed_user_ids(self) -> frozenset[int]:
        return self._parse_telegram_ids(self.TELEGRAM_ALLOWED_USER_IDS)

    # Provider-neutral on-call gateway. Kept opt-in so local deployments do
    # not emit incidents until a webhook and routing policy are configured.
    ONCALL_ENABLED: bool = False
    ONCALL_WEBHOOK_URL: str | None = None
    ONCALL_TIMEOUT_SECONDS: float = 5.0

    # UI Settings
    UI_BASE_URL: str = "http://localhost:3000"


settings = Settings()
