"""Catalog inventory proposals use the ordinary atomic review transaction."""

import unittest
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow as workflow_fixture


class InventoryChangeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        self.changes = DossierChangeService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=4, telegram_id=104))
            connection.execute(
                sa.insert(db.Character).values(character_id=12, user_id=4, name="Другой", status="active")
            )
            connection.execute(
                sa.insert(db.ItemTemplate),
                [
                    dict(item_template_id=1, code="kunai", name="Кунай", weight=1, is_stackable=True),
                    dict(item_template_id=2, code="blade", name="Клинок", weight=2, is_stackable=False),
                ],
            )

    async def test_inventory_template_query_count_is_independent_of_catalog_variety(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 1)
                .values(is_container=True, capacity=10)
            )
            connection.execute(sa.insert(db.ContainerProfile).values(item_template_id=1, storage_kind="physical"))
            connection.execute(
                sa.insert(db.InventoryItem).values(character_id=11, item_template_id=1, location="storage")
            )

        statements = []

        def record(_connection, _cursor, statement, *_unused):
            statements.append(statement)

        sa.event.listen(self.manager.engine, "before_cursor_execute", record)
        self.addCleanup(sa.event.remove, self.manager.engine, "before_cursor_execute", record)
        state = await self.inventory()
        first_read = len(statements)
        self.assertEqual(state["items"][0]["container_profile"]["storage_kind"], "physical")

        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.InventoryItem).values(character_id=11, item_template_id=2, location="storage")
            )
        statements.clear()
        state = await self.inventory()
        self.assertEqual([row["item_template_id"] for row in state["items"]], [1, 2])
        self.assertIsNone(state["items"][1]["container_profile"])
        self.assertEqual(len(statements), first_read)

    async def inventory(self, telegram_id=101, include_retired=False):
        from sw_bot.modules.inventory.service import InventoryChangeService

        return await InventoryChangeService(self.operations).get_inventory(
            telegram_id=telegram_id, character_id=11, include_retired=include_retired
        )

    async def propose(self, effects):
        return await self.changes.submit_change(
            telegram_id=101, character_id=11, effects=effects, reason="Изменение снаряжения"
        )

    async def approve(self, effects):
        request = await self.propose(effects)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        return request

    async def add_item(self, quantity="4", template=1):
        await self.approve(
            [dict(kind="inventory", character_id=11, action="add", item_template_id=template, quantity=quantity)]
        )
        return (await self.inventory())["items"][0]

    async def test_decided_equipment_review_uses_accepted_snapshot_after_further_edits(self):
        item = await self.add_item()
        token = (await self.inventory())["state_token"]
        effect = {
            "kind": "inventory",
            "character_id": 11,
            "inventory_item_id": item["inventory_item_id"],
            "action": "update",
            "expected_state": token,
            "changes": {"location": "storage"},
        }
        request = await self.approve([effect])
        token = (await self.inventory())["state_token"]
        await self.approve([{**effect, "expected_state": token, "changes": {"location": "carried"}}])
        review = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        (change,) = review.effect_changes
        self.assertEqual((change["before"]["location"], change["after"]["location"]), ("carried", "storage"))

    def equipment_items(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 1)
                .values(name="Шлем", is_wearable=True, equipment_group="helmet")
            )
            connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 2)
                .values(name="Шлем из ЧП материала", base_template_id=1)
            )
            connection.execute(
                sa.insert(db.InventoryItem),
                [
                    dict(inventory_item_id=1, character_id=11, item_template_id=1, location="equipped"),
                    dict(inventory_item_id=2, character_id=11, item_template_id=2, location="storage"),
                ],
            )

    async def test_second_helmet_is_rejected_before_creating_a_request(self):
        self.equipment_items()
        token = (await self.inventory())["state_token"]
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="update",
                        inventory_item_id=2,
                        changes={"location": "equipped"},
                        expected_state=token,
                    )
                ]
            )
        self.assertIn("Шлем", caught.exception.public_message)
        self.assertEqual("storage", (await self.inventory())["items"][1]["location"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sa.func.count()).select_from(db.Request)).scalar())

    async def test_atomic_equipment_replacement_checks_the_final_loadout(self):
        self.equipment_items()
        token = (await self.inventory())["state_token"]
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=2,
                    changes={"location": "equipped"},
                    expected_state=token,
                ),
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=1,
                    changes={"location": "storage"},
                    expected_state=token,
                ),
            ]
        )
        items = (await self.inventory())["items"]
        self.assertEqual(["storage", "equipped"], [row["location"] for row in items])

    async def test_nonwearable_item_cannot_be_moved_to_equipped(self):
        item = await self.add_item(quantity="1")
        token = (await self.inventory())["state_token"]
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="update",
                        inventory_item_id=item["inventory_item_id"],
                        changes={"location": "equipped"},
                        expected_state=token,
                    )
                ]
            )
        self.assertIn("нельзя надеть", caught.exception.public_message)
        self.assertEqual("carried", (await self.inventory())["items"][0]["location"])

    async def test_catalog_add_is_approved_once_and_retains_immutable_evidence(self):
        effect = dict(kind="inventory", character_id=11, action="add", item_template_id=1, quantity="4")
        request = await self.propose([effect])
        self.assertEqual([], (await self.inventory())["items"])
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        items = (await self.inventory())["items"]
        self.assertEqual(1, len(items))
        self.assertEqual("Кунай", items[0]["name"])
        self.assertEqual(Decimal(4), items[0]["quantity"])
        with self.manager.engine.connect() as connection:
            rows = connection.execute(sa.select(db.RequestInventoryEffect)).mappings().all()
        self.assertEqual(1, len(rows))
        self.assertIsNone(rows[0]["before_state"])
        self.assertEqual("4", rows[0]["after_state"]["quantity"])

    async def test_partial_and_full_writeoff_use_exact_quantity_and_soft_retirement(self):
        item = await self.add_item("4.5")
        state = await self.inventory()
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="remove",
                    inventory_item_id=item["inventory_item_id"],
                    quantity="1.25",
                    expected_state=state["state_token"],
                )
            ]
        )
        current = await self.inventory()
        self.assertEqual(Decimal("3.25"), current["items"][0]["quantity"])
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="remove",
                    inventory_item_id=item["inventory_item_id"],
                    expected_state=current["state_token"],
                )
            ]
        )
        self.assertEqual([], (await self.inventory())["items"])
        retired = (await self.inventory(include_retired=True))["items"]
        self.assertIsNotNone(retired[0]["retired_at"])
        self.assertEqual(Decimal("3.25"), retired[0]["quantity"])

    async def test_stale_edit_and_foreign_owner_are_rejected(self):
        item = await self.add_item()
        state = await self.inventory()
        effect = dict(
            kind="inventory",
            character_id=11,
            action="update",
            inventory_item_id=item["inventory_item_id"],
            changes={"condition": "worn"},
            expected_state=state["state_token"],
        )
        request = await self.propose([effect])
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.InventoryItem).values(quantity=3))
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.inventory(telegram_id=104)

    async def test_identical_items_stack_despite_legacy_catalog_flag(self):
        await self.add_item("3", template=2)
        self.assertEqual([Decimal(3)], [item["quantity"] for item in (await self.inventory())["items"]])

    async def test_mixed_batch_failure_does_not_apply_any_inventory(self):
        with self.assertRaises(ApplicationValidationError):
            await self.propose(
                [
                    dict(kind="inventory", character_id=11, action="add", item_template_id=1, quantity="2"),
                    dict(kind="inventory", character_id=11, action="add", item_template_id=999, quantity="1"),
                ]
            )
        self.assertEqual([], (await self.inventory())["items"])

    async def test_occupied_carrier_writeoff_is_rejected(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=3, code="bag", name="Сумка", is_container=True, capacity=10
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=3, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=2,
                    character_id=11,
                    item_template_id=1,
                    quantity=1,
                    parent_item_id=1,
                    location=None,
                )
            )
        state = await self.inventory()
        with self.assertRaises(ApplicationValidationError):
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="remove",
                        inventory_item_id=1,
                        expected_state=state["state_token"],
                    )
                ]
            )

    async def test_catalog_mutation_invalidates_an_existing_edit_token(self):
        item = await self.add_item()
        state = await self.inventory()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 1).values(weight=2))
        with self.assertRaises(ConflictError):
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="update",
                        inventory_item_id=item["inventory_item_id"],
                        changes={"condition": "good"},
                        expected_state=state["state_token"],
                    )
                ]
            )

    async def test_sealing_operation_correction_preserves_the_prepared_payload(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    dict(combat_technique_id=1, name="Лезвие", rank="C"),
                    dict(combat_technique_id=2, name="Печать", rank="B"),
                    dict(combat_technique_id=3, name="Слабая печать", rank="D"),
                ],
            )
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=3,
                    code="scroll",
                    name="Свиток",
                    weight=0,
                    is_container=True,
                    capacity=10,
                    is_stackable=False,
                )
            )
            connection.execute(
                sa.insert(db.ContainerProfile).values(
                    item_template_id=3,
                    storage_kind="sealing",
                    paper_grade="medium",
                    allows_techniques=True,
                    max_technique_rank="B",
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=3, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(db.SealedTechnique).values(
                    sealed_technique_id=1, container_item_id=1, technique_id=1, sealed_by_character_id=11
                )
            )
        state = await self.inventory()
        for operation_id in (1, 3, 999):
            with self.subTest(operation_id=operation_id), self.assertRaises(ApplicationValidationError):
                await self.propose(
                    [
                        dict(
                            kind="inventory",
                            character_id=11,
                            action="update",
                            inventory_item_id=1,
                            changes={"sealing_technique_id": operation_id},
                            expected_state=state["state_token"],
                        )
                    ]
                )
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=1,
                    changes={"sealing_technique_id": 2},
                    expected_state=state["state_token"],
                )
            ]
        )
        with self.manager.engine.connect() as connection:
            history = (
                connection.execute(sa.select(db.SealedTechnique).order_by(db.SealedTechnique.sealed_technique_id))
                .mappings()
                .all()
            )
            filling = next(row for row in history if row["consumed_at"] is None)
            ledger = connection.execute(sa.select(db.RequestInventoryEffect)).mappings().one()
        self.assertEqual(2, len(history))
        self.assertIsNotNone(history[0]["consumed_at"])
        self.assertIsNone(history[0]["sealing_technique_id"])
        self.assertNotEqual(1, filling["sealed_technique_id"])
        self.assertEqual(1, filling["technique_id"])
        self.assertEqual(2, filling["sealing_technique_id"])
        self.assertIsNone(filling["consumed_at"])
        self.assertEqual(2, ledger["after_state"]["sealed_technique"]["sealing_technique_id"])
        self.assertEqual(
            filling["sealed_technique_id"], ledger["after_state"]["sealed_technique"]["sealed_technique_id"]
        )

    async def test_attribution_updates_preserve_historical_nin_and_require_real_characters(self):
        await self.test_sealing_operation_correction_preserves_the_prepared_payload()
        state = await self.inventory()
        with self.assertRaises(ApplicationValidationError):
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="update",
                        inventory_item_id=1,
                        expected_state=state["state_token"],
                        changes={"technique_owner_character_id": 999, "technique_owner_ninjutsu": "3"},
                    )
                ]
            )
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=1,
                    expected_state=state["state_token"],
                    changes={
                        "technique_owner_character_id": 11,
                        "technique_owner_ninjutsu": "3",
                        "sealed_by_character_id": 11,
                        "sealed_by_ninjutsu": "2",
                    },
                )
            ]
        )
        filling = (await self.inventory())["items"][0]["sealed_technique"]
        self.assertEqual(11, filling["technique_owner_character_id"])
        self.assertEqual(3, filling["technique_owner_ninjutsu"])
        self.assertEqual(2, filling["sealed_by_ninjutsu"])
        self.assertEqual(2, filling["sealing_technique_id"])

    async def test_two_attribution_edits_on_same_carrier_version_in_batch_order(self):
        await self.test_sealing_operation_correction_preserves_the_prepared_payload()
        state = await self.inventory()
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=1,
                    expected_state=state["state_token"],
                    changes=patch,
                )
                for patch in (
                    {"technique_owner_character_id": 11, "technique_owner_ninjutsu": "3"},
                    {"sealed_by_character_id": 11, "sealed_by_ninjutsu": "4"},
                )
            ]
        )
        filling = (await self.inventory())["items"][0]["sealed_technique"]
        self.assertEqual(filling["technique_owner_ninjutsu"], 3)
        self.assertEqual(filling["sealed_by_ninjutsu"], 4)
        with self.manager.engine.connect() as connection:
            history = (
                connection.execute(sa.select(db.SealedTechnique).order_by(db.SealedTechnique.sealed_technique_id))
                .mappings()
                .all()
            )
            audits = (
                connection.execute(sa.select(db.RequestInventoryEffect).order_by(db.RequestInventoryEffect.effect_id))
                .mappings()
                .all()
            )
        self.assertEqual(len(history), 4)
        self.assertIsNone(history[2]["sealed_by_ninjutsu"])
        self.assertEqual(history[2]["technique_owner_ninjutsu"], 3)
        self.assertTrue(all(row["consumed_at"] is not None for row in history[:-1]))
        self.assertEqual(
            audits[-1]["before_state"]["sealed_technique"]["sealed_technique_id"], history[-2]["sealed_technique_id"]
        )
        self.assertEqual(
            audits[-1]["after_state"]["sealed_technique"]["sealed_technique_id"], history[-1]["sealed_technique_id"]
        )

    async def test_link_only_edit_persists_stat_captured_during_projection(self):
        await self.test_sealing_operation_correction_preserves_the_prepared_payload()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=42, code="ninjutsu", name="Ninjutsu", kind="skill", sort_order=42
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=42, base_value=4, bonus_value=2, temporary_value=0
                )
            )
        state = await self.inventory()
        await self.approve(
            [
                dict(
                    kind="inventory",
                    character_id=11,
                    action="update",
                    inventory_item_id=1,
                    expected_state=state["state_token"],
                    changes={"sealed_by_character_id": 11},
                )
            ]
        )
        filling = (await self.inventory())["items"][0]["sealed_technique"]
        self.assertEqual(filling["sealed_by_ninjutsu"], 6)

    async def test_final_graph_allows_ordered_batch_to_free_a_carrier_before_retirement(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=3, code="bag", name="Сумка", weight=0, is_container=True, capacity=4
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=3, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=2,
                    character_id=11,
                    item_template_id=1,
                    quantity=4,
                    parent_item_id=1,
                    location=None,
                )
            )
        state = await self.inventory()
        effects = [
            dict(
                kind="inventory",
                character_id=11,
                action="remove",
                inventory_item_id=1,
                expected_state=state["state_token"],
            ),
            dict(
                kind="inventory",
                character_id=11,
                action="update",
                inventory_item_id=2,
                changes={"parent_item_id": None, "location": "carried"},
                expected_state=state["state_token"],
            ),
        ]
        await self.approve(effects)
        current = await self.inventory()
        self.assertEqual([2], [item["inventory_item_id"] for item in current["items"]])
        self.assertEqual(current["state_token"], (await self.inventory(include_retired=True))["state_token"])

    async def test_final_graph_capacity_is_checked_after_all_ordered_edits(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=3, code="bag", name="Сумка", weight=0, is_container=True, capacity=4
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=3, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=2,
                    character_id=11,
                    item_template_id=1,
                    quantity=4,
                    parent_item_id=1,
                    location=None,
                )
            )
        state = await self.inventory()
        base = dict(
            kind="inventory", character_id=11, action="update", inventory_item_id=2, expected_state=state["state_token"]
        )
        with self.assertRaises(ApplicationValidationError):
            await self.propose([{**base, "changes": {"quantity": "5"}}])
        await self.approve([{**base, "changes": {"quantity": "5"}}, {**base, "changes": {"quantity": "3"}}])
        self.assertEqual(Decimal(3), (await self.inventory())["items"][1]["quantity"])

    async def test_cancelled_inventory_proposal_leaves_no_instances_or_effects(self):
        request = await self.propose(
            [dict(kind="inventory", character_id=11, action="add", item_template_id=1, quantity="2")]
        )
        await self.service.cancel_request(telegram_id=101, request_id=request.request_id)
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual([], (await self.inventory())["items"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                0, connection.execute(sa.select(sa.func.count()).select_from(db.RequestInventoryEffect)).scalar_one()
            )

    async def test_installed_puppet_component_cannot_change_definition_without_removal(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=3, code="puppet", name="Марионетка", is_container=True, weight=0
                )
            )
            connection.execute(
                sa.insert(db.PuppetComponentProfile).values(item_template_id=2, component_kind="mechanism", slot_cost=1)
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=3, quantity=1, location="carried"
                )
            )
            connection.execute(sa.insert(db.PuppetAssembly).values(inventory_item_id=1))
            connection.execute(
                sa.insert(db.PuppetPart).values(
                    puppet_part_id=1, puppet_item_id=1, code="body", name="Тело", part_kind="body"
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=2,
                    character_id=11,
                    item_template_id=2,
                    quantity=1,
                    parent_item_id=1,
                    location=None,
                    placement_kind="mounted",
                )
            )
            connection.execute(
                sa.insert(db.PuppetInstallation).values(puppet_item_id=1, component_item_id=2, puppet_part_id=1)
            )
        state = await self.inventory()
        with self.assertRaises(ApplicationValidationError):
            await self.propose(
                [
                    dict(
                        kind="inventory",
                        character_id=11,
                        action="update",
                        inventory_item_id=2,
                        changes={"item_template_id": 1},
                        expected_state=state["state_token"],
                    )
                ]
            )

    async def test_historical_inventory_read_allows_an_authorized_inactive_character(self):
        await self.add_item()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(status="dead", is_active=False)
            )
        self.assertEqual("Кунай", (await self.inventory(include_retired=True))["items"][0]["name"])
        with self.assertRaises(ConflictError):
            await self.inventory()
        with self.assertRaises(AccessDeniedError):
            await self.inventory(telegram_id=104, include_retired=True)

    async def test_mixed_batch_cannot_remove_the_talent_authorizing_an_inventory_profile(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterFeature).values(
                    feature_id=1,
                    character_id=11,
                    feature_type="unique_talent",
                    name="Личная печать",
                    description="Основание",
                    is_active=True,
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1, character_id=11, item_template_id=1, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(db.InstanceSealingProfile).values(
                    inventory_item_id=1,
                    source_feature_id=1,
                    allowed_character_id=11,
                    carrier_size_class="small",
                    equivalent_paper_grade="sheet",
                    allows_items=False,
                    allows_techniques=True,
                    max_technique_rank="C",
                )
            )
        with self.assertRaises(ApplicationValidationError):
            await self.propose(
                [
                    dict(kind="feature", character_id=11, action="remove", feature_id=1),
                    dict(kind="inventory", character_id=11, action="add", item_template_id=1, quantity="1"),
                ]
            )

    def test_inventory_contract_rejects_definition_overrides_and_inexact_primitives(self):
        base = dict(kind="inventory", character_id=11, action="add", item_template_id=1, quantity="1")
        for patch in (
            {"custom_name": "mine"},
            {"quantity": 1},
            {"quantity": True},
            {"quantity": "NaN"},
            {"changes": {"unit_weight": "0"}},
            {"changes": {"properties": {"anything": True}}},
        ):
            with self.subTest(patch=patch), self.assertRaises(ApplicationValidationError):
                normalize_effects([{**base, **patch}])


if __name__ == "__main__":
    unittest.main()
