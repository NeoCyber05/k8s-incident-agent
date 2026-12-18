from datetime import datetime, timezone
from pydantic import BaseModel
from k8s_incident_agent.platform_kernel.events import EventEnvelope


class SampleData(BaseModel):
    name: str
    count: int


def test_event_envelope_creation_and_serialization():
    now = datetime.now(timezone.utc)
    data = SampleData(name="test", count=42)
    envelope = EventEnvelope[SampleData](
        event_type="sample.event.v1",
        data=data,
        timestamp=now,
        organization_id="default-org",
        partition_key="test-key",
    )

    assert envelope.event_id is not None
    assert len(envelope.event_id) > 0
    assert envelope.schema_version == "1.0"
    assert envelope.timestamp.tzinfo is not None
    assert envelope.timestamp.tzinfo == timezone.utc

    # Test serialization roundtrip
    json_str = envelope.model_dump_json()
    restored = EventEnvelope[SampleData].model_validate_json(json_str)
    assert restored.event_id == envelope.event_id
    assert restored.event_type == "sample.event.v1"
    assert restored.data.name == "test"
    assert restored.data.count == 42
