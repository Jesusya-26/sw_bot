# pylint: disable=too-many-arguments,too-many-public-methods
"""Exercise personal sealing and equipment mounts on disposable PostgreSQL."""

import os
import secrets
import unittest

import asyncpg

from sw_bot.database.migrations import inventory_technique_basis_sql
from tests.db.test_canonical_inventory_migration import load_revision
from tests.db.test_sealing_operation_migration import render_revision

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class InstanceInventoryPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.owner = await self.character()
        self.feature = await self.connection.fetchval(
            "INSERT INTO shinobi.character_features (character_id,feature_type,name,description) "
            "VALUES ($1,'unique_talent','Personal seals','Confirmed rule') RETURNING feature_id",
            self.owner,
        )
        self.operation = await self.technique("A", "support")

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def character(self):
        user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        return await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'instance fixture','active') "
            "RETURNING character_id",
            user,
        )

    async def technique(self, rank, kind="attack"):
        return await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques (name,rank,technique_type) VALUES ('instance fixture',$1,$2) "
            "RETURNING combat_technique_id",
            rank,
            kind,
        )

    async def item(self, weight=1, *, container=False, capacity=None, template=None, size="small"):
        if template is None:
            template = await self.connection.fetchval(
                "INSERT INTO inventory.item_templates "
                "(code,name,weight,is_container,capacity,is_stackable,sealing_size_class) "
                "VALUES ($1,'instance fixture',$2,$3,$4,true,$5) RETURNING item_template_id",
                secrets.token_hex(12),
                weight,
                container,
                capacity,
                size,
            )
        item = await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) "
            "VALUES ($1,$2,'storage') RETURNING inventory_item_id",
            self.owner,
            template,
        )
        return item, template

    async def profile(self, item, *, capacity=10, equipment=True, rank="C", size="small", operation=None):
        await self.connection.execute(
            "INSERT INTO inventory.instance_sealing_profiles "
            "(inventory_item_id,source_feature_id,allowed_character_id,sealing_technique_id,capacity,"
            "carrier_size_class,equivalent_paper_grade,allows_items,allows_techniques,max_technique_rank) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,true,$9)",
            item,
            self.feature,
            self.owner,
            (operation or self.operation) if equipment else None,
            capacity,
            size,
            {"small": "sheet", "medium": "medium", "large": "large", "huge": "large"}[size],
            equipment,
            rank,
        )

    async def artisan_filling(self, carrier, *, operation=None, ninjutsu=3):
        payload = await self.technique("B")
        return await self.connection.fetchval(
            "INSERT INTO inventory.sealed_techniques "
            "(container_item_id,technique_id,sealing_technique_id,is_artisan_prepared,sealed_by_label,sealed_by_ninjutsu) "
            "VALUES ($1,$2,$3,true,'Моеру (Нин=3)',$4) RETURNING sealed_technique_id",
            carrier,
            payload,
            operation,
            ninjutsu,
        )

    async def test_artisan_seal_on_weapon_has_historical_unregistered_creator(self):
        carrier, template = await self.item(weight=10)
        await self.artisan_filling(carrier, operation=self.operation)
        await self.validate()
        self.assertFalse(
            await self.connection.fetchval(
                "SELECT is_container FROM inventory.item_templates WHERE item_template_id=$1", template
            )
        )
        self.assertEqual(
            0,
            await self.connection.fetchval(
                "SELECT count(*) FROM inventory.instance_sealing_profiles WHERE inventory_item_id=$1", carrier
            ),
        )

    async def test_artisan_seal_does_not_grant_cargo_storage(self):
        carrier, _ = await self.item(weight=10)
        await self.artisan_filling(carrier, operation=self.operation)
        cargo, _ = await self.item()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.place(cargo, carrier)
                await self.validate()

    async def test_artisan_seal_requires_operation_and_historical_skill(self):
        for operation, ninjutsu in ((None, 3), (await self.technique("C"), 3), (self.operation, None)):
            with self.subTest(operation=operation, ninjutsu=ninjutsu):
                with self.assertRaises(asyncpg.PostgresError):
                    async with self.connection.transaction():
                        carrier, _ = await self.item(weight=10)
                        await self.artisan_filling(carrier, operation=operation, ninjutsu=ninjutsu)
                        await self.validate()

    async def place(self, item, parent, *, kind="sealed", actor=None):
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL,placement_kind=$2 "
            "WHERE inventory_item_id=$3",
            parent,
            kind,
            item,
        )
        if kind == "sealed":
            await self.connection.execute(
                "INSERT INTO inventory.sealed_items "
                "(item_id,container_item_id,actor_character_id,sealing_technique_id) "
                "VALUES ($1,$2,$3,$4)",
                item,
                parent,
                self.owner if actor is None else actor,
                self.operation,
            )

    async def validate(self):
        await self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await self.connection.execute("SET CONSTRAINTS ALL DEFERRED")

    async def test_personal_carrier_does_not_change_other_instances_or_catalog(self):
        carrier, template = await self.item()
        other, _ = await self.item(template=template)
        await self.profile(carrier)
        cargo, _ = await self.item(weight=6)
        await self.place(cargo, carrier)
        await self.validate()
        self.assertFalse(
            await self.connection.fetchval(
                "SELECT is_container FROM inventory.item_templates WHERE item_template_id=$1", template
            )
        )
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.place(cargo, other, kind="stored")
                await self.validate()

    async def test_equipment_operation_a_does_not_violate_small_payload_c(self):
        carrier, _ = await self.item()
        await self.profile(carrier)
        cargo, _ = await self.item(weight=6)
        await self.place(cargo, carrier)
        await self.validate()
        self.assertEqual(1, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", carrier))

    async def test_payload_rank_and_actor_are_checked_independently(self):
        carrier, _ = await self.item()
        await self.profile(carrier, equipment=False)
        for rank, actor in (("B", self.owner), ("C", await self.character())):
            with self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    payload = await self.technique(rank)
                    await self.connection.execute(
                        "INSERT INTO inventory.sealed_techniques "
                        "(container_item_id,technique_id,sealed_by_character_id,sealing_technique_id) "
                        "VALUES ($1,$2,$3,$4)",
                        carrier,
                        payload,
                        actor,
                        self.operation,
                    )
                    await self.validate()
        payload = await self.technique("C")
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques "
            "(container_item_id,technique_id,sealed_by_character_id,sealing_technique_id) VALUES ($1,$2,$3,$4)",
            carrier,
            payload,
            self.owner,
            self.operation,
        )
        await self.validate()

    async def test_personal_payload_requires_a_sealing_operation_of_sufficient_rank(self):
        carrier, _ = await self.item()
        await self.profile(carrier, equipment=False)
        payload = await self.technique("C")
        for feature in (None, self.feature):
            for operation_rank, accepted in ((None, False), ("E", False), ("C", True)):
                with self.subTest(source_feature_id=feature, operation_rank=operation_rank):
                    savepoint = self.connection.transaction()
                    await savepoint.start()
                    try:
                        operation = None if operation_rank is None else await self.technique(operation_rank, "support")
                        await self.connection.execute(
                            "INSERT INTO inventory.sealed_techniques "
                            "(container_item_id,technique_id,sealed_by_character_id,"
                            "sealing_technique_id,source_feature_id) "
                            "VALUES ($1,$2,$3,$4,$5)",
                            carrier,
                            payload,
                            self.owner,
                            operation,
                            feature,
                        )
                        if accepted:
                            await self.validate()
                        else:
                            with self.assertRaisesRegex(asyncpg.PostgresError, "sealing operation"):
                                await self.validate()
                    finally:
                        await savepoint.rollback()

    async def test_ready_made_catalog_carrier_keeps_its_operation_free_filling(self):
        carrier, template = await self.item(container=True, capacity=10)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles "
            "(item_template_id,storage_kind,paper_grade,allows_techniques,max_technique_rank,is_prepared) "
            "VALUES ($1,'sealing','sheet',true,'C',true)",
            template,
        )
        payload = await self.technique("C")
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques (container_item_id,technique_id) VALUES ($1,$2)", carrier, payload
        )
        await self.validate()

    async def test_upgrade_rejects_an_existing_talent_payload_without_an_operation(self):
        # Reproduce a filling accepted by a40, then execute the corrective upgrade itself.
        await self.connection.execute(inventory_technique_basis_sql.INSTANCE_SQL)
        carrier, _ = await self.item()
        await self.profile(carrier, equipment=False)
        payload = await self.technique("C")
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques "
            "(container_item_id,technique_id,sealed_by_character_id,source_feature_id) VALUES ($1,$2,$3,$4)",
            carrier,
            payload,
            self.owner,
            self.feature,
        )
        await self.validate()
        with self.assertRaisesRegex(asyncpg.PostgresError, "sealing operation"):
            await self.connection.execute(render_revision("upgrade"))

    async def test_foreign_feature_wrong_actor_and_stack_capability_are_rejected(self):
        for scenario in ("feature", "actor", "quantity"):
            with self.subTest(scenario=scenario), self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    carrier, _ = await self.item()
                    if scenario == "feature":
                        await self.connection.execute(
                            "UPDATE shinobi.character_features SET character_id=$1 WHERE feature_id=$2",
                            await self.character(),
                            self.feature,
                        )
                    await self.profile(carrier)
                    if scenario == "quantity":
                        await self.connection.execute(
                            "UPDATE inventory.inventory_items SET quantity=2 WHERE inventory_item_id=$1", carrier
                        )
                    if scenario == "actor":
                        cargo, _ = await self.item()
                        await self.place(cargo, carrier, actor=await self.character())
                    await self.validate()

    async def test_physical_and_sealed_loads_have_independent_limits(self):
        carrier, template = await self.item(weight=2, container=True, capacity=5)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        await self.profile(carrier, capacity=10)
        ordinary, _ = await self.item(weight=5)
        sealed, _ = await self.item(weight=10)
        await self.place(ordinary, carrier, kind="stored")
        await self.place(sealed, carrier)
        await self.validate()
        self.assertEqual(7, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", carrier))
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE inventory.inventory_items SET quantity=2 WHERE inventory_item_id=$1", ordinary
                )
                await self.validate()

    async def test_unknown_capacity_and_second_sealing_depth_are_rejected(self):
        for scenario in ("unknown", "depth"):
            with self.subTest(scenario=scenario), self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    outer, _ = await self.item()
                    inner, _ = await self.item()
                    await self.profile(outer, capacity=None if scenario == "unknown" else 100)
                    await self.profile(inner)
                    await self.place(inner, outer)
                    if scenario == "depth":
                        cargo, _ = await self.item()
                        await self.place(cargo, inner)
                    await self.validate()

    async def mount(self, component, host):
        await self.place(component, host, kind="mounted")
        return await self.connection.fetchval(
            "INSERT INTO inventory.item_mount_installations (host_item_id,component_item_id) VALUES ($1,$2) "
            "RETURNING item_mount_installation_id",
            host,
            component,
        )

    async def component(self, *, cost=1, scope="any"):
        item, template = await self.item(weight=10)
        await self.connection.execute(
            "INSERT INTO inventory.puppet_component_profiles (item_template_id,component_kind,slot_cost,mount_scope) "
            "VALUES ($1,'mechanism',$2,$3)",
            template,
            cost,
            scope,
        )
        return item

    async def test_prosthesis_uses_slots_without_complete_puppet_weight(self):
        host, _ = await self.item(weight=10)
        await self.connection.execute(
            "INSERT INTO inventory.item_mount_hosts (inventory_item_id,slot_capacity) VALUES ($1,2)", host
        )
        first = await self.mount(await self.component(), host)
        await self.mount(await self.component(scope="limb"), host)
        await self.validate()
        self.assertEqual(30, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", host))
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.mount(await self.component(), host)
                await self.validate()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=NULL,location='storage',placement_kind='stored' "
            "WHERE inventory_item_id=(SELECT component_item_id FROM "
            "inventory.item_mount_installations WHERE item_mount_installation_id=$1)",
            first,
        )
        await self.connection.execute(
            "UPDATE inventory.item_mount_installations SET removed_at=clock_timestamp() WHERE "
            "item_mount_installation_id=$1",
            first,
        )
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "DELETE FROM inventory.item_mount_installations WHERE item_mount_installation_id=$1", first
                )

    async def test_wrong_mount_scope_and_missing_dependency_are_rejected(self):
        for scenario in ("scope", "dependency"):
            with self.subTest(scenario=scenario), self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    host, _ = await self.item(weight=10)
                    await self.connection.execute(
                        "INSERT INTO inventory.item_mount_hosts (inventory_item_id,slot_capacity) VALUES ($1,2)", host
                    )
                    component = await self.component(scope="body" if scenario == "scope" else "any")
                    if scenario == "dependency":
                        dependency = await self.component()
                        await self.connection.execute(
                            "UPDATE inventory.puppet_component_profiles SET requires_component_template_id="
                            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1) "
                            "WHERE item_template_id=(SELECT item_template_id FROM "
                            "inventory.inventory_items WHERE inventory_item_id=$2)",
                            dependency,
                            component,
                        )
                    await self.mount(component, host)
                    await self.validate()

    async def test_sealed_payload_can_coexist_with_physical_cargo_but_not_sealed_cargo(self):
        carrier, template = await self.item(container=True, capacity=5)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        await self.profile(carrier)
        cargo, _ = await self.item(weight=5)
        await self.place(cargo, carrier, kind="stored")
        payload = await self.technique("C")
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques "
            "(container_item_id,technique_id,sealed_by_character_id,sealing_technique_id) VALUES ($1,$2,$3,$4)",
            carrier,
            payload,
            self.owner,
            self.operation,
        )
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                sealed, _ = await self.item()
                await self.place(sealed, carrier)
                await self.validate()

    async def test_depth_is_not_reset_by_a_physical_container(self):
        outer, _ = await self.item()
        inner, _ = await self.item()
        bag, template = await self.item(container=True, capacity=100)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        await self.profile(outer, capacity=100)
        await self.profile(inner)
        await self.place(inner, bag, kind="stored")
        await self.place(bag, outer)
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                cargo, _ = await self.item()
                await self.place(cargo, inner)
                await self.validate()

    async def test_unknown_legacy_capacity_is_not_silently_unbounded(self):
        bag, _ = await self.item(container=True)
        cargo, _ = await self.item()
        with self.assertRaises(asyncpg.CheckViolationError):
            async with self.connection.transaction():
                await self.place(cargo, bag, kind="stored")
                await self.validate()

    async def test_structural_host_legacy_profiles_do_not_invent_bag_capacity(self):
        puppet, _ = await self.item(container=True)
        remains, _ = await self.item(container=True)
        bag, _ = await self.item(container=True)
        donor = await self.character()
        await self.connection.execute("UPDATE shinobi.characters SET status='dead' WHERE character_id=$1", donor)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        await self.connection.execute(
            "INSERT INTO inventory.character_remains (inventory_item_id,source_character_id) VALUES ($1,$2)",
            remains,
            donor,
        )
        for item, expected_mode in ((puppet, "unbounded"), (remains, "unbounded"), (bag, "bounded")):
            self.assertEqual(
                expected_mode,
                await self.connection.fetchval(
                    "SELECT capacity_mode FROM inventory.effective_container_profile($1,'physical')", item
                ),
            )

    async def test_size_rank_limit_and_nonfinite_personal_capacity_are_rejected(self):
        for capacity, rank in ((float("nan"), "C"), (float("inf"), "C"), (10, "B")):
            with self.subTest(capacity=capacity, rank=rank), self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    carrier, _ = await self.item()
                    await self.profile(carrier, capacity=capacity, rank=rank)
                    await self.validate()

    async def test_personal_grants_are_immutable_and_feature_ownership_is_rechecked(self):
        carrier, _ = await self.item()
        await self.profile(carrier)
        await self.validate()
        for sql, args in (
            ("UPDATE inventory.instance_sealing_profiles SET capacity=20 WHERE inventory_item_id=$1", (carrier,)),
            ("DELETE FROM inventory.instance_sealing_profiles WHERE inventory_item_id=$1", (carrier,)),
            (
                "UPDATE shinobi.character_features SET character_id=$1 WHERE feature_id=$2",
                (await self.character(), self.feature),
            ),
        ):
            with self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    await self.connection.execute(sql, *args)
                    await self.validate()

    async def test_catalog_sealing_profile_cannot_be_overridden(self):
        carrier, template = await self.item(container=True, capacity=10)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind,paper_grade) "
            "VALUES ($1,'sealing','sheet')",
            template,
        )
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.profile(carrier)
                await self.validate()

    async def test_sealed_technique_counts_towards_nested_sealing_depth(self):
        outer, _ = await self.item()
        inner, _ = await self.item()
        await self.profile(outer)
        await self.profile(inner, equipment=False)
        await self.place(inner, outer)
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                payload = await self.technique("C")
                await self.connection.execute(
                    "INSERT INTO inventory.sealed_techniques "
                    "(container_item_id,technique_id,sealed_by_character_id,sealing_technique_id) VALUES ($1,$2,$3,$4)",
                    inner,
                    payload,
                    self.owner,
                    self.operation,
                )
                await self.validate()

    async def test_low_rank_operation_uses_explicit_target_size_and_equivalent_paper_grade(self):
        original = self.operation
        for rank, carrier_size, target_size, accepted in (
            ("D", "small", "small", False),
            ("D", "medium", "small", True),
            ("D", "medium", "regular", False),
            ("C", "small", "small", True),
            ("C", "small", "regular", False),
            ("C", "medium", "regular", True),
        ):
            with self.subTest(rank=rank, carrier=carrier_size, target=target_size):
                savepoint = self.connection.transaction()
                await savepoint.start()
                try:
                    self.operation = await self.technique(rank, "support")
                    carrier, _ = await self.item()
                    await self.profile(carrier, size=carrier_size)
                    cargo, _ = await self.item(size=target_size)
                    await self.place(cargo, carrier)
                    if accepted:
                        await self.validate()
                    else:
                        with self.assertRaises(asyncpg.PostgresError):
                            await self.validate()
                finally:
                    await savepoint.rollback()
        self.operation = original

    async def test_downgrade_rejects_existing_personal_grants(self):
        carrier, _ = await self.item()
        await self.profile(carrier)
        await self.validate()
        with self.assertRaisesRegex(asyncpg.PostgresError, "would discard data"):
            async with self.connection.transaction():
                await self.connection.execute(load_revision().DOWNGRADE_GUARD_SQL)

    async def test_artifact_and_living_permissions_follow_operation_rank_and_carrier_grade(self):
        for rank, size, artifacts, living, accepted in (
            ("B", "small", True, False, False),
            ("B", "medium", True, False, True),
            ("A", "small", True, False, True),
            ("A", "small", False, True, False),
            ("A", "large", False, True, True),
            ("S", "small", False, True, True),
        ):
            with self.subTest(rank=rank, size=size, artifacts=artifacts, living=living):
                savepoint = self.connection.transaction()
                await savepoint.start()
                try:
                    carrier, _ = await self.item()
                    operation = await self.technique(rank, "support")
                    await self.connection.execute(
                        "INSERT INTO inventory.instance_sealing_profiles "
                        "(inventory_item_id,source_feature_id,allowed_character_id,sealing_technique_id,capacity,"
                        "carrier_size_class,equivalent_paper_grade,allows_artifacts,allows_characters) "
                        "VALUES ($1,$2,$3,$4,100,$5,$6,$7,$8)",
                        carrier,
                        self.feature,
                        self.owner,
                        operation,
                        size,
                        {"small": "sheet", "medium": "medium", "large": "large"}[size],
                        artifacts,
                        living,
                    )
                    if accepted:
                        await self.validate()
                    else:
                        with self.assertRaises(asyncpg.PostgresError):
                            await self.validate()
                finally:
                    await savepoint.rollback()

    async def test_sealed_living_character_requires_the_confirmed_a_rank_preparation(self):
        carrier, _ = await self.item()
        await self.connection.execute(
            "INSERT INTO inventory.instance_sealing_profiles "
            "(inventory_item_id,source_feature_id,allowed_character_id,sealing_technique_id,capacity,"
            "carrier_size_class,equivalent_paper_grade,allows_characters) "
            "VALUES ($1,$2,$3,$4,100,'large','large',true)",
            carrier,
            self.feature,
            self.owner,
            self.operation,
        )
        captive = await self.character()
        for prepared in (False, True):
            savepoint = self.connection.transaction()
            await savepoint.start()
            try:
                await self.connection.execute(
                    "INSERT INTO inventory.contained_characters "
                    "(character_id,container_item_id,placement_kind,actor_character_id,sealing_technique_id,"
                    "was_bound,was_unconscious) VALUES ($1,$2,'sealed',$3,$4,$5,$5)",
                    captive,
                    carrier,
                    self.owner,
                    self.operation,
                    prepared,
                )
                if prepared:
                    await self.validate()
                else:
                    with self.assertRaises(asyncpg.PostgresError):
                        await self.validate()
            finally:
                await savepoint.rollback()

    async def test_every_instance_uses_shared_catalog_weight_without_overrides(self):
        ordinary, template = await self.item(weight=1)
        modified, _ = await self.item(template=template)
        with self.assertRaises(asyncpg.UndefinedColumnError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE inventory.inventory_items SET unit_weight=2 WHERE inventory_item_id=$1", modified
                )
        await self.validate()
        self.assertEqual(1, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", ordinary))
        self.assertEqual(1, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", modified))
        self.assertEqual(
            1,
            await self.connection.fetchval(
                "SELECT weight FROM inventory.item_templates WHERE item_template_id=$1", template
            ),
        )
        with self.assertRaisesRegex(asyncpg.PostgresError, "would discard data"):
            async with self.connection.transaction():
                await self.connection.execute(load_revision().DOWNGRADE_GUARD_SQL)
        await self.connection.execute(
            "UPDATE inventory.item_templates SET weight=2 WHERE item_template_id=$1", template
        )
        await self.validate()
        for item in (ordinary, modified):
            self.assertEqual(2, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", item))

    async def test_physical_bags_keep_accepting_artifacts_without_sealing_permissions(self):
        bag, template = await self.item(container=True, capacity=10)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        artifact, template = await self.item()
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_artifact=true WHERE item_template_id=$1", template
        )
        await self.place(artifact, bag, kind="stored")
        await self.validate()
