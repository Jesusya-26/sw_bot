# pylint: disable=too-few-public-methods
"""Immutable reviewed inventory mutations and their before/after audit state."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import DECIMAL_VALUE, JSONB, identity_pk


class RequestInventoryEffect(DeclarativeBase):
    """Record an approved inventory mutation with the before and after state for audit."""

    __tablename__ = "request_inventory_effects"
    __table_args__ = (
        sa.CheckConstraint("action IN ('add','update','remove')", name="request_inventory_effects_action_valid"),
        sa.CheckConstraint(
            "(action='add' AND inventory_item_id IS NULL AND item_template_id IS NOT NULL AND quantity IS NOT NULL) "
            "OR (action IN ('update','remove') AND inventory_item_id IS NOT NULL AND expected_state IS NOT NULL)",
            name="request_inventory_effects_target_valid",
        ),
        sa.CheckConstraint("quantity IS NULL OR quantity > 0", name="request_inventory_effects_quantity_positive"),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity::text NOT IN ('NaN','Infinity','-Infinity')",
            name="request_inventory_effects_quantity_finite",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint("jsonb_typeof(changes)='object'", name="request_inventory_effects_changes_object").ddl_if(
            dialect="postgresql"
        ),
        sa.CheckConstraint(
            "expected_state IS NULL OR length(expected_state)=64", name="request_inventory_effects_expected_valid"
        ),
        sa.Index("request_inventory_effects_request_idx", "request_id"),
        {"schema": "workflow"},
    )

    effect_id = identity_pk()
    request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id", ondelete="CASCADE"), nullable=False
    )
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id"), nullable=False)
    action = sa.Column(sa.String(16), nullable=False)
    inventory_item_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("inventory.inventory_items.inventory_item_id"), nullable=True
    )
    item_template_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("inventory.item_templates.item_template_id"), nullable=True
    )
    quantity = sa.Column(DECIMAL_VALUE, nullable=True)
    changes = sa.Column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    expected_state = sa.Column(sa.String(64), nullable=True)
    before_state = sa.Column(JSONB, nullable=True)
    after_state = sa.Column(JSONB, nullable=True)
