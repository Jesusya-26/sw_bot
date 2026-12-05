# pylint: disable=too-few-public-methods
"""Character catalogs, profiles, progression, wallets, and statistics."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    DECIMAL_VALUE,
    JSONB,
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_VILLAGES,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    character_status_enum,
    created_at_column,
    element_kind_enum,
    feature_type_enum,
    identity_pk,
    mission_rank_enum,
    stat_kind_enum,
    updated_at_column,
)

__all__ = [
    "Rank",
    "Clan",
    "ShinobiClass",
    "Element",
    "StatType",
    "Character",
    "CharacterStat",
    "CharacterClass",
    "CharacterElement",
    "CharacterReputation",
    "CharacterFeature",
    "FeatureDefinition",
    "CharacterWallet",
    "CharacterBattleStatistic",
    "CharacterMissionStatistic",
]


class Rank(DeclarativeBase):
    """Define a canonical shinobi rank with its display name and ordering."""

    __tablename__ = "ranks"
    __table_args__ = (
        sa.UniqueConstraint("code", name="ranks_code_key"),
        sa.UniqueConstraint("sort_order", name="ranks_sort_order_key"),
        {"schema": SCHEMA_CORE},
    )

    rank_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    sort_order = sa.Column(sa.Integer(), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)


class Clan(DeclarativeBase):
    """Define clan membership, village affiliation and descriptive bonuses shared by characters."""

    __tablename__ = "clans"
    __table_args__ = (
        sa.UniqueConstraint("village_id", "name", name="clans_village_name_key"),
        sa.CheckConstraint(
            "affiliation_kind IN ('clan','family','cult','community','none','role')",
            name="clans_affiliation_kind_valid",
        ),
        sa.CheckConstraint(
            "role_capacity IS NULL OR (affiliation_kind = 'role' AND role_capacity > 0)",
            name="clans_role_capacity_valid",
        ),
        {"schema": SCHEMA_CORE},
    )

    clan_id = identity_pk()
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    name = sa.Column(sa.String(128), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    affiliation_kind = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'clan'"))
    role_capacity = sa.Column(sa.Integer(), nullable=True)
    bonuses = sa.Column(sa.Text(), nullable=True)
    hidden_mechanics = sa.Column(sa.Text(), nullable=True)
    abilities = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    related_elements = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    source_url = sa.Column(sa.String(1024), nullable=True)
    source_sha256 = sa.Column(sa.String(64), nullable=True)


class ShinobiClass(DeclarativeBase):
    """Define an obtainable shinobi class and its progression rules."""

    __tablename__ = "classes"
    __table_args__ = (sa.UniqueConstraint("code", name="classes_code_key"), {"schema": SCHEMA_CORE})

    class_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))


class Element(DeclarativeBase):
    """Define a chakra nature, genome or other lineage and its catalog classification."""

    __tablename__ = "elements"
    __table_args__ = (
        sa.UniqueConstraint("code", name="elements_code_key"),
        sa.CheckConstraint("NOT is_dojutsu OR kind = 'kekkei_genkai'", name="elements_dojutsu_is_kekkei_genkai"),
        sa.CheckConstraint(
            "hidden_mechanics IS NULL OR kind = 'kekkei_genkai' OR is_dojutsu",
            name="elements_hidden_mechanics_genome_only",
        ),
        sa.CheckConstraint("shinobi.element_stages_valid(stages)", name="elements_stages_valid").ddl_if(
            dialect="postgresql"
        ),
        {"schema": SCHEMA_CORE},
    )

    element_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    kind = sa.Column(element_kind_enum, nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    bonuses = sa.Column(sa.Text(), nullable=True)
    hidden_mechanics = sa.Column(sa.Text(), nullable=True)
    has_chakra_control = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    abilities = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    is_dojutsu = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    stages = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    source_url = sa.Column(sa.String(1024), nullable=True)
    source_sha256 = sa.Column(sa.String(64), nullable=True)


class StatType(DeclarativeBase):
    """Define a character stat, its category and optional chakra control link."""

    __tablename__ = "stat_types"
    __table_args__ = (
        sa.UniqueConstraint("code", name="stat_types_code_key"),
        sa.UniqueConstraint("sort_order", name="stat_types_sort_order_key"),
        sa.UniqueConstraint("element_id", name="stat_types_element_key"),
        sa.CheckConstraint("element_id IS NULL OR kind = 'chakra_control'", name="stat_types_element_control_only"),
        {"schema": SCHEMA_CORE},
    )

    stat_type_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    kind = sa.Column(stat_kind_enum, nullable=False)
    sort_order = sa.Column(sa.Integer(), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    element_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id"), nullable=True)


class Character(DeclarativeBase):
    """Store the persistent profile and ownership of a shinobi, including status and selected-character flag."""

    __tablename__ = "characters"
    __table_args__ = (
        sa.CheckConstraint("age IS NULL OR age >= 0", name="characters_age_nonnegative"),
        sa.CheckConstraint("height_cm IS NULL OR height_cm > 0", name="characters_height_positive"),
        sa.CheckConstraint("weight_kg IS NULL OR weight_kg > 0", name="characters_weight_positive"),
        sa.Index(
            "characters_one_active_per_user_idx",
            "user_id",
            unique=True,
            postgresql_where=sa.text("is_active"),
        ),
        sa.CheckConstraint("NOT is_active OR status = 'active'", name="characters_selection_status_valid"),
        sa.CheckConstraint("profile_version >= 1", name="characters_profile_version_positive"),
        sa.UniqueConstraint("creation_request_id", name="characters_creation_request_key"),
        sa.UniqueConstraint("registration_request_id", name="characters_registration_request_key"),
        sa.Index(
            "characters_one_playable_per_user_idx",
            "user_id",
            unique=True,
            postgresql_where=sa.text("status = 'active'"),
        ),
        sa.Index("characters_village_status_idx", "village_id", "status"),
        {"schema": SCHEMA_CORE},
    )

    character_id = identity_pk()
    user_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id", ondelete="CASCADE"), nullable=False
    )
    creation_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id", name="characters_creation_request_fk", use_alter=True),
        nullable=True,
    )
    profile_version = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("1"))
    registration_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id", name="characters_registration_request_fk", use_alter=True
        ),
        nullable=True,
    )
    name = sa.Column(sa.String(256), nullable=False)
    age = sa.Column(sa.Integer(), nullable=True)
    height_cm = sa.Column(sa.Numeric(6, 2), nullable=True)
    weight_kg = sa.Column(sa.Numeric(7, 3), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    rank_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.ranks.rank_id"), nullable=True)
    clan_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id"), nullable=True)
    status = sa.Column(character_status_enum, nullable=False, server_default=sa.text("'pending'"))
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    biography = sa.Column(sa.Text(), nullable=True)
    questionnaire_url = sa.Column(sa.String(1024), nullable=True)
    origin_post_urls = sa.Column(JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb"))
    notes = sa.Column(sa.Text(), nullable=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class CharacterStat(DeclarativeBase):
    """Store the base, bonus and temporary components of one character's stat."""

    __tablename__ = "character_stats"
    __table_args__ = (
        sa.CheckConstraint("base_value >= 0", name="character_stats_base_nonnegative"),
        {"schema": SCHEMA_CORE},
    )

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    stat_type_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.stat_types.stat_type_id"), primary_key=True)
    base_value = sa.Column(DECIMAL_VALUE, nullable=True)
    bonus_value = sa.Column(DECIMAL_VALUE, nullable=True)
    temporary_value = sa.Column(DECIMAL_VALUE, nullable=True)
    updated_at = updated_at_column()


class CharacterClass(DeclarativeBase):
    """A row represents one acquisition; repeated acquisitions are intentionally allowed."""

    __tablename__ = "character_classes"
    __table_args__ = (sa.Index("character_classes_character_idx", "character_id"), {"schema": SCHEMA_CORE})

    character_class_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    class_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.classes.class_id"), nullable=False)
    acquired_at = created_at_column()
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    revoked_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id", name="character_classes_source_request_fk", use_alter=True
        ),
        nullable=True,
    )
    revoked_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id", name="character_classes_revoked_request_fk", use_alter=True
        ),
        nullable=True,
    )


class CharacterElement(DeclarativeBase):
    """Associate a shinobi with a chakra nature or genome and its current stage."""

    __tablename__ = "character_elements"
    __table_args__ = ({"schema": SCHEMA_CORE},)

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    element_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id"), primary_key=True)
    grant_type = sa.Column(sa.String(64), nullable=False, server_default=sa.text("'base'"))
    stage_code = sa.Column(sa.String(64), nullable=True)
    acquired_at = created_at_column()


class CharacterReputation(DeclarativeBase):
    """Track one character's reputation with a specific village."""

    __tablename__ = "character_reputations"
    __table_args__ = ({"schema": SCHEMA_CORE},)

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"), primary_key=True
    )
    value = sa.Column(DECIMAL_VALUE, nullable=True)
    updated_at = updated_at_column()


class FeatureDefinition(DeclarativeBase):
    """Store a reusable feature independently of its recipients."""

    __tablename__ = "feature_definitions"
    __table_args__ = ({"schema": SCHEMA_CORE},)

    definition_id = identity_pk()
    feature_type = sa.Column(feature_type_enum, nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=False)
    created_at = created_at_column()
    retired_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class CharacterFeature(DeclarativeBase):
    """Store an individual feature such as a unique talent, injury or inherited effect."""

    __tablename__ = "character_features"
    __table_args__ = (
        sa.Index("character_features_character_active_idx", "character_id", "is_active"),
        sa.Index("character_features_definition_active_idx", "definition_id", "is_active"),
        {"schema": SCHEMA_CORE},
    )

    feature_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    definition_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.feature_definitions.definition_id", ondelete="SET NULL")
    )
    feature_type = sa.Column(feature_type_enum, nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=False)
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    acquired_at = created_at_column()
    removed_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class CharacterWallet(DeclarativeBase):
    """Store the current carried and stored ryo balances for one character."""

    __tablename__ = "character_wallets"
    __table_args__ = (
        sa.CheckConstraint("balance_ryo >= 0", name="character_wallets_balance_nonnegative"),
        sa.CheckConstraint("storage_balance_ryo >= 0", name="character_wallets_storage_nonnegative"),
        {"schema": SCHEMA_CORE},
    )

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    balance_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    storage_balance_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    updated_at = updated_at_column()


class CharacterBattleStatistic(DeclarativeBase):
    """Store battle outcome counts for a character, including an imported baseline."""

    __tablename__ = "character_battle_statistics"
    __table_args__ = (
        sa.CheckConstraint("wins >= 0 AND losses >= 0 AND draws >= 0", name="character_battle_statistics_nonnegative"),
        {"schema": SCHEMA_CORE},
    )

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    wins = sa.Column(sa.Integer(), nullable=True)
    losses = sa.Column(sa.Integer(), nullable=True)
    draws = sa.Column(sa.Integer(), nullable=True)
    updated_at = updated_at_column()


class CharacterMissionStatistic(DeclarativeBase):
    """Store per-rank mission outcome counts for a character."""

    __tablename__ = "character_mission_statistics"
    __table_args__ = (
        sa.CheckConstraint(
            "success_count >= 0 AND failure_count >= 0", name="character_mission_statistics_nonnegative"
        ),
        {"schema": SCHEMA_CORE},
    )

    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    mission_rank = sa.Column(mission_rank_enum, primary_key=True)
    success_count = sa.Column(sa.Integer(), nullable=True)
    failure_count = sa.Column(sa.Integer(), nullable=True)
    updated_at = updated_at_column()
