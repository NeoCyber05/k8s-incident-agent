from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENVIRONMENT: str = "development"
    DATABASE_URL: str = "postgresql+asyncpg://vietops:vietops_secret@localhost:5432/vietops"
    DATABASE_SYNC_URL: str = "postgresql://vietops:vietops_secret@localhost:5432/vietops"

    PROMETHEUS_URL: str = "http://localhost:9090"
    LOKI_URL: str = "http://localhost:3100"
    LOG_PROFILES_PATH: str | None = None

    WEBHOOK_SECRET: str = "vietops-webhook-secret-local"

    # LLM Settings (LiteLLM provider agnostic)
    LLM_API_KEY: str = "fake-key"
    LLM_MODEL: str = "gemini/gemini-2.0-flash"
    LLM_BASE_URL: str | None = None
    LLM_TIMEOUT_SECONDS: float = 30.0

    # Telegram Settings
    TELEGRAM_BOT_TOKEN: str = "fake-bot-token"
    TELEGRAM_CHAT_ID: str = "fake-chat-id"

    # UI Settings
    UI_BASE_URL: str = "http://localhost:3000"


settings = Settings()
