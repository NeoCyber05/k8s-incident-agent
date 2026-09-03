"""Runbook search tool based on Open Knowledge Format (YAML Frontmatter + Markdown).

Follows Chapter 6 of DEVOPS_AI_AGENT_SYNTHESIS:
- Runbooks are written in standard Markdown with YAML Frontmatter.
- Hybrid/keyword search across service, symptoms, tags, and content.
- Generates valid EvidenceItem of type 'RUNBOOK' with stable IDs (ev-runbook-...)
  to enable grounding of suggested_actions with cited evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
import yaml

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.rca.evidence import EvidenceItem


@dataclass
class RunbookDocument:
    id: str
    title: str
    service: str
    symptoms: List[str]
    tags: List[str]
    severity: str
    content: str
    filepath: Path
    verified_date: Optional[str] = None
    author: Optional[str] = None

    @classmethod
    def from_file(cls, path: Path) -> Optional[RunbookDocument]:
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            return None

        # Parse YAML frontmatter if present
        match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.DOTALL)
        if not match:
            # Fallback for plain markdown files
            return cls(
                id=path.stem,
                title=path.stem.replace("_", " ").title(),
                service="*",
                symptoms=[],
                tags=[],
                severity="medium",
                content=text.strip(),
                filepath=path,
            )

        raw_meta = match.group(1)
        body = match.group(2).strip()
        try:
            meta = yaml.safe_load(raw_meta) or {}
        except Exception:
            meta = {}

        return cls(
            id=str(meta.get("id") or path.stem),
            title=str(meta.get("title") or path.stem),
            service=str(meta.get("service") or "*"),
            symptoms=list(meta.get("symptoms") or []),
            tags=list(meta.get("tags") or []),
            severity=str(meta.get("severity") or "medium"),
            content=body,
            filepath=path,
            verified_date=str(meta.get("verified_date", "")),
            author=str(meta.get("author", "")),
        )


class SearchRunbooksArgs(BaseModel):
    query: str = Field(
        ...,
        description="Search keywords such as incident symptoms, error codes, or alert names (e.g. 'CrashLoopBackOff', 'connection pool', '5xx').",
    )
    service: Optional[str] = Field(
        default=None,
        description="Target service name to filter runbooks for (e.g. 'checkout', 'payment-service').",
    )
    max_results: int = Field(
        default=3,
        description="Maximum number of relevant runbooks to return.",
    )


class SearchRunbooksTool(AgentTool):
    name = "search_runbooks"
    description = (
        "Search team Runbooks and Standard Operating Procedures (SOPs) in Open Knowledge Format. "
        "Returns verified troubleshooting steps and mitigation actions to ground recommendations."
    )
    args_schema = SearchRunbooksArgs

    def __init__(self, runbooks_dir: Optional[Path] = None):
        if runbooks_dir is not None:
            self.runbooks_dir = Path(runbooks_dir)
        else:
            # Default to docs/runbooks in project root
            current = Path(__file__).resolve()
            # Walk up to find repo root with docs/runbooks
            root = next(
                (p for p in current.parents if (p / "docs" / "runbooks").is_dir()),
                current.parents[4] if len(current.parents) > 4 else current.parent,
            )
            self.runbooks_dir = root / "docs" / "runbooks"

    def _load_runbooks(self) -> List[RunbookDocument]:
        if not self.runbooks_dir.is_dir():
            return []
        runbooks: List[RunbookDocument] = []
        for path in self.runbooks_dir.rglob("*.md"):
            doc = RunbookDocument.from_file(path)
            if doc:
                runbooks.append(doc)
        return runbooks

    async def execute(self, **kwargs: Any) -> ToolResult:
        query: str = kwargs["query"].lower().strip()
        service: Optional[str] = kwargs.get("service")
        service_lower = service.lower().strip() if service else None
        max_results: int = kwargs.get("max_results", 3)

        all_docs = self._load_runbooks()
        if not all_docs:
            return ToolResult(
                status="empty",
                summary="Runbook knowledge base is empty or directory not found.",
                data={"runbooks_dir": str(self.runbooks_dir), "found_count": 0},
            )

        scored_docs: List[tuple[int, RunbookDocument]] = []
        query_terms = [t for t in re.split(r"[\s,;_\-]+", query) if len(t) >= 2]

        for doc in all_docs:
            score = 0
            # Service matching
            if service_lower:
                if doc.service.lower() == service_lower:
                    score += 50
                elif doc.service == "*":
                    score += 10
                elif doc.service.lower() not in service_lower:
                    # Service specified and mismatched
                    score -= 20

            # Title matching
            title_lower = doc.title.lower()
            for term in query_terms:
                if term in title_lower:
                    score += 30

            # Symptoms matching
            symptoms_text = " ".join(doc.symptoms).lower()
            for term in query_terms:
                if term in symptoms_text:
                    score += 25

            # Tags matching
            tags_text = " ".join(doc.tags).lower()
            for term in query_terms:
                if term in tags_text:
                    score += 15

            # Content keyword matching
            content_lower = doc.content.lower()
            for term in query_terms:
                if term in content_lower:
                    score += 5

            if score > 0:
                scored_docs.append((score, doc))

        scored_docs.sort(key=lambda item: item[0], reverse=True)
        top_docs = [doc for _, doc in scored_docs[:max_results]]

        if not top_docs:
            return ToolResult(
                status="empty",
                summary=f"No runbooks matched query '{query}' (service: '{service or 'any'}').",
                data={"query": query, "service": service, "found_count": 0},
            )

        evidence_items: List[EvidenceItem] = []
        for doc in top_docs:
            excerpt = (
                f"RUNBOOK: {doc.title} (ID: {doc.id})\n"
                f"Service: {doc.service} | Severity: {doc.severity} | Verified: {doc.verified_date or 'N/A'}\n"
                f"Symptoms: {', '.join(doc.symptoms)}\n\n"
                f"{doc.content[:1500]}"
            )
            evidence_id = f"ev-runbook-{doc.id}"
            checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()

            evidence_items.append(
                EvidenceItem(
                    id=evidence_id,
                    type="RUNBOOK",
                    query_template_id="search_runbooks",
                    parameters={"query": query, "service": service or "*", "doc_id": doc.id},
                    time_range={"start": "N/A", "end": "N/A"},
                    checksum=checksum,
                    redacted_excerpt=excerpt,
                    freshness=datetime.now(timezone.utc),
                    metadata={
                        "runbook_id": doc.id,
                        "title": doc.title,
                        "service": doc.service,
                        "verified_date": doc.verified_date,
                    },
                )
            )

        return ToolResult(
            status="success",
            summary=f"Found {len(top_docs)} relevant runbook(s) for query '{query}'.",
            data={
                "found_count": len(top_docs),
                "runbook_ids": [doc.id for doc in top_docs],
                "titles": [doc.title for doc in top_docs],
            },
            evidence_items=evidence_items,
        )
