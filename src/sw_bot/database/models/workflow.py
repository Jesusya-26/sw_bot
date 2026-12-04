# pylint: disable=too-few-public-methods
"""Request queue, typed request details, and the effects approved with a request."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    COMBAT_TECHNIQUE_CLASSIFICATION_CHECK,
    DECIMAL_VALUE,
    JSONB,
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_INVENTORY,
    SCHEMA_VILLAGES,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    battle_result_enum,
    battle_status_enum,
    building_request_operation_enum,
    building_status_enum,
    character_status_enum,
    combat_technique_type_enum,
    created_at_column,
    effect_action_enum,
    feature_type_enum,
    identity_pk,
    inventory_condition_enum,
    inventory_request_operation_enum,
    mission_kind_enum,
    mission_rank_enum,
    mission_request_operation_enum,
    mission_result_enum,
    mission_status_enum,
    post_type_enum,
    profile_request_operation_enum,
    request_status_enum,
    request_type_enum,
    social_technique_category_enum,
    stat_component_enum,
    team_request_operation_enum,
    team_status_enum,
    technique_effect_action_enum,
    technique_kind_enum,
    technique_learning_status_enum,
    technique_rank_enum,
    technique_request_operation_enum,
    village_budget_category_enum,
)

__all__ = [
    "Request",
    "CharacterProfileRequestDetail",
    "CharacterRegistrationRequestDetail",
    "PostRequestDetail",
    "CombatTechniqueRequestDetail",
    "SocialTechniqueRequestDetail",
    "InventoryRequestDetail",
    "InventoryRequestItem",
    "MissionRequestDetail",
    "MissionRequestParticipant",
    "BattleRequestDetail",
    "BattleRequestParticipant",
    "TeamRequestDetail",
    "TeamRequestMember",
    "BuildingRequestDetail",
    "RequestStatEffect",
    "RequestStatisticsEffect",
    "RequestWalletEffect",
    "RequestReputationEffect",
    "RequestClassEffect",
    "RequestElementEffect",
    "RequestFeatureEffect",
    "RequestTechniqueEffect",
    "RequestVillageBudgetEffect",
    "RequestAwarenessEffect",
]


def _request_id(*, primary_key: bool = False) -> sa.Column:
    """Declare a request foreign key used by details or effects with the requested uniqueness."""
    return sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id", ondelete="CASCADE"),
        nullable=False,
        primary_key=primary_key,
    )


class Request(DeclarativeBase):
    """Store request ownership, routing and decision status independently of its typed payload."""

    __tablename__ = "requests"
    __table_args__ = (
        sa.CheckConstraint(
            "(status = 'pending' AND reviewer_user_id IS NULL AND decided_at IS NULL) OR "
            "(status IN ('approved', 'rejected') AND reviewer_user_id IS NOT NULL AND decided_at IS NOT NULL) OR "
            "(status = 'cancelled' AND decided_at IS NOT NULL)",
            name="requests_decision_state_valid",
        ),
        sa.CheckConstraint(
            "request_type <> 'manual_adjustment' OR submitter_comment IS NOT NULL",
            name="requests_manual_adjustment_comment_required",
        ),
        sa.UniqueConstraint("submitter_user_id", "submission_key", name="requests_submitter_submission_key"),
        sa.Index("requests_queue_idx", "status", "subject_village_id", "submitted_at"),
        sa.Index("requests_submitter_idx", "submitter_user_id", "submitted_at"),
        sa.Index(
            "requests_registration_owner_pending_idx",
            "submitter_user_id",
            unique=True,
            postgresql_where=sa.text("request_type = 'character_registration' AND status = 'pending'"),
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = identity_pk()
    request_type = sa.Column(request_type_enum, nullable=False)
    status = sa.Column(request_status_enum, nullable=False, server_default=sa.text("'pending'"))
    submitter_user_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False
    )
    subject_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="SET NULL"), nullable=True
    )
    subject_village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="SET NULL"), nullable=True
    )
    submission_key = sa.Column(sa.String(96), nullable=True)
    external_url = sa.Column(sa.String(1024), nullable=True)
    submitter_comment = sa.Column(sa.Text(), nullable=True)
    basis_post_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.character_posts.post_id", name="requests_basis_post_fk", use_alter=True),
        nullable=True,
    )
    reviewer_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True)
    decision_comment = sa.Column(sa.Text(), nullable=True)
    submitted_at = created_at_column()
    decided_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class CharacterRegistrationRequestDetail(DeclarativeBase):
    """Immutable entry documents and origin chosen before the dossier exists."""

    __tablename__ = "character_registration_request_details"
    __table_args__ = (
        sa.CheckConstraint(
            "clanless_bonus_kind IS NULL OR clanless_bonus_kind IN ('stats','genome','talent')",
            name="registration_bonus_kind_valid",
        ),
        sa.CheckConstraint("clan_id IS NULL OR clanless_bonus_kind IS NULL", name="registration_origin_exclusive"),
        {"schema": SCHEMA_WORKFLOW},
    )
    request_id = _request_id(primary_key=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False)
    clan_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id"), nullable=True)
    clanless_bonus_kind = sa.Column(sa.String(16), nullable=True)
    questionnaire_url = sa.Column(sa.String(1024), nullable=False)
    origin_post_urls = sa.Column(JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb"))


class CharacterProfileRequestDetail(DeclarativeBase):
    """Store the typed profile fields or dossier data submitted for character review."""

    __tablename__ = "character_profile_request_details"
    __table_args__ = (
        sa.CheckConstraint("age IS NULL OR age >= 0", name="profile_request_age_nonnegative"),
        sa.CheckConstraint("height_cm IS NULL OR height_cm > 0", name="profile_request_height_positive"),
        sa.CheckConstraint("weight_kg IS NULL OR weight_kg > 0", name="profile_request_weight_positive"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    expected_profile_version = sa.Column(sa.BigInteger(), nullable=True)
    operation = sa.Column(profile_request_operation_enum, nullable=False)
    owner_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    age = sa.Column(sa.Integer(), nullable=True)
    height_cm = sa.Column(sa.Numeric(6, 2), nullable=True)
    weight_kg = sa.Column(sa.Numeric(7, 3), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    rank_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.ranks.rank_id"), nullable=True)
    clan_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id"), nullable=True)
    status = sa.Column(character_status_enum, nullable=False)
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    biography = sa.Column(sa.Text(), nullable=True)
    questionnaire_url = sa.Column(sa.String(1024), nullable=True)
    origin_post_urls = sa.Column(JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb"))
    notes = sa.Column(sa.Text(), nullable=True)


class PostRequestDetail(DeclarativeBase):
    """Store a proposed roleplay post and its reference within the request workflow."""

    __tablename__ = "post_request_details"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    post_type = sa.Column(post_type_enum, nullable=False)
    url = sa.Column(sa.String(1024), nullable=False)
    posted_at = sa.Column(TIMESTAMP_TZ, nullable=False)
    comment = sa.Column(sa.Text(), nullable=True)


class CombatTechniqueRequestDetail(DeclarativeBase):
    """Store the proposed combat technique and progression changes awaiting review."""

    __tablename__ = "combat_technique_request_details"
    __table_args__ = (
        sa.CheckConstraint(
            "maintenance_cost_override >= 0", name="combat_technique_request_maintenance_override_nonnegative"
        ),
        sa.CheckConstraint(COMBAT_TECHNIQUE_CLASSIFICATION_CHECK, name="combat_technique_request_classification_valid"),
        sa.CheckConstraint(
            "attack_speed IS NULL OR (technique_type IS NOT NULL AND technique_type = 'attack' "
            "AND attack_speed IN ('low','medium','fast','superfast'))",
            name="combat_technique_request_attack_speed_valid",
        ),
        sa.CheckConstraint(
            "(operation = 'create' AND combat_technique_id IS NULL AND name IS NOT NULL "
            "AND rank IS NOT NULL AND technique_type IS NOT NULL AND description IS NOT NULL) OR "
            "(operation <> 'create' AND combat_technique_id IS NOT NULL)",
            name="combat_technique_request_target_valid",
        ),
        sa.CheckConstraint(
            "training_posts_delta IS NULL OR training_posts_delta > 0",
            name="combat_technique_request_training_positive",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    operation = sa.Column(technique_request_operation_enum, nullable=False)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True)
    combat_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id"), nullable=True
    )
    name = sa.Column(sa.String(256), nullable=True)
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
    author_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True
    )
    training_posts_delta = sa.Column(sa.Integer(), nullable=True)


class SocialTechniqueRequestDetail(DeclarativeBase):
    """Store the proposed social technique and progression changes awaiting review."""

    __tablename__ = "social_technique_request_details"
    __table_args__ = (
        sa.CheckConstraint(
            "(operation = 'create' AND social_technique_id IS NULL AND name IS NOT NULL "
            "AND category IS NOT NULL AND description IS NOT NULL) OR "
            "(operation <> 'create' AND social_technique_id IS NOT NULL)",
            name="social_technique_request_target_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    operation = sa.Column(technique_request_operation_enum, nullable=False)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True)
    social_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.social_techniques.social_technique_id"), nullable=True
    )
    name = sa.Column(sa.String(256), nullable=True)
    category = sa.Column(social_technique_category_enum, nullable=True)
    is_basic = sa.Column(sa.Boolean(), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)


class InventoryRequestDetail(DeclarativeBase):
    """Identify an inventory request and its intended inventory operation."""

    __tablename__ = "inventory_request_details"
    __table_args__ = (
        sa.CheckConstraint(
            "operation <> 'transfer' OR "
            "(source_character_id IS NOT NULL AND target_character_id IS NOT NULL "
            "AND source_character_id <> target_character_id)",
            name="inventory_request_transfer_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    operation = sa.Column(inventory_request_operation_enum, nullable=False)
    source_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True
    )
    target_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True
    )
    comment = sa.Column(sa.Text(), nullable=True)


class InventoryRequestItem(DeclarativeBase):
    """Record a single proposed item or item change within an inventory request."""

    __tablename__ = "inventory_request_items"
    __table_args__ = (
        sa.CheckConstraint(
            "(item_template_id IS NULL) <> (inventory_item_id IS NULL)",
            name="inventory_request_items_exactly_one_item_reference",
        ),
        sa.CheckConstraint("quantity > 0", name="inventory_request_items_quantity_positive"),
        sa.CheckConstraint(
            "unit_price_ryo IS NULL OR unit_price_ryo >= 0", name="inventory_request_items_price_nonnegative"
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    inventory_request_item_id = identity_pk()
    request_id = _request_id()
    item_template_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id"), nullable=True
    )
    inventory_item_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_INVENTORY}.inventory_items.inventory_item_id"), nullable=True
    )
    quantity = sa.Column(DECIMAL_VALUE, nullable=False)
    unit_price_ryo = sa.Column(sa.BigInteger(), nullable=True)
    custom_name = sa.Column(sa.String(256), nullable=True)
    condition = sa.Column(inventory_condition_enum, nullable=True)
    durability = sa.Column(sa.Numeric(5, 2), nullable=True)
    modification_description = sa.Column(sa.Text(), nullable=True)


class MissionRequestDetail(DeclarativeBase):
    """Store the mission data associated with a workflow request."""

    __tablename__ = "mission_request_details"
    __table_args__ = (
        sa.CheckConstraint("total_reward_ryo >= 0", name="mission_request_reward_nonnegative"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    operation = sa.Column(mission_request_operation_enum, nullable=False)
    mission_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.missions.mission_id"), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    mission_rank = sa.Column(mission_rank_enum, nullable=False)
    mission_kind = sa.Column(mission_kind_enum, nullable=False)
    title = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    external_url = sa.Column(sa.String(1024), nullable=True)
    status = sa.Column(mission_status_enum, nullable=False)
    result = sa.Column(mission_result_enum, nullable=False)
    total_reward_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    started_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    completed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    expected_mission_revision = sa.Column(sa.BigInteger(), nullable=True)


class MissionRequestParticipant(DeclarativeBase):
    """List proposed mission participants attached to the request."""

    __tablename__ = "mission_request_participants"
    __table_args__ = (
        sa.CheckConstraint("reward_ryo >= 0", name="mission_request_participants_reward_nonnegative"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_id = _request_id(primary_key=True)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), primary_key=True)
    role = sa.Column(sa.String(128), nullable=True)
    result = sa.Column(mission_result_enum, nullable=False)
    reward_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    notes = sa.Column(sa.Text(), nullable=True)


class BattleRequestDetail(DeclarativeBase):
    """Store the battle data associated with a workflow request."""

    __tablename__ = "battle_request_details"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    battle_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.battles.battle_id"), nullable=True)
    title = sa.Column(sa.String(256), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    judge_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True)
    external_url = sa.Column(sa.String(1024), nullable=False)
    status = sa.Column(battle_status_enum, nullable=False)
    summary = sa.Column(sa.Text(), nullable=True)
    happened_at = sa.Column(TIMESTAMP_TZ, nullable=False)


class BattleRequestParticipant(DeclarativeBase):
    """Record a proposed battle participant and result in the submitted request."""

    __tablename__ = "battle_request_participants"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), primary_key=True)
    side = sa.Column(sa.String(64), nullable=True)
    result = sa.Column(battle_result_enum, nullable=False)
    notes = sa.Column(sa.Text(), nullable=True)


class TeamRequestDetail(DeclarativeBase):
    """Store team details proposed through a workflow request."""

    __tablename__ = "team_request_details"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    operation = sa.Column(team_request_operation_enum, nullable=False)
    team_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.teams.team_id"), nullable=True)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=True)
    name = sa.Column(sa.String(256), nullable=True)
    specialization = sa.Column(sa.String(256), nullable=True)
    status = sa.Column(team_status_enum, nullable=True)


class TeamRequestMember(DeclarativeBase):
    """Record a proposed membership change within a team request."""

    __tablename__ = "team_request_members"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), primary_key=True)
    action = sa.Column(effect_action_enum, nullable=False)
    role = sa.Column(sa.String(128), nullable=True)


class BuildingRequestDetail(DeclarativeBase):
    """Store building changes proposed through a workflow request."""

    __tablename__ = "building_request_details"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)

    request_id = _request_id(primary_key=True)
    operation = sa.Column(building_request_operation_enum, nullable=False)
    village_building_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_buildings.village_building_id"), nullable=True
    )
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False)
    building_type_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.building_types.building_type_id"), nullable=True
    )
    name = sa.Column(sa.String(256), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)
    status = sa.Column(building_status_enum, nullable=True)
    visited_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class RequestStatEffect(DeclarativeBase):
    """Record an approved change to a specific component of a character's stat."""

    __tablename__ = "request_stat_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "(mode IS NULL AND delta IS NOT NULL AND delta <> 0 AND value IS NULL) OR "
            "(mode IS NOT NULL AND mode = 'set' AND delta IS NULL)",
            name="request_stat_effects_mode_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_stat_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    stat_type_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.stat_types.stat_type_id"), nullable=False)
    component = sa.Column(stat_component_enum, nullable=False)
    delta = sa.Column(DECIMAL_VALUE, nullable=True)
    mode = sa.Column(sa.String(8), nullable=True)
    value = sa.Column(DECIMAL_VALUE, nullable=True)
    expected_value = sa.Column(DECIMAL_VALUE, nullable=True)


class RequestStatisticsEffect(DeclarativeBase):
    """Record an approved correction to one battle or mission counter."""

    __tablename__ = "request_statistics_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "(mission_rank IS NULL AND counter IN ('wins', 'losses', 'draws')) OR "
            "(mission_rank IS NOT NULL AND counter IN ('success_count', 'failure_count'))",
            name="request_statistics_effects_counter_valid",
        ),
        sa.CheckConstraint("count >= 0 AND expected_count >= 0", name="request_statistics_effects_nonnegative"),
        sa.Index("request_statistics_effects_request_idx", "request_id"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_statistics_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    mission_rank = sa.Column(mission_rank_enum, nullable=True)
    counter = sa.Column(sa.String(24), nullable=False)
    count = sa.Column(sa.Integer(), nullable=True)
    expected_count = sa.Column(sa.Integer(), nullable=True)


class RequestWalletEffect(DeclarativeBase):
    """Record the personal wallet adjustment applied by an approved request."""

    __tablename__ = "request_wallet_effects"
    __table_args__ = (
        sa.CheckConstraint("amount_ryo <> 0", name="request_wallet_effects_amount_nonzero"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_wallet_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    amount_ryo = sa.Column(sa.BigInteger(), nullable=False)
    expected_balance_ryo = sa.Column(sa.BigInteger(), nullable=True)


class RequestReputationEffect(DeclarativeBase):
    """Record an approved change to a character's reputation with a village."""

    __tablename__ = "request_reputation_effects"
    __table_args__ = (
        sa.CheckConstraint("delta <> 0", name="request_reputation_effects_delta_nonzero"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_reputation_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False)
    delta = sa.Column(DECIMAL_VALUE, nullable=False)
    expected_value = sa.Column(DECIMAL_VALUE, nullable=True)


class RequestClassEffect(DeclarativeBase):
    """Record a class acquisition or removal authorized by a request."""

    __tablename__ = "request_class_effects"
    __table_args__ = (
        sa.CheckConstraint("action IN ('add', 'remove')", name="request_class_effects_action_valid"),
        sa.CheckConstraint(
            "(action = 'add' AND character_class_id IS NULL) OR "
            "(action = 'remove' AND character_class_id IS NOT NULL)",
            name="request_class_effects_acquisition_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_class_effect_id = identity_pk()
    character_class_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.character_classes.character_class_id"), nullable=True
    )
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    class_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.classes.class_id"), nullable=False)
    action = sa.Column(effect_action_enum, nullable=False)


class RequestElementEffect(DeclarativeBase):
    """Record a chakra nature or genome change authorized by a request."""

    __tablename__ = "request_element_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "(action = 'add' AND expected_stage_code IS NULL) OR "
            "(action = 'remove' AND stage_code IS NULL AND expected_stage_code IS NULL) OR "
            "(action = 'update' AND stage_code IS NOT NULL AND grant_type IS NULL)",
            name="request_element_effects_action_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_element_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    element_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id"), nullable=False)
    action = sa.Column(effect_action_enum, nullable=False)
    grant_type = sa.Column(sa.String(64), nullable=True)
    stage_code = sa.Column(sa.String(64), nullable=True)
    expected_stage_code = sa.Column(sa.String(64), nullable=True)


class RequestFeatureEffect(DeclarativeBase):
    """Record the addition, removal or update of a character feature approved in a request."""

    __tablename__ = "request_feature_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "(action = 'add' AND feature_id IS NULL AND feature_type IS NOT NULL AND name IS NOT NULL "
            "AND description IS NOT NULL) OR (action IN ('remove', 'update') AND feature_id IS NOT NULL)",
            name="request_feature_effects_target_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_feature_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    feature_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.character_features.feature_id"), nullable=True
    )
    action = sa.Column(effect_action_enum, nullable=False)
    feature_type = sa.Column(feature_type_enum, nullable=True)
    name = sa.Column(sa.String(256), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)
    expected_state = sa.Column(JSONB, nullable=True)


class RequestTechniqueEffect(DeclarativeBase):
    """Record approved learning or progression changes to one character technique."""

    __tablename__ = "request_technique_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "(technique_kind = 'combat' AND combat_technique_id IS NOT NULL AND social_technique_id IS NULL) OR "
            "(technique_kind = 'social' AND social_technique_id IS NOT NULL AND combat_technique_id IS NULL)",
            name="request_technique_effects_kind_valid",
        ),
        sa.CheckConstraint(
            "training_posts_delta IS NULL OR training_posts_delta > 0",
            name="request_technique_effects_training_positive",
        ),
        sa.CheckConstraint(
            "initial_training_posts IS NULL OR initial_training_posts >= 0",
            name="request_technique_effects_initial_training_nonnegative",
        ),
        sa.CheckConstraint(
            "learning_status IS NULL OR (action = 'grant' AND learning_status IN ('known', 'learning'))",
            name="request_technique_effects_grant_status_valid",
        ),
        sa.CheckConstraint(
            "initial_training_posts IS NULL OR (action = 'grant' AND technique_kind = 'combat')",
            name="request_technique_effects_initial_training_valid",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_technique_effect_id = identity_pk()
    request_id = _request_id()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    technique_kind = sa.Column(technique_kind_enum, nullable=False)
    action = sa.Column(technique_effect_action_enum, nullable=False)
    combat_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id"), nullable=True
    )
    social_technique_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.social_techniques.social_technique_id"), nullable=True
    )
    training_posts_delta = sa.Column(sa.Integer(), nullable=True)
    learning_status = sa.Column(technique_learning_status_enum, nullable=True)
    initial_training_posts = sa.Column(sa.Integer(), nullable=True)
    changes = sa.Column(JSONB, nullable=True)
    expected_state = sa.Column(JSONB, nullable=True)


class RequestVillageBudgetEffect(DeclarativeBase):
    """Record a request's approved adjustment to a village treasury."""

    __tablename__ = "request_village_budget_effects"
    __table_args__ = (
        sa.CheckConstraint("amount_ryo <> 0", name="request_village_budget_effects_amount_nonzero"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_village_budget_effect_id = identity_pk()
    request_id = _request_id()
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False)
    amount_ryo = sa.Column(sa.BigInteger(), nullable=False)
    category = sa.Column(village_budget_category_enum, nullable=False)
    description = sa.Column(sa.Text(), nullable=False)


class RequestAwarenessEffect(DeclarativeBase):
    """Record a request's approved change to directional village awareness."""

    __tablename__ = "request_awareness_effects"
    __table_args__ = (
        sa.CheckConstraint(
            "source_village_id <> target_village_id", name="request_awareness_effects_distinct_villages"
        ),
        sa.CheckConstraint("delta <> 0", name="request_awareness_effects_delta_nonzero"),
        {"schema": SCHEMA_WORKFLOW},
    )

    request_awareness_effect_id = identity_pk()
    request_id = _request_id()
    source_village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False
    )
    target_village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False
    )
    delta = sa.Column(sa.Integer(), nullable=False)
