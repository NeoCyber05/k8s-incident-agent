"""Corridor (route) definitions for the live map overview."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from aiops_its.its.topology import Topology
from aiops_its.platform_kernel.config import settings

DEFAULT_CORRIDORS_PATH = Path(__file__).resolve().parents[4] / "config" / "its_corridors.yaml"


def configured_corridors_path() -> Path:
    configured = getattr(settings, "ITS_CORRIDORS_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return DEFAULT_CORRIDORS_PATH


def load_corridors(topology: Topology, path: Path | None = None) -> list[dict[str, Any]]:
    """Corridors whose sites all exist; unknown sites are dropped, short corridors skipped."""
    source = path or configured_corridors_path()
    if not source.exists():
        return []
    raw = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    corridors = []
    for item in raw.get("corridors") or []:
        sites = [site for site in item.get("sites") or [] if topology.get(str(site)) is not None]
        if len(sites) >= 2:
            corridors.append({"id": str(item["id"]), "name": str(item.get("name") or item["id"]), "sites": sites})
    return corridors
