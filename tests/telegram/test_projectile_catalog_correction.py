"""Correct proposed ammunition factors through revision-bound catalog forms."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms, review_catalogs
from tests.business.test_catalog_batch import CatalogFixture
from tests.telegram.test_import_flow import Message


class ProjectileCatalogCorrectionTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=2,
                    code="launcher",
                    name="Пусковой механизм",
                    is_container=True,
                    capacity="10",
                )
            )
            connection.execute(
                sa.insert(db.ContainerProfile).values(
                    item_template_id=2, storage_kind="physical", capacity_unit="projectile"
                )
            )

    async def prepared_ammunition(self, *, existing=False):
        request, card = await self.prepared(
            [
                {"key": "launcher", "name": "Пусковой механизм", "is_container": True, "location": "carried"},
                {
                    "key": "ammo",
                    "name": "Кунай" if existing else "Сенбон с парализующим ядом",
                    "parent_key": "launcher",
                    "placement_kind": "stored",
                    "quantity": "3" if existing else "50",
                    "weight": "0.1" if not existing else None,
                },
            ]
        )
        if not existing:
            await self.services.catalogs.confirm_entries(
                telegram_id=102,
                request_id=request.request_id,
                paths=["inventory.1.name"],
                create_new=True,
                metadata={
                    "catalog_kind": "special_order",
                    "name": "Сенбон с парализующим ядом",
                    "category": "ammo",
                    "weight": "0.1",
                    "is_wearable": False,
                    "is_container": False,
                    "is_stackable": True,
                    "description": "Проверенный спецзаказ",
                },
                expected_version=card.version,
            )
        return request, await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)

    @staticmethod
    def labels(message):
        return [button.text for row in message.answers[-1][1]["reply_markup"].inline_keyboard for button in row]

    async def choose(self, message, label):
        button = next(
            button
            for row in message.answers[-1][1]["reply_markup"].inline_keyboard
            for button in row
            if button.text == label
        )
        _, action, *parts = button.callback_data.split(":")
        self.assertTrue(await forms.handle_form_callback(message, self.services, 102, action, parts))

    async def open_ammunition(self, request, message):
        await review_catalogs.references(message, self.services, 102, request.request_id)
        label = next(label for label in self.labels(message) if label.startswith("Предмет · "))
        await self.choose(message, label)

    async def test_preflight_factor_issue_keeps_successfully_resolved_proposal_in_pending_references(self):
        request, card = await self.prepared_ammunition()
        self.assertTrue(any(issue.startswith("inventory.1.name:") for issue in card.issues), card.issues)

        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        ammo = next(ref for ref in refs if ref["path"] == "inventory.1.name")

        self.assertFalse(ammo["resolved"])
        self.assertIn("мест в пусковом механизме", ammo["issue"])
        message = Message()
        await self.open_ammunition(request, message)
        self.assertIn("Мест в пусковом механизме", self.labels(message))

    async def test_factor_input_previews_then_preserves_proposal_and_clears_issue_on_apply(self):
        request, card = await self.prepared_ammunition()
        original = card.resolutions["inventory.1.name"]["metadata"]
        message = Message()
        await self.open_ammunition(request, message)
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(["inventory.1.name"], state.payload["reference"]["paths"])
        await self.choose(message, "Мест в пусковом механизме")
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual("reference_projectile_factor", state.step)
        self.assertIn("одной штуки", message.answers[-1][0])
        self.assertIn("0.1", message.answers[-1][0])
        self.assertIn("Назад", self.labels(message))
        self.assertIn("Отменить ввод", self.labels(message))

        for invalid in ("0", "-1", "NaN", "Infinity", "нет"):
            with self.subTest(invalid=invalid), self.assertRaises(ApplicationValidationError):
                message.text = invalid
                await forms.handle_form_message(message, self.services, 102, state)
        message.text = "0,1"
        self.assertTrue(await forms.handle_form_message(message, self.services, 102, state))
        self.assertIn("Мест в пусковом механизме: 0.1", message.answers[-1][0])
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.version, current.version)
        self.assertEqual(original, current.resolutions["inventory.1.name"]["metadata"])

        await self.choose(message, "Применить к 1 вхожд.")
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.version + 1, current.version)
        self.assertEqual(
            {"create_new": True, "metadata": {**original, "projectiles_per_unit": "0.1"}},
            current.resolutions["inventory.1.name"],
        )
        self.assertFalse(any(issue.startswith("inventory.1.name:") for issue in current.issues), current.issues)
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        self.assertTrue(next(ref for ref in refs if ref["path"] == "inventory.1.name")["resolved"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(2, connection.scalar(sa.select(sa.func.count()).select_from(db.ItemTemplate)))
            self.assertEqual(0, connection.scalar(sa.select(sa.func.count()).select_from(db.InventoryItem)))

    async def test_unknown_launcher_capacity_keeps_parent_catalog_reference_pending(self):
        request, card = await self.prepared_ammunition()
        await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.1.name"],
            create_new=True,
            metadata={**card.resolutions["inventory.1.name"]["metadata"], "projectiles_per_unit": "0.1"},
            expected_version=card.version,
        )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 2).values(capacity=None)
            )

        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        parent = next(ref for ref in refs if ref["path"] == "inventory.0.name")

        self.assertFalse(parent["resolved"])
        self.assertTrue(parent["issue"].startswith("inventory.0:"))
        self.assertIn("справочник", parent["issue"].casefold())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 2).values(capacity="1")
            )
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        self.assertTrue(next(ref for ref in refs if ref["path"] == "inventory.0.name")["resolved"])

    async def test_unknown_ordinary_item_has_no_launcher_factor_prompt(self):
        request, card = await self.prepared([{"key": "bag", "name": "Обычная сумка", "weight": "1"}])
        await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.0.name"],
            create_new=True,
            metadata={
                "catalog_kind": "special_order",
                "name": "Обычная сумка",
                "category": "tool",
                "weight": "1",
                "description": "Небольшая вещь.",
                "is_container": False,
                "is_wearable": False,
            },
            expected_version=card.version,
        )
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        ref = next(ref for ref in refs if ref["kind"] == "item")
        message = Message()
        await review_catalogs.reference_matches(
            message, self.services, 102, {"request_id": request.request_id, "reference": ref}
        )
        self.assertNotIn("Мест в пусковом механизме", self.labels(message))

    async def test_factor_input_rejects_rounding_and_overflow_in_catalog_numeric(self):
        request, card = await self.prepared_ammunition()
        message = Message()
        for invalid in ("0.0001", "0.1001", "1000000000", "9e9999"):
            await self.open_ammunition(request, message)
            await self.choose(message, "Мест в пусковом механизме")
            state = await self.services.conversations.get(telegram_id=102)
            with self.subTest(invalid=invalid), self.assertRaises(ApplicationValidationError):
                message.text = invalid
                await forms.handle_form_message(message, self.services, 102, state)
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.version, current.version)
        self.assertNotIn("projectiles_per_unit", current.resolutions["inventory.1.name"]["metadata"])

    async def test_factor_correction_keeps_identical_proposal_outside_launcher_in_same_definition(self):
        request, card = await self.prepared_ammunition()
        snapshot = card.snapshot
        snapshot["inventory"].append(
            {
                **snapshot["inventory"][1],
                "key": "carried-ammo",
                "quantity": "1",
                "parent_key": None,
                "placement_kind": None,
                "location": "carried",
            }
        )
        resolutions = {
            **card.resolutions,
            "inventory.2.name": card.resolutions["inventory.1.name"],
        }
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            resolutions=resolutions,
            expected_version=card.version,
        )
        message = Message()
        await self.open_ammunition(request, message)
        await self.choose(message, "Мест в пусковом механизме")
        state = await self.services.conversations.get(telegram_id=102)
        message.text = "0.1"
        await forms.handle_form_message(message, self.services, 102, state)
        await self.choose(message, "Применить к 2 вхожд.")

        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.resolutions["inventory.1.name"], card.resolutions["inventory.2.name"])
        self.assertEqual("0.1", card.resolutions["inventory.2.name"]["metadata"]["projectiles_per_unit"])

    async def test_existing_catalog_gap_explains_repair_and_does_not_offer_duplicate_definition(self):
        request, _ = await self.prepared_ammunition(existing=True)
        message = Message()
        await self.open_ammunition(request, message)

        self.assertNotIn("Мест в пусковом механизме", self.labels(message))
        self.assertNotIn("Уникальный предмет / спецзаказ", self.labels(message))
        self.assertIn("совместимую базовую запись", message.answers[-1][0])
        self.assertIn("суперадминистратор", message.answers[-1][0].casefold())

    async def test_factor_confirmation_rejects_changed_review_revision(self):
        request, _ = await self.prepared_ammunition()
        message = Message()
        await self.open_ammunition(request, message)
        await self.choose(message, "Мест в пусковом механизме")
        state = await self.services.conversations.get(telegram_id=102)
        message.text = "0.1"
        await forms.handle_form_message(message, self.services, 102, state)
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, expected_version=card.version
        )

        with self.assertRaises(ConflictError):
            await self.choose(message, "Применить к 1 вхожд.")
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertNotIn("projectiles_per_unit", current.resolutions["inventory.1.name"]["metadata"])
