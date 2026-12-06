"""Registration links require a scoped decision before any dossier source is accepted."""

import unittest
from unittest.mock import AsyncMock

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.modules.registration.access import RegistrationState, bind_registration_links
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class RegistrationLinkBindingTests(unittest.TestCase):
    def test_legacy_topic_links_match_canonical_dossier_links(self):
        registration = RegistrationState(
            "approved",
            questionnaire_url="https://t.me/c/1234567890/2/2440",
            origin_post_urls=["https://t.me/c/1234567890/14/2445"],
        )
        snapshot = {
            "profile": {
                "questionnaire_url": "https://t.me/c/1234567890/2440",
                "origin_post_urls": ["https://t.me/c/1234567890/2445"],
            }
        }

        profile = bind_registration_links(snapshot, registration)["profile"]

        self.assertEqual(registration.questionnaire_url, profile["questionnaire_url"])
        self.assertEqual(registration.origin_post_urls, profile["origin_post_urls"])

        snapshot["profile"]["origin_post_urls"] = ["https://t.me/c/1234567890/2446"]
        with self.assertRaises(ApplicationValidationError):
            bind_registration_links(snapshot, registration)


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.documents = MemoryDocumentStore()
        self.services = create_services(self.manager, documents=self.documents)
        self.registration = getattr(self.services, "registration", None)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": False},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": False},
                    {"user_id": 3, "telegram_id": 103, "is_superadmin": False},
                    {"user_id": 4, "telegram_id": 104, "is_superadmin": True},
                    {"user_id": 5, "telegram_id": 105, "is_superadmin": False},
                ],
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 7, "code": "leaf", "name": "Коноха"},
                    {"village_id": 8, "code": "stone", "name": "Ива"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageAdmin), [{"user_id": 2, "village_id": 7}, {"user_id": 3, "village_id": 8}]
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 5).values(is_questionnaire_reviewer=True)
            )
            connection.execute(sa.insert(db.Clan).values(clan_id=11, name="Учиха"))
            connection.execute(sa.insert(db.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))

    async def submit(self, **values):
        self.assertIsNotNone(self.registration, "Registration use case must be composed in application services")
        payload = {
            "telegram_id": 101,
            "village_id": 7,
            "questionnaire_url": "https://t.me/questionnaires/11",
            "origin_post_urls": ["https://t.me/origins/1"],
            "submission_key": "registration-1",
        }
        payload.update(values)
        return await self.registration.submit(**payload)

    async def test_unapproved_user_cannot_start_or_upload_a_dossier(self):
        self.assertIsNotNone(self.registration, "Registration use case must be composed in application services")
        state = await self.services.identity.get_onboarding_state(telegram_id=101)
        self.assertEqual(state.state, "needs_registration")
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.start_import(telegram_id=101)
        self.assertEqual(self.documents.objects, {})

    async def test_submission_is_visible_only_to_owner_questionnaire_reviewers_and_superadmins(self):
        await self.services.administration.grant_questionnaire_reviewer(telegram_id=104, user_id=3)
        request = await self.submit()
        self.assertEqual(request.request_type, "character_registration")
        self.assertEqual(request.status, "pending")
        state = await self.registration.get_state(telegram_id=101)
        self.assertEqual(state.state, "pending")
        self.assertEqual(state.village_id, 7)
        self.assertEqual(
            (await self.services.identity.get_onboarding_state(telegram_id=101)).state, "registration_pending"
        )
        self.assertEqual(
            [row.request_id for row in await self.services.moderation.list_review_queue(telegram_id=103)],
            [request.request_id],
        )
        self.assertEqual(await self.services.moderation.list_review_queue(telegram_id=102), [])
        with self.assertRaises(AccessDeniedError):
            await self.services.requests.get_request(telegram_id=102, request_id=request.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_approval_unlocks_sources_without_creating_a_character_or_bonuses(self):
        request = await self.submit(clanless_bonus_kind="stats", origin_post_urls=["https://t.me/origins/21"])
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        state = await self.registration.get_state(telegram_id=101)
        self.assertEqual(state.state, "approved")
        self.assertEqual((await self.services.identity.get_onboarding_state(telegram_id=101)).state, "needs_dossier")
        draft = await self.services.dossiers.start_import(telegram_id=101)
        self.assertEqual(draft.payload["registration_request_id"], request.request_id)
        await self.services.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Тест")
        self.assertEqual(len(self.documents.objects), 1)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sql_count()).select_from(db.Character)).scalar_one(), 0)
            self.assertEqual(connection.execute(sa.select(sql_count()).select_from(db.CharacterStat)).scalar_one(), 0)

    async def test_questionnaire_reviewer_cannot_review_own_submission_but_superadmin_can(self):
        request = await self.submit(telegram_id=105)
        with self.assertRaises(AccessDeniedError):
            await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        await self.services.moderation.approve_request(telegram_id=104, request_id=request.request_id)
        self.assertEqual((await self.registration.get_state(telegram_id=105)).state, "approved")

    async def test_registration_requires_exactly_one_origin_post(self):
        for overrides in [
            {"origin_post_urls": []},
            {"clan_id": 11, "origin_post_urls": []},
            {"clanless_bonus_kind": "stats", "origin_post_urls": []},
            {"clan_id": 11, "clanless_bonus_kind": "stats", "origin_post_urls": ["https://t.me/origins/1"]},
            {"questionnaire_url": "javascript:alert(1)"},
            {"origin_post_urls": ["https://t.me/origins/1", "https://t.me/origins/2"]},
        ]:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ApplicationValidationError):
                    await self.submit(**overrides)
        request = await self.submit()
        self.assertEqual(request.payload["origin_post_urls"], ["https://t.me/origins/1"])

    async def test_rejected_registration_can_be_resubmitted_but_cannot_unlock_import(self):
        request = await self.submit()
        await self.services.moderation.reject_request(
            telegram_id=105, request_id=request.request_id, reason="Дополните анкету"
        )
        state = await self.registration.get_state(telegram_id=101)
        self.assertEqual(state.state, "needs_registration")
        self.assertEqual(state.decision_comment, "Дополните анкету")
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.start_import(telegram_id=101)
        replacement = await self.submit(submission_key="registration-2")
        self.assertNotEqual(replacement.request_id, request.request_id)

    async def test_submission_retry_is_idempotent_and_second_pending_request_is_blocked(self):
        request = await self.submit()
        self.assertEqual((await self.submit()).request_id, request.request_id)
        with self.assertRaises(ConflictError):
            await self.submit(submission_key="another-key")

    async def test_replacement_request_invalidates_old_draft_before_object_storage(self):
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        draft = await self.services.dossiers.start_import(telegram_id=101)
        await self.submit(submission_key="replacement")
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Тест")
        self.assertEqual(self.documents.objects, {})

    async def test_approved_registration_cannot_be_reused_after_its_character_dies(self):
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=21,
                    user_id=1,
                    name="Прошлый",
                    status="dead",
                    is_active=False,
                    registration_request_id=request.request_id,
                )
            )
        self.assertEqual((await self.registration.get_state(telegram_id=101)).state, "needs_registration")
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.start_import(telegram_id=101)

    async def test_registration_review_cannot_carry_gameplay_effects(self):
        request = await self.submit()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=21, user_id=1, name="Прошлый", status="dead", is_active=False, village_id=7
                )
            )
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=21, balance_ryo=0))
        with self.assertRaises(ApplicationValidationError):
            await self.services.moderation.save_review_draft(
                telegram_id=105,
                request_id=request.request_id,
                effects=[{"kind": "wallet", "character_id": 21, "amount_ryo": 5}],
            )

    async def test_questionnaire_notifies_only_active_questionnaire_reviewers(self):
        await self.services.administration.grant_questionnaire_reviewer(telegram_id=104, user_id=3)
        await self.services.administration.block_user(telegram_id=104, user_id=3)
        request = await self.submit()
        with self.manager.engine.connect() as connection:
            event = (
                connection.execute(
                    sa.select(db.NotificationOutbox).where(db.NotificationOutbox.request_id == request.request_id)
                )
                .mappings()
                .one()
            )
        self.assertEqual(event["recipient_user_id"], 5)
        self.assertEqual(event["event_type"], "questionnaire_submitted")
        self.assertIn(request.payload["questionnaire_url"], event["payload"]["text"])

        (job,) = await self.services.notifications.claim_batch()
        await self.services.administration.revoke_questionnaire_reviewer(telegram_id=104, user_id=5)
        with self.assertRaises(AccessDeniedError):
            await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        sender = AsyncMock()
        self.assertFalse(await self.services.notifications.deliver(job, sender))
        sender.assert_not_awaited()

    async def test_only_superadmin_can_grant_the_questionnaire_role(self):
        for telegram_id in (101, 102, 105):
            with self.assertRaises(AccessDeniedError):
                await self.services.administration.grant_questionnaire_reviewer(telegram_id=telegram_id, user_id=1)

    async def imported_character(self, **registration_values):
        registration = await self.submit(**registration_values)
        await self.services.moderation.approve_request(telegram_id=105, request_id=registration.request_id)
        draft = await self.services.dossiers.start_import(telegram_id=101)
        draft = await self.services.dossiers.add_source(
            telegram_id=101, draft_id=draft.draft_id, text="Имя: Новый персонаж\nРанг: Генин"
        )
        draft = await self.services.dossiers.parse_source(telegram_id=101, draft_id=draft.draft_id)
        request = await self.services.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        return registration, request

    async def test_actual_import_copies_approved_links_and_consumes_permission_once(self):
        registration, request = await self.imported_character()
        self.assertEqual(request.registration_request_id, registration.request_id)
        result = await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            character = connection.execute(sa.select(db.Character)).mappings().one()
        self.assertEqual(character["registration_request_id"], registration.request_id)
        self.assertEqual(character["questionnaire_url"], "https://t.me/questionnaires/11")
        self.assertEqual(character["origin_post_urls"], ["https://t.me/origins/1"])
        self.assertEqual(character["character_id"], result.result_character_id)
        self.assertEqual((await self.registration.get_state(telegram_id=101)).state, "needs_registration")

    async def test_registration_review_does_not_grant_dossier_or_village_access(self):
        registration, request = await self.imported_character()
        with self.assertRaises(AccessDeniedError):
            await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        self.assertEqual(
            [row.request_id for row in await self.services.moderation.list_review_queue(telegram_id=105)],
            [],
        )
        with self.manager.engine.connect() as connection:
            recipients = list(
                connection.execute(
                    sa.select(db.NotificationOutbox.recipient_user_id).where(
                        db.NotificationOutbox.request_id == request.request_id
                    )
                ).scalars()
            )
        self.assertEqual(recipients, [2])
        approved = await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.services.character_queries.get_dossier(
                telegram_id=105, character_id=approved.result_character_id
            )
        with self.assertRaises(AccessDeniedError):
            await self.services.villages.get_admin_details(telegram_id=105, village_id=7)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).values(village_id=8))
        for telegram_id in (102, 103):
            with self.assertRaises(AccessDeniedError):
                await self.services.requests.get_request(telegram_id=telegram_id, request_id=registration.request_id)
        self.assertEqual(
            (await self.services.requests.get_request(telegram_id=105, request_id=registration.request_id)).village_id,
            7,
        )

    async def test_review_cannot_switch_dossier_to_an_unapproved_village_or_clan(self):
        _, request = await self.imported_character()
        review = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        candidate = dict(review.snapshot)
        candidate["profile"] = {**candidate["profile"], "clan": "Учиха"}
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=candidate
        )
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("происхождением" in item for item in preview.issues))
        with self.assertRaises(ConflictError):
            await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sql_count()).select_from(db.Character)).scalar_one(), 0)

    async def test_reviewer_can_confirm_an_origin_clan_correction_without_rewriting_registration(self):
        registration, request = await self.imported_character(clanless_bonus_kind="stats")
        moderation = self.services.moderation
        review = await moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        candidate = {**review.snapshot, "profile": {**review.snapshot["profile"], "clan": "Учиха"}}
        draft = await moderation.save_review_draft(telegram_id=102, request_id=request.request_id, snapshot=candidate)
        with self.assertRaises(AccessDeniedError):
            await moderation.confirm_import_clan(
                telegram_id=103, request_id=request.request_id, expected_revision=draft.revision
            )
        await moderation.confirm_import_clan(
            telegram_id=102, request_id=request.request_id, expected_revision=draft.revision
        )
        corrected = await moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(corrected.can_approve, corrected.issues)
        await moderation.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            character = connection.execute(sa.select(db.Character)).mappings().one()
            origin = connection.execute(sa.select(db.CharacterRegistrationRequestDetail)).mappings().one()
            accepted = connection.scalar(
                sa.select(db.ApprovedDossier.snapshot).where(db.ApprovedDossier.request_id == request.request_id)
            )
        self.assertEqual((11, registration.request_id), (character["clan_id"], character["registration_request_id"]))
        self.assertEqual((None, "stats"), (origin["clan_id"], origin["clanless_bonus_kind"]))
        self.assertEqual(11, accepted["registration_clan_correction"]["clan_id"])

    async def test_occupied_role_blocks_approval_and_projects_for_its_current_member(self):
        role_id = 90
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.Clan).values(
                    clan_id=role_id,
                    name="Кулак Раканкен",
                    affiliation_kind="role",
                    role_capacity=1,
                    bonuses="+2 к урону Тайдзюцу",
                )
            )
        _, request = await self.imported_character(clan_id=role_id)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.Character).values(
                    character_id=30,
                    user_id=3,
                    name="Первый боец",
                    village_id=8,
                    clan_id=role_id,
                    status="active",
                    is_active=True,
                )
            )
        dossier = await self.services.character_queries.get_dossier(
            telegram_id=103, character_id=30, sections=("features",)
        )
        self.assertIn("Особенности роли «Кулак Раканкен»", str(dossier.sections["features"]))
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("заняты" in issue for issue in preview.issues))
        with self.assertRaises(ConflictError):
            await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_other_users_permission_cannot_authorize_a_forged_upload_draft(self):
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        with self.manager.engine.begin() as connection:
            identifier = connection.execute(
                sa.insert(db.WorkflowDraft)
                .values(
                    owner_user_id=2,
                    draft_kind="import",
                    step="collecting",
                    payload={"registration_request_id": request.request_id, "source_ids": []},
                )
                .returning(db.WorkflowDraft.draft_id)
            ).scalar_one()
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.add_source(telegram_id=102, draft_id=identifier, text="Имя: Чужой")
        self.assertEqual(self.documents.objects, {})

    async def test_new_approved_documents_replace_an_old_draft_without_deleting_sources(self):
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        old = await self.services.dossiers.start_import(telegram_id=101)
        await self.services.dossiers.add_source(telegram_id=101, draft_id=old.draft_id, text="Имя: Первый")
        second = await self.submit(submission_key="replacement", questionnaire_url="https://t.me/questionnaires/22")
        await self.services.moderation.approve_request(telegram_id=105, request_id=second.request_id)
        new = await self.services.dossiers.start_import(telegram_id=101)
        self.assertNotEqual(new.draft_id, old.draft_id)
        self.assertEqual(new.payload["registration_request_id"], second.request_id)
        self.assertEqual(new.payload["source_ids"], [])
        self.assertEqual(len(self.documents.objects), 1)

    async def test_cancelled_documents_allow_resubmission_but_not_import(self):
        request = await self.submit()
        await self.services.requests.cancel_request(telegram_id=101, request_id=request.request_id)
        self.assertEqual((await self.registration.get_state(telegram_id=101)).state, "needs_registration")
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.start_import(telegram_id=101)

    async def test_dossier_cannot_replace_approved_questionnaire_link(self):
        request = await self.submit()
        await self.services.moderation.approve_request(telegram_id=105, request_id=request.request_id)
        draft = await self.services.dossiers.start_import(telegram_id=101)
        draft = await self.services.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Тест")
        draft = await self.services.dossiers.parse_source(telegram_id=101, draft_id=draft.draft_id)
        snapshot = draft.payload["snapshot"]
        snapshot["profile"]["questionnaire_url"] = "https://t.me/questionnaires/99"
        with self.assertRaises(ApplicationValidationError):
            await self.services.dossiers.update_draft(telegram_id=101, draft_id=draft.draft_id, snapshot=snapshot)
