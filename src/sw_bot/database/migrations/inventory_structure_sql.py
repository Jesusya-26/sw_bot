# pylint: disable=line-too-long,too-many-lines
"""Frozen PostgreSQL guards for composite inventory and durable placement history."""

_STRUCTURE_TABLES = (
    "inventory.item_templates",
    "inventory.inventory_items",
    "inventory.item_modifications",
    "inventory.container_profiles",
    "inventory.puppet_component_profiles",
    "inventory.puppet_assemblies",
    "inventory.puppet_parts",
    "inventory.puppet_installations",
    "inventory.puppet_chakra_cores",
    "inventory.character_remains",
    "inventory.contained_characters",
    "inventory.sealed_items",
    "inventory.sealed_techniques",
    "shinobi.characters",
    "shinobi.character_elements",
    "shinobi.character_combat_techniques",
    "shinobi.combat_techniques",
)

_HISTORY_TABLES = (
    ("puppet_parts", "retired_at"),
    ("puppet_installations", "removed_at"),
    ("character_remains", "retired_at"),
    ("contained_characters", "released_at"),
    ("sealed_items", "released_at"),
    ("sealed_techniques", "consumed_at"),
)

_FUNCTION_SQL = (
    """CREATE FUNCTION inventory.mark_structure_dirty()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE inventory.integrity_state SET dirty = true WHERE singleton_id = 1;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'inventory integrity singleton is missing';
        END IF;
        IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END $$""",
    """CREATE OR REPLACE FUNCTION inventory.validate_inventory_item()
    RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE template_stackable boolean;
    BEGIN
        IF NEW.quantity::text IN ('NaN','Infinity','-Infinity')
           OR NEW.durability::text IN ('NaN','Infinity','-Infinity')
        THEN RAISE EXCEPTION 'inventory quantity and durability must be finite'; END IF;
        SELECT is_stackable INTO template_stackable
          FROM inventory.item_templates WHERE item_template_id = NEW.item_template_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'item template % does not exist', NEW.item_template_id; END IF;
        IF NOT template_stackable AND NEW.quantity <> 1 THEN
            RAISE EXCEPTION 'non-stackable items must have quantity 1';
        END IF;
        IF NEW.quantity <> 1 AND EXISTS (
            SELECT 1 FROM inventory.item_modifications WHERE inventory_item_id = NEW.inventory_item_id
        ) THEN RAISE EXCEPTION 'modified items must have quantity 1'; END IF;
        RETURN NEW;
    END $$""",
    """CREATE FUNCTION inventory.guard_structure_history()
    RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE terminal text := TG_ARGV[0];
    BEGIN
        IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'inventory structure history cannot be deleted'; END IF;
        IF (to_jsonb(OLD) ->> terminal) IS NULL
           AND (to_jsonb(NEW) ->> terminal) IS NOT NULL
           AND (to_jsonb(OLD) - terminal) = (to_jsonb(NEW) - terminal)
           AND ((to_jsonb(OLD) ->> 'created_at') IS NULL
                OR (to_jsonb(NEW) ->> terminal)::timestamptz >= (to_jsonb(OLD) ->> 'created_at')::timestamptz)
        THEN RETURN NEW; END IF;
        RAISE EXCEPTION 'inventory structure history permits only one terminal transition';
    END $$""",
    """CREATE FUNCTION inventory.guard_chakra_core_selection()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'chakra core provenance cannot be deleted'; END IF;
        IF TG_OP = 'UPDATE' THEN
            IF OLD.element_id IS NOT NULL OR NEW.element_id IS NULL
               OR (to_jsonb(OLD) - ARRAY['element_id','technique_1_id','technique_2_id','technique_3_id'])
                  IS DISTINCT FROM
                  (to_jsonb(NEW) - ARRAY['element_id','technique_1_id','technique_2_id','technique_3_id'])
            THEN RAISE EXCEPTION 'chakra core donor and selected techniques are immutable'; END IF;
        END IF;
        IF NEW.element_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM shinobi.characters
                            WHERE character_id = NEW.source_character_id AND status = 'dead')
            THEN RAISE EXCEPTION 'chakra core selection requires a deceased donor'; END IF;
            IF NOT EXISTS (SELECT 1 FROM shinobi.character_elements
                            WHERE character_id = NEW.source_character_id AND element_id = NEW.element_id)
            THEN RAISE EXCEPTION 'chakra core element must belong to its donor'; END IF;
            IF EXISTS (
                SELECT 1 FROM unnest(ARRAY[NEW.technique_1_id,NEW.technique_2_id,NEW.technique_3_id]) AS selected(id)
                WHERE NOT EXISTS (SELECT 1 FROM shinobi.character_combat_techniques learned
                                   WHERE learned.character_id = NEW.source_character_id
                                     AND learned.combat_technique_id = selected.id AND learned.status = 'known')
            ) THEN RAISE EXCEPTION 'chakra core techniques must be known by its donor at selection'; END IF;
        END IF;
        RETURN NEW;
    END $$""",
    """CREATE FUNCTION inventory.validate_structure()
    RETURNS void LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            JOIN inventory.item_templates template USING (item_template_id)
            WHERE item.quantity::text IN ('NaN','Infinity','-Infinity')
               OR item.durability::text IN ('NaN','Infinity','-Infinity')
               OR (template.is_stackable = false AND item.quantity <> 1)
               OR (item.quantity <> 1 AND EXISTS (SELECT 1 FROM inventory.item_modifications modification
                                                 WHERE modification.inventory_item_id = item.inventory_item_id))
        ) THEN RAISE EXCEPTION 'non-stackable or modified items require quantity 1'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.container_profiles profile
            JOIN inventory.item_templates template USING (item_template_id)
            WHERE NOT template.is_container
        ) THEN RAISE EXCEPTION 'container profile requires a container item template'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.puppet_component_profiles
            WHERE units_per_installation::text IN ('NaN','Infinity','-Infinity')
               OR armor_points::text IN ('NaN','Infinity','-Infinity')
               OR projectile_speed::text IN ('NaN','Infinity','-Infinity')
        ) THEN RAISE EXCEPTION 'component installation quantities and numeric properties must be finite'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            WHERE item.quantity <> 1 AND (
                EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id = item.inventory_item_id)
                OR EXISTS (SELECT 1 FROM inventory.puppet_chakra_cores WHERE inventory_item_id = item.inventory_item_id)
                OR EXISTS (SELECT 1 FROM inventory.character_remains WHERE inventory_item_id = item.inventory_item_id)
                OR EXISTS (SELECT 1 FROM inventory.inventory_items child WHERE child.parent_item_id = item.inventory_item_id)
                OR EXISTS (SELECT 1 FROM inventory.contained_characters placement
                            WHERE placement.container_item_id = item.inventory_item_id AND placement.released_at IS NULL)
                OR EXISTS (SELECT 1 FROM inventory.sealed_techniques filling
                            WHERE filling.container_item_id = item.inventory_item_id AND filling.consumed_at IS NULL)
            )
        ) THEN RAISE EXCEPTION 'concrete structures and occupied containers require quantity 1'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            WHERE (CASE WHEN EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id = item.inventory_item_id) THEN 1 ELSE 0 END
                 + CASE WHEN EXISTS (SELECT 1 FROM inventory.puppet_chakra_cores WHERE inventory_item_id = item.inventory_item_id) THEN 1 ELSE 0 END
                 + CASE WHEN EXISTS (SELECT 1 FROM inventory.character_remains WHERE inventory_item_id = item.inventory_item_id) THEN 1 ELSE 0 END) > 1
        ) THEN RAISE EXCEPTION 'one inventory item cannot be multiple concrete target types'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            LEFT JOIN inventory.puppet_installations installation
              ON installation.component_item_id = item.inventory_item_id AND installation.removed_at IS NULL
            WHERE (item.placement_kind = 'mounted') IS DISTINCT FROM (installation.puppet_installation_id IS NOT NULL)
               OR (installation.puppet_installation_id IS NOT NULL
                   AND item.parent_item_id IS DISTINCT FROM installation.puppet_item_id)
        ) THEN RAISE EXCEPTION 'mounted item placement must match its active installation'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            LEFT JOIN inventory.sealed_items receipt ON receipt.item_id = item.inventory_item_id AND receipt.released_at IS NULL
            WHERE (item.placement_kind = 'sealed') IS DISTINCT FROM (receipt.sealed_item_id IS NOT NULL)
               OR (receipt.sealed_item_id IS NOT NULL AND item.parent_item_id IS DISTINCT FROM receipt.container_item_id)
        ) THEN RAISE EXCEPTION 'sealed item placement must match its active sealing history'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items item
            JOIN inventory.inventory_items parent ON parent.inventory_item_id = item.parent_item_id
            JOIN inventory.item_templates parent_template ON parent_template.item_template_id = parent.item_template_id
            LEFT JOIN inventory.container_profiles profile ON profile.item_template_id = parent.item_template_id
            LEFT JOIN inventory.character_remains remains
              ON remains.inventory_item_id = item.inventory_item_id AND remains.retired_at IS NULL
            LEFT JOIN inventory.container_profiles child_profile ON child_profile.item_template_id = item.item_template_id
            JOIN inventory.item_templates child_template ON child_template.item_template_id = item.item_template_id
            WHERE item.placement_kind <> 'mounted' AND (
                NOT parent_template.is_container
                OR (item.placement_kind = 'stored' AND profile.storage_kind = 'sealing')
                OR (item.placement_kind = 'sealed' AND profile.storage_kind IS DISTINCT FROM 'sealing')
                OR (remains.inventory_item_id IS NOT NULL AND profile.allows_remains IS DISTINCT FROM true)
                OR (remains.inventory_item_id IS NULL AND profile.allows_items = false)
                OR (item.placement_kind = 'sealed' AND child_profile.paper_grade IS NOT NULL)
                OR (item.placement_kind = 'sealed' AND child_template.is_artifact = true
                    AND profile.allows_artifacts IS DISTINCT FROM true)
                OR (profile.item_template_id IS NULL AND item.compartment_index IS NOT NULL)
                OR COALESCE(item.compartment_index,1) > profile.compartment_count
            )
        ) THEN RAISE EXCEPTION 'item placement violates container capabilities or compartment bounds'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items WHERE placement_kind = 'mounted' AND compartment_index IS NOT NULL
        ) THEN RAISE EXCEPTION 'mounted components use puppet parts instead of storage compartments'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.contained_characters placement
            JOIN shinobi.characters character ON character.character_id = placement.character_id
            JOIN inventory.inventory_items carrier ON carrier.inventory_item_id = placement.container_item_id
            JOIN inventory.item_templates template ON template.item_template_id = carrier.item_template_id
            LEFT JOIN inventory.container_profiles profile ON profile.item_template_id = carrier.item_template_id
            WHERE placement.released_at IS NULL AND (
                character.status = 'dead' OR NOT template.is_container
                OR profile.allows_characters IS DISTINCT FROM true
                OR (placement.placement_kind = 'stored' AND profile.storage_kind IS DISTINCT FROM 'physical')
                OR (placement.placement_kind = 'sealed' AND profile.storage_kind IS DISTINCT FROM 'sealing')
                OR (placement.is_stasis AND profile.supports_stasis IS DISTINCT FROM true)
                OR COALESCE(placement.compartment_index,1) > profile.compartment_count
            )
        ) THEN RAISE EXCEPTION 'living character placement violates container capabilities or life status'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.character_remains remains
            JOIN shinobi.characters source ON source.character_id = remains.source_character_id
            WHERE remains.retired_at IS NULL AND source.status <> 'dead'
        ) THEN RAISE EXCEPTION 'active physical remains require a deceased source character'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.puppet_installations installation
            JOIN inventory.inventory_items item ON item.inventory_item_id = installation.component_item_id
            JOIN inventory.puppet_parts part ON part.puppet_part_id = installation.puppet_part_id
            LEFT JOIN inventory.puppet_component_profiles profile ON profile.item_template_id = item.item_template_id
            WHERE installation.removed_at IS NULL AND (
                profile.item_template_id IS NULL OR item.quantity IS DISTINCT FROM profile.units_per_installation
                OR part.retired_at IS NOT NULL
                OR (profile.mount_scope <> 'any' AND profile.mount_scope <> part.part_kind)
                OR (profile.requires_component_template_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM inventory.puppet_installations dependency
                    JOIN inventory.inventory_items dependency_item ON dependency_item.inventory_item_id = dependency.component_item_id
                    WHERE dependency.puppet_item_id = installation.puppet_item_id AND dependency.removed_at IS NULL
                      AND dependency_item.item_template_id = profile.requires_component_template_id
                ))
                OR (profile.requires_matching_body_material AND NOT EXISTS (
                    SELECT 1 FROM inventory.puppet_installations body
                    JOIN inventory.inventory_items body_item ON body_item.inventory_item_id = body.component_item_id
                    JOIN inventory.puppet_component_profiles body_profile ON body_profile.item_template_id = body_item.item_template_id
                    WHERE body.puppet_item_id = installation.puppet_item_id AND body.removed_at IS NULL
                      AND body_profile.component_kind = 'body' AND body_profile.material_code = profile.material_code
                ))
                OR (profile.component_kind = 'mobility_upgrade' AND NOT EXISTS (
                    SELECT 1 FROM inventory.puppet_installations mobility
                    JOIN inventory.inventory_items mobility_item ON mobility_item.inventory_item_id = mobility.component_item_id
                    JOIN inventory.puppet_component_profiles mobility_profile ON mobility_profile.item_template_id = mobility_item.item_template_id
                    WHERE mobility.puppet_item_id = installation.puppet_item_id AND mobility.removed_at IS NULL
                      AND mobility_profile.component_kind = 'mobility' AND mobility_profile.agility IS NOT NULL
                ))
                OR (profile.component_kind = 'chakra_core' AND NOT EXISTS (
                    SELECT 1 FROM inventory.puppet_chakra_cores core
                    WHERE core.inventory_item_id = item.inventory_item_id AND core.element_id IS NOT NULL
                ))
            )
        ) THEN RAISE EXCEPTION 'puppet installation violates component profile, mount, or dependency rules'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.puppet_chakra_cores core
            JOIN inventory.inventory_items item USING (inventory_item_id)
            LEFT JOIN inventory.puppet_component_profiles profile USING (item_template_id)
            WHERE profile.component_kind IS DISTINCT FROM 'chakra_core'
        ) THEN RAISE EXCEPTION 'chakra core provenance requires a chakra core component profile'; END IF;

        IF EXISTS (
            SELECT installation.puppet_item_id
            FROM inventory.puppet_installations installation
            JOIN inventory.inventory_items item ON item.inventory_item_id = installation.component_item_id
            JOIN inventory.puppet_component_profiles profile ON profile.item_template_id = item.item_template_id
            WHERE installation.removed_at IS NULL GROUP BY installation.puppet_item_id
            HAVING count(*) FILTER (WHERE profile.component_kind = 'body') > 1
                OR count(*) FILTER (WHERE profile.component_kind = 'mobility') > 1
                OR COALESCE(sum(profile.agility) FILTER (WHERE profile.component_kind = 'mobility'),0)
                   + COALESCE(sum(profile.agility_bonus),0) > 100
        ) THEN RAISE EXCEPTION 'puppet has duplicate base components or agility above 100'; END IF;

        IF EXISTS (
            SELECT installation.puppet_item_id, item.item_template_id
            FROM inventory.puppet_installations installation
            JOIN inventory.inventory_items item ON item.inventory_item_id = installation.component_item_id
            JOIN inventory.puppet_component_profiles profile ON profile.item_template_id = item.item_template_id
            WHERE installation.removed_at IS NULL AND profile.max_per_puppet IS NOT NULL
            GROUP BY installation.puppet_item_id,item.item_template_id,profile.max_per_puppet
            HAVING count(*) > profile.max_per_puppet
        ) THEN RAISE EXCEPTION 'puppet exceeds a component installation limit'; END IF;

        IF EXISTS (
            SELECT part.puppet_item_id FROM inventory.puppet_parts part
            WHERE part.part_kind = 'limb' AND part.retired_at IS NULL
            GROUP BY part.puppet_item_id HAVING count(*) > 4 + (
                SELECT count(*) FROM inventory.puppet_installations installation
                JOIN inventory.inventory_items item ON item.inventory_item_id = installation.component_item_id
                JOIN inventory.puppet_component_profiles profile ON profile.item_template_id = item.item_template_id
                WHERE installation.puppet_item_id = part.puppet_item_id AND installation.removed_at IS NULL
                  AND profile.component_kind = 'extra_limb'
            )
        ) THEN RAISE EXCEPTION 'extra puppet limbs require installed extra limb components'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.sealed_techniques filling
            JOIN inventory.inventory_items carrier ON carrier.inventory_item_id = filling.container_item_id
            JOIN inventory.item_templates template ON template.item_template_id = carrier.item_template_id
            JOIN shinobi.combat_techniques technique ON technique.combat_technique_id = filling.technique_id
            LEFT JOIN inventory.container_profiles profile ON profile.item_template_id = carrier.item_template_id
            WHERE filling.consumed_at IS NULL AND (
                NOT template.is_container OR profile.storage_kind IS DISTINCT FROM 'sealing'
                OR profile.allows_techniques IS DISTINCT FROM true
                OR profile.max_technique_rank IS NULL OR technique.rank IS NULL
                OR technique.rank > profile.max_technique_rank
                OR (profile.technique_specialization IN ('attack','defense')
                    AND technique.technique_type::text IS DISTINCT FROM profile.technique_specialization)
                OR EXISTS (SELECT 1 FROM inventory.inventory_items child
                            WHERE child.parent_item_id = carrier.inventory_item_id AND child.placement_kind <> 'mounted')
                OR EXISTS (SELECT 1 FROM inventory.contained_characters placement
                            WHERE placement.container_item_id = carrier.inventory_item_id AND placement.released_at IS NULL)
            )
        ) THEN RAISE EXCEPTION 'prepared technique violates carrier capabilities or exclusive filling mode'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.container_profiles profile
            JOIN inventory.inventory_items carrier USING (item_template_id)
            WHERE profile.max_occupants IS NOT NULL AND profile.max_occupants < (
                (SELECT count(*) FROM inventory.contained_characters placement
                  WHERE placement.container_item_id = carrier.inventory_item_id AND placement.released_at IS NULL)
                + (SELECT count(*) FROM inventory.inventory_items item WHERE item.parent_item_id = carrier.inventory_item_id
                    AND item.placement_kind <> 'mounted' AND (
                        EXISTS (SELECT 1 FROM inventory.character_remains
                                 WHERE inventory_item_id = item.inventory_item_id AND retired_at IS NULL)
                        OR EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id = item.inventory_item_id)))
            )
        ) THEN RAISE EXCEPTION 'container exceeds its maximum occupant count'; END IF;

        IF EXISTS (
            WITH RECURSIVE edges(child_kind,child_id,parent_kind,parent_id) AS (
                SELECT 'item',inventory_item_id,'item',parent_item_id FROM inventory.inventory_items WHERE parent_item_id IS NOT NULL
                UNION ALL
                SELECT 'item',inventory_item_id,'character',character_id FROM inventory.inventory_items
                 WHERE parent_item_id IS NULL AND location IN ('carried','equipped') AND NOT is_deployed
                UNION ALL
                SELECT 'character',character_id,'item',container_item_id FROM inventory.contained_characters WHERE released_at IS NULL
            ), paths(start_kind,start_id,end_kind,end_id) AS (
                SELECT child_kind,child_id,parent_kind,parent_id FROM edges
                UNION
                SELECT paths.start_kind,paths.start_id,edges.parent_kind,edges.parent_id FROM paths
                JOIN edges ON edges.child_kind = paths.end_kind AND edges.child_id = paths.end_id
            ) SELECT 1 FROM paths WHERE start_kind = end_kind AND start_id = end_id
        ) THEN RAISE EXCEPTION 'inventory physical containment cycle detected'; END IF;

        PERFORM inventory.validate_container_capacities();
    END $$""",
    """CREATE FUNCTION inventory.validate_structure_deferred()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT (SELECT dirty FROM inventory.integrity_state WHERE singleton_id = 1) THEN RETURN NULL; END IF;
        PERFORM inventory.validate_structure();
        UPDATE inventory.integrity_state SET dirty = false WHERE singleton_id = 1;
        RETURN NULL;
    END $$""",
)

UPGRADE_SQL = (
    *_FUNCTION_SQL,
    *(
        statement
        for table in _STRUCTURE_TABLES
        for statement in (
            f"CREATE TRIGGER a_inventory_structure_lock BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION inventory.mark_structure_dirty()",
            f"CREATE CONSTRAINT TRIGGER inventory_structure_validate AFTER INSERT OR UPDATE OR DELETE ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION inventory.validate_structure_deferred()",
        )
    ),
    *(
        f"CREATE TRIGGER b_inventory_structure_history BEFORE UPDATE OR DELETE ON inventory.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION inventory.guard_structure_history('{terminal}')"
        for table, terminal in _HISTORY_TABLES
    ),
    "CREATE TRIGGER b_inventory_core_selection BEFORE INSERT OR UPDATE OR DELETE ON inventory.puppet_chakra_cores "
    "FOR EACH ROW EXECUTE FUNCTION inventory.guard_chakra_core_selection()",
)

_LEGACY_ITEM_VALIDATOR = """CREATE OR REPLACE FUNCTION inventory.validate_inventory_item()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            DECLARE
                template_stackable boolean;
                parent_is_container boolean;
                cycle_found boolean;
            BEGIN
                SELECT is_stackable
                  INTO template_stackable
                  FROM inventory.item_templates
                 WHERE item_template_id = NEW.item_template_id;

                IF NOT FOUND THEN
                    RAISE EXCEPTION 'item template % does not exist', NEW.item_template_id;
                END IF;
                IF NOT template_stackable AND NEW.quantity <> 1 THEN
                    RAISE EXCEPTION 'non-stackable items must have quantity 1';
                END IF;
                IF NEW.quantity <> 1 AND EXISTS (
                    SELECT 1 FROM inventory.item_modifications m
                     WHERE m.inventory_item_id = NEW.inventory_item_id
                ) THEN
                    RAISE EXCEPTION 'modified items must have quantity 1';
                END IF;

                IF NEW.parent_item_id IS NOT NULL THEN
                    SELECT template.is_container
                      INTO parent_is_container
                      FROM inventory.inventory_items parent
                      JOIN inventory.item_templates template
                        ON template.item_template_id = parent.item_template_id
                     WHERE parent.inventory_item_id = NEW.parent_item_id
                       AND parent.character_id = NEW.character_id;

                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'parent item does not exist or belongs to another character';
                    END IF;
                    IF NOT parent_is_container THEN
                        RAISE EXCEPTION 'parent item is not a container';
                    END IF;

                    WITH RECURSIVE ancestors AS (
                        SELECT i.inventory_item_id, i.parent_item_id
                          FROM inventory.inventory_items i
                         WHERE i.inventory_item_id = NEW.parent_item_id
                        UNION ALL
                        SELECT parent.inventory_item_id, parent.parent_item_id
                          FROM inventory.inventory_items parent
                          JOIN ancestors child ON parent.inventory_item_id = child.parent_item_id
                    )
                    SELECT EXISTS (
                        SELECT 1 FROM ancestors WHERE inventory_item_id = NEW.inventory_item_id
                    ) INTO cycle_found;

                    IF cycle_found THEN
                        RAISE EXCEPTION 'inventory container cycle detected';
                    END IF;
                END IF;
                RETURN NEW;
            END;
            $$"""

DOWNGRADE_SQL = (
    *(
        statement
        for table in _STRUCTURE_TABLES
        for statement in (
            f"DROP TRIGGER inventory_structure_validate ON {table}",
            f"DROP TRIGGER a_inventory_structure_lock ON {table}",
        )
    ),
    *(f"DROP TRIGGER b_inventory_structure_history ON inventory.{table}" for table, _terminal in _HISTORY_TABLES),
    "DROP TRIGGER b_inventory_core_selection ON inventory.puppet_chakra_cores",
    "DROP FUNCTION inventory.validate_structure_deferred()",
    "DROP FUNCTION inventory.validate_structure()",
    "DROP FUNCTION inventory.guard_chakra_core_selection()",
    "DROP FUNCTION inventory.guard_structure_history()",
    "DROP FUNCTION inventory.mark_structure_dirty()",
    _LEGACY_ITEM_VALIDATOR,
)
