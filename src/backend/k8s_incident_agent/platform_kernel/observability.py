import logging
import sys
from datetime import datetime, timezone
import json
from typing import Any, Dict


class JSONLogFormatter(logging.Formatter):
    def __init__(self, service_name: str = "k8s-incident-agent-platform", environment: str = "development"):
        super().__init__()
        self.service_name = service_name
        self.environment = environment

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "environment": self.environment,
            "logger": record.name,
            "message": record.getMessage(),
        }

        for attr in (
            "request_id",
            "trace_id",
            "alert_id",
            "run_id",
            "event_id",
            "error_type",
            "work_id",
            "attempt",
            "claimed_by",
            "phase",
            "kind",
            "result",
        ):
            if hasattr(record, attr):
                payload[attr] = getattr(record, attr)

        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        if record.exc_text:
            payload["exception"] = redact_diagnostics(record.exc_text)

        return json.dumps(payload)


def redact_diagnostics(text: Any) -> str:
    """Redact tokens, credentials, DSN passwords, and sensitive bodies from diagnostic strings."""
    if text is None:
        return ""
    val = str(text)
    try:
        from k8s_incident_agent.platform_kernel.config import settings

        if getattr(settings, "TELEGRAM_BOT_TOKEN", None) and settings.TELEGRAM_BOT_TOKEN != "fake-bot-token":
            val = val.replace(settings.TELEGRAM_BOT_TOKEN, "[REDACTED_TOKEN]")
        if getattr(settings, "LLM_API_KEY", None) and settings.LLM_API_KEY != "fake-key":
            val = val.replace(settings.LLM_API_KEY, "[REDACTED_KEY]")
        if getattr(settings, "WEBHOOK_SECRET", None):
            val = val.replace(settings.WEBHOOK_SECRET, "[REDACTED_SECRET]")
    except Exception:
        pass

    import re

    val = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "[REDACTED_TELEGRAM_TOKEN]", val)
    val = re.sub(r"://([^:]+):([^@]+)@", r"://\1:[REDACTED]@", val)
    val = re.sub(r"(Bearer\s+)[A-Za-z0-9_\-\.]+", r"\1[REDACTED]", val)
    val = re.sub(r"\bsk-[A-Za-z0-9_\-]{8,}", "[REDACTED_KEY]", val)
    return val



def get_logger(name: str = "k8s-incident-agent") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JSONLogFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger
