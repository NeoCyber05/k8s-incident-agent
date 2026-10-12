"""Safely upgrade an already persisted MongoDB demo inventory.

Defaults to preview. --apply commits an additive, optimistic transaction.
The baseline is HEAD's old seed; customized catalog entries are preserved.
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import subprocess
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "backend"))

from aiops_its.its.inventory.document import merge_iot_seed
from aiops_its.its.inventory.service import InventoryService, seed_document
from aiops_its.platform_kernel.mongo import close_mongo_client, get_mongo_database


async def upgrade(previous: dict, apply: bool, profile: str | None = None) -> None:
    service = InventoryService(get_mongo_database())
    try:
        revision, current = await service.document()
        updated = seed_document(profile=profile)
        merged = merge_iot_seed(current, previous, updated)
        print(f"revision={revision}; types {len(current['device_types'])} -> {len(merged['device_types'])}; devices {len(current['devices'])} -> {len(merged['devices'])}")
        if current == merged:
            print("Inventory already current; no write.")
        elif apply:
            new_revision, _ = await service.apply(lambda fresh: merge_iot_seed(fresh, previous, updated))
            print(f"Updated inventory revision={new_revision}; existing edits preserved.")
        else:
            print("Preview only. Use --apply to persist this additive update.")
    finally:
        await close_mongo_client()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument('--fleet-profile', choices=['small', 'city', 'stress'], default=None)
    parser.add_argument("--previous-seed", type=Path, help="Saved prior seed YAML; otherwise reads HEAD without changing Git.")
    args = parser.parse_args()
    previous_text = args.previous_seed.read_text(encoding="utf-8") if args.previous_seed else subprocess.run(
        ["git", "show", "HEAD:config/its_topology.yaml"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    asyncio.run(upgrade(yaml.safe_load(previous_text), args.apply, args.fleet_profile))


if __name__ == "__main__":
    main()
