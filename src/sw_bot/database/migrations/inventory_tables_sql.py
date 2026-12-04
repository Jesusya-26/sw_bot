# pylint: disable=line-too-long
"""Frozen table DDL for revision b72f1e9c40a6; independent of live ORM metadata."""

CREATE_SQL = (
    """
CREATE TABLE inventory.integrity_state (
	singleton_id INTEGER NOT NULL, 
	dirty BOOLEAN DEFAULT false NOT NULL, 
	CONSTRAINT integrity_state_pk PRIMARY KEY (singleton_id), 
	CONSTRAINT inventory_integrity_singleton CHECK (singleton_id = 1)
)
    """,
    """
CREATE TABLE inventory.container_profiles (
	item_template_id BIGINT NOT NULL, 
	storage_kind VARCHAR(16) NOT NULL, 
	capacity_unit VARCHAR(24) DEFAULT 'weight' NOT NULL,
	capacity_mode VARCHAR(16) DEFAULT 'bounded' NOT NULL,
	projectiles_are_unbounded BOOLEAN DEFAULT false NOT NULL, 
	compartment_count INTEGER DEFAULT 1 NOT NULL, 
	paper_grade VARCHAR(16), 
	allows_items BOOLEAN DEFAULT true NOT NULL, 
	allows_artifacts BOOLEAN DEFAULT false NOT NULL,
	allows_characters BOOLEAN DEFAULT false NOT NULL, 
	allows_remains BOOLEAN DEFAULT false NOT NULL, 
	allows_techniques BOOLEAN DEFAULT false NOT NULL, 
	supports_stasis BOOLEAN DEFAULT false NOT NULL, 
	is_prepared BOOLEAN DEFAULT false NOT NULL, 
	max_technique_rank shinobi.technique_rank_enum, 
	technique_specialization VARCHAR(16), 
	can_cut BOOLEAN, 
	max_occupants INTEGER, 
	rule_code VARCHAR(64), 
	CONSTRAINT container_profiles_pk PRIMARY KEY (item_template_id), 
	CONSTRAINT container_profiles_storage_kind_valid CHECK (storage_kind IN ('physical', 'sealing')), 
	CONSTRAINT container_profiles_capacity_unit_valid CHECK (capacity_unit IN ('weight', 'projectile')),
	CONSTRAINT container_profiles_capacity_mode_valid CHECK (capacity_mode IN ('bounded', 'unbounded')), 
	CONSTRAINT container_profiles_compartments_positive CHECK (compartment_count > 0), 
	CONSTRAINT container_profiles_paper_grade_valid CHECK (paper_grade IS NULL OR paper_grade IN ('sheet', 'medium', 'large')), 
	CONSTRAINT container_profiles_paper_matches_storage CHECK ((storage_kind = 'sealing' AND paper_grade IS NOT NULL) OR (storage_kind = 'physical' AND paper_grade IS NULL)), 
	CONSTRAINT container_profiles_prepared_is_sealing CHECK (NOT is_prepared OR storage_kind = 'sealing'), 
	CONSTRAINT container_profiles_technique_rank_valid CHECK (max_technique_rank IS NULL OR max_technique_rank IN ('E', 'D', 'C', 'B', 'A', 'S')), 
	CONSTRAINT container_profiles_rank_requires_techniques CHECK (max_technique_rank IS NULL OR allows_techniques), 
	CONSTRAINT container_profiles_specialization_valid CHECK (technique_specialization IS NULL OR technique_specialization IN ('attack', 'defense', 'medical', 'sensory')), 
	CONSTRAINT container_profiles_specialization_requires_techniques CHECK (technique_specialization IS NULL OR allows_techniques), 
	CONSTRAINT container_profiles_stasis_requires_characters CHECK (NOT supports_stasis OR allows_characters), 
	CONSTRAINT container_profiles_occupants_positive CHECK (max_occupants IS NULL OR max_occupants > 0), 
	CONSTRAINT container_profiles_fk_item_template_id__item_templates FOREIGN KEY(item_template_id) REFERENCES inventory.item_templates (item_template_id) ON DELETE RESTRICT
)
    """,
    """
CREATE TABLE inventory.puppet_component_profiles (
	item_template_id BIGINT NOT NULL, 
	component_kind VARCHAR(24) NOT NULL, 
	slot_cost INTEGER NOT NULL, 
	units_per_installation NUMERIC(12, 3) DEFAULT 1 NOT NULL, 
	mount_scope VARCHAR(16) DEFAULT 'any' NOT NULL, 
	material_code VARCHAR(64), 
	armor_points NUMERIC(12, 3), 
	agility INTEGER, 
	melee_actions INTEGER, 
	agility_bonus INTEGER, 
	melee_actions_bonus INTEGER, 
	max_per_puppet INTEGER, 
	requires_component_template_id BIGINT, 
	requires_matching_body_material BOOLEAN DEFAULT false NOT NULL, 
	projectile_speed NUMERIC(12, 3), 
	immobilizes_when_deployed BOOLEAN DEFAULT false NOT NULL, 
	CONSTRAINT puppet_component_profiles_pk PRIMARY KEY (item_template_id), 
	CONSTRAINT puppet_component_profiles_kind_valid CHECK (component_kind IN ('body', 'mobility', 'mobility_upgrade', 'mechanism', 'chakra_core', 'extra_limb')), 
	CONSTRAINT puppet_component_profiles_slot_cost_positive CHECK (slot_cost > 0), 
	CONSTRAINT puppet_component_profiles_units_positive CHECK (units_per_installation > 0), 
	CONSTRAINT puppet_component_profiles_mount_scope_valid CHECK (mount_scope IN ('any', 'body', 'limb')), 
	CONSTRAINT puppet_component_profiles_armor_nonnegative CHECK (armor_points IS NULL OR armor_points >= 0), 
	CONSTRAINT puppet_component_profiles_agility_positive CHECK (agility IS NULL OR agility > 0), 
	CONSTRAINT puppet_component_profiles_melee_actions_positive CHECK (melee_actions IS NULL OR melee_actions > 0), 
	CONSTRAINT puppet_component_profiles_agility_bonus_nonnegative CHECK (agility_bonus IS NULL OR agility_bonus >= 0), 
	CONSTRAINT puppet_component_profiles_melee_bonus_nonnegative CHECK (melee_actions_bonus IS NULL OR melee_actions_bonus >= 0), 
	CONSTRAINT puppet_component_profiles_max_per_puppet_positive CHECK (max_per_puppet IS NULL OR max_per_puppet > 0), 
	CONSTRAINT puppet_component_profiles_dependency_not_self CHECK (requires_component_template_id IS NULL OR requires_component_template_id <> item_template_id), 
	CONSTRAINT puppet_component_profiles_projectile_speed_nonnegative CHECK (projectile_speed IS NULL OR projectile_speed >= 0), 
	CONSTRAINT puppet_component_profiles_fk_item_template_id__item_templates FOREIGN KEY(item_template_id) REFERENCES inventory.item_templates (item_template_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_component_profiles_fk_requires_component_templat_1bba FOREIGN KEY(requires_component_template_id) REFERENCES inventory.puppet_component_profiles (item_template_id) ON DELETE RESTRICT
)
    """,
    """
CREATE TABLE inventory.character_remains (
	inventory_item_id BIGINT NOT NULL, 
	source_character_id BIGINT NOT NULL, 
	description TEXT, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	retired_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT character_remains_pk PRIMARY KEY (inventory_item_id), 
	CONSTRAINT character_remains_time_valid CHECK (retired_at IS NULL OR retired_at >= created_at),
	CONSTRAINT character_remains_fk_inventory_item_id__inventory_items FOREIGN KEY(inventory_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT character_remains_fk_source_character_id__characters FOREIGN KEY(source_character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT character_remains_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE TABLE inventory.contained_characters (
	contained_character_id BIGINT GENERATED BY DEFAULT AS IDENTITY, 
	character_id BIGINT NOT NULL, 
	container_item_id BIGINT NOT NULL, 
	placement_kind VARCHAR(16) DEFAULT 'stored' NOT NULL, 
	compartment_index INTEGER, 
	actor_character_id BIGINT, 
	sealing_technique_id BIGINT, 
	is_stasis BOOLEAN DEFAULT false NOT NULL, 
	was_bound BOOLEAN, 
	was_unconscious BOOLEAN, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	released_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT contained_characters_pk PRIMARY KEY (contained_character_id), 
	CONSTRAINT contained_characters_kind_valid CHECK (placement_kind IN ('stored', 'sealed')), 
	CONSTRAINT contained_characters_compartment_positive CHECK (compartment_index > 0), 
	CONSTRAINT contained_characters_stasis_sealed CHECK (NOT is_stasis OR placement_kind = 'sealed'), 
	CONSTRAINT contained_characters_time_valid CHECK (released_at IS NULL OR released_at >= created_at), 
	CONSTRAINT contained_characters_fk_character_id__characters FOREIGN KEY(character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT contained_characters_fk_container_item_id__inventory_items FOREIGN KEY(container_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT contained_characters_fk_actor_character_id__characters FOREIGN KEY(actor_character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT contained_characters_fk_sealing_technique_id__combat_techniques FOREIGN KEY(sealing_technique_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT contained_characters_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE TABLE inventory.puppet_assemblies (
	inventory_item_id BIGINT NOT NULL, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT puppet_assemblies_pk PRIMARY KEY (inventory_item_id), 
	CONSTRAINT puppet_assemblies_fk_inventory_item_id__inventory_items FOREIGN KEY(inventory_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_assemblies_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE TABLE inventory.puppet_chakra_cores (
	inventory_item_id BIGINT NOT NULL, 
	source_character_id BIGINT NOT NULL, 
	element_id BIGINT, 
	technique_1_id BIGINT, 
	technique_2_id BIGINT, 
	technique_3_id BIGINT, 
	CONSTRAINT puppet_chakra_cores_pk PRIMARY KEY (inventory_item_id), 
	CONSTRAINT puppet_chakra_cores_selection_complete CHECK ((element_id IS NULL AND technique_1_id IS NULL AND technique_2_id IS NULL AND technique_3_id IS NULL) OR (element_id IS NOT NULL AND technique_1_id IS NOT NULL AND technique_2_id IS NOT NULL AND technique_3_id IS NOT NULL)), 
	CONSTRAINT puppet_chakra_cores_distinct_techniques CHECK (technique_1_id <> technique_2_id AND technique_1_id <> technique_3_id AND technique_2_id <> technique_3_id), 
	CONSTRAINT puppet_chakra_cores_fk_inventory_item_id__inventory_items FOREIGN KEY(inventory_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_chakra_cores_fk_source_character_id__characters FOREIGN KEY(source_character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_chakra_cores_fk_element_id__elements FOREIGN KEY(element_id) REFERENCES shinobi.elements (element_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_chakra_cores_fk_technique_1_id__combat_techniques FOREIGN KEY(technique_1_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_chakra_cores_fk_technique_2_id__combat_techniques FOREIGN KEY(technique_2_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_chakra_cores_fk_technique_3_id__combat_techniques FOREIGN KEY(technique_3_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT
)
    """,
    """
CREATE TABLE inventory.sealed_items (
	sealed_item_id BIGINT GENERATED BY DEFAULT AS IDENTITY, 
	item_id BIGINT NOT NULL, 
	container_item_id BIGINT NOT NULL, 
	actor_character_id BIGINT, 
	sealing_technique_id BIGINT, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	released_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT sealed_items_pk PRIMARY KEY (sealed_item_id), 
	CONSTRAINT sealed_items_not_self CHECK (item_id <> container_item_id), 
	CONSTRAINT sealed_items_time_valid CHECK (released_at IS NULL OR released_at >= created_at), 
	CONSTRAINT sealed_items_fk_item_id__inventory_items FOREIGN KEY(item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_items_fk_container_item_id__inventory_items FOREIGN KEY(container_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_items_fk_actor_character_id__characters FOREIGN KEY(actor_character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_items_fk_sealing_technique_id__combat_techniques FOREIGN KEY(sealing_technique_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_items_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE TABLE inventory.sealed_techniques (
	sealed_technique_id BIGINT GENERATED BY DEFAULT AS IDENTITY, 
	container_item_id BIGINT NOT NULL, 
	technique_id BIGINT NOT NULL, 
	sealed_by_character_id BIGINT, 
	sealing_technique_id BIGINT, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	consumed_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT sealed_techniques_pk PRIMARY KEY (sealed_technique_id), 
	CONSTRAINT sealed_techniques_time_valid CHECK (consumed_at IS NULL OR consumed_at >= created_at), 
	CONSTRAINT sealed_techniques_fk_container_item_id__inventory_items FOREIGN KEY(container_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_techniques_fk_technique_id__combat_techniques FOREIGN KEY(technique_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_techniques_fk_sealed_by_character_id__characters FOREIGN KEY(sealed_by_character_id) REFERENCES shinobi.characters (character_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_techniques_fk_sealing_technique_id__combat_techniques FOREIGN KEY(sealing_technique_id) REFERENCES shinobi.combat_techniques (combat_technique_id) ON DELETE RESTRICT, 
	CONSTRAINT sealed_techniques_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE TABLE inventory.puppet_parts (
	puppet_part_id BIGINT GENERATED BY DEFAULT AS IDENTITY, 
	puppet_item_id BIGINT NOT NULL, 
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(256) NOT NULL, 
	part_kind VARCHAR(16) NOT NULL, 
	retired_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT puppet_parts_pk PRIMARY KEY (puppet_part_id), 
	CONSTRAINT puppet_parts_code_key UNIQUE (puppet_item_id, code), 
	CONSTRAINT puppet_parts_id_assembly_key UNIQUE (puppet_part_id, puppet_item_id), 
	CONSTRAINT puppet_parts_kind_valid CHECK (part_kind IN ('body', 'head', 'limb')), 
	CONSTRAINT puppet_parts_fk_puppet_item_id__puppet_assemblies FOREIGN KEY(puppet_item_id) REFERENCES inventory.puppet_assemblies (inventory_item_id) ON DELETE RESTRICT
)
    """,
    """
CREATE TABLE inventory.puppet_installations (
	puppet_installation_id BIGINT GENERATED BY DEFAULT AS IDENTITY, 
	puppet_item_id BIGINT NOT NULL, 
	component_item_id BIGINT NOT NULL, 
	puppet_part_id BIGINT NOT NULL, 
	source_request_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	removed_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT puppet_installations_pk PRIMARY KEY (puppet_installation_id), 
	CONSTRAINT puppet_installations_part_assembly_fk FOREIGN KEY(puppet_part_id, puppet_item_id) REFERENCES inventory.puppet_parts (puppet_part_id, puppet_item_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_installations_not_self CHECK (component_item_id <> puppet_item_id), 
	CONSTRAINT puppet_installations_time_valid CHECK (removed_at IS NULL OR removed_at >= created_at), 
	CONSTRAINT puppet_installations_fk_puppet_item_id__puppet_assemblies FOREIGN KEY(puppet_item_id) REFERENCES inventory.puppet_assemblies (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_installations_fk_component_item_id__inventory_items FOREIGN KEY(component_item_id) REFERENCES inventory.inventory_items (inventory_item_id) ON DELETE RESTRICT, 
	CONSTRAINT puppet_installations_fk_source_request_id__requests FOREIGN KEY(source_request_id) REFERENCES workflow.requests (request_id)
)
    """,
    """
CREATE UNIQUE INDEX character_remains_active_source_idx ON inventory.character_remains (source_character_id) WHERE retired_at IS NULL
    """,
    """
CREATE UNIQUE INDEX contained_characters_active_character_idx ON inventory.contained_characters (character_id) WHERE released_at IS NULL
    """,
    """
CREATE INDEX contained_characters_container_idx ON inventory.contained_characters (container_item_id)
    """,
    """
CREATE UNIQUE INDEX sealed_items_active_item_idx ON inventory.sealed_items (item_id) WHERE released_at IS NULL
    """,
    """
CREATE UNIQUE INDEX sealed_techniques_active_carrier_idx ON inventory.sealed_techniques (container_item_id) WHERE consumed_at IS NULL
    """,
    """
CREATE UNIQUE INDEX puppet_installations_active_component_idx ON inventory.puppet_installations (component_item_id) WHERE removed_at IS NULL
    """,
    """
CREATE INDEX puppet_installations_assembly_idx ON inventory.puppet_installations (puppet_item_id)
    """,
)

DROP_SQL = (
    "DROP TABLE inventory.puppet_installations",
    "DROP TABLE inventory.puppet_parts",
    "DROP TABLE inventory.sealed_techniques",
    "DROP TABLE inventory.sealed_items",
    "DROP TABLE inventory.puppet_chakra_cores",
    "DROP TABLE inventory.puppet_assemblies",
    "DROP TABLE inventory.contained_characters",
    "DROP TABLE inventory.character_remains",
    "DROP TABLE inventory.puppet_component_profiles",
    "DROP TABLE inventory.container_profiles",
    "DROP TABLE inventory.integrity_state",
)
