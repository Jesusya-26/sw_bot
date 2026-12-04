# pylint: disable=too-few-public-methods
"""Two technique catalogs and the techniques owned by characters."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    COMBAT_TECHNIQUE_CLASSIFICATION_CHECK,
    DECIMAL_VALUE,
    SCHEMA_CORE,
    SCHEMA_WORKFLOW,
    combat_technique_type_enum,
    created_at_column,
    identity_pk,
    social_technique_category_enum,
    technique_learning_status_enum,
    technique_rank_enum,
)

__all__ = [
    "CombatTechnique",
    "CombatTechniqueImport",
    "SocialTechnique",
    "CharacterCombatTechnique",
    "CharacterSocialTechnique",
]


class CombatTechnique(DeclarativeBase):
    """Define a combat technique's classification, rank, costs and catalog access requirements."""

    __tablename__ = "combat_techniques"
    __table_args__ = (
        sa.CheckConstraint("activation_chakra_cost >= 0", name="combat_techniques_activation_cost_nonnegative"),
        sa.CheckConstraint("activation_cost_override >= 0", name="combat_techniques_activation_override_nonnegative"),
        sa.CheckConstraint(
            "maintenance_chakra_cost IS NULL OR maintenance_chakra_cost >= 0",
            name="combat_techniques_maintenance_cost_nonnegative",
        ),
        sa.CheckConstraint("maintenance_cost_override >= 0", name="combat_techniques_maintenance_override_nonnegative"),
        sa.CheckConstraint("chakra_control_required >= 0", name="combat_techniques_control_nonnegative"),
        sa.CheckConstraint(COMBAT_TECHNIQUE_CLASSIFICATION_CHECK, name="combat_techniques_classification_valid"),
        sa.CheckConstraint(
            "attack_speed IS NULL OR (technique_type IS NOT NULL AND technique_type = 'attack' "
            "AND attack_speed IN ('low','medium','fast','superfast'))",
            name="combat_techniques_attack_speed_valid",
        ),
        sa.Index("combat_techniques_name_idx", "name"),
        {"schema": SCHEMA_CORE},
    )

    combat_technique_id = identity_pk()
    name = sa.Column(sa.String(256), nullable=False)
    rank = sa.Column(technique_rank_enum, nullable=True)
    technique_type = sa.Column(combat_technique_type_enum, nullable=True)
    technique_subtype = sa.Column(sa.String(32), nullable=True)
    activation_chakra_cost = sa.Column(DECIMAL_VALUE, nullable=True)
    activation_cost_override = sa.Column(DECIMAL_VALUE, nullable=True)
    maintenance_chakra_cost = sa.Column(DECIMAL_VALUE, nullable=True)
    maintenance_cost_override = sa.Column(DECIMAL_VALUE, nullable=True)
    maintenance_enabled = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    attack_speed = sa.Column(sa.String(16), nullable=True)
    chakra_control_required = sa.Column(sa.Numeric(4, 1), nullable=True)
    chakra_control_stat_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.stat_types.stat_type_id"), nullable=True
    )
    description = sa.Column(sa.Text(), nullable=True)
    access_reviewed = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    author_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="SET NULL"), nullable=True
    )
    clan_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id", ondelete="RESTRICT"))
    required_element_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id", ondelete="RESTRICT"), nullable=True
    )
    owner_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="RESTRICT")
    )
    created_at = created_at_column()


class CombatTechniqueImport(DeclarativeBase):
    """Bind a stable curated source identity to its accepted catalog definition."""

    __tablename__ = "combat_technique_imports"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    source_key = sa.Column(sa.String(64), primary_key=True)
    combat_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_sha256 = sa.Column(sa.String(64), nullable=False)
    definition_sha256 = sa.Column(sa.String(64), nullable=False)
    snapshot = sa.Column(JSONB, nullable=False)
    created_at = created_at_column()


class SocialTechnique(DeclarativeBase):
    """Define rules and independently optional personal and clan access."""

    __tablename__ = "social_techniques"
    __table_args__ = (sa.Index("social_techniques_name_idx", "name"), {"schema": SCHEMA_CORE})

    social_technique_id = identity_pk()
    name = sa.Column(sa.String(256), nullable=False)
    category = sa.Column(social_technique_category_enum, nullable=True)
    is_basic = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    description = sa.Column(sa.Text(), nullable=True)
    access_reviewed = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    clan_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id", ondelete="RESTRICT"))
    owner_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="RESTRICT")
    )
    created_at = created_at_column()


class CharacterCombatTechnique(DeclarativeBase):
    """Record a character's combat technique and its learning progress."""

    __tablename__ = "character_combat_techniques"
    __table_args__ = (
        sa.UniqueConstraint(
            "character_id", "combat_technique_id", name="character_combat_techniques_character_technique_key"
        ),
        sa.CheckConstraint("training_posts >= 0", name="character_combat_techniques_training_posts_nonnegative"),
        {"schema": SCHEMA_CORE},
    )

    character_combat_technique_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    combat_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id"), nullable=False
    )
    status = sa.Column(technique_learning_status_enum, nullable=False, server_default=sa.text("'known'"))
    training_posts = sa.Column(sa.Integer(), nullable=True)
    acquired_at = created_at_column()
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="character_combat_techniques_source_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )


class CharacterSocialTechnique(DeclarativeBase):
    """Record a character's acquisition and progress for a social technique."""

    __tablename__ = "character_social_techniques"
    __table_args__ = (
        sa.UniqueConstraint(
            "character_id", "social_technique_id", name="character_social_techniques_character_technique_key"
        ),
        {"schema": SCHEMA_CORE},
    )

    character_social_technique_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    social_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.social_techniques.social_technique_id"), nullable=False
    )
    status = sa.Column(technique_learning_status_enum, nullable=True)
    acquired_at = created_at_column()
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="character_social_techniques_source_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )
