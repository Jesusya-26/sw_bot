"""Store the viewer's personal dossier presentation preference."""

import sqlalchemy as sa
from alembic import op

revision = "5a6f9c2d1140"
down_revision = "8f9a12c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "telegram_users",
        sa.Column("is_presentation_mode", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema="auth",
    )


def downgrade() -> None:
    op.drop_column("telegram_users", "is_presentation_mode", schema="auth")
