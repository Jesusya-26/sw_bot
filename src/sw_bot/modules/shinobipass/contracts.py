"""Current membership projections returned to transports."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class MembershipStatus:
    """Distinguish automatic administrator access from an independently granted term."""

    user_id: int
    active: bool
    source: str
    expires_at: datetime | None
