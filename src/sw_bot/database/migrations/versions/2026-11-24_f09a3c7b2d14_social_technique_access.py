"""Keep public social catalog records and enforce newly entered access rules."""

# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "f09a3c7b2d14"
down_revision = "8ebc47df56e2"
branch_labels = None
depends_on = None

ACCESS_TRIGGER = """
CREATE FUNCTION shinobi.check_social_technique_access() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    technique shinobi.social_techniques%ROWTYPE;
    recipient shinobi.characters%ROWTYPE;
BEGIN
    SELECT * INTO technique FROM shinobi.social_techniques
        WHERE social_technique_id = NEW.social_technique_id FOR SHARE;
    SELECT * INTO recipient FROM shinobi.characters
        WHERE character_id = NEW.character_id FOR SHARE;
    IF (technique.clan_id IS NOT NULL AND technique.clan_id IS DISTINCT FROM recipient.clan_id)
        OR (technique.owner_character_id IS NOT NULL AND technique.owner_character_id IS DISTINCT FROM NEW.character_id)
    THEN
        RAISE EXCEPTION 'Technique access denied for character' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""


def upgrade():
    """Add optional restrictions and grandfather existing public catalog rows."""
    op.add_column(
        "social_techniques",
        sa.Column("access_reviewed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        schema="shinobi",
    )
    for field, target, key in (("clan_id", "clans", "clan_id"), ("owner_character_id", "characters", "character_id")):
        op.add_column("social_techniques", sa.Column(field, sa.BigInteger()), schema="shinobi")
        op.create_foreign_key(
            f"social_techniques_{field}_fkey",
            "social_techniques",
            target,
            [field],
            [key],
            source_schema="shinobi",
            referent_schema="shinobi",
            ondelete="RESTRICT",
        )
    op.execute(ACCESS_TRIGGER)
    op.execute(
        """CREATE TRIGGER character_social_techniques_access
        BEFORE INSERT OR UPDATE OF character_id, social_technique_id ON shinobi.character_social_techniques
        FOR EACH ROW EXECUTE FUNCTION shinobi.check_social_technique_access()"""
    )


def downgrade():
    """Remove the restrictions and their acquisition guard."""
    op.execute("DROP TRIGGER character_social_techniques_access ON shinobi.character_social_techniques")
    op.execute("DROP FUNCTION shinobi.check_social_technique_access()")
    for field in ("owner_character_id", "clan_id"):
        op.drop_constraint(f"social_techniques_{field}_fkey", "social_techniques", schema="shinobi", type_="foreignkey")
        op.drop_column("social_techniques", field, schema="shinobi")
    op.drop_column("social_techniques", "access_reviewed", schema="shinobi")
