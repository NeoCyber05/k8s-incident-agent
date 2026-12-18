"""Request/response views of the runbooks admin API."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel

from k8s_incident_agent.agent.tools.runbooks import RunbookDocument


class RunbookListItem(BaseModel):
    id: str
    title: str
    service: str
    symptoms: List[str]
    tags: List[str]
    severity: str
    verified_date: Optional[str] = None
    author: Optional[str] = None


class RunbookDetail(RunbookListItem):
    content: str


class RunbookContentUpdate(BaseModel):
    content: str
    expected_content: str


def list_item_view(doc: RunbookDocument) -> RunbookListItem:
    return RunbookListItem(
        id=doc.id,
        title=doc.title,
        service=doc.service,
        symptoms=doc.symptoms,
        tags=doc.tags,
        severity=doc.severity,
        verified_date=doc.verified_date or None,
        author=doc.author or None,
    )


def detail_view(doc: RunbookDocument) -> RunbookDetail:
    return RunbookDetail(**list_item_view(doc).model_dump(), content=doc.content)
