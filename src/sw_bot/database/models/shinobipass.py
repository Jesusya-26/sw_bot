"""Account-level SHINOBIPASS terms, immutable administration and presentation content."""

# pylint: disable=too-few-public-methods
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import TIMESTAMP_TZ, created_at_column, identity_pk


class ShinobipassMembership(DeclarativeBase):
    """Store an independently granted term; administrator benefits are computed from live roles."""

    __tablename__ = "shinobipass_memberships"
    __table_args__ = ({"schema": "auth"},)
    user_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id", ondelete="CASCADE"), primary_key=True
    )
    expires_at = sa.Column(TIMESTAMP_TZ, nullable=False)


class ShinobipassAction(DeclarativeBase):
    """Record who granted or revoked access and deduplicate command retries."""

    __tablename__ = "shinobipass_actions"
    __table_args__ = (
        sa.UniqueConstraint("operation_key", name="shinobipass_actions_operation_key"),
        sa.CheckConstraint("kind IN ('grant', 'revoke')", name="shinobipass_actions_kind"),
        sa.CheckConstraint("days BETWEEN 0 AND 3650", name="shinobipass_actions_days"),
        {"schema": "auth"},
    )
    action_id = identity_pk()
    user_id = sa.Column(sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False)
    actor_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False)
    operation_key = sa.Column(sa.String(128), nullable=False)
    kind = sa.Column(sa.String(16), nullable=False)
    days = sa.Column(sa.Integer(), nullable=False)
    reason = sa.Column(sa.String(500), nullable=False)
    expires_at = sa.Column(TIMESTAMP_TZ, nullable=False)
    created_at = created_at_column()


class DossierAppearance(DeclarativeBase):
    """Keep paid presentation separate from approved gameplay data."""

    __tablename__ = "dossier_appearances"
    __table_args__ = (
        sa.CheckConstraint("theme IN ('standard', 'scroll', 'shadow', 'flame')", name="dossier_appearances_theme"),
        {"schema": "shinobi"},
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    theme = sa.Column(sa.String(16), nullable=False)
    title = sa.Column(sa.String(64), nullable=False, server_default=sa.text("''"))
    tagline = sa.Column(sa.String(240), nullable=False, server_default=sa.text("''"))
    editor_revision = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0"))
    designs = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    use_default = sa.Column(sa.Boolean(), nullable=False, server_default=sa.false())


class ShinobipassContent(DeclarativeBase):
    """Publish member text and register early features with an explicit public release."""

    __tablename__ = "shinobipass_content"
    __table_args__ = (
        sa.UniqueConstraint("operation_key", name="shinobipass_content_operation_key"),
        sa.Index(
            "shinobipass_live_feature", "feature_key", unique=True, postgresql_where=sa.text("removed_at IS NULL")
        ),
        sa.CheckConstraint("audience IN ('admins','pass','all')", name="shinobipass_audience"),
        sa.CheckConstraint("kind IN ('exclusive', 'early_access')", name="shinobipass_content_kind"),
        sa.CheckConstraint("feature_key IS NULL OR kind = 'early_access'", name="shinobipass_content_feature_kind"),
        {"schema": "auth"},
    )
    content_id = identity_pk()
    actor_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False)
    title = sa.Column(sa.String(160), nullable=False)
    body = sa.Column(sa.Text(), nullable=False)
    kind = sa.Column(sa.String(16), nullable=False)
    audience = sa.Column(sa.String(8), nullable=False, server_default="pass")
    entities = sa.Column(JSONB, nullable=False, server_default=sa.text("'[]'"))
    publish_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    queued_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    feature_key = sa.Column(sa.String(96), nullable=True)
    operation_key = sa.Column(sa.String(128), nullable=False)
    released_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    removed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    created_at = created_at_column()
