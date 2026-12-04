"""Canonical inventory and audited corrections on a disposable PostgreSQL."""

import json
import os
import secrets
import unittest

import asyncpg

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class CanonicalInventoryPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        self.owner = await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name) VALUES ($1,'canonical test') RETURNING character_id",
            self.user,
        )

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def item(self, *, container=False, weight=1, stackable=False):
        template = await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name,is_container,is_stackable,weight,capacity) "
            "VALUES ($1,'canonical',$2,$3,$4,CASE WHEN $2 THEN 10 ELSE NULL END) RETURNING item_template_id",
            secrets.token_hex(12),
            container,
            stackable,
            weight,
        )
        item = await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) "
            "VALUES ($1,$2,'carried') RETURNING inventory_item_id",
            self.owner,
            template,
        )
        return item, template

    async def validate(self):
        await self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await self.connection.execute("SET CONSTRAINTS ALL DEFERRED")

    async def test_retirement_preserves_receipt_and_excludes_it_from_capacity(self):
        parent, template = await self.item(container=True, weight=0)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles(item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        child, _ = await self.item(weight=5)
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
            parent,
            child,
        )
        await self.validate()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET retired_at=clock_timestamp() WHERE inventory_item_id=$1", child
        )
        await self.validate()
        self.assertEqual(0, await self.connection.fetchval("SELECT inventory.inventory_item_load($1,false)", parent))
        self.assertEqual(
            1,
            await self.connection.fetchval(
                "SELECT quantity FROM inventory.inventory_items WHERE inventory_item_id=$1", child
            ),
        )
        self.assertEqual(
            0,
            await self.connection.fetchval(
                "SELECT count(*) FROM inventory.active_inventory_items WHERE inventory_item_id=$1", child
            ),
        )

    async def test_occupied_parent_retirement_and_attachment_to_retired_parent_are_rejected(self):
        parent, _ = await self.item(container=True)
        child, _ = await self.item()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET parent_item_id=$1,location=NULL WHERE inventory_item_id=$2",
            parent,
            child,
        )
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE inventory.inventory_items SET retired_at=clock_timestamp() WHERE inventory_item_id=$1",
                    parent,
                )
                await self.validate()
        empty, _ = await self.item(container=True)
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET retired_at=clock_timestamp() WHERE inventory_item_id=$1", empty
        )
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE inventory.inventory_items SET parent_item_id=$1 WHERE inventory_item_id=$2", empty, child
                )
                await self.validate()
        for statement in (
            "UPDATE inventory.inventory_items SET retired_at=NULL WHERE inventory_item_id=$1",
            "DELETE FROM inventory.inventory_items WHERE inventory_item_id=$1",
        ):
            with self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    await self.connection.execute(statement, empty)

    async def filling(self):
        carrier, template = await self.item(container=True)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles(item_template_id,storage_kind,paper_grade,allows_techniques,max_technique_rank) "
            "VALUES ($1,'sealing','large',true,'S')",
            template,
        )
        payload = await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques(name,rank) VALUES ('payload','B') RETURNING combat_technique_id"
        )
        operation = await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques(name,rank) VALUES ('operation','A') RETURNING combat_technique_id"
        )
        filling = await self.connection.fetchval(
            "INSERT INTO inventory.sealed_techniques(container_item_id,technique_id,sealing_technique_id) "
            "VALUES ($1,$2,$2) RETURNING sealed_technique_id",
            carrier,
            payload,
        )
        return carrier, payload, operation, filling

    async def test_operation_correction_requires_pending_immutable_matching_audit(self):
        carrier, payload, operation, filling = await self.filling()
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE inventory.sealed_techniques SET sealing_technique_id=$1 WHERE sealed_technique_id=$2",
                    operation,
                    filling,
                )
        request = await self.connection.fetchval(
            "INSERT INTO workflow.requests(request_type,submitter_user_id,subject_character_id,submitter_comment) "
            "VALUES ('manual_adjustment',$1,$2,'audited correction') RETURNING request_id",
            self.user,
            self.owner,
        )
        before = {
            "inventory_item_id": carrier,
            "character_id": self.owner,
            "sealed_technique": {
                "sealed_technique_id": filling,
                "technique_id": payload,
                "sealing_technique_id": payload,
            },
        }
        after = {**before, "sealed_technique": {**before["sealed_technique"], "sealing_technique_id": operation}}
        effect = await self.connection.fetchval(
            "INSERT INTO workflow.request_inventory_effects(request_id,character_id,action,inventory_item_id,changes,expected_state,before_state,after_state) "
            "VALUES ($1,$2,'update',$3,$4,$5,$6,$7) RETURNING effect_id",
            request,
            self.owner,
            carrier,
            json.dumps({"sealing_technique_id": operation}),
            "a" * 64,
            json.dumps(before),
            json.dumps(after),
        )
        await self.connection.execute(
            "UPDATE inventory.sealed_techniques SET sealing_technique_id=$1 WHERE sealed_technique_id=$2",
            operation,
            filling,
        )
        await self.validate()
        row = await self.connection.fetchrow(
            "SELECT * FROM inventory.sealed_techniques WHERE sealed_technique_id=$1", filling
        )
        self.assertEqual(row["technique_id"], payload)
        self.assertEqual(row["sealing_technique_id"], operation)
        self.assertIsNone(row["consumed_at"])
        for query, args in (
            ("UPDATE workflow.request_inventory_effects SET expected_state=$1 WHERE effect_id=$2", ("b" * 64, effect)),
            ("DELETE FROM workflow.request_inventory_effects WHERE effect_id=$1", (effect,)),
            (
                "UPDATE inventory.sealed_techniques SET sealing_technique_id=$1 WHERE sealed_technique_id=$2",
                (payload, filling),
            ),
            (
                "UPDATE inventory.sealed_techniques SET sealing_technique_id=$1 WHERE sealed_technique_id=$2",
                (operation, filling),
            ),
        ):
            with self.assertRaises(asyncpg.PostgresError):
                async with self.connection.transaction():
                    await self.connection.execute(query, *args)
        await self.connection.execute(
            "UPDATE workflow.requests SET status='approved',reviewer_user_id=$1,decided_at=clock_timestamp() WHERE request_id=$2",
            self.user,
            request,
        )
        await self.validate()
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "INSERT INTO workflow.request_inventory_effects(request_id,character_id,action,item_template_id,quantity) "
                    "VALUES ($1,$2,'add',(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$3),1)",
                    request,
                    self.owner,
                    carrier,
                )


if __name__ == "__main__":
    unittest.main()
