"""Review historical author evidence before creating an accepted inventory."""

import unittest
from copy import deepcopy
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.errors import ConflictError
from sw_bot.database import models as db
from tests.business.test_author_attribution import modified_item
from tests.business.test_catalog_batch import CatalogFixture


class AuthorshipPreflightTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=3, telegram_id=103))
            connection.execute(sa.insert(db.Character).values(character_id=7, user_id=3, name="Бэнико", village_id=1))
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="ninjutsu", name="Ниндзюцу", kind="skill", sort_order=1
                )
            )

    def author_issue(self, card):
        path = "inventory.0.modifications.0.author:"
        return next((issue for issue in card.issues if issue.startswith(path)), None)

    async def test_missing_self_ninjutsu_is_editable_before_approval_and_annotation_unblocks_it(self):
        request, card = await self.prepared([modified_item("one", "Куби")])
        self.assertFalse(card.can_approve)
        issue = self.author_issue(card)
        self.assertIsNotNone(issue, card.issues)
        self.assertIn("Ниндзюцу", issue)
        self.assertIn("Нин=", issue)
        with self.assertRaises(ConflictError):
            await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(1, connection.scalar(sa.select(count()).select_from(db.Character)))
            self.assertEqual(0, connection.scalar(sa.select(count()).select_from(db.InventoryItem)))
        snapshot = deepcopy(card.snapshot)
        snapshot["inventory"][0]["modifications"][0]["author"] = "Куби (Нин=3)"
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        corrected = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(corrected.can_approve, corrected.issues)
        accepted = await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.ItemModification)).mappings().one()
            self.assertEqual(accepted.result_character_id, row["author_character_id"])
            self.assertEqual(Decimal("3"), row["author_ninjutsu"])
            self.assertEqual("Куби (Нин=3)", row["author_label"])

    async def test_known_author_requires_evidence_and_can_use_a_complete_current_stat(self):
        request, card = await self.prepared([modified_item("one", "Бэнико")])
        self.assertFalse(card.can_approve)
        self.assertIsNotNone(self.author_issue(card), card.issues)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=7, stat_type_id=1, base_value=3, bonus_value=1, temporary_value=0
                )
            )
        corrected = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(corrected.can_approve, corrected.issues)
        await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.ItemModification)).mappings().one()
            self.assertEqual(7, row["author_character_id"])
            self.assertEqual(Decimal("4"), row["author_ninjutsu"])

    async def test_self_stat_projection_retains_unknown_components_and_accepts_explicit_zero(self):
        request, card = await self.prepared([modified_item("one", "Куби")])
        for base, bonus, temporary, can_approve in (
            ("3", None, "0", False),
            ("3", "1", "0", True),
            ("0", "0", "0", True),
        ):
            with self.subTest(base=base, bonus=bonus, temporary=temporary):
                snapshot = deepcopy(card.snapshot)
                snapshot["stats"] = [{"code": "Ниндзюцу", "base": base, "bonus": bonus, "temporary": temporary}]
                await self.services.moderation.save_review_draft(
                    telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
                )
                card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
                self.assertEqual(can_approve, card.can_approve, card.issues)

    async def test_unlinked_self_signature_and_unknown_external_author_remain_nullable(self):
        request, card = await self.prepared([modified_item("one", "Куби"), modified_item("two", "Внешний мастер")])
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            resolutions={f"inventory.{index}.modifications.0.author": {"unlinked": True} for index in (0, 1)},
            expected_version=card.version,
        )
        corrected = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(corrected.can_approve, corrected.issues)
        await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            rows = connection.execute(sa.select(db.ItemModification)).mappings().all()
            self.assertEqual(2, len(rows))
            self.assertTrue(all(row["author_character_id"] is None and row["author_ninjutsu"] is None for row in rows))
