"""Runbook search tool based on Open Knowledge Format (YAML Frontmatter + Markdown).

Conventions:
- Runbooks are written in standard Markdown with YAML Frontmatter.
- Hybrid/keyword search across service, symptoms, tags, and content.
- Generates valid EvidenceItem of type 'RUNBOOK' with stable IDs (ev-runbook-...)
  to enable grounding of suggested_actions with cited evidence.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import math
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional
import litellm
from pydantic import BaseModel, Field
import yaml

from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.evidence import EvidenceItem

logger = get_logger("k8s_incident_agent.agent.tools.runbooks")


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _embedding_vector(item: Any) -> List[float]:
    return item["embedding"] if isinstance(item, dict) else item.embedding


class RunbookEmbedder:
    """Thin litellm wrapper around a local text-embedding model (e.g. Ollama gemma-embedding).

    Separate from the chat LlmConnection infra: embeddings are a different
    model kind and are not operator-selectable via the LLM settings page yet.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        api_base: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.model = model or settings.EMBEDDING_MODEL
        self.api_key = api_key if api_key is not None else settings.EMBEDDING_API_KEY
        self.api_base = api_base if api_base is not None else settings.EMBEDDING_BASE_URL
        self.timeout = timeout or settings.EMBEDDING_TIMEOUT_SECONDS

    async def embed(self, texts: List[str]) -> List[List[float]]:
        response = await litellm.aembedding(
            model=self.model,
            input=texts,
            api_key=self.api_key,
            api_base=self.api_base,
            timeout=self.timeout,
            num_retries=0,
        )
        return [_embedding_vector(item) for item in response.data]


def default_runbooks_dir() -> Path:
    """Resolve the on-disk ``docs/runbooks`` directory relative to this file.

    Walks up from this module's location to find a repo root containing a
    ``docs/runbooks`` directory. Shared by ``SearchRunbooksTool`` and the
    runbooks admin API so they can never point at different directories.
    """
    current = Path(__file__).resolve()
    root = next(
        (p for p in current.parents if (p / "docs" / "runbooks").is_dir()),
        current.parents[4] if len(current.parents) > 4 else current.parent,
    )
    return root / "docs" / "runbooks"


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
    def from_text(cls, text: str, path: Path) -> Optional[RunbookDocument]:
        """Parse YAML-frontmatter + Markdown from already-read text.

        ``path`` is only used for id/title fallbacks and is carried through
        on the returned document; it does not need to exist on disk, which
        lets callers validate uploaded content before it is written anywhere.
        """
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

    @classmethod
    def from_file(cls, path: Path) -> Optional[RunbookDocument]:
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            return None
        return cls.from_text(text, path)


@dataclass
class _CachedRunbook:
    mtime_ns: int
    size: int
    content_hash: str
    doc: RunbookDocument


class RunbookRegistry:
    """Process-lifetime cache of parsed runbooks, keyed by file path.

    Re-scans the directory listing on every access (``Path.glob`` + a
    ``stat()`` per file - metadata-only, no content read) but only re-reads
    and re-parses a file when its mtime/size changed since the last scan.
    This is the disk I/O a growing runbook corpus would otherwise pay on
    every single RCA search call. Each cached entry also carries a SHA-256
    of its content as a stable fingerprint independent of filesystem
    metadata (mtime can lie after a `cp -p`/container remount; size+mtime
    together are still the cheap fast path that avoids reading unchanged
    files, which hashing alone cannot do).
    """

    def __init__(self, directory: Path):
        self.directory = directory
        self._entries: Dict[Path, _CachedRunbook] = {}

    def get_all(self) -> List[RunbookDocument]:
        if not self.directory.is_dir():
            self._entries.clear()
            return []
        seen: set[Path] = set()
        docs: List[RunbookDocument] = []
        for path in sorted(self.directory.rglob("*.md")):
            seen.add(path)
            try:
                file_stat = path.stat()
            except OSError:
                continue
            cached = self._entries.get(path)
            if cached is not None and cached.mtime_ns == file_stat.st_mtime_ns and cached.size == file_stat.st_size:
                docs.append(cached.doc)
                continue
            doc = RunbookDocument.from_file(path)
            if doc is None:
                continue
            content_hash = hashlib.sha256(doc.content.encode("utf-8")).hexdigest()
            self._entries[path] = _CachedRunbook(file_stat.st_mtime_ns, file_stat.st_size, content_hash, doc)
            docs.append(doc)
        for stale_path in set(self._entries) - seen:
            del self._entries[stale_path]
        return docs

    def get_by_id(self, runbook_id: str) -> Optional[RunbookDocument]:
        return next((doc for doc in self.get_all() if doc.id == runbook_id), None)

    def invalidate(self) -> None:
        self._entries.clear()


_registries: Dict[Path, RunbookRegistry] = {}


def get_runbook_registry(directory: Optional[Path] = None) -> RunbookRegistry:
    """Process-wide singleton per resolved directory (tests pass their own tmp dir)."""
    resolved = (directory or default_runbooks_dir()).resolve()
    registry = _registries.get(resolved)
    if registry is None:
        registry = RunbookRegistry(resolved)
        _registries[resolved] = registry
    return registry


def _embed_text(doc: RunbookDocument) -> str:
    return "\n".join(
        [doc.title, doc.service, " ".join(doc.symptoms), " ".join(doc.tags), doc.content]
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

    # Weight given to semantic (cosine) similarity vs normalized keyword score.
    SEMANTIC_WEIGHT = 0.5
    # Minimum cosine similarity for a doc with zero keyword score to still
    # qualify purely on semantic grounds (catches terminology mismatches).
    SEMANTIC_MIN_SIMILARITY = 0.5
    # After an embedding failure, skip retrying it for this long so a down
    # embedder doesn't add multi-second latency to every single search call.
    EMBEDDING_COOLDOWN_SECONDS = 300.0

    def __init__(self, runbooks_dir: Optional[Path] = None, embedder: Optional[RunbookEmbedder] = None):
        if embedder is not None:
            self.embedder: Optional[RunbookEmbedder] = embedder
        elif settings.RUNBOOKS_HYBRID_SEARCH_ENABLED:
            self.embedder = RunbookEmbedder()
        else:
            self.embedder = None
        self._embedding_cache: Dict[str, List[float]] = {}
        self._embedding_unavailable_until: float = 0.0
        self.runbooks_dir = Path(runbooks_dir) if runbooks_dir is not None else default_runbooks_dir()

    def _load_runbooks(self) -> List[RunbookDocument]:
        return get_runbook_registry(self.runbooks_dir).get_all()

    async def _cosine_scores(
        self, query: str, all_docs: List[RunbookDocument]
    ) -> Dict[str, float]:
        """Cosine similarity per doc id, or {} if the embedder is unavailable.

        Uses a process-lifetime cache keyed by doc id so repeated searches
        only pay to embed the runbook corpus once; the query is re-embedded
        every call since it changes per search.
        """
        if self.embedder is None or time.monotonic() < self._embedding_unavailable_until:
            return {}

        uncached = [doc for doc in all_docs if doc.id not in self._embedding_cache]
        try:
            texts = [query] + [_embed_text(doc) for doc in uncached]
            vectors = await asyncio.wait_for(self.embedder.embed(texts), timeout=self.embedder.timeout)
        except Exception as exc:
            logger.warning("Runbook embedding unavailable, falling back to keyword-only search: %s", exc)
            self._embedding_unavailable_until = time.monotonic() + self.EMBEDDING_COOLDOWN_SECONDS
            return {}

        query_vector = vectors[0]
        for doc, vector in zip(uncached, vectors[1:]):
            self._embedding_cache[doc.id] = vector

        return {
            doc.id: max(0.0, _cosine_similarity(query_vector, self._embedding_cache[doc.id]))
            for doc in all_docs
        }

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

        raw_scores: Dict[str, int] = {}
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

            raw_scores[doc.id] = score

        cosine_scores = await self._cosine_scores(query, all_docs)

        min_score = min(raw_scores.values())
        max_score = max(raw_scores.values())
        score_range = max_score - min_score or 1

        combined_docs: List[tuple[float, RunbookDocument]] = []
        for doc in all_docs:
            raw = raw_scores[doc.id]
            keyword_norm = (raw - min_score) / score_range
            cosine = cosine_scores.get(doc.id, 0.0)
            combined = self.SEMANTIC_WEIGHT * cosine + (1 - self.SEMANTIC_WEIGHT) * keyword_norm
            if raw > 0 or cosine >= self.SEMANTIC_MIN_SIMILARITY:
                combined_docs.append((combined, doc))

        combined_docs.sort(key=lambda item: item[0], reverse=True)
        top_docs = [doc for _, doc in combined_docs[:max_results]]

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
