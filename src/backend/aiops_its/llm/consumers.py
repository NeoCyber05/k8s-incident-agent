"""Registry of real application paths that may consume an LLM."""

CONSUMERS = (
    {"id": "assistant_chat", "purpose": "assistant", "availability": "active", "inherits_from": None},
    {"id": "session_title", "purpose": "assistant", "availability": "active", "inherits_from": None},
    {"id": "rca", "purpose": "rca", "availability": "active", "inherits_from": None},
    {"id": "rca_investigator", "purpose": "rca", "availability": "active", "inherits_from": "rca"},
    {"id": "rca_remediation", "purpose": "rca", "availability": "active", "inherits_from": "rca"},
    {"id": "autonomous_agent", "purpose": "agent", "availability": "unregistered", "inherits_from": None},
)
