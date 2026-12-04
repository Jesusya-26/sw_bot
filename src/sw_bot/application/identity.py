"""Database-backed identity used by application scenarios."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Actor:
    """Snapshot the database account flags and village grants used for one authorization decision."""

    user_id: int
    is_blocked: bool
    is_superadmin: bool
    admin_village_ids: frozenset[int]
    is_questionnaire_reviewer: bool = False
