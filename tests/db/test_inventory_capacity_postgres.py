"""Exercise capacity rules against an explicitly configured disposable PostgreSQL."""

# pylint: disable=too-many-arguments,too-many-public-methods

import os
import secrets
import unittest

import asyncpg

from sw_bot.database.migrations.inventory_capacity_sql import UPGRADE_SQL

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class InventoryCapacityPostgresTests(unittest.IsolatedAsyncioTestCase):
    """Keep each scenario isolated while forcing deferred capacity validation."""

    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        for statement in UPGRADE_SQL:
            await self.connection.execute(statement)
        self.owner = await self.character()

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def character(self, status="active"):
        user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        return await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'capacity',$2) RETURNING character_id",
            user,
            status,
        )

    async def template(self, *, weight=1, capacity=None, container=False, projectiles=None):
        return await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name,weight,is_container,capacity,projectiles_per_unit) "
            "VALUES ($1,'capacity fixture',$2,$3,$4,$5) RETURNING item_template_id",
            secrets.token_hex(12),
            weight,
            container,
            capacity,
            projectiles,
        )

    async def item(self, template, *, parent=None, quantity=1, compartment=None, kind="stored"):
        return await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items "
            "(character_id,item_template_id,parent_item_id,location,quantity,compartment_index,placement_kind) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING inventory_item_id",
            self.owner,
            template,
            parent,
            "carried" if parent is None else None,
            quantity,
            compartment,
            kind,
        )

    async def container(self, *, capacity=100, kind="sealing", compartments=1, unit="weight", characters=False):
        template = await self.template(container=True, capacity=capacity)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles "
            "(item_template_id,storage_kind,paper_grade,compartment_count,capacity_unit,allows_characters) "
            "VALUES ($1,$2,$3,$4,$5,$6)",
            template,
            kind,
            "large" if kind == "sealing" else None,
            compartments,
            unit,
            characters,
        )
        return await self.item(template)

    async def validate(self):
        await self.connection.execute("SELECT inventory.validate_container_capacities()")

    async def reject(self, message):
        with self.assertRaisesRegex(asyncpg.CheckViolationError, message):
            async with self.connection.transaction():
                await self.validate()

    async def test_puppet_costs_100_including_unknown_component_weights(self):
        scroll = await self.container(capacity=100)
        puppet = await self.item(await self.template(weight=None, container=True), parent=scroll)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        await self.item(await self.template(weight=None), parent=puppet)
        await self.validate()
        await self.item(await self.template(weight=1), parent=scroll)
        await self.reject("capacity exceeded")

    async def test_ordinary_nested_contents_are_not_silently_omitted(self):
        scroll = await self.container(capacity=10)
        bag = await self.item(await self.template(weight=2, container=True), parent=scroll)
        await self.item(await self.template(weight=3), parent=bag, quantity=3)
        await self.reject("capacity exceeded")

    async def test_unknown_ordinary_weight_or_capacity_blocks_nonempty_container(self):
        scroll = await self.container(capacity=None)
        await self.validate()
        await self.item(await self.template(weight=1), parent=scroll)
        await self.reject("capacity is unknown")
        await self.connection.execute(
            "UPDATE inventory.item_templates SET capacity=100 WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            scroll,
        )
        await self.item(await self.template(weight=None), parent=scroll)
        await self.reject("weight is unknown")

    async def test_inner_capacity_checked_even_inside_fixed_puppet_load(self):
        scroll = await self.container(capacity=100)
        puppet = await self.item(await self.template(weight=None, container=True), parent=scroll)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        launcher = await self.container(capacity=10, kind="physical", unit="projectile")
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
            puppet,
            launcher,
        )
        await self.item(await self.template(projectiles=1), parent=launcher, quantity=11)
        await self.reject("capacity exceeded")

    async def test_ten_senbon_use_one_projectile_unit(self):
        launcher = await self.container(capacity=1, kind="physical", unit="projectile")
        await self.item(await self.template(projectiles="0.1"), parent=launcher, quantity=10)
        await self.validate()
        await self.item(await self.template(projectiles="0.1"), parent=launcher)
        await self.reject("capacity exceeded")

    async def test_projectile_factor_must_be_known(self):
        launcher = await self.container(capacity=10, kind="physical", unit="projectile")
        await self.item(await self.template(), parent=launcher)
        await self.reject("projectile units are unknown")

    async def test_each_tube_has_separate_capacity_and_explicit_address(self):
        launcher = await self.container(capacity=10, kind="physical", unit="projectile", compartments=2)
        ammo = await self.template(projectiles=1)
        await self.item(ammo, parent=launcher, quantity=10, compartment=1)
        await self.item(ammo, parent=launcher, quantity=10, compartment=2)
        await self.validate()
        await self.item(ammo, parent=launcher)
        await self.reject("compartment")

    async def test_contained_person_is_100_with_carried_gear(self):
        scroll = await self.container(capacity=100, characters=True)
        guest = await self.character()
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id,placement_kind) "
            "VALUES ($1,$2,'sealed')",
            guest,
            scroll,
        )
        await self.connection.execute(
            "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) VALUES ($1,$2,'carried')",
            guest,
            await self.template(weight=None),
        )
        await self.validate()
        await self.item(await self.template(weight=1), parent=scroll)
        await self.reject("capacity exceeded")

    async def test_technique_filling_is_exclusive_from_cargo(self):
        scroll = await self.container(capacity=100)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET allows_techniques=true WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            scroll,
        )
        technique = await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques (name) VALUES ('capacity technique') RETURNING combat_technique_id"
        )
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques (container_item_id,technique_id) VALUES ($1,$2)", scroll, technique
        )
        await self.validate()
        await self.item(await self.template(weight=1), parent=scroll)
        await self.reject("technique filling cannot share")

    async def test_unprofiled_legacy_container_keeps_previous_contract(self):
        bag = await self.item(await self.template(container=True, capacity=1))
        await self.item(await self.template(weight=None), parent=bag, quantity=100)
        await self.validate()

    async def test_unlimited_projectiles_do_not_remove_other_cargo_limits(self):
        chamber = await self.container(capacity=100, kind="physical", characters=True)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET projectiles_are_unbounded=true,max_occupants=1 "
            "WHERE item_template_id=(SELECT item_template_id FROM inventory.inventory_items "
            "WHERE inventory_item_id=$1)",
            chamber,
        )
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            await self.character(),
            chamber,
        )
        await self.item(await self.template(weight=None, projectiles=1), parent=chamber, quantity=10000)
        await self.validate()
        await self.item(await self.template(weight=1), parent=chamber)
        await self.reject("capacity exceeded")

    async def test_explicit_unbounded_mode_is_distinct_from_unknown_capacity(self):
        chamber = await self.container(capacity=None, kind="physical")
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET capacity_mode='unbounded' WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            chamber,
        )
        await self.item(await self.template(weight=None), parent=chamber, quantity=10000)
        await self.validate()

    async def test_unlimited_ammunition_does_not_require_unknown_bounded_capacity(self):
        chamber = await self.container(capacity=None, kind="physical")
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET projectiles_are_unbounded=true WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            chamber,
        )
        await self.item(await self.template(weight=None, projectiles=1), parent=chamber, quantity=10000)
        await self.validate()

        # Even a weightless ordinary item needs a confirmed bounded capacity.
        await self.item(await self.template(weight=0), parent=chamber)
        await self.reject("capacity is unknown")

    async def test_passenger_still_requires_known_capacity_with_unlimited_ammunition(self):
        chamber = await self.container(capacity=None, kind="physical", characters=True)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET projectiles_are_unbounded=true WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            chamber,
        )
        await self.item(await self.template(weight=None, projectiles=1), parent=chamber)
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            await self.character(),
            chamber,
        )
        await self.reject("capacity is unknown")

    async def test_remains_cost_100_without_recreating_the_dead_character(self):
        scroll = await self.container(capacity=100)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET allows_remains=true WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            scroll,
        )
        body = await self.item(await self.template(weight=None), parent=scroll)
        await self.connection.execute(
            "INSERT INTO inventory.character_remains (inventory_item_id,source_character_id) VALUES ($1,$2)",
            body,
            await self.character("dead"),
        )
        await self.validate()
        await self.item(await self.template(weight=1), parent=scroll)
        await self.reject("capacity exceeded")

    async def test_occupant_limit_applies_even_when_weight_capacity_is_sufficient(self):
        chamber = await self.container(capacity=500, kind="physical", characters=True)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET max_occupants=1 WHERE item_template_id = "
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            chamber,
        )
        for _ in range(2):
            await self.connection.execute(
                "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
                await self.character(),
                chamber,
            )
        await self.reject("occupant capacity exceeded")

    async def test_physical_puppet_weight_is_not_replaced_by_sealing_allowance(self):
        bag = await self.container(capacity=100, kind="physical")
        puppet = await self.item(await self.template(weight=None), parent=bag)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        await self.reject("weight is unknown")

    async def test_compartment_address_cannot_exceed_the_configured_count(self):
        launcher = await self.container(capacity=10, kind="physical", unit="projectile", compartments=2)
        await self.item(await self.template(projectiles=1), parent=launcher, compartment=3)
        await self.reject("compartment")

    async def test_catalog_profile_cannot_turn_an_ordinary_template_into_a_container(self):
        template = await self.template()
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        await self.reject("requires a container template")
