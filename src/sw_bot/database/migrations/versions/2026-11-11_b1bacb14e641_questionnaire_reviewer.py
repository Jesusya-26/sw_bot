"""Add a questionnaire-only review grant without assigning it to existing accounts."""

import sqlalchemy as sa
from alembic import op

revision = "b1bacb14e641"
down_revision = "a0a9bbfff530"
branch_labels = None
depends_on = None


def upgrade():
    """Add the grant and retire undelivered registration notices under the old routing."""
    op.add_column(
        "telegram_users",
        sa.Column("is_questionnaire_reviewer", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        schema="auth",
    )
    op.execute(
        """
        UPDATE workflow.notification_outbox AS outbox
        SET status = 'failed', locked_until = NULL, last_error = 'QuestionnaireRoutingChanged'
        FROM workflow.requests AS request
        WHERE request.request_id = outbox.request_id AND request.request_type = 'character_registration'
          AND outbox.event_type = 'request_submitted' AND outbox.status IN ('pending', 'processing')
        """
    )


def downgrade():
    """Remove the grant while retaining historical outbox outcomes."""
    op.drop_column("telegram_users", "is_questionnaire_reviewer", schema="auth")
