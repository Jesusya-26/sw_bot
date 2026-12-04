# pylint: disable=too-few-public-methods
"""Posts, teams, missions, and final battle results stored in the shinobi schema."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_VILLAGES,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    battle_result_enum,
    battle_status_enum,
    created_at_column,
    identity_pk,
    mission_kind_enum,
    mission_rank_enum,
    mission_result_enum,
    mission_status_enum,
    post_status_enum,
    post_type_enum,
    team_status_enum,
    updated_at_column,
)

__all__ = [
    "CharacterPost",
    "Team",
    "TeamMember",
    "Mission",
    "MissionParticipant",
    "Battle",
    "BattleParticipant",
]


def _source_request_column(constraint_name: str) -> sa.Column:
    """Link an accepted gameplay record back to the request that created it when available."""
    return sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name=constraint_name,
            use_alter=True,
        ),
        nullable=True,
    )


class CharacterPost(DeclarativeBase):
    """Associate a character's authored roleplay post with its URL, type and approval record."""

    __tablename__ = "character_posts"
    __table_args__ = (
        sa.UniqueConstraint("character_id", "normalized_url", name="character_posts_character_normalized_url_key"),
        sa.Index("character_posts_character_posted_idx", "character_id", "posted_at"),
        {"schema": SCHEMA_CORE},
    )

    post_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    post_type = sa.Column(post_type_enum, nullable=False)
    url = sa.Column(sa.String(1024), nullable=False)
    normalized_url = sa.Column(sa.String(1024), nullable=False)
    posted_at = sa.Column(TIMESTAMP_TZ, nullable=False)
    status = sa.Column(post_status_enum, nullable=False, server_default=sa.text("'pending'"))
    reviewed_by = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True)
    reviewed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    comment = sa.Column(sa.Text(), nullable=True)
    source_request_id = _source_request_column("character_posts_source_request_fk")
    created_at = created_at_column()


class Team(DeclarativeBase):
    """Represent a named village team and its current status."""

    __tablename__ = "teams"
    __table_args__ = (
        sa.UniqueConstraint("village_id", "name", name="teams_village_name_key"),
        sa.UniqueConstraint("village_id", "import_key", name="teams_village_import_key"),
        {"schema": SCHEMA_CORE},
    )

    team_id = identity_pk()
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    name = sa.Column(sa.String(256), nullable=False)
    specialization = sa.Column(sa.String(256), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)
    import_key = sa.Column(sa.String(256), nullable=True)
    source_url = sa.Column(sa.String(1024), nullable=True)
    status = sa.Column(team_status_enum, nullable=False, server_default=sa.text("'active'"))
    source_request_id = _source_request_column("teams_source_request_fk")
    created_at = created_at_column()
    updated_at = updated_at_column()


class TeamMember(DeclarativeBase):
    """Associate a character with a team and retain the membership lifecycle."""

    __tablename__ = "team_members"
    __table_args__ = ({"schema": SCHEMA_CORE},)

    team_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.teams.team_id", ondelete="CASCADE"), primary_key=True
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    role = sa.Column(sa.String(128), nullable=True)
    joined_at = created_at_column()


class Mission(DeclarativeBase):
    """Track a village or shared mission, its lifecycle, publication and participation limits."""

    __tablename__ = "missions"
    __table_args__ = (
        sa.CheckConstraint("total_reward_ryo >= 0", name="missions_total_reward_nonnegative"),
        sa.CheckConstraint("max_participants > 0", name="missions_max_participants_positive"),
        sa.CheckConstraint("revision > 0", name="missions_revision_positive"),
        sa.CheckConstraint(
            "village_id IS NOT NULL OR publication_audience IS NULL OR publication_audience = 'all'",
            name="missions_global_audience",
        ),
        sa.CheckConstraint(
            "publication_audience IS NULL OR publication_audience IN ('village', 'all')",
            name="missions_publication_audience_valid",
        ),
        sa.CheckConstraint(
            "(published_at IS NULL AND publication_audience IS NULL) OR "
            "(published_at IS NOT NULL AND publication_audience IS NOT NULL AND is_free)",
            name="missions_publication_state_valid",
        ),
        sa.UniqueConstraint("created_by_user_id", "creation_key", name="missions_creator_creation_key"),
        sa.Index("missions_village_status_idx", "village_id", "status"),
        {"schema": SCHEMA_CORE},
    )

    mission_id = identity_pk()
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    mission_rank = sa.Column(mission_rank_enum, nullable=False)
    mission_kind = sa.Column(mission_kind_enum, nullable=False, server_default=sa.text("'ordinary'"))
    title = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    external_url = sa.Column(sa.String(1024), nullable=True)
    status = sa.Column(mission_status_enum, nullable=False, server_default=sa.text("'planned'"))
    result = sa.Column(mission_result_enum, nullable=False, server_default=sa.text("'unknown'"))
    total_reward_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    started_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    completed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    source_request_id = _source_request_column("missions_source_request_fk")
    created_at = created_at_column()
    max_participants = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("10"))
    is_free = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    publication_audience = sa.Column(sa.String(16), nullable=True)
    published_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    created_by_user_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True
    )
    creation_key = sa.Column(sa.String(96), nullable=True)
    revision = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("1"))
    cancellation_reason = sa.Column(sa.Text(), nullable=True)
    deleted_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class MissionParticipant(DeclarativeBase):
    """Link a character to a mission and retain their participation and outcome."""

    __tablename__ = "mission_participants"
    __table_args__ = (
        sa.CheckConstraint("reward_ryo >= 0", name="mission_participants_reward_nonnegative"),
        {"schema": SCHEMA_CORE},
    )

    mission_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.missions.mission_id", ondelete="CASCADE"), primary_key=True
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    role = sa.Column(sa.String(128), nullable=True)
    result = sa.Column(mission_result_enum, nullable=False, server_default=sa.text("'unknown'"))
    reward_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    notes = sa.Column(sa.Text(), nullable=True)


class Battle(DeclarativeBase):
    """Record a battle and its lifecycle independently of individual participants."""

    __tablename__ = "battles"
    __table_args__ = (sa.Index("battles_happened_at_idx", "happened_at"), {"schema": SCHEMA_CORE})

    battle_id = identity_pk()
    title = sa.Column(sa.String(256), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    judge_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True)
    external_url = sa.Column(sa.String(1024), nullable=True)
    status = sa.Column(battle_status_enum, nullable=False, server_default=sa.text("'planned'"))
    summary = sa.Column(sa.Text(), nullable=True)
    happened_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    source_request_id = _source_request_column("battles_source_request_fk")
    created_at = created_at_column()


class BattleParticipant(DeclarativeBase):
    """Record a character's participation and result in a battle."""

    __tablename__ = "battle_participants"
    __table_args__ = ({"schema": SCHEMA_CORE},)

    battle_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.battles.battle_id", ondelete="CASCADE"), primary_key=True
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    side = sa.Column(sa.String(64), nullable=True)
    result = sa.Column(battle_result_enum, nullable=False, server_default=sa.text("'unknown'"))
    notes = sa.Column(sa.Text(), nullable=True)
