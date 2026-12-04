"""Frozen effective-profile guards for revision f39a06d44023."""

_RESOLVER_SQL = """CREATE FUNCTION inventory.effective_container_profile(p_item_id bigint, p_kind text)
RETURNS TABLE (
    inventory_item_id bigint, item_template_id bigint, profile_source text, storage_kind text,
    capacity numeric, capacity_unit text, capacity_mode text, projectiles_are_unbounded boolean,
    compartment_count integer, paper_grade text, equivalent_paper_grade text,
    allows_items boolean, allows_artifacts boolean, allows_characters boolean, allows_remains boolean,
    allows_techniques boolean, supports_stasis boolean, max_technique_rank shinobi.technique_rank_enum,
    technique_specialization text, max_occupants integer, allowed_character_id bigint
) LANGUAGE sql STABLE AS $$
    SELECT i.inventory_item_id, i.item_template_id, 'catalog', p.storage_kind::text,
           t.capacity, p.capacity_unit::text, p.capacity_mode::text, p.projectiles_are_unbounded,
           p.compartment_count, p.paper_grade::text, p.paper_grade::text,
           p.allows_items,p.allows_artifacts,p.allows_characters,p.allows_remains,
           p.allows_techniques,p.supports_stasis,p.max_technique_rank,
           p.technique_specialization::text,p.max_occupants,NULL::bigint
      FROM inventory.inventory_items i
      JOIN inventory.item_templates t USING (item_template_id)
      JOIN inventory.container_profiles p USING (item_template_id)
     WHERE i.inventory_item_id=p_item_id AND p.storage_kind=p_kind
    UNION ALL
    SELECT i.inventory_item_id,i.item_template_id,'instance','sealing',p.capacity,'weight',
           p.capacity_mode::text,false,p.compartment_count,NULL::text,p.equivalent_paper_grade::text,
           p.allows_items,p.allows_artifacts,p.allows_characters,p.allows_remains,
           p.allows_techniques,p.supports_stasis,p.max_technique_rank,
           p.technique_specialization::text,p.max_occupants,p.allowed_character_id
      FROM inventory.inventory_items i JOIN inventory.instance_sealing_profiles p USING(inventory_item_id)
     WHERE i.inventory_item_id=p_item_id AND p_kind='sealing'
    UNION ALL
    -- Concrete structures describe equipment composition, not an unmeasured bag.
    SELECT i.inventory_item_id,i.item_template_id,'legacy','physical',t.capacity,'weight',
           CASE WHEN EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id=i.inventory_item_id)
                  OR EXISTS (SELECT 1 FROM inventory.character_remains
                             WHERE inventory_item_id=i.inventory_item_id AND retired_at IS NULL)
                THEN 'unbounded' ELSE 'bounded' END,false,
           1,NULL::text,NULL::text,true,false,false,false,false,false,NULL::shinobi.technique_rank_enum,
           NULL::text,NULL::integer,NULL::bigint
      FROM inventory.inventory_items i JOIN inventory.item_templates t USING(item_template_id)
     WHERE i.inventory_item_id=p_item_id AND p_kind='physical' AND t.is_container
       AND NOT EXISTS (SELECT 1 FROM inventory.container_profiles p WHERE p.item_template_id=i.item_template_id)
$$"""

_LOAD_SQL = """CREATE OR REPLACE FUNCTION inventory.inventory_item_load(
    p_item_id bigint,p_sealing boolean,p_path bigint[] DEFAULT ARRAY[]::bigint[]
) RETURNS numeric LANGUAGE plpgsql AS $$
DECLARE current_item record; child record; result numeric;
BEGIN
    IF p_item_id=ANY(p_path) THEN RAISE EXCEPTION 'inventory containment cycle while calculating load' USING ERRCODE='23514'; END IF;
    SELECT i.quantity,coalesce(i.unit_weight,t.weight) AS weight INTO STRICT current_item FROM inventory.inventory_items i
    JOIN inventory.item_templates t USING(item_template_id) WHERE i.inventory_item_id=p_item_id;
    IF EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id=p_item_id)
       OR (p_sealing AND EXISTS (SELECT 1 FROM inventory.character_remains WHERE inventory_item_id=p_item_id AND retired_at IS NULL))
    THEN
        IF current_item.quantity<>1 THEN RAISE EXCEPTION 'a concrete puppet or body must have quantity one' USING ERRCODE='23514'; END IF;
        RETURN 100;
    END IF;
    IF current_item.weight IS NULL OR current_item.weight::text IN ('NaN','Infinity','-Infinity') THEN
        RAISE EXCEPTION 'item % weight is unknown or nonfinite',p_item_id USING ERRCODE='23514';
    END IF;
    result:=current_item.weight*current_item.quantity;
    -- Only the sealed channel is weightless; mounted and physically stored cargo remains physical.
    FOR child IN SELECT inventory_item_id FROM inventory.inventory_items
        WHERE parent_item_id=p_item_id AND placement_kind<>'sealed'
    LOOP result:=result+inventory.inventory_item_load(child.inventory_item_id,p_sealing,p_path||p_item_id); END LOOP;
    RETURN result+100*(SELECT count(*) FROM inventory.contained_characters
        WHERE container_item_id=p_item_id AND released_at IS NULL AND placement_kind='stored');
END $$"""

_INSTANCE_SQL = """CREATE FUNCTION inventory.validate_instance_capabilities()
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
            operation.rank IS NULL OR payload.rank IS NULL OR operation.rank<payload.rank
        )
    ) THEN RAISE EXCEPTION 'personal technique filling requires a sealing operation of sufficient rank'; END IF;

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

_GUARD_SQL = """CREATE FUNCTION inventory.guard_instance_grant_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'accepted instance capability provenance is immutable';
END $$"""

_STRUCTURE_SQL = """CREATE OR REPLACE FUNCTION inventory.validate_structure()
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
                OR EXISTS (SELECT 1 FROM inventory.instance_sealing_profiles WHERE inventory_item_id = item.inventory_item_id)
                OR EXISTS (SELECT 1 FROM inventory.item_mount_hosts WHERE inventory_item_id = item.inventory_item_id)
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
            LEFT JOIN LATERAL (
                SELECT count(*) AS count, min(host_item_id) AS host_item_id FROM (
                    SELECT puppet_item_id AS host_item_id FROM inventory.puppet_installations
                     WHERE component_item_id=item.inventory_item_id AND removed_at IS NULL
                    UNION ALL
                    SELECT host_item_id FROM inventory.item_mount_installations
                     WHERE component_item_id=item.inventory_item_id AND removed_at IS NULL
                ) active
            ) installation ON true
            WHERE (item.placement_kind = 'mounted') IS DISTINCT FROM (installation.count = 1)
               OR installation.count > 1
               OR (installation.count = 1 AND item.parent_item_id IS DISTINCT FROM installation.host_item_id)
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
            LEFT JOIN LATERAL inventory.effective_container_profile(parent.inventory_item_id,
                CASE item.placement_kind WHEN 'sealed' THEN 'sealing' ELSE 'physical' END) profile ON true
            LEFT JOIN inventory.character_remains remains
              ON remains.inventory_item_id = item.inventory_item_id AND remains.retired_at IS NULL
            LEFT JOIN inventory.container_profiles child_profile ON child_profile.item_template_id = item.item_template_id
            JOIN inventory.item_templates child_template ON child_template.item_template_id = item.item_template_id
            WHERE item.placement_kind <> 'mounted' AND (
                profile.inventory_item_id IS NULL
                OR (remains.inventory_item_id IS NOT NULL AND profile.allows_remains IS DISTINCT FROM true)
                OR (remains.inventory_item_id IS NULL
                    AND (item.placement_kind <> 'sealed' OR child_template.is_artifact IS DISTINCT FROM true)
                    AND profile.allows_items = false)
                OR (item.placement_kind = 'sealed' AND child_profile.paper_grade IS NOT NULL)
                OR (item.placement_kind = 'sealed' AND child_template.is_artifact = true
                    AND profile.allows_artifacts IS DISTINCT FROM true)
                OR COALESCE(item.compartment_index,1) > profile.compartment_count
            )
        ) THEN RAISE EXCEPTION 'item placement violates container capabilities or compartment bounds'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items WHERE placement_kind = 'mounted' AND compartment_index IS NOT NULL
        ) THEN RAISE EXCEPTION 'mounted components use installation points instead of storage compartments'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.contained_characters placement
            JOIN shinobi.characters character ON character.character_id = placement.character_id
            JOIN inventory.inventory_items carrier ON carrier.inventory_item_id = placement.container_item_id
            JOIN inventory.item_templates template ON template.item_template_id = carrier.item_template_id
            LEFT JOIN LATERAL inventory.effective_container_profile(carrier.inventory_item_id,
                CASE placement.placement_kind WHEN 'sealed' THEN 'sealing' ELSE 'physical' END) profile ON true
            WHERE placement.released_at IS NULL AND (
                character.status = 'dead' OR profile.inventory_item_id IS NULL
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
            LEFT JOIN LATERAL inventory.effective_container_profile(carrier.inventory_item_id,'sealing') profile ON true
            WHERE filling.consumed_at IS NULL AND (
                profile.storage_kind IS DISTINCT FROM 'sealing'
                OR profile.allows_techniques IS DISTINCT FROM true
                OR profile.max_technique_rank IS NULL OR technique.rank IS NULL
                OR technique.rank > profile.max_technique_rank
                OR (profile.technique_specialization IN ('attack','defense')
                    AND technique.technique_type::text IS DISTINCT FROM profile.technique_specialization)
                OR EXISTS (SELECT 1 FROM inventory.inventory_items child
                            WHERE child.parent_item_id = carrier.inventory_item_id AND child.placement_kind = 'sealed')
                OR EXISTS (SELECT 1 FROM inventory.contained_characters placement
                            WHERE placement.container_item_id = carrier.inventory_item_id AND placement.released_at IS NULL
                              AND placement.placement_kind = 'sealed')
            )
        ) THEN RAISE EXCEPTION 'prepared technique violates carrier capabilities or exclusive filling mode'; END IF;

        IF EXISTS (
            SELECT 1 FROM inventory.inventory_items carrier
            CROSS JOIN LATERAL inventory.effective_container_profile(carrier.inventory_item_id,'physical') profile
            WHERE profile.max_occupants IS NOT NULL AND profile.max_occupants < (
                (SELECT count(*) FROM inventory.contained_characters placement
                  WHERE placement.container_item_id = carrier.inventory_item_id AND placement.released_at IS NULL
                    AND placement.placement_kind = 'stored')
                + (SELECT count(*) FROM inventory.inventory_items item WHERE item.parent_item_id = carrier.inventory_item_id
                    AND item.placement_kind = 'stored' AND (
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

        PERFORM inventory.validate_instance_capabilities();
        PERFORM inventory.validate_container_capacities();
    END $$"""

_CAPACITY_SQL = """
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
            SELECT p.* FROM inventory.inventory_items i
              CROSS JOIN LATERAL (SELECT * FROM inventory.effective_container_profile(i.inventory_item_id,'physical')
                                  UNION ALL SELECT * FROM inventory.effective_container_profile(i.inventory_item_id,'sealing')) p
        LOOP
            SELECT count(*) INTO filling_count FROM inventory.sealed_techniques
             WHERE container_item_id = current_container.inventory_item_id AND consumed_at IS NULL;
            SELECT count(*) INTO cargo_count FROM inventory.inventory_items
             WHERE parent_item_id = current_container.inventory_item_id AND placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END;
            cargo_count := cargo_count + (
                SELECT count(*) FROM inventory.contained_characters
                 WHERE container_item_id = current_container.inventory_item_id AND released_at IS NULL
                       AND placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END
            );
            IF filling_count > 0 AND current_container.storage_kind='sealing' THEN
                IF current_container.storage_kind <> 'sealing' OR NOT current_container.allows_techniques THEN
                    RAISE EXCEPTION 'container does not allow a technique filling' USING ERRCODE = '23514';
                END IF;
                IF cargo_count > 0 THEN
                    RAISE EXCEPTION 'technique filling cannot share a carrier with cargo' USING ERRCODE = '23514';
                END IF;
            END IF;

            IF EXISTS (
                SELECT 1 FROM inventory.inventory_items i
                 WHERE i.parent_item_id = current_container.inventory_item_id AND i.placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END
                   AND (i.compartment_index > current_container.compartment_count
                        OR (i.compartment_index IS NULL AND current_container.compartment_count > 1))
            ) OR EXISTS (
                SELECT 1 FROM inventory.contained_characters c
                 WHERE c.container_item_id = current_container.inventory_item_id AND c.released_at IS NULL
                   AND c.placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END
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
                           coalesce((SELECT is_artifact FROM inventory.item_templates
                                     WHERE item_template_id=i.item_template_id),false) AS is_artifact,
                           EXISTS (SELECT 1 FROM inventory.character_remains r
                                    WHERE r.inventory_item_id = i.inventory_item_id
                                      AND r.retired_at IS NULL) AS is_remains
                      FROM inventory.inventory_items i
                     WHERE i.parent_item_id = current_container.inventory_item_id AND i.placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END
                       AND coalesce(i.compartment_index, 1) = compartment
                LOOP
                    IF cargo.is_remains OR EXISTS (SELECT 1 FROM inventory.puppet_assemblies WHERE inventory_item_id=cargo.inventory_item_id) THEN
                        occupant_count := occupant_count + 1;
                    END IF;
                    IF (cargo.is_remains AND NOT current_container.allows_remains)
                       OR (current_container.storage_kind = 'sealing' AND cargo.is_artifact AND NOT current_container.allows_artifacts)
                       OR (NOT cargo.is_remains AND (current_container.storage_kind <> 'sealing' OR NOT cargo.is_artifact)
                           AND NOT current_container.allows_items) THEN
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
                       AND placement_kind = CASE current_container.storage_kind WHEN 'sealing' THEN 'sealed' ELSE 'stored' END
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
    """

_NEW_TABLES = (
    "inventory.instance_sealing_profiles",
    "inventory.item_mount_hosts",
    "inventory.item_mount_installations",
    "shinobi.character_features",
)

UPGRADE_SQL = (
    _RESOLVER_SQL,
    _LOAD_SQL,
    _INSTANCE_SQL,
    _CAPACITY_SQL,
    _STRUCTURE_SQL,
    _GUARD_SQL,
    *(
        statement
        for table in _NEW_TABLES
        for statement in (
            f"CREATE TRIGGER a_inventory_structure_lock BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION inventory.mark_structure_dirty()",
            f"CREATE CONSTRAINT TRIGGER inventory_structure_validate AFTER INSERT OR UPDATE OR DELETE ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION inventory.validate_structure_deferred()",
        )
    ),
    *(
        f"CREATE TRIGGER b_inventory_instance_provenance BEFORE UPDATE OR DELETE ON inventory.{table} "
        "FOR EACH ROW EXECUTE FUNCTION inventory.guard_instance_grant_mutation()"
        for table in ("instance_sealing_profiles", "item_mount_hosts")
    ),
    "CREATE TRIGGER b_inventory_structure_history BEFORE UPDATE OR DELETE ON inventory.item_mount_installations "
    "FOR EACH ROW EXECUTE FUNCTION inventory.guard_structure_history('removed_at')",
)

REMOVE_SQL = (
    *(
        statement
        for table in _NEW_TABLES
        for statement in (
            f"DROP TRIGGER inventory_structure_validate ON {table}",
            f"DROP TRIGGER a_inventory_structure_lock ON {table}",
        )
    ),
    "DROP TRIGGER b_inventory_instance_provenance ON inventory.instance_sealing_profiles",
    "DROP TRIGGER b_inventory_instance_provenance ON inventory.item_mount_hosts",
    "DROP TRIGGER b_inventory_structure_history ON inventory.item_mount_installations",
    "DROP FUNCTION inventory.guard_instance_grant_mutation()",
    "DROP FUNCTION inventory.validate_instance_capabilities()",
    "DROP FUNCTION inventory.effective_container_profile(bigint,text)",
)
