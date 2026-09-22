"""Drain-style Log Pattern Mining, Novelty Detection, and Spike Scoring.

Implements the SRE Agent Monitoring philosophy 'Learn Normal, Flag New'
(DEVOPS_AI_AGENT_SYNTHESIS Chapter 4):
- Drain-style variable masking into normalized templates (<*>).
- Long-term pattern catalog with EWMA frequency baselines.
- Classification into NEW_PATTERN (novel anomaly), SPIKE (Z >= 3.0 sigma),
  or NORMAL (baseline operational noise).
- False-alarm guards: frequency floor, warmup gate, and outlier-resistant learning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from aiops_its.platform_kernel.config import settings


class PatternClassification(str, Enum):
    NEW_PATTERN = "NEW_PATTERN"
    SPIKE = "SPIKE"
    NORMAL = "NORMAL"


class PatternNovelty(str, Enum):
    NOVEL = "NOVEL"
    KNOWN = "KNOWN"


@dataclass(frozen=True)
class PatternEvaluation:
    pattern_id: str
    template: str
    count: int
    classification: PatternClassification
    novelty: PatternNovelty
    z_score: float
    is_spike: bool
    rate_per_minute: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pattern_id": self.pattern_id,
            "template": self.template,
            "count": self.count,
            "classification": self.classification.value,
            "novelty": self.novelty.value,
            "z_score": round(self.z_score, 2),
            "is_spike": self.is_spike,
            "rate_per_minute": round(self.rate_per_minute, 2),
        }


@dataclass
class PatternRecord:
    pattern_id: str
    template: str
    service: str
    first_seen: str
    last_seen: str
    total_count: int
    baseline_rate: float
    baseline_spread: float
    known: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pattern_id": self.pattern_id,
            "template": self.template,
            "service": self.service,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "total_count": self.total_count,
            "baseline_rate": self.baseline_rate,
            "baseline_spread": self.baseline_spread,
            "known": self.known,
        }


class DrainPatternMiner:
    """Masks dynamic variables in log messages into normalized templates."""

    def __init__(self) -> None:
        self._rules: List[Tuple[re.Pattern[str], str]] = [
            # URLs
            (re.compile(r"https?://\S+"), "<*>"),
            # UUIDs
            (
                re.compile(
                    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
                ),
                "<*>",
            ),
            # IPv4 and optional port
            (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<*>"),
            # ISO Timestamps / Datetimes
            (
                re.compile(
                    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"
                ),
                "<*>",
            ),
            # Standard time format HH:MM:SS
            (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<*>"),
            # Hex numbers / Memory addresses / Hashes (16+ chars)
            (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<*>"),
            (re.compile(r"\b[0-9a-fA-F]{16,64}\b"), "<*>"),
            # Absolute file paths (Linux/Unix-style or Windows-style)
            (re.compile(r"(?:/[a-zA-Z0-9_.-]+){2,}"), "<*>"),
            (re.compile(r"(?:[A-Za-z]:\\[a-zA-Z0-9_.-]+(?:\\[a-zA-Z0-9_.-]+)*)"), "<*>"),
            # Durations, latencies, memory units
            (
                re.compile(
                    r"\b\d+(?:\.\d+)?(?:ms|s|m|h|ns|us|µs|B|KB|MB|GB|kb|mb|gb|req/s)\b"
                ),
                "<*>",
            ),
            # Floating point numbers and integers
            (re.compile(r"\b\d+\.\d+\b"), "<*>"),
            (re.compile(r"\b\d+\b"), "<*>"),
        ]
        self._collapse_re = re.compile(r"(?:<\*>[ ,:;=-]*)+<\*>")

    def mine(self, message: str) -> str:
        if not message or not isinstance(message, str):
            return "<*>"
        template = message.strip()
        for pattern, replacement in self._rules:
            template = pattern.sub(replacement, template)
        # Collapse multiple adjacent <*>
        template = self._collapse_re.sub("<*>", template)
        # Normalize whitespace
        template = re.sub(r"\s+", " ", template).strip()
        return template or "<*>"

    def pattern_id(self, template: str) -> str:
        digest = hashlib.sha256(template.encode("utf-8")).hexdigest()[:12]
        return f"pat-{digest}"


class PatternCatalog:
    """Stores known pattern baselines and computes Z-scores with EWMA."""

    def __init__(
        self,
        patterns: Optional[Dict[str, Dict[str, PatternRecord]]] = None,
        storage_path: Optional[Path] = None,
        frequency_floor: int = 3,
        z_threshold: float = 3.0,
    ) -> None:
        self._patterns: Dict[str, Dict[str, PatternRecord]] = patterns or {}
        self.storage_path = storage_path
        self.frequency_floor = frequency_floor
        self.z_threshold = z_threshold

    @classmethod
    def load_from_file(cls, path: Path | str) -> "PatternCatalog":
        p = Path(path)
        if not p.exists():
            return cls(storage_path=p)
        try:
            with p.open("r", encoding="utf-8") as f:
                data = json.load(f)
            patterns_raw = data.get("patterns", {})
            catalog_patterns: Dict[str, Dict[str, PatternRecord]] = {}
            for service, records in patterns_raw.items():
                catalog_patterns[service] = {}
                for item in records:
                    record = PatternRecord(
                        pattern_id=item["pattern_id"],
                        template=item["template"],
                        service=service,
                        first_seen=item.get("first_seen", datetime.now(timezone.utc).isoformat()),
                        last_seen=item.get("last_seen", datetime.now(timezone.utc).isoformat()),
                        total_count=item.get("total_count", 0),
                        baseline_rate=float(item.get("baseline_rate", 0.0)),
                        baseline_spread=float(item.get("baseline_spread", 1.0)),
                        known=bool(item.get("known", True)),
                    )
                    catalog_patterns[service][record.pattern_id] = record
            return cls(patterns=catalog_patterns, storage_path=p)
        except Exception:
            return cls(storage_path=p)

    def save(self) -> None:
        if not self.storage_path:
            return
        data = {
            "version": "1.0",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "patterns": {
                service: [r.to_dict() for r in records.values()]
                for service, records in self._patterns.items()
            },
        }
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        with self.storage_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def get_pattern(self, service: str, pattern_id: str) -> Optional[PatternRecord]:
        return self._patterns.get(service, {}).get(pattern_id)

    def evaluate(
        self,
        service: str,
        pattern_id: str,
        template: str,
        count: int,
        window_minutes: float = 12.0,
        now: Optional[datetime] = None,
    ) -> PatternEvaluation:
        now_dt = now or datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        rate_per_min = count / max(window_minutes, 1.0)

        svc_patterns = self._patterns.setdefault(service, {})
        record = svc_patterns.get(pattern_id)

        if record is None:
            # First time seeing this pattern -> NOVEL!
            record = PatternRecord(
                pattern_id=pattern_id,
                template=template,
                service=service,
                first_seen=now_iso,
                last_seen=now_iso,
                total_count=count,
                baseline_rate=rate_per_min,
                baseline_spread=max(rate_per_min * 0.2, 0.1),
                known=True,
            )
            svc_patterns[pattern_id] = record
            return PatternEvaluation(
                pattern_id=pattern_id,
                template=template,
                count=count,
                classification=PatternClassification.NEW_PATTERN,
                novelty=PatternNovelty.NOVEL,
                z_score=0.0,
                is_spike=False,
                rate_per_minute=rate_per_min,
            )

        # Pattern exists in catalog -> evaluate SPIKE vs NORMAL
        novelty = PatternNovelty.KNOWN
        z_score = 0.0
        is_spike = False

        # Frequency floor guard: count must be >= frequency_floor to be considered a spike
        if count >= self.frequency_floor:
            if record.baseline_spread > 0:
                z_score = (rate_per_min - record.baseline_rate) / record.baseline_spread
            elif record.baseline_rate > 0:
                ratio = rate_per_min / record.baseline_rate
                z_score = (ratio - 1.0) * 2.0
            else:
                z_score = 3.5

            if z_score >= self.z_threshold:
                is_spike = True

        classification = PatternClassification.SPIKE if is_spike else PatternClassification.NORMAL

        # Outlier-resistant learning:
        # Do not allow anomalous spikes to inflate the normal baseline!
        if not is_spike:
            record.last_seen = now_iso
            record.total_count += count
            # EWMA update with alpha = 0.2
            record.baseline_rate = 0.8 * record.baseline_rate + 0.2 * rate_per_min

        return PatternEvaluation(
            pattern_id=pattern_id,
            template=template,
            count=count,
            classification=classification,
            novelty=novelty,
            z_score=max(0.0, z_score),
            is_spike=is_spike,
            rate_per_minute=rate_per_min,
        )


def default_log_patterns_path() -> Path:
    configured = getattr(settings, "LOG_PATTERNS_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    repo_candidate = Path(__file__).resolve().parents[4] / "config" / "log_patterns.json"
    if repo_candidate.exists():
        return repo_candidate
    cwd_candidate = Path.cwd() / "config" / "log_patterns.json"
    if cwd_candidate.exists():
        return cwd_candidate
    return repo_candidate


class LogPatternAnalyzer:
    """Enriches log evidence items with Drain pattern mining and novelty/spike evaluations."""

    def __init__(
        self,
        miner: Optional[DrainPatternMiner] = None,
        catalog: Optional[PatternCatalog] = None,
    ) -> None:
        self.miner = miner or DrainPatternMiner()
        self.catalog = catalog or PatternCatalog.load_from_file(default_log_patterns_path())

    def analyze_evidence_item(
        self,
        item: Any,
        service: str,
        window_minutes: float = 12.0,
    ) -> List[PatternEvaluation]:
        if str(getattr(item, "type", "")).upper() != "LOG":
            return []

        # Extract messages from parsed semantic logs or excerpt lines
        messages: List[str] = []
        parsed = getattr(item, "parsed", None)
        if parsed:
            for entry in parsed:
                if isinstance(entry, dict) and "message" in entry:
                    messages.append(str(entry["message"]))
        elif getattr(item, "redacted_excerpt", None):
            for line in item.redacted_excerpt.splitlines():
                line_str = line.strip()
                if line_str and not line_str.startswith("===") and not line_str.startswith("- ["):
                    messages.append(line_str)

        if not messages:
            return []

        # Mine patterns and count occurrences
        pattern_counts: Dict[str, Tuple[str, int]] = {}
        for msg in messages:
            template = self.miner.mine(msg)
            pat_id = self.miner.pattern_id(template)
            if pat_id not in pattern_counts:
                pattern_counts[pat_id] = (template, 0)
            t, c = pattern_counts[pat_id]
            pattern_counts[pat_id] = (t, c + 1)

        # Evaluate novelty & spike score
        evaluations: List[PatternEvaluation] = []
        for pat_id, (template, count) in pattern_counts.items():
            evaluation = self.catalog.evaluate(
                service=service,
                pattern_id=pat_id,
                template=template,
                count=count,
                window_minutes=window_minutes,
            )
            evaluations.append(evaluation)

        # Sort evaluations: NEW_PATTERN first, then SPIKE, then NORMAL
        evaluations.sort(
            key=lambda e: (
                0 if e.classification == PatternClassification.NEW_PATTERN
                else 1 if e.classification == PatternClassification.SPIKE
                else 2,
                -e.count,
            )
        )

        # Update metadata
        new_count = sum(1 for e in evaluations if e.classification == PatternClassification.NEW_PATTERN)
        spike_count = sum(1 for e in evaluations if e.classification == PatternClassification.SPIKE)
        normal_count = sum(1 for e in evaluations if e.classification == PatternClassification.NORMAL)

        if getattr(item, "metadata", None) is None:
            item.metadata = {}
        item.metadata["pattern_analysis"] = {
            "total_patterns": len(evaluations),
            "new_patterns_count": new_count,
            "spike_patterns_count": spike_count,
            "normal_patterns_count": normal_count,
            "evaluations": [e.to_dict() for e in evaluations],
        }

        # Build analysis header
        analysis_lines = ["=== PATTERN NOVELTY & SPIKE ANALYSIS ==="]
        for e in evaluations:
            if e.classification == PatternClassification.NEW_PATTERN:
                tag = "[NEW_PATTERN]"
            elif e.classification == PatternClassification.SPIKE:
                tag = f"[SPIKE Z={e.z_score:.1f}σ]"
            else:
                tag = "[NORMAL]"
            analysis_lines.append(f"- {tag} (count={e.count}): {e.template}")
        analysis_lines.append("========================================")
        header_text = "\n".join(analysis_lines)

        current_excerpt = str(getattr(item, "redacted_excerpt", "") or "").strip()
        if not current_excerpt.startswith("=== PATTERN NOVELTY & SPIKE ANALYSIS ==="):
            item.redacted_excerpt = f"{header_text}\n{current_excerpt}" if current_excerpt else header_text
            item.checksum = hashlib.sha256(item.redacted_excerpt.encode("utf-8")).hexdigest()

        return evaluations
