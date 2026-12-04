# pylint: disable=line-too-long,protected-access
"""Canonical catalog definitions, retired receipts and reviewed sealing corrections."""

from sw_bot.database.migrations import inventory_instances_sql, inventory_sealing_operation_sql


def _active(statement: str) -> str:
    """Reissue the frozen graph rules over active instances while retaining history."""
    return statement.replace("inventory.inventory_items", "inventory.active_inventory_items").replace(
        "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1
    )


ATTRIBUTION_SQL = (
    "ALTER TABLE inventory.sealed_techniques DISABLE TRIGGER b_inventory_structure_history",
    r"""UPDATE inventory.sealed_techniques filling SET
        technique_owner_label=coalesce(filling.technique_owner_label,
            substring(item.custom_description FROM '(?im)^\s*Владелец[^\r\n:]*техники\s*:\s*([^\r\n]+)')),
        sealed_by_label=coalesce(
            substring(item.custom_description FROM '(?im)^\s*Автор\s+запечатывания\s*:\s*([^\r\n]+)'),
            filling.sealed_by_label)
        FROM inventory.inventory_items item WHERE item.inventory_item_id=filling.container_item_id""",
    "SET CONSTRAINTS ALL IMMEDIATE",
    "ALTER TABLE inventory.sealed_techniques ENABLE TRIGGER b_inventory_structure_history",
    r"""UPDATE inventory.item_modifications modification
        SET author_label=coalesce(modification.author_label,
            CASE WHEN modification.modification_type='seal' THEN
                substring(item.custom_description FROM '(?im)^\s*Автор\s+запечатывания\s*:\s*([^\r\n]+)') END,
            substring(item.custom_description FROM '(?im)^\s*Автор\s*:\s*([^\r\n]+)'))
        FROM inventory.inventory_items item WHERE item.inventory_item_id=modification.inventory_item_id""",
    r"""WITH labels AS (
        SELECT modification.item_modification_id, coalesce(
            modification.properties->>'technique_owner_label',
            substring(CASE WHEN jsonb_typeof(modification.properties->'source_notes')='array' THEN
                (SELECT string_agg(note,E'\n') FROM jsonb_array_elements_text(modification.properties->'source_notes') AS notes(note))
                END FROM '(?im)^\s*Владелец[^\r\n:]*техники\s*:\s*([^\r\n]+)'),
            substring(modification.description FROM '(?im)^\s*Владелец[^\r\n:]*техники\s*:\s*([^\r\n]+)'),
            CASE WHEN (SELECT count(*) FROM inventory.item_modifications other
                       WHERE other.inventory_item_id=item.inventory_item_id)=1 THEN
                substring(item.custom_description FROM '(?im)^\s*Владелец[^\r\n:]*техники\s*:\s*([^\r\n]+)') END
        ) AS owner_label
        FROM inventory.item_modifications modification
        JOIN inventory.inventory_items item USING(inventory_item_id)
        WHERE modification.modification_type IN ('seal','craft')
    ) UPDATE inventory.item_modifications modification
      SET properties=modification.properties||jsonb_build_object('technique_owner_label',labels.owner_label)
      FROM labels WHERE modification.item_modification_id=labels.item_modification_id AND labels.owner_label IS NOT NULL""",
    "SET CONSTRAINTS ALL IMMEDIATE",
    "SET CONSTRAINTS ALL DEFERRED",
)

RETIREMENT_SQL = """CREATE FUNCTION inventory.validate_retirement()
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM inventory.inventory_items child
        JOIN inventory.inventory_items parent ON parent.inventory_item_id=child.parent_item_id
        WHERE child.retired_at IS NULL AND parent.retired_at IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM inventory.sealed_items receipt
        JOIN inventory.inventory_items cargo ON cargo.inventory_item_id=receipt.item_id
        JOIN inventory.inventory_items carrier ON carrier.inventory_item_id=receipt.container_item_id
        WHERE receipt.released_at IS NULL AND (cargo.retired_at IS NOT NULL OR carrier.retired_at IS NOT NULL)
    ) OR EXISTS (
        SELECT 1 FROM inventory.sealed_techniques filling
        JOIN inventory.inventory_items carrier ON carrier.inventory_item_id=filling.container_item_id
        WHERE filling.consumed_at IS NULL AND carrier.retired_at IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM inventory.contained_characters placement
        JOIN inventory.inventory_items carrier ON carrier.inventory_item_id=placement.container_item_id
        WHERE placement.released_at IS NULL AND carrier.retired_at IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM inventory.item_mount_installations installation
        JOIN inventory.inventory_items carrier ON carrier.inventory_item_id=installation.host_item_id
        JOIN inventory.inventory_items cargo ON cargo.inventory_item_id=installation.component_item_id
        WHERE installation.removed_at IS NULL AND (carrier.retired_at IS NOT NULL OR cargo.retired_at IS NOT NULL)
    ) OR EXISTS (
        SELECT 1 FROM inventory.puppet_installations installation
        JOIN inventory.inventory_items carrier ON carrier.inventory_item_id=installation.puppet_item_id
        JOIN inventory.inventory_items cargo ON cargo.inventory_item_id=installation.component_item_id
        WHERE installation.removed_at IS NULL AND (carrier.retired_at IS NOT NULL OR cargo.retired_at IS NOT NULL)
    ) THEN RAISE EXCEPTION 'retired inventory cannot retain active contents or installations' USING ERRCODE='23514'; END IF;
END $$"""

RETIREMENT_GUARD_SQL = """CREATE FUNCTION inventory.guard_retired_inventory()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.retired_at IS NOT NULL THEN
        RAISE EXCEPTION 'retired inventory receipts are immutable';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$"""

HISTORY_GUARD_SQL = """CREATE OR REPLACE FUNCTION inventory.guard_structure_history()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE terminal text := TG_ARGV[0];
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'inventory structure history cannot be deleted'; END IF;
    IF TG_TABLE_NAME='sealed_techniques' THEN
      IF OLD.consumed_at IS NULL AND NEW.consumed_at IS NULL
       AND NEW.sealing_technique_id IS DISTINCT FROM OLD.sealing_technique_id
       AND (to_jsonb(OLD)-'sealing_technique_id')=(to_jsonb(NEW)-'sealing_technique_id') THEN
        PERFORM 1 FROM workflow.request_inventory_effects effect
        JOIN workflow.requests request USING(request_id)
        JOIN inventory.inventory_items item ON item.inventory_item_id=OLD.container_item_id
        WHERE request.status='pending' AND request.subject_character_id=item.character_id
          AND effect.character_id=item.character_id AND item.retired_at IS NULL
          AND effect.action='update' AND effect.inventory_item_id=OLD.container_item_id
          AND effect.expected_state IS NOT NULL
          AND effect.changes ? 'sealing_technique_id'
          AND effect.changes->'sealing_technique_id'=coalesce(to_jsonb(NEW.sealing_technique_id),'null'::jsonb)
          AND effect.before_state->>'inventory_item_id'=OLD.container_item_id::text
          AND effect.after_state->>'inventory_item_id'=OLD.container_item_id::text
          AND effect.before_state->'sealed_technique' ?& ARRAY['sealed_technique_id','technique_id','sealing_technique_id']
          AND effect.after_state->'sealed_technique' ?& ARRAY['sealed_technique_id','technique_id','sealing_technique_id']
          AND effect.before_state->'sealed_technique'->>'sealed_technique_id'=OLD.sealed_technique_id::text
          AND effect.after_state->'sealed_technique'->>'sealed_technique_id'=OLD.sealed_technique_id::text
          AND effect.before_state->'sealed_technique'->>'technique_id'=OLD.technique_id::text
          AND effect.after_state->'sealed_technique'->>'technique_id'=OLD.technique_id::text
          AND (effect.before_state->'sealed_technique'->>'sealing_technique_id') IS NOT DISTINCT FROM OLD.sealing_technique_id::text
          AND (effect.after_state->'sealed_technique'->>'sealing_technique_id') IS NOT DISTINCT FROM NEW.sealing_technique_id::text
        FOR UPDATE OF request;
        IF FOUND THEN RETURN NEW; END IF;
        RAISE EXCEPTION 'sealing operation correction requires matching pending inventory audit';
      END IF;
    END IF;
    IF (to_jsonb(OLD)->>terminal) IS NULL AND (to_jsonb(NEW)->>terminal) IS NOT NULL
       AND (to_jsonb(OLD)-terminal)=(to_jsonb(NEW)-terminal)
       AND ((to_jsonb(OLD)->>'created_at') IS NULL
            OR (to_jsonb(NEW)->>terminal)::timestamptz >= (to_jsonb(OLD)->>'created_at')::timestamptz)
    THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'inventory structure history permits only one terminal transition';
END $$"""

_LOAD_SQL = (
    _active(inventory_instances_sql._LOAD_SQL)
    .replace("coalesce(i.unit_weight,t.weight) AS weight", "t.weight")  # pylint: disable=protected-access
    .replace(
        "    SELECT i.quantity,",
        "    IF EXISTS (SELECT 1 FROM inventory.inventory_items WHERE inventory_item_id=p_item_id AND retired_at IS NOT NULL) THEN RETURN 0; END IF;\n    SELECT i.quantity,",
    )
)

_STRUCTURE_SQL = _active(inventory_instances_sql._STRUCTURE_SQL).replace(  # pylint: disable=protected-access
    "    BEGIN", "    BEGIN\n        PERFORM inventory.validate_retirement();", 1
)

UPGRADE_SQL = (
    "CREATE VIEW inventory.active_inventory_items AS SELECT * FROM inventory.inventory_items WHERE retired_at IS NULL",
    RETIREMENT_SQL,
    RETIREMENT_GUARD_SQL,
    "CREATE TRIGGER b_inventory_retirement BEFORE UPDATE OR DELETE ON inventory.inventory_items "
    "FOR EACH ROW EXECUTE FUNCTION inventory.guard_retired_inventory()",
    _active(inventory_instances_sql._RESOLVER_SQL),  # pylint: disable=protected-access
    _LOAD_SQL,
    _active(inventory_sealing_operation_sql.INSTANCE_SQL),
    _active(inventory_instances_sql._CAPACITY_SQL),  # pylint: disable=protected-access
    _STRUCTURE_SQL,
    HISTORY_GUARD_SQL,
    "ALTER FUNCTION workflow.validate_request_shape(bigint,workflow.request_type_enum) RENAME TO validate_request_shape_before_inventory",
    """CREATE FUNCTION workflow.validate_request_shape(p_request_id bigint,p_request_type workflow.request_type_enum)
    RETURNS void LANGUAGE plpgsql AS $$ BEGIN
        IF p_request_type='manual_adjustment' AND EXISTS (
            SELECT 1 FROM workflow.request_inventory_effects WHERE request_id=p_request_id
        ) THEN RETURN; END IF;
        PERFORM workflow.validate_request_shape_before_inventory(p_request_id,p_request_type);
    END $$""",
    "SELECT inventory.validate_structure()",
)
