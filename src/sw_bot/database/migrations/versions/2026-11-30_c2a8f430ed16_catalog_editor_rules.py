"""Record approved genome stage changes and ignore the retired stack setting."""

import sqlalchemy as sa
from alembic import op

revision = "c2a8f430ed16"
down_revision = "d04731af9e62"
branch_labels = None
depends_on = None

SCHEMA = "workflow"
TABLE = "request_element_effects"
ACTION = "request_element_effects_action_valid"
LEGACY_STACK_GUARD = "OR (template.is_stackable = false AND item.quantity <> 1)"
MODIFIED_GUARD = "OR (item.quantity <> 1 AND EXISTS (SELECT 1 FROM inventory.item_modifications modification"
ROW_LOOKUP = """SELECT is_stackable INTO template_stackable
          FROM inventory.item_templates WHERE item_template_id = NEW.item_template_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'item template % does not exist', NEW.item_template_id; END IF;
        IF NOT template_stackable AND NEW.quantity <> 1 THEN
            RAISE EXCEPTION 'non-stackable items must have quantity 1';
        END IF;"""
ITEM_LOOKUP = """PERFORM 1 FROM inventory.item_templates WHERE item_template_id = NEW.item_template_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'item template % does not exist', NEW.item_template_id; END IF;"""
ROW_DECLARATION = "DECLARE template_stackable boolean;\n    BEGIN"


def _replace_stack_guard(function, old, new):
    """Change only the obsolete guard within the currently installed inventory rules."""
    op.execute(
        f"""
        DO $stack_guard$
        DECLARE
            definition text := pg_get_functiondef('inventory.{function}()'::regprocedure);
            old_fragment text := $previous${old}$previous$;
            new_fragment text := $replacement${new}$replacement$;
        BEGIN
            IF length(definition) - length(replace(definition, old_fragment, '')) <> length(old_fragment) THEN
                RAISE EXCEPTION 'Unexpected inventory stack guard in {function}';
            END IF;
            EXECUTE replace(definition, old_fragment, new_fragment);
        END
        $stack_guard$;
        """
    )


def _split_byakugan_descriptions():
    """Replace only untouched grouped source descriptions, retaining original evidence."""
    op.execute(
        """
        UPDATE shinobi.elements element
           SET stages = (
               SELECT jsonb_agg(
                   CASE WHEN stage.value->>'description' = legacy.old_description
                             AND stage.value->'source'->>'node_path' = legacy.node_path
                        THEN jsonb_set(stage.value, '{description}', to_jsonb(legacy.description))
                        ELSE stage.value END
                   ORDER BY stage.ordinality)
               FROM jsonb_array_elements(element.stages) WITH ORDINALITY stage
               LEFT JOIN (VALUES
                   ('rank_2', '26.1', '2–3 ранги: +10/+15 Восприятие, обзор чакры в радиусе 25м/35м.' || chr(10) ||
                       'Затраты чакры: 6 на активацию и 3 на поддержание',
                       '+10 к восприятию. Обзор чакры в радиусе 25 м. Чакра на активацию — 6, на поддержание — 3.'),
                   ('rank_3', '26.1', '2–3 ранги: +10/+15 Восприятие, обзор чакры в радиусе 25м/35м.' || chr(10) ||
                       'Затраты чакры: 6 на активацию и 3 на поддержание',
                       '+15 к восприятию. Обзор чакры в радиусе 35 м. Чакра на активацию — 6, на поддержание — 3.'),
                   ('rank_4', '26.2', '4-5 ранги: +20/+25 Восприятие, обзор чакры в радиусе 45/70 м.' || chr(10) ||
                       'Затраты чакры: 6 на активацию и 3 на поддержание',
                       '+20 к восприятию. Обзор чакры в радиусе 45 м. Чакра на активацию — 6, на поддержание — 3.'),
                   ('rank_5', '26.2', '4-5 ранги: +20/+25 Восприятие, обзор чакры в радиусе 45/70 м.' || chr(10) ||
                       'Затраты чакры: 6 на активацию и 3 на поддержание',
                       '+25 к восприятию. Обзор чакры в радиусе 70 м. Чакра на активацию — 6, на поддержание — 3.')
               ) legacy(code, node_path, old_description, description) ON stage.value->>'code' = legacy.code
           )
         WHERE element.code = 'byakugan' AND jsonb_array_length(element.stages) > 0
        """
    )


def upgrade():
    """Store the current and proposed stages on approved request effects."""
    op.add_column(TABLE, sa.Column("stage_code", sa.String(64)), schema=SCHEMA)
    op.add_column(TABLE, sa.Column("expected_stage_code", sa.String(64)), schema=SCHEMA)
    op.drop_constraint(ACTION, TABLE, schema=SCHEMA, type_="check")
    op.create_check_constraint(
        ACTION,
        TABLE,
        "(action = 'add' AND expected_stage_code IS NULL) OR "
        "(action = 'remove' AND stage_code IS NULL AND expected_stage_code IS NULL) OR "
        "(action = 'update' AND stage_code IS NOT NULL AND grant_type IS NULL)",
        schema=SCHEMA,
    )
    _replace_stack_guard("validate_structure", LEGACY_STACK_GUARD, "")
    _replace_stack_guard("validate_inventory_item", ROW_LOOKUP, ITEM_LOOKUP)
    _replace_stack_guard("validate_inventory_item", ROW_DECLARATION, "BEGIN")
    _split_byakugan_descriptions()


def downgrade():
    """Keep approved stage history and newly grouped inventory valid."""
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM workflow.request_element_effects WHERE stage_code IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot remove approved stage change history';
            END IF;
        END $$;
        """
    )
    _replace_stack_guard(
        "validate_structure", MODIFIED_GUARD, LEGACY_STACK_GUARD + "\n               " + MODIFIED_GUARD
    )
    _replace_stack_guard("validate_inventory_item", "BEGIN", ROW_DECLARATION)
    _replace_stack_guard("validate_inventory_item", ITEM_LOOKUP, ROW_LOOKUP)
    op.execute("SELECT inventory.validate_structure()")
    op.drop_constraint(ACTION, TABLE, schema=SCHEMA, type_="check")
    op.create_check_constraint(ACTION, TABLE, "action IN ('add', 'remove')", schema=SCHEMA)
    op.drop_column(TABLE, "expected_stage_code", schema=SCHEMA)
    op.drop_column(TABLE, "stage_code", schema=SCHEMA)
