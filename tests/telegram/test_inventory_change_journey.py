"""Catalog-backed equipment proposals use the existing reviewed dossier journey."""

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore


class InventoryChangeJourneyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.telegram_id == 103).values(is_superadmin=True)
            )
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=71,
                    code="journey-kunai",
                    name="Кунай (метательный)",
                    weight=1,
                    is_stackable=True,
                    is_container=False,
                    projectiles_per_unit=1,
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=81,
                    character_id=11,
                    item_template_id=71,
                    quantity=10,
                    location="carried",
                )
            )
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock())

    def buttons(self):
        return [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]

    async def choose(self, label, *, prefix=False):
        button = next(
            (
                button
                for button in self.buttons()
                if (button.text.startswith(label) if prefix else button.text == label)
            ),
            None,
        )
        self.assertIsNotNone(button, f"Нет кнопки «{label}»")
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def enter(self, text):
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = text
        await forms.handle_form_message(self.message, self.services, 101, state)

    async def open_inventory(self):
        await forms.handle_form_callback(self.message, self.services, 101, "changes", ["11"])
        await self.choose("Заполнить по кнопкам")
        await self.choose("Снаряжение")

    async def submit(self):
        await self.enter("Исправление снаряжения по согласованию")
        await self.choose("Отправить заявку")
        return (await self.services.requests.list_my_requests(telegram_id=101))[0]

    async def test_player_adds_catalog_item_without_private_definition_and_admin_approves(self):
        await self.open_inventory()
        await self.choose("Добавить")
        await self.choose("Кунай (метательный)")
        await self.enter("3")
        await self.choose("С собой")
        request = await self.submit()
        self.assertEqual(request.status, "pending")
        self.assertEqual(request.payload["effects"][0]["kind"], "inventory")
        self.assertEqual(request.payload["effects"][0]["item_template_id"], 71)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.sum(db.InventoryItem.quantity))).scalar_one(), 10)
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.sum(db.InventoryItem.quantity))).scalar_one(), 13)
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )

    async def test_player_proposes_partial_writeoff_and_keeps_remainder(self):
        await self.open_inventory()
        await self.choose("Списать")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.enter("4")
        request = await self.submit()
        self.assertEqual(request.payload["effects"][0]["quantity"], "4")
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.InventoryItem.quantity)).scalar_one(), 6)

    async def test_quantity_edit_has_no_custom_name_description_or_weight_fields(self):
        await self.open_inventory()
        await self.choose("Изменить")
        await self.choose("Кунай (метательный)", prefix=True)
        labels = [button.text for button in self.buttons()]
        self.assertIn("Количество", labels)
        self.assertIn("Размещение", labels)
        self.assertNotIn("Название", labels)
        self.assertNotIn("Описание", labels)
        self.assertNotIn("Вес", labels)
        await self.choose("Количество")
        await self.enter("12")
        request = await self.submit()
        self.assertEqual(request.payload["effects"][0]["changes"]["quantity"], "12")

    async def test_cancel_and_back_do_not_submit_or_apply_anything(self):
        await self.open_inventory()
        await self.choose("Добавить")
        self.assertTrue(any(button.text in {"Назад", "К персонажу"} for button in self.buttons()))
        self.assertTrue(any(button.text == "Отменить ввод" for button in self.buttons()))
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])

    async def test_identical_leaves_are_one_choice_and_partial_writeoff_targets_exact_instances(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.InventoryItem).values(quantity=1))
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=82,
                    character_id=11,
                    item_template_id=71,
                    quantity=1,
                    location="carried",
                )
            )
        await self.open_inventory()
        await self.choose("Списать")
        self.assertEqual(sum(button.text.startswith("Кунай (метательный)") for button in self.buttons()), 1)
        await self.choose("Кунай (метательный)", prefix=True)
        await self.enter("1.5")
        request = await self.submit()
        effects = request.payload["effects"]
        self.assertEqual([effect["inventory_item_id"] for effect in effects], [81, 82])
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        current = await self.services.inventory_changes.get_inventory(telegram_id=101, character_id=11)
        self.assertEqual(current["items"][0]["quantity"], Decimal("0.5"))

    async def test_selected_item_rejects_inventory_changes_before_finishing_form(self):
        await self.open_inventory()
        await self.choose("Изменить")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("Количество")
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.InventoryItem).values(quantity=9))
        with self.assertRaises(ConflictError):
            await self.enter("12")
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])

    async def test_several_field_edits_merge_for_one_exact_instance(self):
        await self.open_inventory()
        await self.choose("Изменить")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("Количество")
        await self.enter("12")
        await self.choose("Заполнить по кнопкам")
        await self.choose("Снаряжение")
        await self.choose("Изменить")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("Размещение")
        await self.choose("В хранилище")
        request = await self.submit()
        self.assertEqual(len(request.payload["effects"]), 1)
        patch = request.payload["effects"][0]["changes"]
        self.assertEqual(patch["quantity"], "12")
        self.assertEqual(patch["location"], "storage")

    async def test_large_scientific_quantity_is_rejected_without_formatting_overflow(self):
        await self.open_inventory()
        await self.choose("Добавить")
        await self.choose("Кунай (метательный)")
        with self.assertRaises(ApplicationValidationError):
            await self.enter("1e1000000")

    async def test_physical_container_asks_for_its_compartment(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=72,
                    code="journey-two-pockets",
                    name="Двухсекционная сумка",
                    weight=0,
                    is_stackable=False,
                    is_container=True,
                    capacity=20,
                )
            )
            connection.execute(
                sa.insert(db.ContainerProfile).values(
                    item_template_id=72,
                    storage_kind="physical",
                    compartment_count=2,
                )
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=82,
                    character_id=11,
                    item_template_id=72,
                    quantity=1,
                    location="carried",
                )
            )
        await self.open_inventory()
        await self.choose("Добавить")
        await self.choose("Кунай (метательный)")
        await self.enter("3")
        await self.choose("Внутри предмета")
        await self.choose("Двухсекционная сумка", prefix=True)
        await self.enter("2")
        request = await self.submit()
        self.assertEqual(request.payload["effects"][0]["changes"]["compartment_index"], 2)
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)

    def prepare_transfer(self, *, modified=False, target_capacity=30):
        """Place a concrete item into one of two catalog-backed backpacks."""
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate),
                [
                    dict(
                        item_template_id=72,
                        code="transfer-source",
                        name="Рюкзак",
                        weight=0,
                        is_container=True,
                        is_stackable=False,
                        capacity=30,
                    ),
                    dict(
                        item_template_id=73,
                        code="transfer-target",
                        name="Рюкзак",
                        weight=0,
                        is_container=True,
                        is_stackable=False,
                        capacity=target_capacity,
                    ),
                ],
            )
            connection.execute(
                sa.insert(db.InventoryItem),
                [
                    dict(inventory_item_id=82, character_id=11, item_template_id=72, quantity=1, location="carried"),
                    dict(inventory_item_id=83, character_id=11, item_template_id=73, quantity=1, location="storage"),
                ],
            )
            values = dict(parent_item_id=82, location=None)
            if modified:
                values.update(quantity=1, condition="worn", durability=75)
            connection.execute(
                sa.update(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 81).values(**values)
            )
            if modified:
                connection.execute(
                    sa.insert(db.ItemModification).values(
                        item_modification_id=91,
                        inventory_item_id=81,
                        modification_type="poison",
                        name="Парализующий яд",
                        description="Отравленное оружие",
                        properties={},
                    )
                )

    async def test_transfer_shortcut_moves_between_named_containers_after_approval(self):
        self.prepare_transfer()
        await self.open_inventory()
        await self.choose("Перенести")
        source = next(button for button in self.buttons() if button.text.startswith("Кунай (метательный)"))
        self.assertIn("Рюкзак · 1", source.text)
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("Внутри предмета")
        await self.choose("Рюкзак · 2")
        request = await self.submit()
        effect = request.payload["effects"][0]
        self.assertEqual((effect["action"], effect["inventory_item_id"]), ("update", 81))
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(
                    sa.select(db.InventoryItem.parent_item_id).where(db.InventoryItem.inventory_item_id == 81)
                ).scalar_one(),
                82,
            )
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            row = (
                connection.execute(sa.select(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 81))
                .mappings()
                .one()
            )
            self.assertEqual(row["parent_item_id"], 83)
            self.assertEqual(row["quantity"], 10)

    async def test_transfer_preserves_modification_condition_and_durability(self):
        self.prepare_transfer(modified=True)
        await self.open_inventory()
        await self.choose("Перенести")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("В хранилище")
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            row = (
                connection.execute(sa.select(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 81))
                .mappings()
                .one()
            )
            self.assertEqual(
                (row["location"], row["parent_item_id"], row["condition"], row["durability"]),
                ("storage", None, "worn", 75),
            )
            self.assertEqual(
                connection.execute(
                    sa.select(db.ItemModification.inventory_item_id).where(
                        db.ItemModification.item_modification_id == 91
                    )
                ).scalar_one(),
                81,
            )

    async def test_transfer_to_full_container_keeps_source_unchanged(self):
        self.prepare_transfer(target_capacity=5)
        await self.open_inventory()
        await self.choose("Перенести")
        await self.choose("Кунай (метательный)", prefix=True)
        await self.choose("Внутри предмета")
        with self.assertRaises(ApplicationValidationError):
            await self.choose("Рюкзак · 2")
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(
                    sa.select(db.InventoryItem.parent_item_id).where(db.InventoryItem.inventory_item_id == 81)
                ).scalar_one(),
                82,
            )

    async def test_filled_container_moves_with_its_existing_contents(self):
        self.prepare_transfer(modified=True)
        await self.open_inventory()
        await self.choose("Перенести")
        await self.choose("Рюкзак", prefix=True)
        await self.choose("В хранилище")
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            rows = {row["inventory_item_id"]: row for row in connection.execute(sa.select(db.InventoryItem)).mappings()}
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[82]["location"], "storage")
            self.assertEqual((rows[81]["parent_item_id"], rows[81]["quantity"]), (82, 1))
            self.assertEqual(connection.execute(sa.select(db.ItemModification.inventory_item_id)).scalar_one(), 81)

    async def test_identical_source_containers_at_same_location_have_distinct_labels(self):
        self.prepare_transfer()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 83).values(location="carried")
            )
        await self.open_inventory()
        await self.choose("Перенести")
        labels = [button.text for button in self.buttons() if button.text.startswith("Рюкзак")]
        self.assertEqual(len(labels), 2)
        self.assertTrue(any("Рюкзак · 1" in label for label in labels))
        self.assertTrue(any("Рюкзак · 2" in label for label in labels))
