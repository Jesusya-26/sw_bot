"""Seed Shigakure and complete directed awareness outside Sunagakure."""

# Alembic revision names and its dynamic operation proxy follow framework conventions.
# pylint: disable=invalid-name,no-member

from alembic import op

revision = "j39ea6bee523"
down_revision = "i28d95add412"
branch_labels = None
depends_on = None

SEED_SHIGA = """
INSERT INTO villages.villages (code, name, full_name, status)
VALUES ('shiga', 'Шигакуре', 'Шигакуре', 'active')
ON CONFLICT (code) DO NOTHING
"""

FILL_AWARENESS = """
INSERT INTO villages.village_awareness (source_village_id, target_village_id, value)
SELECT source.village_id, target.village_id, 0
FROM villages.villages source CROSS JOIN villages.villages target
WHERE source.village_id <> target.village_id
    AND source.code <> 'suna' AND target.code <> 'suna'
ON CONFLICT (source_village_id, target_village_id) DO NOTHING
"""

AWARENESS_GUARD = """
CREATE FUNCTION villages.guard_awareness_villages() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM village_id FROM villages.villages
    WHERE village_id IN (NEW.source_village_id, NEW.target_village_id)
    ORDER BY village_id FOR SHARE;
    IF EXISTS (
        SELECT 1 FROM villages.villages
        WHERE village_id IN (NEW.source_village_id, NEW.target_village_id) AND code = 'suna'
    ) THEN
        RAISE EXCEPTION 'Sunagakure does not participate in village awareness' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""

VILLAGE_CODE_GUARD = """
CREATE FUNCTION villages.guard_awareness_village_code() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM villages.village_awareness
        WHERE source_village_id = NEW.village_id OR target_village_id = NEW.village_id
    ) THEN
        RAISE EXCEPTION 'An awareness participant cannot become Sunagakure' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""


def upgrade():
    """Add Shigakure and missing directed awareness rows for eligible village pairs."""
    op.execute(SEED_SHIGA)
    op.execute(FILL_AWARENESS)
    op.execute(AWARENESS_GUARD)
    op.execute(VILLAGE_CODE_GUARD)
    op.execute(
        "CREATE TRIGGER village_awareness_no_suna BEFORE INSERT OR UPDATE ON villages.village_awareness "
        "FOR EACH ROW EXECUTE FUNCTION villages.guard_awareness_villages()"
    )
    op.execute(
        "CREATE TRIGGER village_awareness_code_no_suna BEFORE UPDATE OF code ON villages.villages "
        "FOR EACH ROW WHEN (OLD.code IS DISTINCT FROM NEW.code AND NEW.code = 'suna') "
        "EXECUTE FUNCTION villages.guard_awareness_village_code()"
    )


def downgrade():
    # Village identities and awareness may already belong to characters or gameplay history.
    """Undo the village seed and awareness rows introduced by this revision."""
    op.execute("DROP TRIGGER village_awareness_code_no_suna ON villages.villages")
    op.execute("DROP TRIGGER village_awareness_no_suna ON villages.village_awareness")
    op.execute("DROP FUNCTION villages.guard_awareness_village_code()")
    op.execute("DROP FUNCTION villages.guard_awareness_villages()")
