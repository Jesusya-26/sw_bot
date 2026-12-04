"""Frozen PostgreSQL capacity rules for the composite-inventory revision."""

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
    """
    CREATE OR REPLACE FUNCTION inventory.validate_container_capacities()
    RETURNS void LANGUAGE plpgsql AS $$
    DECLARE
        current_container record;
        cargo record;
        passenger record;
        compartment integer;
        compartment_load numeric;
        occupant_count integer;
        filling_count integer;
        cargo_count integer;
        factor numeric;
        capacity_required boolean;
    BEGIN
        IF EXISTS (
            SELECT 1 FROM inventory.container_profiles p
            JOIN inventory.item_templates t USING (item_template_id) WHERE NOT t.is_container
        ) THEN
            RAISE EXCEPTION 'container profile requires a container template' USING ERRCODE = '23514';
        END IF;

        FOR current_container IN
            SELECT i.inventory_item_id, t.capacity, p.*
              FROM inventory.inventory_items i
              JOIN inventory.item_templates t USING (item_template_id)
              JOIN inventory.container_profiles p USING (item_template_id)
        LOOP
            SELECT count(*) INTO filling_count FROM inventory.sealed_techniques
             WHERE container_item_id = current_container.inventory_item_id AND consumed_at IS NULL;
            SELECT count(*) INTO cargo_count FROM inventory.inventory_items
             WHERE parent_item_id = current_container.inventory_item_id AND placement_kind <> 'mounted';
            cargo_count := cargo_count + (
                SELECT count(*) FROM inventory.contained_characters
                 WHERE container_item_id = current_container.inventory_item_id AND released_at IS NULL
            );
            IF filling_count > 0 THEN
                IF current_container.storage_kind <> 'sealing' OR NOT current_container.allows_techniques THEN
                    RAISE EXCEPTION 'container does not allow a technique filling' USING ERRCODE = '23514';
                END IF;
                IF cargo_count > 0 THEN
                    RAISE EXCEPTION 'technique filling cannot share a carrier with cargo' USING ERRCODE = '23514';
                END IF;
            END IF;

            IF EXISTS (
                SELECT 1 FROM inventory.inventory_items i
                 WHERE i.parent_item_id = current_container.inventory_item_id AND i.placement_kind <> 'mounted'
                   AND (i.compartment_index > current_container.compartment_count
                        OR (i.compartment_index IS NULL AND current_container.compartment_count > 1))
            ) OR EXISTS (
                SELECT 1 FROM inventory.contained_characters c
                 WHERE c.container_item_id = current_container.inventory_item_id AND c.released_at IS NULL
                   AND (c.compartment_index > current_container.compartment_count
                        OR (c.compartment_index IS NULL AND current_container.compartment_count > 1))
            ) THEN
                RAISE EXCEPTION 'container compartment is missing or outside its range' USING ERRCODE = '23514';
            END IF;

            FOR compartment IN 1..current_container.compartment_count LOOP
                compartment_load := 0;
                occupant_count := 0;
                capacity_required := false;
                FOR cargo IN
                    SELECT i.inventory_item_id, i.item_template_id, i.quantity,
                           EXISTS (SELECT 1 FROM inventory.character_remains r
                                    WHERE r.inventory_item_id = i.inventory_item_id
                                      AND r.retired_at IS NULL) AS is_remains
                      FROM inventory.inventory_items i
                     WHERE i.parent_item_id = current_container.inventory_item_id AND i.placement_kind <> 'mounted'
                       AND coalesce(i.compartment_index, 1) = compartment
                LOOP
                    IF (cargo.is_remains AND NOT current_container.allows_remains)
                       OR (NOT cargo.is_remains AND NOT current_container.allows_items) THEN
                        RAISE EXCEPTION 'container does not allow this cargo type' USING ERRCODE = '23514';
                    END IF;
                    IF current_container.capacity_unit = 'projectile' THEN
                        capacity_required := true;
                        SELECT projectiles_per_unit INTO factor FROM inventory.item_templates
                         WHERE item_template_id = cargo.item_template_id;
                        IF factor IS NULL OR factor::text IN ('NaN', 'Infinity', '-Infinity') THEN
                            RAISE EXCEPTION 'projectile units are unknown or nonfinite' USING ERRCODE = '23514';
                        END IF;
                        compartment_load := compartment_load + cargo.quantity * factor;
                    ELSIF current_container.projectiles_are_unbounded THEN
                        SELECT projectiles_per_unit INTO factor FROM inventory.item_templates
                         WHERE item_template_id = cargo.item_template_id;
                        IF factor IS NOT NULL THEN
                            IF factor::text IN ('NaN', 'Infinity', '-Infinity') THEN
                                RAISE EXCEPTION 'projectile units are unknown or nonfinite' USING ERRCODE = '23514';
                            END IF;
                            -- This exception applies to ammunition, not other equipment.
                            CONTINUE;
                        END IF;
                        IF current_container.capacity_mode = 'bounded' THEN
                            capacity_required := true;
                            compartment_load := compartment_load + inventory.inventory_item_load(
                                cargo.inventory_item_id, current_container.storage_kind = 'sealing'
                            );
                        END IF;
                    ELSIF current_container.capacity_mode = 'bounded' THEN
                        capacity_required := true;
                        compartment_load := compartment_load + inventory.inventory_item_load(
                            cargo.inventory_item_id, current_container.storage_kind = 'sealing'
                        );
                    END IF;
                END LOOP;
                FOR passenger IN
                    SELECT * FROM inventory.contained_characters
                     WHERE container_item_id = current_container.inventory_item_id AND released_at IS NULL
                       AND coalesce(compartment_index, 1) = compartment
                LOOP
                    IF NOT current_container.allows_characters OR current_container.capacity_unit <> 'weight' THEN
                        RAISE EXCEPTION 'container does not allow characters' USING ERRCODE = '23514';
                    END IF;
                    occupant_count := occupant_count + 1;
                    capacity_required := true;
                    compartment_load := compartment_load + 100;
                END LOOP;
                IF current_container.max_occupants IS NOT NULL
                   AND occupant_count > current_container.max_occupants THEN
                    RAISE EXCEPTION 'container occupant capacity exceeded' USING ERRCODE = '23514';
                END IF;
                IF capacity_required AND current_container.capacity_mode = 'bounded'
                   AND (current_container.capacity IS NULL
                        OR current_container.capacity::text IN ('NaN', 'Infinity', '-Infinity')) THEN
                    RAISE EXCEPTION 'container % capacity is unknown or nonfinite', current_container.inventory_item_id
                        USING ERRCODE = '23514';
                END IF;
                IF current_container.capacity_mode = 'bounded' AND compartment_load > current_container.capacity THEN
                    RAISE EXCEPTION 'container % compartment % capacity exceeded',
                        current_container.inventory_item_id, compartment USING ERRCODE = '23514';
                END IF;
            END LOOP;
        END LOOP;
    END $$
    """,
)

DOWNGRADE_SQL = (
    "DROP FUNCTION inventory.validate_container_capacities()",
    "DROP FUNCTION inventory.inventory_item_load(bigint, boolean, bigint[])",
)
