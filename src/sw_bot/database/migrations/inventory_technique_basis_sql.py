"""Frozen talent provenance and craft exclusion guards for revision a40b17e55034."""

INSTANCE_SQL = """CREATE OR REPLACE FUNCTION inventory.validate_instance_capabilities()
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM inventory.instance_sealing_profiles p
        JOIN inventory.inventory_items item USING(inventory_item_id)
        JOIN shinobi.character_features feature ON feature.feature_id=p.source_feature_id
        LEFT JOIN shinobi.combat_techniques operation ON operation.combat_technique_id=p.sealing_technique_id
        WHERE item.quantity<>1 OR feature.character_id<>p.allowed_character_id
           OR p.capacity::text IN ('NaN','Infinity','-Infinity')
           OR EXISTS (SELECT 1 FROM inventory.container_profiles catalog
                      WHERE catalog.item_template_id=item.item_template_id AND catalog.storage_kind='sealing')
           OR (p.allows_techniques AND (p.max_technique_rank IS NULL OR p.max_technique_rank>
               CASE p.carrier_size_class WHEN 'small' THEN 'C' WHEN 'medium' THEN 'B'
               WHEN 'large' THEN 'A' ELSE 'S' END::shinobi.technique_rank_enum))
           OR ((p.allows_items OR p.allows_artifacts OR p.allows_remains OR p.allows_characters)
               AND (operation.rank IS NULL OR operation.rank<'D'))
           OR ((p.allows_artifacts OR p.allows_remains) AND
               (operation.rank<'B' OR (operation.rank='B' AND p.equivalent_paper_grade='sheet')))
           OR (p.allows_characters AND
               (operation.rank<'A' OR (operation.rank='A' AND p.equivalent_paper_grade<>'large')))
    ) THEN RAISE EXCEPTION 'personal sealing grant violates provenance, singleton, rank or carrier rules'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.sealed_items receipt
        JOIN inventory.instance_sealing_profiles p ON p.inventory_item_id=receipt.container_item_id
        JOIN inventory.inventory_items cargo ON cargo.inventory_item_id=receipt.item_id
        JOIN inventory.item_templates template ON template.item_template_id=cargo.item_template_id
        JOIN shinobi.combat_techniques operation ON operation.combat_technique_id=p.sealing_technique_id
        WHERE receipt.released_at IS NULL AND (
            receipt.actor_character_id IS DISTINCT FROM p.allowed_character_id
            OR receipt.sealing_technique_id IS DISTINCT FROM p.sealing_technique_id
            OR (operation.rank='D' AND (template.sealing_size_class IS DISTINCT FROM 'small'
                                      OR p.equivalent_paper_grade='sheet'))
            OR (operation.rank='C' AND (template.sealing_size_class IS NULL
                                      OR (template.sealing_size_class<>'small' AND p.equivalent_paper_grade='sheet')))
        )
    ) THEN RAISE EXCEPTION 'personal equipment sealing violates actor, operation or target size rules'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.sealed_techniques filling
        JOIN inventory.instance_sealing_profiles p ON p.inventory_item_id=filling.container_item_id
        WHERE filling.consumed_at IS NULL AND filling.sealed_by_character_id IS DISTINCT FROM p.allowed_character_id
    ) THEN RAISE EXCEPTION 'personal technique filling requires the permitted character'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.sealed_techniques filling
        JOIN inventory.instance_sealing_profiles p ON p.inventory_item_id=filling.container_item_id
        JOIN shinobi.combat_techniques payload ON payload.combat_technique_id=filling.technique_id
        LEFT JOIN shinobi.combat_techniques operation ON operation.combat_technique_id=filling.sealing_technique_id
        WHERE filling.consumed_at IS NULL AND (
            payload.rank IS NULL OR (
                (filling.source_feature_id IS NULL OR filling.sealing_technique_id IS NOT NULL)
                AND (operation.rank IS NULL OR operation.rank<payload.rank)
            )
        )
    ) THEN RAISE EXCEPTION 'personal technique filling requires a sealing operation of sufficient rank'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.sealed_techniques filling
        LEFT JOIN inventory.instance_sealing_profiles p ON p.inventory_item_id=filling.container_item_id
        LEFT JOIN shinobi.character_features feature ON feature.feature_id=filling.source_feature_id
        WHERE filling.consumed_at IS NULL AND filling.source_feature_id IS NOT NULL AND (
            p.inventory_item_id IS NULL OR p.source_feature_id IS DISTINCT FROM filling.source_feature_id
            OR feature.character_id IS DISTINCT FROM p.allowed_character_id
            OR feature.feature_type::text IS DISTINCT FROM 'unique_talent'
            OR feature.is_active IS DISTINCT FROM true OR feature.removed_at IS NOT NULL
        )
    ) THEN RAISE EXCEPTION 'talent technique filling requires its matching active personal talent'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.sealed_techniques filling
        JOIN inventory.item_modifications modification ON modification.inventory_item_id=filling.container_item_id
        WHERE filling.consumed_at IS NULL AND modification.modification_type='craft'
    ) THEN RAISE EXCEPTION 'a permanent craft technique and a consumable sealed technique cannot share an item'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.contained_characters placement
        JOIN inventory.instance_sealing_profiles p ON p.inventory_item_id=placement.container_item_id
        JOIN shinobi.combat_techniques operation ON operation.combat_technique_id=p.sealing_technique_id
        WHERE placement.released_at IS NULL AND placement.placement_kind='sealed' AND (
            placement.actor_character_id IS DISTINCT FROM p.allowed_character_id
            OR placement.sealing_technique_id IS DISTINCT FROM p.sealing_technique_id
            OR (operation.rank='A' AND (placement.was_bound IS DISTINCT FROM true OR placement.was_unconscious IS DISTINCT FROM true))
        )
    ) THEN RAISE EXCEPTION 'personal character sealing violates actor, operation or preparation rules'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.item_mount_hosts host
        JOIN inventory.inventory_items item USING(inventory_item_id)
        WHERE item.quantity<>1 OR EXISTS (SELECT 1 FROM inventory.puppet_assemblies p WHERE p.inventory_item_id=item.inventory_item_id)
    ) THEN RAISE EXCEPTION 'equipment mount host requires one non-puppet item'; END IF;

    IF EXISTS (
        SELECT 1 FROM inventory.item_mount_installations installation
        JOIN inventory.item_mount_hosts host ON host.inventory_item_id=installation.host_item_id
        JOIN inventory.inventory_items item ON item.inventory_item_id=installation.component_item_id
        LEFT JOIN inventory.puppet_component_profiles p USING(item_template_id)
        WHERE installation.removed_at IS NULL AND (
            p.item_template_id IS NULL OR item.quantity IS DISTINCT FROM p.units_per_installation
            OR (p.mount_scope<>'any' AND p.mount_scope<>host.part_kind)
            OR p.component_kind <> 'mechanism'
            OR (p.requires_matching_body_material AND
                (p.material_code IS NULL OR host.material_code IS NULL OR p.material_code IS DISTINCT FROM host.material_code))
            OR (p.requires_component_template_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM inventory.item_mount_installations dependency
                JOIN inventory.inventory_items dependency_item ON dependency_item.inventory_item_id=dependency.component_item_id
                WHERE dependency.host_item_id=host.inventory_item_id AND dependency.removed_at IS NULL
                  AND dependency_item.item_template_id=p.requires_component_template_id))
        )
    ) THEN RAISE EXCEPTION 'equipment installation violates component, mount or dependency rules'; END IF;
    IF EXISTS (
        SELECT installation.host_item_id FROM inventory.item_mount_installations installation
        JOIN inventory.item_mount_hosts host ON host.inventory_item_id=installation.host_item_id
        JOIN inventory.inventory_items item ON item.inventory_item_id=installation.component_item_id
        JOIN inventory.puppet_component_profiles p USING(item_template_id)
        WHERE installation.removed_at IS NULL GROUP BY installation.host_item_id,host.slot_capacity
        HAVING sum(p.slot_cost)>host.slot_capacity
    ) THEN RAISE EXCEPTION 'equipment installation slot capacity exceeded'; END IF;
    IF EXISTS (
        SELECT installation.host_item_id,item.item_template_id FROM inventory.item_mount_installations installation
        JOIN inventory.inventory_items item ON item.inventory_item_id=installation.component_item_id
        JOIN inventory.puppet_component_profiles p USING(item_template_id)
        WHERE installation.removed_at IS NULL AND p.max_per_puppet IS NOT NULL
        GROUP BY installation.host_item_id,item.item_template_id,p.max_per_puppet HAVING count(*)>p.max_per_puppet
    ) THEN RAISE EXCEPTION 'equipment exceeds a component installation limit'; END IF;

    -- Physical nesting does not reset sealing depth, including through carried belongings.
    IF EXISTS (
        WITH RECURSIVE edges(child_kind,child_id,parent_kind,parent_id,sealed) AS (
            SELECT 'item',inventory_item_id,'item',parent_item_id,(placement_kind='sealed')::integer
            FROM inventory.inventory_items WHERE parent_item_id IS NOT NULL
            UNION ALL
            SELECT 'item',inventory_item_id,'character',character_id,0 FROM inventory.inventory_items
            WHERE parent_item_id IS NULL AND location IN ('carried','equipped') AND NOT is_deployed
            UNION ALL
            SELECT 'character',character_id,'item',container_item_id,(placement_kind='sealed')::integer
            FROM inventory.contained_characters WHERE released_at IS NULL
            UNION ALL
            SELECT 'technique',sealed_technique_id,'item',container_item_id,1
            FROM inventory.sealed_techniques WHERE consumed_at IS NULL
        ), paths(end_kind,end_id,depth) AS (
            SELECT parent_kind,parent_id,sealed FROM edges
            UNION
            SELECT edges.parent_kind,edges.parent_id,paths.depth+edges.sealed
            FROM paths JOIN edges ON edges.child_kind=paths.end_kind AND edges.child_id=paths.end_id WHERE paths.depth<2
        ) SELECT 1 FROM paths WHERE depth>1
    ) THEN RAISE EXCEPTION 'nested sealing depth exceeds one level'; END IF;
END $$"""
