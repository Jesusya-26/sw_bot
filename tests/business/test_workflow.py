import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, NotificationOutbox, Rank, Request, TelegramUser, Village, VillageAdmin
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.service = WorkflowService(self.operations)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(TelegramUser),
                [
                    dict(user_id=1, telegram_id=101),
                    dict(user_id=2, telegram_id=102),
                    dict(user_id=3, telegram_id=103, is_superadmin=True),
                ],
            )
            conn.execute(
                sa.insert(Village),
                [dict(village_id=7, code="konoha", name="Коноха"), dict(village_id=8, code="kiri", name="Кири")],
            )
            conn.execute(sa.insert(Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            conn.execute(sa.insert(VillageAdmin).values(user_id=2, village_id=7))
            conn.execute(
                sa.insert(Character).values(
                    character_id=11, user_id=1, name="Куби", village_id=7, rank_id=1, status="active", is_active=True
                )
            )

    async def test_submission_retry_and_approval_are_idempotent(self):
        first = await self.service.submit_post(
            telegram_id=101,
            character_id=11,
            url="https://example.org/post#x",
            post_type="solo",
            submission_key="post-1",
        )
        second = await self.service.submit_post(
            telegram_id=101,
            character_id=11,
            url="https://example.org/post#x",
            post_type="solo",
            submission_key="post-1",
        )
        self.assertEqual(first.request_id, second.request_id)
        approved = await self.service.approve_request(telegram_id=102, request_id=first.request_id)
        self.assertEqual("approved", approved.status)
        again = await self.service.approve_request(telegram_id=102, request_id=first.request_id)
        self.assertEqual("approved", again.status)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.execute(sa.text("SELECT count(*) FROM character_posts")).scalar_one())
            self.assertEqual(
                1,
                conn.execute(
                    sa.select(sa.func.count())
                    .select_from(NotificationOutbox)
                    .where(NotificationOutbox.event_type == "request_approved")
                ).scalar_one(),
            )

    async def test_submission_key_respects_database_length_limit(self):
        request = await self.service.submit_post(
            telegram_id=101, character_id=11, url="https://example.org/key96", post_type="solo", submission_key="k" * 96
        )
        self.assertEqual("pending", request.status)
        with self.assertRaises(ValueError):
            await self.service.submit_post(
                telegram_id=101,
                character_id=11,
                url="https://example.org/key97",
                post_type="solo",
                submission_key="k" * 97,
            )

    async def test_current_village_controls_old_queue_and_decision(self):
        request = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Новый"}, submission_key="name-1"
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(Character).where(Character.character_id == 11).values(village_id=8))
        self.assertEqual([], await self.service.list_review_queue(telegram_id=102))
        with self.assertRaises(AccessDeniedError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        own = await self.service.list_my_requests(telegram_id=101)
        self.assertEqual(8, own[0].subject_village_id)

    async def test_stale_profile_change_is_rejected_without_terminal_transition(self):
        request = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Новый"}, submission_key="name-2"
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(Character).where(Character.character_id == 11).values(profile_version=2))
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        current = await self.service.get_request(telegram_id=101, request_id=request.request_id)
        self.assertEqual("pending", current.status)

    async def test_player_cannot_edit_rank_or_other_owner(self):
        for changes in ({"rank_id": 2}, {"user_id": 2}):
            with self.subTest(changes=changes), self.assertRaises((AccessDeniedError, ValueError)):
                await self.service.submit_profile_change(
                    telegram_id=101, character_id=11, changes=changes, submission_key="bad"
                )

    async def test_former_administrator_cannot_read_own_submission_for_transferred_character(self):
        request = await self.service.submit_adjustment(
            telegram_id=102, character_id=11, effects=[], description="Правка", submission_key="scope"
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(Character).where(Character.character_id == 11).values(village_id=8))
        with self.assertRaises(AccessDeniedError):
            await self.service.get_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual([], await self.service.list_my_requests(telegram_id=102))

    async def test_effect_preview_shows_aggregate_balance_without_applying_changes(self):
        from sw_bot.database.models import CharacterWallet

        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(CharacterWallet).values(character_id=11, balance_ryo=100))
        preview = await self.service.preview_effects(
            telegram_id=102,
            effects=[
                {"kind": "wallet", "character_id": 11, "amount_ryo": 20},
                {"kind": "wallet", "character_id": 11, "amount_ryo": -5},
            ],
        )
        self.assertEqual([100, 120], [change["before"] for change in preview])
        self.assertEqual([120, 115], [change["after"] for change in preview])
        with self.manager.engine.connect() as conn:
            self.assertEqual(100, conn.execute(sa.select(CharacterWallet.balance_ryo)).scalar_one())

    async def test_owner_is_notified_when_administrator_submits_change(self):
        request = await self.service.submit_profile_change(
            telegram_id=102, character_id=11, changes={"name": "Куби Номи"}, submission_key="notify-owner"
        )
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                0,
                conn.scalar(
                    sa.select(sa.func.count())
                    .select_from(NotificationOutbox)
                    .where(NotificationOutbox.recipient_user_id == 1)
                ),
            )
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            recipients = conn.execute(
                sa.select(NotificationOutbox.recipient_user_id, NotificationOutbox.payload)
                .where(
                    NotificationOutbox.request_id == request.request_id,
                    NotificationOutbox.event_type == "request_approved",
                )
                .order_by(NotificationOutbox.recipient_user_id)
            ).all()
        self.assertEqual([1, 2], [recipient for recipient, _ in recipients])
        self.assertEqual({"kind": "open_character", "character_id": 11}, recipients[0].payload["next_action"])
        self.assertIn("досье", recipients[0].payload["text"].lower())

    async def test_owner_request_view_hides_effects_for_other_characters(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(Character).values(
                    character_id=31, user_id=3, name="Чужой", village_id=7, status="active", is_active=True
                )
            )
        request = await self.service.submit_adjustment(
            telegram_id=102,
            character_id=11,
            effects=[
                {"kind": "wallet", "character_id": 11, "amount_ryo": 1},
                {"kind": "wallet", "character_id": 31, "amount_ryo": 2},
            ],
            description="Общая награда",
            submission_key="private-effects",
        )
        player_view = await self.service.get_request(telegram_id=101, request_id=request.request_id)
        self.assertEqual([11], [effect["character_id"] for effect in player_view.payload["effects"]])

    async def test_review_queue_filters_effects_outside_administrators_current_scope(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(TelegramUser).where(TelegramUser.user_id == 3).values(is_superadmin=True))
            conn.execute(
                sa.insert(Character).values(
                    character_id=31, user_id=3, name="Чужой", village_id=8, status="active", is_active=True
                )
            )
        await self.service.submit_adjustment(
            telegram_id=103,
            character_id=11,
            effects=[
                {"kind": "wallet", "character_id": 11, "amount_ryo": 1},
                {
                    "kind": "feature",
                    "character_id": 31,
                    "action": "add",
                    "feature_type": "curse",
                    "name": "Скрыто",
                    "description": "Закрытые сведения",
                },
            ],
            description="Общая награда",
            submission_key="private-queue",
        )
        queue = await self.service.list_review_queue(telegram_id=102)
        self.assertEqual([11], [effect["character_id"] for effect in queue[0].payload["effects"]])

    async def test_admin_can_approve_own_adjustment_and_apply_its_effects(self):
        from sw_bot.database.models import CharacterWallet, WalletTransaction

        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(TelegramUser).where(TelegramUser.user_id == 3).values(is_superadmin=True))
            conn.execute(
                sa.insert(Character).values(
                    character_id=21, user_id=2, name="Администратор", village_id=7, status="active", is_active=True
                )
            )
            conn.execute(sa.insert(CharacterWallet).values(character_id=21, balance_ryo=10))
        effects = [{"kind": "wallet", "character_id": 21, "amount_ryo": 5}]
        await self.service.validate_effects(telegram_id=102, effects=effects)
        preview = await self.service.preview_effects(telegram_id=102, effects=effects)
        self.assertEqual(15, preview[0]["after"])
        request = await self.service.submit_adjustment(
            telegram_id=102, character_id=21, effects=effects, description="Награда себе", submission_key="self-adjust"
        )
        approved = await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual("approved", approved.status)
        with self.manager.engine.connect() as conn:
            entry = conn.execute(
                sa.select(WalletTransaction.balance_after_ryo, WalletTransaction.created_by).where(
                    WalletTransaction.source_request_id == request.request_id
                )
            ).one()
            self.assertEqual((15, 2), tuple(entry))

    async def test_replayed_submission_filters_transferred_effect_target(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(Character).values(
                    character_id=31, user_id=3, name="Чужой", village_id=7, status="active", is_active=True
                )
            )
        effects = [
            {"kind": "wallet", "character_id": 11, "amount_ryo": 1},
            {
                "kind": "feature",
                "character_id": 31,
                "action": "add",
                "feature_type": "curse",
                "name": "Скрыто",
                "description": "Закрытые сведения",
            },
        ]
        request = await self.service.submit_adjustment(
            telegram_id=102, character_id=11, effects=effects, description="Награда", submission_key="retry-scope"
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(Character).where(Character.character_id == 31).values(village_id=8))
        replay = await self.service.submit_adjustment(
            telegram_id=102, character_id=11, effects=effects, description="Награда", submission_key="retry-scope"
        )
        self.assertEqual([11], [effect["character_id"] for effect in replay.payload["effects"]])
        rejected = await self.service.reject_request(
            telegram_id=102, request_id=request.request_id, reason="Отмена общей награды"
        )
        self.assertEqual([11], [effect["character_id"] for effect in rejected.payload["effects"]])

    async def test_reviewed_profile_can_be_corrected_without_mutating_submission(self):
        request = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Предложение"}, submission_key="profile-review"
        )
        card = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        snapshot = dict(card.snapshot)
        snapshot["name"] = "Исправленное имя"
        await self.service.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        approved = await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual("Предложение", approved.payload["name"])
        self.assertEqual("Исправленное имя", approved.reviewed_payload["name"])
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                "Исправленное имя",
                conn.execute(sa.select(Character.name).where(Character.character_id == 11)).scalar_one(),
            )

    async def test_cancel_and_reject_retain_reason_and_reject_conflicting_actions(self):
        request = await self.service.submit_post(
            telegram_id=101, character_id=11, url="https://example.org/2", post_type="co_role", submission_key="post-2"
        )
        rejected = await self.service.reject_request(
            telegram_id=102, request_id=request.request_id, reason="Недостаточно текста"
        )
        self.assertEqual("rejected", rejected.status)
        self.assertEqual("Недостаточно текста", rejected.review_note)
        with self.assertRaises(ConflictError):
            await self.service.cancel_request(telegram_id=101, request_id=request.request_id)

    async def test_profile_measurements_reject_rounding_and_numeric_overflow(self):
        for field, value in [
            ("height_cm", "1.23456"),
            ("weight_kg", "1.0001"),
            ("height_cm", "10000"),
            ("weight_kg", "10000"),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                await self.service.submit_profile_change(
                    telegram_id=101,
                    character_id=11,
                    changes={field: value},
                    submission_key=f"precision-{field}-{value}",
                )
        request = await self.service.submit_profile_change(
            telegram_id=101,
            character_id=11,
            changes={"height_cm": "9999.9900", "weight_kg": "9999.999"},
            submission_key="measurements-boundary",
        )
        self.assertEqual("9999.99", request.payload["height_cm"])
        card = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        snapshot = dict(card.snapshot)
        snapshot["height_cm"] = "1.23456"
        with self.assertRaises(ValueError):
            await self.service.save_review_draft(
                telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
            )

    async def test_restore_preview_blocks_second_playing_character_and_apply_rechecks(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(Character).values(
                    character_id=12, user_id=1, name="Архивный", village_id=7, status="archived", is_active=False
                )
            )
        request = await self.service.submit_status_change(
            telegram_id=102, character_id=12, status="active", submission_key="restore"
        )
        preview = await self.service.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("игровой персонаж" in issue for issue in preview.issues))
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(Character).where(Character.character_id == 11).values(status="archived", is_active=False)
            )
        self.assertTrue(
            (await self.service.preview_decision(telegram_id=102, request_id=request.request_id)).can_approve
        )
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(Character).where(Character.character_id == 11).values(status="active", is_active=True)
            )
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_queue_filters_reject_unknown_enum_values(self):
        for method, arguments in [
            (self.service.list_my_requests, {"telegram_id": 101, "status": "unknown"}),
            (self.service.list_review_queue, {"telegram_id": 102, "status": "unknown"}),
            (self.service.list_review_queue, {"telegram_id": 102, "request_type": "unknown"}),
        ]:
            with self.subTest(method=method.__name__, arguments=arguments), self.assertRaises(ValueError):
                await method(**arguments)

    async def test_profile_age_respects_postgresql_integer_range(self):
        with self.assertRaises(ValueError):
            await self.service.submit_profile_change(
                telegram_id=101, character_id=11, changes={"age": 2**31}, submission_key="age-overflow"
            )
        request = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"age": 2**31 - 1}, submission_key="age-boundary"
        )
        self.assertEqual(2**31 - 1, request.payload["age"])
