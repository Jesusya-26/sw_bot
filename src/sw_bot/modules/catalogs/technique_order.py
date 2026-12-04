"""Consistent ascending rank order for technique read projections and menus."""

from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa

RANKS = ("E", "D", "C", "B", "A", "S")


def rank_order(technique: Mapping[str, Any]) -> int:
    """Keep unknown or absent ranks last while Python's stable sort preserves ties."""
    catalog = technique.get("catalog_entry") or {}
    rank = technique.get("rank") or catalog.get("rank")
    normalized = str(rank or "").strip().upper().translate(str.maketrans("АВСЕ", "ABCE"))
    return RANKS.index(normalized) if normalized in RANKS else len(RANKS)


def rank_order_clause(column):
    """Apply the same order before database pagination on any supported dialect."""
    return sa.case(*((column == rank, index) for index, rank in enumerate(RANKS)), else_=len(RANKS))
