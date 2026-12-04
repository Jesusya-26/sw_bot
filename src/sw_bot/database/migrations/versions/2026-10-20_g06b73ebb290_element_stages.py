"""Store source-backed dojutsu stages and explicit character selections."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "g06b73ebb290"
down_revision = "f95a62daa189"
branch_labels = None
depends_on = None

STAGES_VALID_SQL = """
CREATE FUNCTION shinobi.element_stages_valid(definitions jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE stage jsonb; member jsonb; field_name text; stage_code text; seen text[] := ARRAY[]::text[];
BEGIN
    IF jsonb_typeof(definitions) IS DISTINCT FROM 'array' THEN RETURN false; END IF;
    IF jsonb_array_length(definitions) > 500 THEN RETURN false; END IF;
    FOR stage IN SELECT value FROM jsonb_array_elements(definitions) LOOP
        IF jsonb_typeof(stage) IS DISTINCT FROM 'object'
           OR jsonb_typeof(stage->'code') IS DISTINCT FROM 'string'
           OR jsonb_typeof(stage->'name') IS DISTINCT FROM 'string'
           OR jsonb_typeof(stage->'description') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
        stage_code := stage->>'code';
        IF stage_code !~ '^[A-Za-z0-9_-]{1,64}$' OR stage_code = ANY(seen)
           OR length(btrim(stage->>'name')) = 0 OR length(stage->>'name') > 256 THEN RETURN false; END IF;
        seen := array_append(seen, stage_code);
        FOREACH field_name IN ARRAY ARRAY['conditions', 'aliases'] LOOP
            IF stage ? field_name THEN
                IF jsonb_typeof(stage->field_name) IS DISTINCT FROM 'array' THEN RETURN false; END IF;
                FOR member IN SELECT value FROM jsonb_array_elements(stage->field_name) LOOP
                    IF jsonb_typeof(member) IS DISTINCT FROM 'string'
                       OR length(btrim(member #>> '{}')) = 0 THEN RETURN false; END IF;
                END LOOP;
            END IF;
        END LOOP;
        IF stage ? 'source' AND jsonb_typeof(stage->'source') IS DISTINCT FROM 'object' THEN RETURN false; END IF;
    END LOOP;
    RETURN true;
END $$
"""

CHARACTER_STAGE_SQL = """
CREATE FUNCTION shinobi.validate_character_element_stage() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE definitions jsonb;
BEGIN
    IF NEW.stage_code IS NULL THEN RETURN NEW; END IF;
    SELECT element.stages INTO definitions FROM shinobi.elements element
    WHERE element.element_id = NEW.element_id FOR SHARE;
    IF NOT FOUND THEN RETURN NEW; END IF;
    IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(definitions) stage
                   WHERE stage->>'code' = NEW.stage_code) THEN
        RAISE EXCEPTION 'selected stage does not belong to the character element' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""

CATALOG_STAGE_SQL = """
CREATE FUNCTION shinobi.guard_element_stage_references() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT shinobi.element_stages_valid(NEW.stages) THEN
        RAISE EXCEPTION 'invalid element stage definitions' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM shinobi.character_elements selected
        WHERE selected.element_id = OLD.element_id AND selected.stage_code IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(NEW.stages) stage
                          WHERE stage->>'code' = selected.stage_code)
    ) THEN
        RAISE EXCEPTION 'cannot remove an element stage selected by a character' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""


def upgrade() -> None:
    """Store available lineage stages and the stage selected by a character."""
    op.add_column(
        "elements",
        sa.Column("is_dojutsu", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        schema="shinobi",
    )
    op.add_column(
        "elements",
        sa.Column("stages", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        schema="shinobi",
    )
    op.add_column("character_elements", sa.Column("stage_code", sa.String(64), nullable=True), schema="shinobi")
    op.execute(STAGES_VALID_SQL)
    op.create_check_constraint(
        "elements_stages_valid", "elements", "shinobi.element_stages_valid(stages)", schema="shinobi"
    )
    op.create_check_constraint(
        "elements_dojutsu_is_kekkei_genkai", "elements", "NOT is_dojutsu OR kind = 'kekkei_genkai'", schema="shinobi"
    )
    op.execute(CHARACTER_STAGE_SQL)
    op.execute(CATALOG_STAGE_SQL)
    op.execute(
        "CREATE TRIGGER character_element_stage_validate BEFORE INSERT OR UPDATE OF element_id, stage_code ON shinobi.character_elements FOR EACH ROW EXECUTE FUNCTION shinobi.validate_character_element_stage()"
    )
    op.execute(
        "CREATE TRIGGER element_stage_references_guard BEFORE UPDATE OF stages ON shinobi.elements FOR EACH ROW EXECUTE FUNCTION shinobi.guard_element_stage_references()"
    )


def downgrade() -> None:
    """Remove explicit lineage stages after enforcing the revision's data safety checks."""
    op.execute("DROP TRIGGER element_stage_references_guard ON shinobi.elements")
    op.execute("DROP TRIGGER character_element_stage_validate ON shinobi.character_elements")
    op.execute("DROP FUNCTION shinobi.guard_element_stage_references()")
    op.execute("DROP FUNCTION shinobi.validate_character_element_stage()")
    op.drop_constraint("elements_stages_valid", "elements", schema="shinobi", type_="check")
    op.drop_constraint("elements_dojutsu_is_kekkei_genkai", "elements", schema="shinobi", type_="check")
    op.execute("DROP FUNCTION shinobi.element_stages_valid(jsonb)")
    op.drop_column("character_elements", "stage_code", schema="shinobi")
    op.drop_column("elements", "stages", schema="shinobi")
    op.drop_column("elements", "is_dojutsu", schema="shinobi")
