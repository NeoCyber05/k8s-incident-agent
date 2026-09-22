import uuid
from datetime import datetime, timezone
from typing import Generic, TypeVar
from pydantic import BaseModel, Field

T = TypeVar("T")


def generate_event_id() -> str:
    """Generate sortable UUID-based ID."""
    return str(uuid.uuid4())


class EventEnvelope(BaseModel, Generic[T]):
    event_id: str = Field(default_factory=generate_event_id)
    event_type: str = Field(..., description="Canonical event name (e.g. alerts.normalized.v1)")
    schema_version: str = Field(default="1.0", description="Contract version")
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Timezone-aware event creation timestamp",
    )
    organization_id: str = Field(default="default-org", description="Tenant / organization ID")
    partition_key: str = Field(..., description="Kafka partition key (e.g. fingerprint or alert_id)")
    data: T = Field(..., description="Event payload")
