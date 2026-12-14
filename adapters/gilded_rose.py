"""Adapter for the Gilded Rose kata (Python version).

An adapter is written by a person, once per repository. It is the only place that
knows how to call the real code. It fixes the business vocabulary (input and output
names) that the extractor agent must use in every Rule Card's notation and test vectors.

Contract (every adapter must provide these):
    REPO_KEY            short upper-case key used in rule IDs, e.g. GR -> GR-R001
    INPUTS / OUTPUTS    business name -> {"type", "term"}; the only names allowed in notation
    DOMAIN              sample values per input, used to build test vectors
    load(snapshot_root) import the code under test from the pinned snapshot
    run_case(inputs)    run the real code once and return OUTPUTS as a dict
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_KEY = "GR"

INPUTS = {
    "item_name": {"type": "str", "term": "Item name"},
    "sell_in": {"type": "int", "term": "Days left to sell the item (start of day)"},
    "quality": {"type": "int", "term": "Item quality (start of day)"},
}

OUTPUTS = {
    "new_sell_in": {"type": "int", "term": "Days left to sell (end of day)"},
    "new_quality": {"type": "int", "term": "Item quality (end of day)"},
}

DOMAIN = {
    "item_name": [
        "Aged Brie",
        "Backstage passes to a TAFKAL80ETC concert",
        "Sulfuras, Hand of Ragnaros",
        "+5 Dexterity Vest",
        "Conjured Mana Cake",
    ],
    "sell_in": [-2, -1, 0, 1, 2, 5, 6, 7, 10, 11, 12, 15],
    "quality": [-1, 0, 1, 2, 10, 47, 48, 49, 50, 51, 80],
}

_module = None


def load(snapshot_root: str | Path) -> None:
    """Import python/gilded_rose.py from the pinned snapshot (never from the internet)."""
    global _module
    path = Path(snapshot_root) / "python" / "gilded_rose.py"
    spec = importlib.util.spec_from_file_location("gilded_rose_under_test", path)
    _module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(_module)


def run_case(inputs: dict) -> dict:
    """One item, one day: call the real update_quality and report the item afterwards."""
    if _module is None:
        raise RuntimeError("call load(snapshot_root) first")
    item = _module.Item(inputs["item_name"], inputs["sell_in"], inputs["quality"])
    _module.GildedRose([item]).update_quality()
    return {"new_sell_in": item.sell_in, "new_quality": item.quality}
