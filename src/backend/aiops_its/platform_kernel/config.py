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
    INTEGRATION_MARKETPLACE_ENABLED: bool = False
    PROVIDER_GATEWAY_ENABLED: bool = False
    PROVIDER_RUNNER_TOKEN: str = "aiops-its-provider-runner-local"

    WEBHOOK_SECRET: str = "aiops-its-webhook-secret-local"
    INTEGRATIONS_ADMIN_TOKEN: str = "aiops-its-integrations-admin-local"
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

    # Provider-neutral on-call gateway. Kept opt-in so local deployments do
    # not emit incidents until a webhook and routing policy are configured.
    ONCALL_ENABLED: bool = False
    ONCALL_WEBHOOK_URL: str | None = None
    ONCALL_TIMEOUT_SECONDS: float = 5.0

    # UI Settings
    UI_BASE_URL: str = "http://localhost:3000"


settings = Settings()
