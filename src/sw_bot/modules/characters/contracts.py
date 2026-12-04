"""Application output without private profile fields or ORM instances."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CharacterSummary:
    """Minimal character identity and affiliation returned by character selection."""

    character_id: int
    name: str
    village_id: int | None
    rank_id: int | None
    clan_id: int | None
    status: str
    is_active: bool
