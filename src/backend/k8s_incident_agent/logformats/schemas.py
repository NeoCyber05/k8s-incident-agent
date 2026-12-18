"""Request bodies and response views of the log-format API."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.logformats.preview import ProfileDraft
from k8s_incident_agent.logformats.safety import MAX_EXPRESSION_CHARS, MAX_RECORD_BYTES, MAX_RECORDS, MAX_SAMPLE_BYTES
from k8s_incident_agent.logformats.store import StoredProfile
from k8s_incident_agent.rca.log_profiles import MAX_MULTILINE_LINES, LogProfile

LOG_TYPE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
SemanticField = Literal["timestamp", "severity", "message", "event_type"]
RecordList = Annotated[
    list[Annotated[str, Field(max_length=MAX_RECORD_BYTES)]],
    Field(min_length=1, max_length=MAX_RECORDS),
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MultilineBody(Strict):
    first_line_pattern: str = Field(min_length=1, max_length=MAX_EXPRESSION_CHARS)
    max_lines: int = Field(default=200, ge=1, le=MAX_MULTILINE_LINES)


class DraftBody(Strict):
    log_type: str = Field(pattern=LOG_TYPE_PATTERN)
    parser: Literal["json", "logfmt", "regexp", "pattern", "raw"]
    parser_expression: Optional[str] = Field(default=None, max_length=MAX_EXPRESSION_CHARS)
    field_mapping: dict[SemanticField, str] = Field(default_factory=dict)
    severity_mapping: dict[str, str] = Field(default_factory=dict, max_length=1000)
    multiline: Optional[MultilineBody] = None
    query_templates: Optional[dict[str, str]] = Field(default=None, max_length=20)

    def to_draft(self) -> ProfileDraft:
        return ProfileDraft(
            log_type=self.log_type,
            parser=self.parser,
            parser_expression=self.parser_expression,
            field_mapping=dict(self.field_mapping),
            severity_mapping=dict(self.severity_mapping),
            multiline=self.multiline.model_dump() if self.multiline else None,
            query_templates=dict(self.query_templates) if self.query_templates else None,
        )


class SourceBody(Strict):
    detector_id: str = Field(default="manual", max_length=64)
    llm_assisted: bool = False


class DetectRequest(Strict):
    sample_text: str = Field(min_length=1, max_length=MAX_SAMPLE_BYTES)


class PreviewRequest(Strict):
    draft: DraftBody
    records: RecordList


class InferRequest(Strict):
    records: RecordList


class SaveRequest(Strict):
    draft: DraftBody
    services: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=50)
    sample_records: RecordList
    source: SourceBody = Field(default_factory=SourceBody)


class UpdateRequest(SaveRequest):
    expected_revision: int = Field(ge=1)


def profile_view(
    profile: LogProfile,
    *,
    builtin: bool,
    stored: Optional[StoredProfile] = None,
    builtin_services: Optional[list[str]] = None,
    include_samples: bool = False,
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "log_type": profile.log_type,
        "parser": profile.parser,
        "parser_expression": profile.parser_expression,
        "field_mapping": dict(profile.field_mapping),
        "severity_mapping": dict(profile.severity_mapping),
        "multiline": profile.multiline.as_dict() if profile.multiline else None,
        "query_templates": dict(profile.query_templates),
        "builtin": builtin,
        "services": list(stored.services) if stored else list(builtin_services or []),
        "source": dict(stored.source) if stored else {},
        "revision": stored.revision if stored else None,
        "updated_at": stored.updated_at.isoformat() if stored else None,
    }
    if include_samples:
        view["sample_records"] = list(stored.sample_records) if stored else []
    return view
