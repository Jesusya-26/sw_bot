"""Independent projections and delivery checks on an explicit disposable PostgreSQL DB.

Run with SW_TEST_POSTGRES_DSN and: python -m unittest tests.services.postgres_read_delivery -v
"""

import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import sqlalchemy as sa
import structlog

from sw_bot.application.errors import BlockedActorError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.database.config import DBConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.modules.administration.service import AdministrationService
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.notifications.service import NotificationService
from sw_bot.modules.villages.service import VillageService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import approve_registration

DSN = os.environ.get("SW_TEST_POSTGRES_DSN")


@unittest.skipUnless(DSN, "requires SW_TEST_POSTGRES_DSN pointing to a disposable migrated database")
class ReadDeliveryPostgresTests(unittest.IsolatedAsyncioTestCase):
    # Test fixtures keep independent account, storage and service handles.
    # pylint: disable=too-many-instance-attributes,attribute-defined-outside-init
    async def asyncSetUp(self):
        parsed = urlsplit(DSN)
        config = DBConfig(
            host=parsed.hostname,
            port=parsed.port or 5432,
            database=parsed.path.lstrip("/"),
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            pool_size=10,
        )
        self.manager = PostgresConnectionManager(config, None, structlog.get_logger("read_delivery_test"))
        self.addAsyncCleanup(self.manager.shutdown)
        self.operations = OperationFactory(self.manager)
        self.identity = IdentityService(self.operations)
        self.administration = AdministrationService(self.operations)
        self.workflow = WorkflowService(self.operations)
        self.suffix = uuid4().hex[:12]
        self.player_tg = int(uuid4().hex[:12], 16)
        self.admin_tg = self.player_tg + 1
        self.super_tg = self.player_tg + 2
        self.stranger_tg = self.player_tg + 3
        self.player = await self.identity.ensure_user(telegram_id=self.player_tg)
        self.admin = await self.identity.ensure_user(telegram_id=self.admin_tg)
        await self.identity.ensure_user(telegram_id=self.stranger_tg)
        self.super_id = await self.administration.bootstrap_superadmin(telegram_id=self.super_tg)
        async with self.manager.transaction() as connection:
            self.village_id = (
                await connection.execute(
                    sa.insert(db.Village)
                    .values(code=f"read_{self.suffix}", name=f"Деревня {self.suffix}")
                    .returning(db.Village.village_id)
                )
            ).scalar_one()
        await self.administration.grant_village_admin(
            telegram_id=self.super_tg,
            user_id=self.admin.user_id,
            village_id=self.village_id,
        )
        self.store = MemoryDocumentStore()
        self.imports = DossierImportService(self.operations, self.store)
        self.reader = CharacterReadService(self.operations)
        self.villages = VillageService(self.operations)

    async def _full_import(self):
        clan_name = f"Клан {self.suffix}"
        combat_name = f"Боевая {self.suffix}"
        social_name = f"Социальная {self.suffix}"
        bag_name = f"Сумка {self.suffix}"
        item_name = f"Кунай {self.suffix}"
        async with self.manager.transaction() as connection:
            clan_id = (
                await connection.execute(
                    sa.insert(db.Clan).values(name=clan_name, village_id=self.village_id).returning(db.Clan.clan_id)
                )
            ).scalar_one()
            await connection.execute(sa.insert(db.CombatTechnique).values(name=combat_name, access_reviewed=True))
            await connection.execute(sa.insert(db.SocialTechnique).values(name=social_name, is_basic=False))
            for name, container, category in ((bag_name, True, "container"), (item_name, False, "weapon")):
                await connection.execute(
                    sa.insert(db.ItemTemplate).values(
                        code=f"item_{uuid4().hex[:16]}",
                        name=name,
                        is_container=container,
                        is_stackable=False,
                        category=category,
                        weight=1,
                        capacity=10 if container else None,
                    )
                )
        self.source_text = f"Имя: Герой {self.suffix}\nДеревня: Деревня {self.suffix}\nРанг: Генин"
        await approve_registration(
            self.operations,
            telegram_id=self.player_tg,
            reviewer_telegram_id=self.super_tg,
            village_id=self.village_id,
            clan_id=clan_id,
        )
        draft = await self.imports.start_import(telegram_id=self.player_tg)
        draft = await self.imports.add_source(
            telegram_id=self.player_tg,
            draft_id=draft.draft_id,
            text=self.source_text,
        )
        snapshot = {
            "profile": {
                "name": f"Герой {self.suffix}",
                "village": f"read_{self.suffix}",
                "rank": "genin",
                "clan": clan_name,
                "age": 22,
                "height_cm": "173.25",
                "weight_kg": "65.125",
                "biography": "История героя",
                "notes": "Заметки",
            },
            "stats": [{"code": "chakra", "base": "100", "bonus": None, "temporary": None}],
            "classes": ["melee_fighter_taijutsu", "melee_fighter_taijutsu"],
            "elements": ["fire"],
            "features": [{"name": "Рана", "feature_type": "injury", "description": "Описание", "is_active": True}],
            "reputations": [{"village": f"read_{self.suffix}", "value": "3.5"}],
            "techniques": [
                {"kind": "combat", "name": combat_name, "status": "learning", "training_posts": 1},
                {"kind": "social", "name": social_name, "status": "sealed"},
            ],
            "inventory": [
                {
                    "key": "bag",
                    "name": bag_name,
                    "quantity": "1",
                    "is_container": True,
                    "is_stackable": False,
                    "capacity": "10",
                    "category": "container",
                    "location": "carried",
                    "condition": "good",
                },
                {
                    "key": "kunai",
                    "name": item_name,
                    "parent_key": "bag",
                    "quantity": "1",
                    "is_container": False,
                    "is_stackable": False,
                    "category": "weapon",
                    "condition": "good",
                    "modifications": [
                        {
                            "name": "Печать",
                            "modification_type": "seal",
                            "description": "Механика печати",
                            "author": f"Герой {self.suffix} (Нин=3)",
                            "properties": {"uses": 2},
                        }
                    ],
                },
            ],
            "wallet_ryo": 300,
            "battle_statistics": {"wins": 2, "losses": 1},
            "mission_statistics": [{"rank": "D", "successes": 3}],
        }
        draft = await self.imports.update_draft(
            telegram_id=self.player_tg,
            draft_id=draft.draft_id,
            snapshot=snapshot,
            expected_revision=draft.revision,
        )
        request = await self.imports.submit_import(telegram_id=self.player_tg, draft_id=draft.draft_id)
        approved = await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        self.character_id = approved.result_character_id
        return approved

    async def test_full_dossier_projection_sources_and_ledger_after_approval(self):
        await self._full_import()
        dossier = await self.reader.get_dossier(telegram_id=self.player_tg, character_id=self.character_id)
        self.assertEqual(
            {
                "profile",
                "stats",
                "development",
                "features",
                "reputation",
                "techniques",
                "inventory",
                "wallet",
                "statistics",
            },
            set(dossier.sections),
        )
        self.assertEqual("История героя", dossier.sections["profile"]["biography"])
        self.assertEqual(Decimal("173.25"), dossier.sections["profile"]["height_cm"])
        self.assertEqual(Decimal("100"), dossier.sections["stats"][0]["base_value"])
        self.assertIsNone(dossier.sections["stats"][0]["total_value"])
        self.assertEqual(2, len(dossier.sections["development"]["classes"]))
        self.assertEqual(1, len(dossier.sections["development"]["elements"]))
        self.assertEqual("Рана", dossier.sections["features"][0]["name"])
        self.assertEqual(Decimal("3.5"), dossier.sections["reputation"][0]["value"])
        self.assertEqual("learning", dossier.sections["techniques"]["combat"][0]["status"])
        self.assertEqual("sealed", dossier.sections["techniques"]["social"][0]["status"])
        items = dossier.sections["inventory"]
        self.assertEqual(2, len(items))
        self.assertEqual(items[0]["inventory_item_id"], items[1]["parent_item_id"])
        self.assertEqual({"uses": 2}, items[1]["modifications"][0]["properties"])
        self.assertEqual(self.character_id, items[1]["modifications"][0]["author_character_id"])
        self.assertEqual(300, dossier.sections["wallet"]["balance_ryo"])
        self.assertIsNone(dossier.sections["statistics"]["battles"][0]["draws"])
        self.assertIsNone(dossier.sections["statistics"]["missions"][0]["failure_count"])
        source = (await self.reader.get_source(telegram_id=self.player_tg, character_id=self.character_id))[0]
        self.assertEqual(self.source_text.encode(), await self.store.read(source["storage_key"]))
        self.assertEqual(self.source_text, source["extracted_text"])
        ledger = await self.reader.list_wallet_transactions(telegram_id=self.player_tg, character_id=self.character_id)
        self.assertEqual(1, len(ledger))
        self.assertEqual((0, 300), (ledger[0]["balance_before_ryo"], ledger[0]["balance_after_ryo"]))
        for telegram_id in (self.admin_tg, self.super_tg):
            self.assertEqual(
                self.character_id,
                (await self.reader.get_dossier(telegram_id=telegram_id, character_id=self.character_id)).character_id,
            )
        for method in (self.reader.get_dossier, self.reader.get_source, self.reader.list_wallet_transactions):
            with self.assertRaises(AccessDeniedError):
                await method(telegram_id=self.stranger_tg, character_id=self.character_id)

    async def test_village_public_projection_hides_administration_fields(self):
        await self._full_import()
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == self.village_id)
                .values(budget_confirmed_at=datetime.now(timezone.utc))
            )
            other = (
                await connection.execute(
                    sa.insert(db.Village)
                    .values(
                        code=f"other_{self.suffix}",
                        name=f"Другие {self.suffix}",
                    )
                    .returning(db.Village.village_id)
                )
            ).scalar_one()
            await connection.execute(
                sa.insert(db.VillageAwareness).values(
                    source_village_id=self.village_id,
                    target_village_id=other,
                    value=3,
                )
            )
        public = await self.villages.get_my_village(telegram_id=self.player_tg)
        self.assertEqual(self.village_id, public.village_id)
        for key in ("budget_ryo", "awareness", "budget_transactions"):
            self.assertNotIn(key, public.data)
        private = await self.villages.get_admin_details(telegram_id=self.admin_tg, village_id=self.village_id)
        self.assertEqual(0, private.data["budget_ryo"])
        self.assertEqual(1, len(private.data["awareness"]))
        with self.assertRaises(AccessDeniedError):
            await self.villages.get_admin_details(telegram_id=self.player_tg, village_id=self.village_id)
        with self.assertRaises(AccessDeniedError):
            await self.villages.get_public_card(telegram_id=self.player_tg, village_id=other)

    async def test_administration_bootstrap_grants_and_blocking_preserve_flags(self):
        self.assertEqual(self.super_id, await self.administration.bootstrap_superadmin(telegram_id=self.super_tg))
        actor = await self.identity.get_actor(telegram_id=self.admin_tg)
        self.assertEqual(frozenset({self.village_id}), actor.admin_village_ids)
        await self.administration.block_user(telegram_id=self.super_tg, user_id=self.admin.user_id)
        with self.assertRaises(BlockedActorError):
            await self.identity.get_actor(telegram_id=self.admin_tg)
        async with self.manager.transaction() as connection:
            self.assertEqual(
                self.admin.user_id,
                (
                    await connection.execute(
                        sa.select(db.VillageAdmin.user_id).where(db.VillageAdmin.user_id == self.admin.user_id)
                    )
                ).scalar_one(),
            )
        await self.administration.unblock_user(telegram_id=self.super_tg, user_id=self.admin.user_id)
        await self.administration.revoke_village_admin(
            telegram_id=self.super_tg,
            user_id=self.admin.user_id,
            village_id=self.village_id,
        )
        self.assertEqual(frozenset(), (await self.identity.get_actor(telegram_id=self.admin_tg)).admin_village_ids)
        with self.assertRaises(AccessDeniedError):
            await self.administration.grant_village_admin(
                telegram_id=self.player_tg,
                user_id=self.admin.user_id,
                village_id=self.village_id,
            )
        await self.administration.block_user(telegram_id=self.super_tg, user_id=self.player.user_id)
        self.assertEqual(
            self.player.user_id, await self.administration.bootstrap_superadmin(telegram_id=self.player_tg)
        )
        async with self.manager.transaction() as connection:
            preserved = (
                await connection.execute(
                    sa.select(db.TelegramUser.is_blocked, db.TelegramUser.is_superadmin).where(
                        db.TelegramUser.user_id == self.player.user_id
                    )
                )
            ).one()
        self.assertEqual((True, True), tuple(preserved))
        await self.administration.unblock_user(telegram_id=self.super_tg, user_id=self.player.user_id)

    async def _claim_target(self, service, outbox_id):
        while True:
            jobs = await service.claim_batch(limit=50)
            if not jobs:
                self.fail(f"Expected outbox row {outbox_id} was not claimable")
            for job in jobs:
                if job.outbox_id == outbox_id:
                    return job

    async def test_outbox_claim_commits_and_stale_lease_cannot_acknowledge(self):
        async with self.manager.transaction() as connection:
            outbox_id = (
                await connection.execute(
                    sa.insert(db.NotificationOutbox)
                    .values(
                        recipient_user_id=self.player.user_id,
                        event_type="verification",
                        payload={"text": "Проверка"},
                        deduplication_key=f"read-delivery:{self.suffix}",
                    )
                    .returning(db.NotificationOutbox.outbox_id)
                )
            ).scalar_one()
        notifications = NotificationService(self.manager)
        job = await self._claim_target(notifications, outbox_id)
        self.assertEqual(self.player_tg, job.telegram_id)
        self.assertEqual("Проверка", job.payload["text"])
        self.assertNotIn(outbox_id, [item.outbox_id for item in await notifications.claim_batch(limit=50)])
        seen = []

        async def sender(claim):
            async with self.manager.transaction() as connection:
                row = (
                    await connection.execute(
                        sa.select(db.NotificationOutbox.status, db.NotificationOutbox.attempts).where(
                            db.NotificationOutbox.outbox_id == claim.outbox_id
                        )
                    )
                ).one()
                seen.append(tuple(row))

        self.assertTrue(await notifications.deliver(job, sender))
        self.assertEqual([("processing", 1)], seen)
        async with self.manager.transaction() as connection:
            status = (
                await connection.execute(
                    sa.select(db.NotificationOutbox.status).where(db.NotificationOutbox.outbox_id == outbox_id)
                )
            ).scalar_one()
        self.assertEqual("delivered", status)

    async def test_outbox_failure_and_expired_claim_are_recovered(self):
        async with self.manager.transaction() as connection:
            outbox_id = (
                await connection.execute(
                    sa.insert(db.NotificationOutbox)
                    .values(
                        recipient_user_id=self.player.user_id,
                        event_type="verification",
                        payload={"text": "Повтор"},
                        deduplication_key=f"read-retry:{self.suffix}",
                    )
                    .returning(db.NotificationOutbox.outbox_id)
                )
            ).scalar_one()
        notifications = NotificationService(self.manager)
        old_job = await self._claim_target(notifications, outbox_id)

        async def failing_sender(_job):
            raise RuntimeError("simulated transport failure")

        self.assertFalse(await notifications.deliver(old_job, failing_sender))
        async with self.manager.transaction() as connection:
            row = (
                (
                    await connection.execute(
                        sa.select(db.NotificationOutbox).where(db.NotificationOutbox.outbox_id == outbox_id)
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual(("pending", "RuntimeError"), (row["status"], row["last_error"]))
            await connection.execute(
                sa.update(db.NotificationOutbox)
                .where(db.NotificationOutbox.outbox_id == outbox_id)
                .values(available_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
        renewed = await self._claim_target(notifications, outbox_id)
        self.assertFalse(await notifications.mark_delivered(old_job))
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.update(db.NotificationOutbox)
                .where(db.NotificationOutbox.outbox_id == outbox_id)
                .values(locked_until=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
        recovered = await self._claim_target(notifications, outbox_id)
        self.assertEqual(renewed.attempts + 1, recovered.attempts)
        self.assertFalse(await notifications.mark_delivered(renewed))
        self.assertTrue(await notifications.mark_delivered(recovered))


if __name__ == "__main__":
    unittest.main()
