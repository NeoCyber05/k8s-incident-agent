"""Seed topology plus the real lab cabinet (config/inventory/lab-vdt.yaml)."""

from __future__ import annotations

from pathlib import Path

import yaml

from aiops_its.its.inventory.document import merge_documents
from aiops_its.its.topology import Topology, default_topology_path, parse_topology

LAB_INVENTORY_PATH = Path(__file__).resolve().parents[3] / "config" / "inventory" / "lab-vdt.yaml"


def lab_document() -> dict:
    return yaml.safe_load(LAB_INVENTORY_PATH.read_text(encoding="utf-8"))


def hybrid_document() -> dict:
    seed = yaml.safe_load(default_topology_path().read_text(encoding="utf-8"))
    return merge_documents(seed, lab_document())


def hybrid_topology() -> Topology:
    return parse_topology(hybrid_document())
