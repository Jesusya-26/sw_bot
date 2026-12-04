"""Structural guards against an explicitly configured disposable PostgreSQL database."""

import asyncio
import os
import secrets
import unittest

import asyncpg

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class InventoryPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.owner_id = await self.character()

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def character(self, status="active"):
        user_id = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        return await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'inventory test',$2) RETURNING character_id",
            user_id,
            status,
        )

    async def item(self, *, container=False, location="storage", owner=None):
        template_id = await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name,is_container,is_stackable,weight,capacity) "
            "VALUES ($1,'test', $2,false,1,CASE WHEN $2 THEN 1000 ELSE NULL END) RETURNING item_template_id",
            secrets.token_hex(10),
            container,
        )
        item_id = await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) "
            "VALUES ($1,$2,$3) RETURNING inventory_item_id",
            self.owner_id if owner is None else owner,
            template_id,
            location,
        )
        return item_id, template_id

    async def profile(self, template_id, *, sealing=False, characters=False, techniques=False):
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles "
            "(item_template_id,storage_kind,paper_grade,allows_characters,allows_techniques,max_technique_rank) "
            "VALUES ($1,$2,$3,$4,$5,$6)",
            template_id,
            "sealing" if sealing else "physical",
            "large" if sealing else None,
            characters,
            techniques,
            "S" if techniques else None,
        )

    async def validate(self):
        await self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await self.connection.execute("SET CONSTRAINTS ALL DEFERRED")

    async def expect_rejected(self, sql, *args):
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(sql, *args)
                await self.validate()

    async def puppet(self):
        item_id, _ = await self.item(container=True)
        await self.connection.execute(
            "INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", item_id
        )
        part_id = await self.connection.fetchval(
            "INSERT INTO inventory.puppet_parts (puppet_item_id,code,name,part_kind) "
            "VALUES ($1,'body','Body','body') RETURNING puppet_part_id",
            item_id,
        )
        return item_id, part_id

    async def component(self, kind="mechanism", *, max_per_puppet=None):
        item_id, template_id = await self.item()
        await self.connection.execute(
            "INSERT INTO inventory.puppet_component_profiles (item_template_id,component_kind,slot_cost,max_per_puppet) "
            "VALUES ($1,$2,1,$3)",
            template_id,
            kind,
            max_per_puppet,
        )
        return item_id, template_id

    async def install(self, puppet_id, part_id, component_id):
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL,placement_kind='mounted' "
            "WHERE inventory_item_id=$2",
            puppet_id,
            component_id,
        )
        return await self.connection.fetchval(
            "INSERT INTO inventory.puppet_installations (puppet_item_id,component_item_id,puppet_part_id) "
            "VALUES ($1,$2,$3) RETURNING puppet_installation_id",
            puppet_id,
            component_id,
            part_id,
        )

    async def test_mounted_placement_requires_matching_installation(self):
        puppet_id, _ = await self.puppet()
        component_id, _ = await self.component()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL,placement_kind='mounted' "
            "WHERE inventory_item_id=$2",
            puppet_id,
            component_id,
        )

    async def test_installation_and_removal_validate_final_state(self):
        puppet_id, part_id = await self.puppet()
        component_id, _ = await self.component()
        installation_id = await self.install(puppet_id, part_id, component_id)
        await self.validate()
        await self.connection.execute(
            "UPDATE inventory.puppet_installations SET removed_at=clock_timestamp() WHERE puppet_installation_id=$1",
            installation_id,
        )
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=NULL,location='storage',placement_kind='stored' "
            "WHERE inventory_item_id=$1",
            component_id,
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.puppet_installations SET removed_at=NULL WHERE puppet_installation_id=$1", installation_id
        )

    async def test_sealed_placement_requires_matching_history(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, sealing=True)
        item_id, _ = await self.item()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL,placement_kind='sealed' "
            "WHERE inventory_item_id=$2",
            carrier_id,
            item_id,
        )

    async def test_sealing_carrier_rejects_ordinary_storage_bypass(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, sealing=True)
        item_id, _ = await self.item()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
            carrier_id,
            item_id,
        )

    async def test_mixed_cycle_includes_carried_items_and_contained_owner(self):
        carrier_id, template_id = await self.item(container=True, location="carried")
        await self.profile(template_id, characters=True)
        await self.expect_rejected(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            self.owner_id,
            carrier_id,
        )

    async def test_ownership_alone_is_not_a_physical_cycle(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, characters=True)
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            self.owner_id,
            carrier_id,
        )
        await self.validate()

    async def test_character_death_requires_releasing_live_placement(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, characters=True)
        captive_id = await self.character()
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            captive_id,
            carrier_id,
        )
        await self.validate()
        await self.expect_rejected("UPDATE shinobi.characters SET status='dead' WHERE character_id=$1", captive_id)

    async def test_container_profile_change_revalidates_existing_characters(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, characters=True)
        captive_id = await self.character()
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            captive_id,
            carrier_id,
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.container_profiles SET allows_characters=false WHERE item_template_id=$1", template_id
        )

    async def test_installation_cannot_exceed_material_or_mount_constraints(self):
        puppet_id, part_id = await self.puppet()
        component_id, template_id = await self.component()
        await self.install(puppet_id, part_id, component_id)
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.puppet_component_profiles SET mount_scope='limb' WHERE item_template_id=$1", template_id
        )
        await self.expect_rejected(
            "UPDATE inventory.puppet_component_profiles SET requires_matching_body_material=true "
            "WHERE item_template_id=$1",
            template_id,
        )

    async def test_prepared_technique_can_be_consumed_once_and_carrier_refilled(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, sealing=True, techniques=True)
        technique_id = await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques (name,rank,technique_type) "
            "VALUES ('Prepared attack','B','attack') RETURNING combat_technique_id"
        )
        filling_id = await self.connection.fetchval(
            "INSERT INTO inventory.sealed_techniques (container_item_id,technique_id) "
            "VALUES ($1,$2) RETURNING sealed_technique_id",
            carrier_id,
            technique_id,
        )
        await self.validate()
        await self.connection.execute(
            "UPDATE inventory.sealed_techniques SET consumed_at=clock_timestamp() WHERE sealed_technique_id=$1",
            filling_id,
        )
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques (container_item_id,technique_id) VALUES ($1,$2)",
            carrier_id,
            technique_id,
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.sealed_techniques SET consumed_at=NULL WHERE sealed_technique_id=$1", filling_id
        )
        await self.expect_rejected("DELETE FROM inventory.sealed_techniques WHERE sealed_technique_id=$1", filling_id)

    async def test_stackable_quantity_rejects_postgresql_nan(self):
        item_id, template_id = await self.item()
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_stackable=true WHERE item_template_id=$1", template_id
        )
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET quantity='NaN' WHERE inventory_item_id=$1", item_id
        )

    async def test_owner_can_enter_own_deployed_puppet(self):
        puppet_id, _ = await self.puppet()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='carried',is_deployed=true WHERE inventory_item_id=$1",
            puppet_id,
        )
        template_id = await self.connection.fetchval(
            "SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1", puppet_id
        )
        await self.profile(template_id, characters=True)
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id) VALUES ($1,$2)",
            self.owner_id,
            puppet_id,
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET is_deployed=false WHERE inventory_item_id=$1", puppet_id
        )

    async def test_sealed_item_receipt_survives_release_and_cannot_be_reopened(self):
        carrier_id, template_id = await self.item(container=True)
        await self.profile(template_id, sealing=True)
        item_id, _ = await self.item()
        receipt_id = await self.connection.fetchval(
            "INSERT INTO inventory.sealed_items (item_id,container_item_id) VALUES ($1,$2) RETURNING sealed_item_id",
            item_id,
            carrier_id,
        )
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL,placement_kind='sealed' "
            "WHERE inventory_item_id=$2",
            carrier_id,
            item_id,
        )
        await self.validate()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=NULL,location='storage',placement_kind='stored' "
            "WHERE inventory_item_id=$1",
            item_id,
        )
        await self.connection.execute(
            "UPDATE inventory.sealed_items SET released_at=clock_timestamp() WHERE sealed_item_id=$1", receipt_id
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.sealed_items SET released_at=NULL WHERE sealed_item_id=$1", receipt_id
        )

    async def test_puppet_cannot_install_two_bodies(self):
        puppet_id, part_id = await self.puppet()
        first, _ = await self.component("body")
        second, _ = await self.component("body")
        await self.install(puppet_id, part_id, first)
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.install(puppet_id, part_id, second)
                await self.validate()

    async def test_known_mobility_and_upgrade_cannot_exceed_one_hundred_agility(self):
        puppet_id, part_id = await self.puppet()
        mobility, mobility_template = await self.component("mobility")
        upgrade, upgrade_template = await self.component("mobility_upgrade")
        await self.connection.execute(
            "UPDATE inventory.puppet_component_profiles SET agility=80 WHERE item_template_id=$1", mobility_template
        )
        await self.connection.execute(
            "UPDATE inventory.puppet_component_profiles SET agility_bonus=40 WHERE item_template_id=$1",
            upgrade_template,
        )
        await self.install(puppet_id, part_id, mobility)
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.install(puppet_id, part_id, upgrade)
                await self.validate()

    async def test_core_selects_known_donor_techniques_once_and_keeps_provenance(self):
        donor = await self.character("dead")
        core_item, _ = await self.component("chakra_core")
        element = await self.connection.fetchval(
            "INSERT INTO shinobi.elements (code,name,kind) VALUES ($1,'Donor element','basic_element') RETURNING element_id",
            secrets.token_hex(10),
        )
        await self.connection.execute(
            "INSERT INTO shinobi.character_elements (character_id,element_id) VALUES ($1,$2)", donor, element
        )
        techniques = []
        for _ in range(3):
            technique = await self.connection.fetchval(
                "INSERT INTO shinobi.combat_techniques (name) VALUES ('Donor technique') RETURNING combat_technique_id"
            )
            techniques.append(technique)
            await self.connection.execute(
                "INSERT INTO shinobi.character_combat_techniques (character_id,combat_technique_id) VALUES ($1,$2)",
                donor,
                technique,
            )
        await self.connection.execute(
            "INSERT INTO inventory.puppet_chakra_cores (inventory_item_id,source_character_id) VALUES ($1,$2)",
            core_item,
            donor,
        )
        await self.connection.execute(
            "UPDATE inventory.puppet_chakra_cores SET element_id=$2,technique_1_id=$3,technique_2_id=$4,technique_3_id=$5 "
            "WHERE inventory_item_id=$1",
            core_item,
            element,
            *techniques,
        )
        await self.validate()
        await self.connection.execute("DELETE FROM shinobi.character_combat_techniques WHERE character_id=$1", donor)
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.puppet_chakra_cores SET technique_1_id=$2,technique_2_id=$3 WHERE inventory_item_id=$1",
            core_item,
            techniques[1],
            techniques[0],
        )
        await self.expect_rejected("DELETE FROM inventory.puppet_chakra_cores WHERE inventory_item_id=$1", core_item)

    async def test_concrete_puppet_cannot_become_a_stack(self):
        puppet_id, _ = await self.puppet()
        template_id = await self.connection.fetchval(
            "SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1", puppet_id
        )
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_stackable=true WHERE item_template_id=$1", template_id
        )
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET quantity=2 WHERE inventory_item_id=$1", puppet_id
        )

    async def test_concurrent_reciprocal_moves_serialize_and_cannot_commit_a_cycle(self):
        first_item, first_template = await self.item(container=True)
        second_item, second_template = await self.item(container=True)
        user_id = await self.connection.fetchval(
            "SELECT user_id FROM shinobi.characters WHERE character_id=$1", self.owner_id
        )
        await self.transaction.commit()
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        first = await asyncpg.connect(DSN)
        second = await asyncpg.connect(DSN)
        pending = None

        async def reciprocal_move():
            async with second.transaction():
                await second.execute(
                    "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
                    first_item,
                    second_item,
                )

        try:
            async with first.transaction():
                await first.execute(
                    "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
                    second_item,
                    first_item,
                )
                pending = asyncio.create_task(reciprocal_move())
                await asyncio.sleep(0.05)
                self.assertFalse(pending.done(), "A structural writer must wait for the shared integrity lock.")
            with self.assertRaises(asyncpg.PostgresError):
                await pending
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await first.close()
            await second.close()
            await self.connection.execute(
                "UPDATE inventory.inventory_items SET parent_item_id=NULL,location='storage' WHERE inventory_item_id=ANY($1)",
                [first_item, second_item],
            )
            await self.connection.execute(
                "DELETE FROM inventory.inventory_items WHERE inventory_item_id=ANY($1)", [first_item, second_item]
            )
            await self.connection.execute(
                "DELETE FROM inventory.item_templates WHERE item_template_id=ANY($1)", [first_template, second_template]
            )
            await self.connection.execute("DELETE FROM shinobi.characters WHERE character_id=$1", self.owner_id)
            await self.connection.execute("DELETE FROM auth.telegram_users WHERE user_id=$1", user_id)
            await self.transaction.commit()
            self.transaction = self.connection.transaction()
            await self.transaction.start()


if __name__ == "__main__":
    unittest.main()
