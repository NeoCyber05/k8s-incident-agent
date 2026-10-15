import math
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENVIRONMENT: str = "development"
    RCA_ENGINE: Literal["legacy", "gala_plus"] = "legacy"
    GALA_SHADOW_ENABLED: bool = False
    GALA_SHADOW_TARGET_IDS: str = ""

    # Graph-augmented RCA algorithm settings. The immutable GalaConfig copies
    # these values and applies the cross-field constraints before use.
    GALA_TOP_K: int = Field(default=3, ge=1, le=3)
    GALA_PRUNING_THRESHOLD: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    GALA_NEIGHBOR_BATCH_SIZE: int = Field(default=2, ge=1)
    GALA_AGENT_CONCURRENCY: int = Field(default=3, ge=1, le=3)
    GALA_RWR_ALPHA: float = Field(default=0.15, gt=0, le=1, allow_inf_nan=False)
    GALA_RWR_TOLERANCE: float = Field(default=1e-8, gt=0, allow_inf_nan=False)
    GALA_RWR_MAX_ITERATIONS: int = Field(default=100, ge=1)
    GALA_RWR_MASS_TOLERANCE: float = Field(default=1e-12, gt=0, allow_inf_nan=False)
    GALA_INVESTIGATION_MODE: Literal["direct_synthesis", "graph_investigator"] = "direct_synthesis"
    GALA_MAX_NULL_RATIO: float = 0.2
    GALA_MODALITY_WEIGHTS: dict[str, float] = Field(
        default_factory=lambda: {"fcadl": 0.5, "strix": 0.5}
    )
    GALA_GRAPH_DEPTH: int = Field(default=2, ge=0, le=5)
    GALA_GRAPH_DEPTH_MAX: int = Field(default=5, ge=1, le=5)
    GALA_GRAPH_FRESHNESS_SECONDS: int = Field(default=300, ge=1)
    GALA_GRAPH_NODE_CAP: int = Field(default=200, ge=3)
    GALA_GRAPH_EDGE_CAP: int = Field(default=1_000, ge=1)
    GALA_MAX_INVESTIGATED_NODES: int = Field(default=12, ge=1)
    GALA_LATENCY_FLOOR_MS: float = Field(default=0.001, gt=0, allow_inf_nan=False)
    GALA_STRIX_MIN_SAMPLES: int = Field(default=5, ge=1)
    GALA_PAGERANK_DAMPING: float = Field(default=0.85, gt=0, lt=1, allow_inf_nan=False)
    GALA_PAGERANK_TOLERANCE: float = Field(default=1e-8, gt=0, allow_inf_nan=False)
    GALA_PAGERANK_MAX_ITERATIONS: int = Field(default=100, ge=1)
    GALA_DIAGNOSTIC_DELTA_SECONDS: int = Field(default=600, ge=1)
    GALA_TRACE_SPAN_CAP_PER_SERVICE: int = Field(default=100, ge=1)
    GALA_DIAGNOSTIC_PROMPT_TOKEN_CAP: int = Field(default=4_000, ge=1)
    GALA_INVESTIGATOR_ATTEMPTS: int = Field(default=2, ge=1)
    GALA_SYNTHESIS_ATTEMPTS: int = Field(default=2, ge=1)
    GALA_REMEDIATION_ATTEMPTS: int = Field(default=2, ge=1)
    GALA_LLM_TIMEOUT_SECONDS: float = Field(default=30, gt=0, allow_inf_nan=False)
    GALA_PER_BRANCH_TIMEOUT_SECONDS: float = Field(default=120, gt=0, allow_inf_nan=False)
    GALA_WHOLE_RUN_TIMEOUT_SECONDS: float = Field(default=240, gt=0, le=300, allow_inf_nan=False)
    GALA_MAX_TOTAL_TOKENS: int = Field(default=80_000, ge=1)
    GALA_PRODUCTION_TEMPERATURE: float = Field(default=0.0, ge=0, le=2, allow_inf_nan=False)
    GALA_AGENT_MAX_STEPS_PER_SERVICE: int = Field(default=4, ge=1, le=10)
    GALA_AGENT_TOOL_TIMEOUT_SECONDS: float = Field(default=20, gt=0, allow_inf_nan=False)
    GALA_AGENT_RECURSION_LIMIT: int = Field(default=200, ge=10)

    DATABASE_URL: str = "postgresql+asyncpg://aiops_its:aiops_its_secret@localhost:5432/aiops_its"
    DATABASE_SYNC_URL: str = "postgresql://aiops_its:aiops_its_secret@localhost:5432/aiops_its"

    # MongoDB operational data platform
    # (docs/superpowers/specs/2026-10-08-mongodb-operational-data-platform-design.md).
    MONGODB_URI: str = (
        "mongodb://aiops_its:aiops_its_secret@localhost:27017/?directConnection=true&authSource=admin"
    )
    MONGODB_DATABASE: str = "aiops_its"
    MONGODB_SERVER_SELECTION_TIMEOUT_MS: int = Field(default=5000, ge=100, le=60000)
    # ITS telemetry history (time series collection its_telemetry).
    ITS_TELEMETRY_TTL_SECONDS: int = Field(default=7 * 24 * 3600, ge=3600)
    ITS_TELEMETRY_INGEST_TOKEN: str = ""

    # PostgreSQL LISTEN/NOTIFY wake hints for durable work queues (not a broker).
    WORK_WAKE_CHANNEL: str = "aiops_work_available"
    LIVE_EVENT_CHANNEL: str = "aiops_live_events"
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
    # Global Alertmanager used by IoT lab readiness checks. Cloud scenarios read
    # a per-telemetry-source alertmanager_url from config/lab/telemetry_sources.yaml
    # instead; IoT has no telemetry-source catalog, so it needs this global default.
    LAB_ALERTMANAGER_URL: str = "http://alertmanager:9093"
    LOKI_URL: str = "http://localhost:3100"
    TEMPO_URL: str = "http://localhost:3200"
    TRACE_EVIDENCE_ENABLED: bool = False
    LOG_PROFILES_PATH: str | None = None
    # Reload operator log profiles from MongoDB (change stream, polling fallback).
    LOG_PROFILE_WATCH_ENABLED: bool = True
    # Addresses shown in log-format connection snippets; they must be reachable by the log source.
    LOG_INGEST_LOKI_PUSH_URL: str = "http://localhost:3100/loki/api/v1/push"
    LOG_INGEST_OTLP_HTTP_URL: str = "http://localhost:4318"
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
    # Base64 of 32 random bytes; encrypts the API key saved from the UI.
    # Empty = derive a local-only key from INTEGRATIONS_ADMIN_TOKEN.
    LLM_SECRET_KEY: str = ""
    LLM_GATEWAY_BASE_URL: str = "https://stream-netmind.viettel.vn/aigw/ai/v1"
    # Seconds a worker reuses the DB-stored LLM connection before re-reading it.
    LLM_CONFIG_CACHE_SECONDS: float = Field(default=5.0, ge=0, le=300)

    # Local embedding model (runbook hybrid search). Off by default: no new
    # dependency is assumed to be running until an operator opts in. Points
    # at an Ollama-style OpenAI-compatible endpoint; kept separate from LLM_*
    # since this is a text-embedding model, not a chat model.
    RUNBOOKS_HYBRID_SEARCH_ENABLED: bool = False
    EMBEDDING_MODEL: str = "ollama/embeddinggemma"
    EMBEDDING_BASE_URL: str | None = "http://localhost:11434"
    EMBEDDING_API_KEY: str | None = None
    EMBEDDING_TIMEOUT_SECONDS: float = 10.0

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

    @field_validator("WORK_WAKE_CHANNEL", "LIVE_EVENT_CHANNEL")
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

    @field_validator("GALA_MODALITY_WEIGHTS")
    @classmethod
    def validate_gala_modality_weights(cls, value: dict[str, float]) -> dict[str, float]:
        allowed = {"fcadl", "strix", "baro"}
        if "fcadl" not in value or not set(value).issubset(allowed):
            raise ValueError("GALA_MODALITY_WEIGHTS must contain fcadl and optionally strix")
        if any(not math.isfinite(weight) or weight <= 0 for weight in value.values()):
            raise ValueError("GALA_MODALITY_WEIGHTS values must be finite and positive")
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

    def gala_shadow_enabled_for(self, canonical_target_id: str) -> bool:
        if not self.GALA_SHADOW_ENABLED or not canonical_target_id:
            return False
        targets = {target.strip() for target in self.GALA_SHADOW_TARGET_IDS.split(",") if target.strip()}
        return canonical_target_id in targets


    # Provider-neutral on-call gateway. Kept opt-in so local deployments do
    # not emit incidents until a webhook and routing policy are configured.
    ONCALL_ENABLED: bool = False
    ONCALL_WEBHOOK_URL: str | None = None
    ONCALL_TIMEOUT_SECONDS: float = 5.0

    # ITS / IoT field-device module. Opt-in so the generic alert-to-RCA flow is
    # unchanged unless the topology-aware correlation is explicitly enabled.
    ITS_MODULE_ENABLED: bool = False
    ITS_TOPOLOGY_PATH: str | None = None
    ITS_CORRIDORS_PATH: str | None = None
    ITS_INHIBITION_RULES_PATH: str | None = None
    ITS_SYMPTOM_PROMOTION_GRACE_SECONDS: int = Field(default=60, ge=0, le=86400)
    ITS_SIMULATOR_URL: str = "http://its-simulator:9106"
    # Field gateway for sites with telemetry_source: real (same API as the simulator).
    ITS_FIELD_GATEWAY_URL: str = "http://its-field-gateway:9108"
    # "yaml": topology comes from ITS_TOPOLOGY_PATH only (tests, offline tools).
    # "db": topology comes from the MongoDB its_inventory collection, editable via the API.
    ITS_INVENTORY_BACKEND: Literal["yaml", "db"] = "yaml"
    # Bearer token for inventory writes; empty disables all writes.
    ITS_INVENTORY_ADMIN_TOKEN: str = ""
    # Closed-loop verification of ITS field actions. Must stay below the
    # 60s execution lease in ActionWorker so a slow verify is never re-claimed.
    ITS_ACTION_VERIFY_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0, le=55)
    ITS_ACTION_VERIFY_INTERVAL_SECONDS: float = Field(default=5.0, gt=0, le=30)

    # UI Settings
    UI_BASE_URL: str = "http://localhost:3000"

    # Chat Session Maintenance Settings
    CHAT_SESSION_MAINTENANCE_LEASE_SECONDS: int = Field(default=300, ge=1, le=86400)
    CHAT_SESSION_TITLE_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    CHAT_SESSION_TITLE_RETRY_SECONDS: int = Field(default=30, ge=1, le=3600)
    CHAT_SESSION_MAINTENANCE_POLL_INTERVAL_SECONDS: float = Field(default=15.0, ge=0.5, le=300.0)

    # ITS smart alerting worker (design doc docs/superpowers/specs/
    # 2026-10-07-its-smart-alerting-design.md, Task 8). V1 is a single
    # worker; DB lease fencing still protects against overlap on
    # restart/deploy -- it is not a multi-worker sharding mechanism.
    SMART_ALERT_MONITORS_PATH: str = "config/its_smart_monitors.yaml"
    SMART_ALERT_TICK_INTERVAL_SECONDS: float = Field(default=60.0, gt=0, le=600)
    SMART_ALERT_LEASE_SECONDS: int = Field(default=120, ge=1, le=3600)
    SMART_ALERT_METRICS_PORT: int = Field(default=9107, ge=1024, le=65535)
    SMART_ALERT_DIAGNOSTIC_SNAPSHOT_SECONDS: float = Field(default=300.0, gt=0, le=3600)


settings = Settings()
