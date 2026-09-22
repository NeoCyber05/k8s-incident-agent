import re

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENVIRONMENT: str = "development"
    DATABASE_URL: str = "postgresql+asyncpg://aiops_its:aiops_its_secret@localhost:5432/aiops_its"
    DATABASE_SYNC_URL: str = "postgresql://aiops_its:aiops_its_secret@localhost:5432/aiops_its"

    # PostgreSQL LISTEN/NOTIFY wake hints for durable work queues (not a broker).
    WORK_WAKE_CHANNEL: str = "aiops_work_available"
    WORK_WAKE_RECONNECT_INITIAL_SECONDS: float = Field(default=0.5, gt=0, le=60)
    WORK_WAKE_RECONNECT_MAX_SECONDS: float = Field(default=30.0, gt=0, le=300)

    # Durable work queue and worker settings
    WORK_SWEEP_INTERVAL_SECONDS: float = Field(default=30.0, gt=0, le=3600)
    RCA_WORKER_BATCH_SIZE: int = Field(default=4, ge=1, le=100)
    RCA_WORKER_CONCURRENCY: int = Field(default=2, ge=1, le=50)
    RCA_LEASE_SECONDS: int = Field(default=300, ge=1, le=86400)
    NOTIFICATION_WORKER_BATCH_SIZE: int = Field(default=20, ge=1, le=100)
    NOTIFICATION_WORKER_CONCURRENCY: int = Field(default=8, ge=1, le=50)
    NOTIFICATION_LEASE_SECONDS: int = Field(default=60, ge=1, le=86400)
    NOTIFICATION_RETRY_BASE_SECONDS: float = Field(default=2.0, gt=0, le=60)
    NOTIFICATION_RETRY_CAP_SECONDS: float = Field(default=60.0, gt=0, le=3600)
    NOTIFICATION_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=20)
    RCA_METRICS_PORT: int = Field(default=9101, ge=1024, le=65535)
    NOTIFICATION_METRICS_PORT: int = Field(default=9102, ge=1024, le=65535)

    # Incident and Chat Session settings
    INCIDENT_CLOSE_GRACE_SECONDS: int = Field(default=600, ge=0, le=86400)
    INCIDENT_USE_ALERTMANAGER_GROUP_KEY: bool = False
    CHAT_SESSION_ARCHIVE_HOURS: int = Field(default=24, ge=1, le=8760)
    CHAT_RUN_LEASE_SECONDS: int = Field(default=300, ge=1, le=86400)
    CHAT_SESSION_WORKER_BATCH_SIZE: int = Field(default=20, ge=1, le=100)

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
    TELEGRAM_ACTION_APPROVER_USER_IDS: str = ""
    TELEGRAM_ACTION_CARD_LEASE_SECONDS: int = Field(default=60, ge=1, le=3600)
    TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS: float = Field(default=1.0, gt=0, le=60)
    TELEGRAM_ACTION_CARD_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=20)
    TELEGRAM_WORKER_METRICS_PORT: int = Field(default=9103, ge=1024, le=65535)

    @field_validator("WORK_WAKE_CHANNEL")
    @classmethod
    def validate_work_wake_channel(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError("WORK_WAKE_CHANNEL must be a simple PostgreSQL identifier")
        return value

    @model_validator(mode="after")
    def validate_work_wake_reconnect_bounds(self) -> "Settings":
        if self.WORK_WAKE_RECONNECT_INITIAL_SECONDS > self.WORK_WAKE_RECONNECT_MAX_SECONDS:
            raise ValueError(
                "WORK_WAKE_RECONNECT_INITIAL_SECONDS must be <= WORK_WAKE_RECONNECT_MAX_SECONDS"
            )
        return self

    @model_validator(mode="after")
    def validate_notification_retry_bounds(self) -> "Settings":
        if self.NOTIFICATION_RETRY_BASE_SECONDS > self.NOTIFICATION_RETRY_CAP_SECONDS:
            raise ValueError(
                "NOTIFICATION_RETRY_BASE_SECONDS must be <= NOTIFICATION_RETRY_CAP_SECONDS"
            )
        return self

    @field_validator(
        "TELEGRAM_ALLOWED_CHAT_IDS",
        "TELEGRAM_ALLOWED_USER_IDS",
        "TELEGRAM_ACTION_APPROVER_USER_IDS",
    )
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

    @property
    def telegram_action_approver_user_ids(self) -> frozenset[int]:
        return self._parse_telegram_ids(self.TELEGRAM_ACTION_APPROVER_USER_IDS)


    # Provider-neutral on-call gateway. Kept opt-in so local deployments do
    # not emit incidents until a webhook and routing policy are configured.
    ONCALL_ENABLED: bool = False
    ONCALL_WEBHOOK_URL: str | None = None
    ONCALL_TIMEOUT_SECONDS: float = 5.0

    # UI Settings
    UI_BASE_URL: str = "http://localhost:3000"

    # Chat Session Maintenance Settings
    CHAT_SESSION_MAINTENANCE_LEASE_SECONDS: int = Field(default=300, ge=1, le=86400)
    CHAT_SESSION_TITLE_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    CHAT_SESSION_TITLE_RETRY_SECONDS: int = Field(default=30, ge=1, le=3600)
    CHAT_SESSION_MAINTENANCE_POLL_INTERVAL_SECONDS: float = Field(default=15.0, ge=0.5, le=300.0)


settings = Settings()
