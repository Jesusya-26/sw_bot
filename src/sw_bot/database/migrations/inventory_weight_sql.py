"""Frozen carrying-weight rules for revision c83d72a110f0."""

UPGRADE_SQL = (
    """
    CREATE OR REPLACE FUNCTION inventory.inventory_item_load(
        p_item_id bigint, p_sealing boolean, p_path bigint[] DEFAULT ARRAY[]::bigint[]
    ) RETURNS numeric LANGUAGE plpgsql AS $$
    DECLARE
        current_item record;
        child record;
        result numeric;
    BEGIN
        IF p_item_id = ANY(p_path) THEN
            RAISE EXCEPTION 'inventory containment cycle while calculating load' USING ERRCODE = '23514';
        END IF;
        SELECT i.quantity, t.weight INTO STRICT current_item
          FROM inventory.inventory_items i
          JOIN inventory.item_templates t USING (item_template_id)
         WHERE i.inventory_item_id = p_item_id;

        -- A sealed puppet or body includes its complete equipment and contents.
        IF p_sealing AND (
            EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id = p_item_id)
            OR EXISTS (SELECT 1 FROM inventory.character_remains
                        WHERE inventory_item_id = p_item_id AND retired_at IS NULL)
        ) THEN
            IF current_item.quantity <> 1 THEN
                RAISE EXCEPTION 'a concrete puppet or body must have quantity one' USING ERRCODE = '23514';
            END IF;
            RETURN 100;
        END IF;
        IF current_item.weight IS NULL OR current_item.weight::text IN ('NaN', 'Infinity', '-Infinity') THEN
            RAISE EXCEPTION 'item % weight is unknown or nonfinite', p_item_id USING ERRCODE = '23514';
        END IF;
        result := current_item.weight * current_item.quantity;
        -- Sealed payload does not add physical weight to its carrier.
        -- Each profiled container still has its own capacity validated separately.
        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items i
            JOIN inventory.container_profiles p USING (item_template_id)
            WHERE i.inventory_item_id = p_item_id AND p.storage_kind = 'sealing'
        ) THEN
            RETURN result;
        END IF;
        FOR child IN SELECT inventory_item_id FROM inventory.inventory_items WHERE parent_item_id = p_item_id LOOP
            result := result + inventory.inventory_item_load(child.inventory_item_id, p_sealing, p_path || p_item_id);
        END LOOP;
        -- A person always costs 100, including everything they are carrying.
        result := result + 100 * (
            SELECT count(*) FROM inventory.contained_characters
             WHERE container_item_id = p_item_id AND released_at IS NULL
        );
        RETURN result;
    END $$
    """,
)

DOWNGRADE_SQL = (
    """
    CREATE OR REPLACE FUNCTION inventory.inventory_item_load(
        p_item_id bigint, p_sealing boolean, p_path bigint[] DEFAULT ARRAY[]::bigint[]
    ) RETURNS numeric LANGUAGE plpgsql AS $$
    DECLARE
        current_item record;
        child record;
        result numeric;
    BEGIN
        IF p_item_id = ANY(p_path) THEN
            RAISE EXCEPTION 'inventory containment cycle while calculating load' USING ERRCODE = '23514';
        END IF;
        SELECT i.quantity, t.weight INTO STRICT current_item
          FROM inventory.inventory_items i
          JOIN inventory.item_templates t USING (item_template_id)
         WHERE i.inventory_item_id = p_item_id;

        -- A sealed puppet or body includes its complete equipment and contents.
        IF p_sealing AND (
            EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id = p_item_id)
            OR EXISTS (SELECT 1 FROM inventory.character_remains
                        WHERE inventory_item_id = p_item_id AND retired_at IS NULL)
        ) THEN
            IF current_item.quantity <> 1 THEN
                RAISE EXCEPTION 'a concrete puppet or body must have quantity one' USING ERRCODE = '23514';
            END IF;
            RETURN 100;
        END IF;
        IF current_item.weight IS NULL OR current_item.weight::text IN ('NaN', 'Infinity', '-Infinity') THEN
            RAISE EXCEPTION 'item % weight is unknown or nonfinite', p_item_id USING ERRCODE = '23514';
        END IF;
        result := current_item.weight * current_item.quantity;
        FOR child IN SELECT inventory_item_id FROM inventory.inventory_items WHERE parent_item_id = p_item_id LOOP
            result := result + inventory.inventory_item_load(child.inventory_item_id, p_sealing, p_path || p_item_id);
        END LOOP;
        -- A person always costs 100, including everything they are carrying.
        result := result + 100 * (
            SELECT count(*) FROM inventory.contained_characters
             WHERE container_item_id = p_item_id AND released_at IS NULL
        );
        RETURN result;
    END $$
    """,
)
