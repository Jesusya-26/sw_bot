import asyncio
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import sqlalchemy as sa
from aiogram import Bot
from aiogram.types import Update

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import DossierImport, DossierSource, Rank, TelegramUser, Village
from sw_bot.interfaces.telegram.context import BotContext
from sw_bot.interfaces.telegram.editor.fields import COLLECTIONS
from sw_bot.interfaces.telegram.factory import create_dispatcher
from sw_bot.interfaces.telegram.handlers.imports import begin_import, handle_import_callback, handle_import_message
from sw_bot.modules.conversations.service import ConversationService
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.identity.service import IdentityService
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class Message:
    def __init__(self, text=None, *, document=None):
        self.text, self.document = text, document
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))


class ImportFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.directory = Path("dist").resolve() / "import-flow-tests" / uuid4().hex
        self.directory.mkdir(parents=True)
        self.addCleanup(self.cleanup_directory)
        operations = OperationFactory(self.manager)
        self.store = MemoryDocumentStore()
        self.services = SimpleNamespace(
            dossiers=DossierImportService(operations, self.store),
            conversations=ConversationService(operations),
            identity=IdentityService(operations),
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(user_id=1, telegram_id=101))
            connection.execute(sa.insert(TelegramUser).values(user_id=2, telegram_id=102, is_superadmin=True))
            connection.execute(sa.insert(Village).values(village_id=7, code="konoha", name="Коноха"))
            connection.execute(sa.insert(Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            seed_approved_registration(connection, owner_user_id=1, village_id=7, reviewer_user_id=2)

    def cleanup_directory(self):
        if not self.directory.resolve().is_relative_to(Path("dist").resolve()):
            raise AssertionError("Unsafe cleanup directory")
        shutil.rmtree(self.directory)

    async def draft(self):
        return await self.services.dossiers.get_draft(telegram_id=101)

    async def send(self, text):
        message = Message(text)
        conversation = await self.services.conversations.get(telegram_id=101)
        self.assertTrue(await handle_import_message(message, self.services, 101, conversation))
        return message

    async def prepared(self):
        await begin_import(Message(), self.services, 101)
        await self.send("ИМЯ: Куби\nДеревня: Коноха\nРанг: Генин")
        await self.send("Готово")
        return await self.draft()

    async def test_multiple_messages_are_preserved_and_submission_is_explicit(self):
        await begin_import(Message(), self.services, 101)
        await self.send("ИМЯ: Куби\nДеревня: Коноха\nРанг: Генин")
        await self.send("ТАЛАНТЫ\n• Чакра: 60")
        await self.send("Готово")
        draft = await self.draft()
        self.assertEqual(draft.payload["snapshot"]["profile"]["name"], "Куби")
        self.assertEqual(draft.payload["snapshot"]["stats"][0]["base"], "60")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.count()).select_from(DossierSource)).scalar_one(), 2)
            self.assertEqual(connection.execute(sa.select(sa.func.count()).select_from(DossierImport)).scalar_one(), 0)
        message = Message()
        self.assertTrue(
            await handle_import_callback(
                message, self.services, 101, "isubmit", [str(draft.draft_id), str(draft.version)]
            )
        )
        self.assertTrue(any("отправлен" in text.lower() for text, _ in message.answers))
        self.assertTrue(
            message.answers[-1][1]["reply_markup"].inline_keyboard[0][0].callback_data.startswith("sw:req:")
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.count()).select_from(DossierImport)).scalar_one(), 1)
        self.assertTrue(all(kwargs.get("parse_mode") is None for _, kwargs in message.answers))

    async def test_stale_confirmation_cannot_submit_newer_draft(self):
        draft = await self.prepared()
        updated = await self.services.dossiers.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={"profile": {"name": "Новое имя"}},
            expected_revision=draft.version,
        )
        self.assertGreater(updated.version, draft.version)
        with self.assertRaises(ConflictError):
            await handle_import_callback(
                Message(), self.services, 101, "isubmit", [str(draft.draft_id), str(draft.version)]
            )
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.count()).select_from(DossierImport)).scalar_one(), 0)

    async def test_empty_list_markers_in_collected_text_do_not_create_items(self):
        await begin_import(Message(), self.services, 101)
        await self.send("ИМЯ: Куби\r\nИнвентарь\r\nС собой:\r\n•\u00a0")
        await self.send("• Кунай ×2 (6)\n\t•\n*\n-")
        draft = await self.draft()
        await handle_import_callback(Message(), self.services, 101, "iparse", [str(draft.draft_id), str(draft.version)])
        inventory = (await self.draft()).payload["snapshot"]["inventory"]
        self.assertEqual([(item["name"], item["unit_weight"]) for item in inventory], [("Кунай", "3")])

    async def test_dispatcher_keeps_rapid_dossier_fragments_and_done_in_order(self):
        await begin_import(Message(), self.services, 101)
        logger = Mock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock())
        logger.bind.return_value = logger
        runtime = SimpleNamespace(services=self.services, logger=logger, connection_manager=self.manager)
        dispatcher = create_dispatcher(BotContext(config=Mock(), runtime=runtime, metrics=Mock()))
        self.addAsyncCleanup(dispatcher.fsm.close)
        first_text = "ИМЯ: Куби\nДеревня: Коноха\nРанг: Генин"
        uploading = asyncio.Event()
        release_upload = asyncio.Event()
        put = self.store.put

        async def hold_first_upload(content, filename):
            if content == first_text.encode("utf-8"):
                uploading.set()
                await release_upload.wait()
            return await put(content, filename)

        async with Bot("12345:test") as bot:

            async def feed(update_id, text):
                update = Update.model_validate(
                    {
                        "update_id": update_id,
                        "message": {
                            "message_id": update_id,
                            "date": 0,
                            "chat": {"id": 101, "type": "private"},
                            "from": {"id": 101, "first_name": "Test", "is_bot": False},
                            "text": text,
                        },
                    }
                )
                await dispatcher.feed_update(bot, update)

            with (
                patch.object(bot.session, "make_request", new_callable=AsyncMock),
                patch.object(self.store, "put", side_effect=hold_first_upload),
            ):
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(feed(1, first_text))
                    await asyncio.wait_for(uploading.wait(), timeout=10)
                    second = tasks.create_task(feed(2, "ТАЛАНТЫ\n• Чакра: 60"))
                    await asyncio.wait({second}, timeout=0.25)
                    tasks.create_task(feed(3, "  ГоТоВо  "))
                    release_upload.set()

        payload = (await self.draft()).payload
        self.assertEqual(len(payload["source_ids"]), 2)
        self.assertEqual(payload["snapshot"]["profile"]["name"], "Куби")
        self.assertEqual(payload["snapshot"]["stats"][0]["base"], "60")
        logger.awarning.assert_not_awaited()
        logger.aerror.assert_not_awaited()

    async def test_field_correction_and_guided_feature_add_remove_persist(self):
        draft = await self.prepared()
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        age_index = next(index for index, field in enumerate(fields) if field.path == "profile.age")
        await handle_import_callback(
            Message(), self.services, 101, "ifield", [str(draft.draft_id), str(draft.version), str(age_index)]
        )
        await self.send("14")
        draft = await self.draft()
        self.assertEqual(draft.payload["snapshot"]["profile"]["age"], 14)
        await handle_import_callback(
            Message(), self.services, 101, "iadd", [str(draft.draft_id), str(draft.version), "3"]
        )
        for text in ("Новая печать", "Печать", "Описание печати", "да"):
            await self.send(text)
        draft = await self.draft()
        self.assertEqual(draft.payload["snapshot"]["features"][0]["name"], "Новая печать")
        self.assertEqual(draft.payload["snapshot"]["features"][0]["feature_type"], "seal")
        await handle_import_callback(
            Message(), self.services, 101, "iremove", [str(draft.draft_id), str(draft.version), "3", "0"]
        )
        self.assertEqual((await self.draft()).payload["snapshot"]["features"], [])

    async def test_unrelated_form_is_not_consumed_and_malformed_button_is_rejected(self):
        self.assertFalse(
            await handle_import_message(Message("anything"), self.services, 101, SimpleNamespace(step="post_url"))
        )
        self.assertFalse(await handle_import_callback(Message(), self.services, 101, "unknown", []))
        with self.assertRaises(ValueError):
            await handle_import_callback(Message(), self.services, 101, "iview", ["-1"])

    async def test_previous_choice_button_cannot_answer_a_different_field(self):
        draft = await self.prepared()
        snapshot = draft.payload["snapshot"]
        snapshot["features"] = [{"name": "Печать", "feature_type": "seal"}]
        draft = await self.services.dossiers.update_draft(
            telegram_id=101, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.version
        )
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        village_index = next(index for index, field in enumerate(fields) if field.path == "profile.village")
        feature_index = next(index for index, field in enumerate(fields) if field.path == "features.0.feature_type")
        old_message = Message()
        await handle_import_callback(
            old_message, self.services, 101, "ifield", [str(draft.draft_id), str(draft.version), str(village_index)]
        )
        callback = old_message.answers[-1][1]["reply_markup"].inline_keyboard[0][0].callback_data.split(":")
        await handle_import_callback(
            Message(), self.services, 101, "ifield", [str(draft.draft_id), str(draft.version), str(feature_index)]
        )
        with self.assertRaises(ConflictError):
            await handle_import_callback(Message(), self.services, 101, callback[1], callback[2:])
        self.assertEqual((await self.draft()).payload["snapshot"]["features"][0]["feature_type"], "seal")

    async def test_supported_file_is_saved_and_oversized_file_is_rejected_before_download(self):
        await begin_import(Message(), self.services, 101)

        class Bot:
            async def download(self, _document, *, destination):
                destination.write("ИМЯ: Из файла".encode("utf-8"))

        message = Message(document=SimpleNamespace(file_name="досье.txt", file_size=100))
        message.bot = Bot()
        conversation = await self.services.conversations.get(telegram_id=101)
        self.assertTrue(await handle_import_message(message, self.services, 101, conversation))
        self.assertEqual(len((await self.draft()).payload["source_ids"]), 1)
        message = Message(document=SimpleNamespace(file_name="досье.pdf", file_size=10 * 1024 * 1024 + 1))
        conversation = await self.services.conversations.get(telegram_id=101)
        with self.assertRaises(ValueError):
            await handle_import_message(message, self.services, 101, conversation)

    async def test_guided_modification_can_be_added_and_removed_without_json(self):
        draft = await self.prepared()
        snapshot = draft.payload["snapshot"]
        snapshot["inventory"] = [{"key": "x", "name": "Кунай", "quantity": "1", "location": "carried"}]
        draft = await self.services.dossiers.update_draft(
            telegram_id=101, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.version
        )
        await handle_import_callback(
            Message(), self.services, 101, "imodtarget", [str(draft.draft_id), str(draft.version), "0"]
        )
        for text in ("Техника", "Печать", "Описание", "Куби"):
            await self.send(text)
        draft = await self.draft()
        modification = draft.payload["snapshot"]["inventory"][0]["modifications"][0]
        self.assertEqual(modification["modification_type"], "seal")
        self.assertEqual(modification["author"], "Куби")
        await handle_import_callback(
            Message(), self.services, 101, "iremove", [str(draft.draft_id), str(draft.version), "8", "0", "0"]
        )
        self.assertEqual((await self.draft()).payload["snapshot"]["inventory"][0]["modifications"], [])

    def test_collection_callbacks_keep_original_indices_when_genomes_are_added(self):
        self.assertEqual(
            (
                "stats",
                "classes",
                "elements",
                "features",
                "reputations",
                "techniques",
                "inventory",
                "mission_statistics",
                "modifications",
            ),
            tuple(section for section, _, _ in COLLECTIONS[:9]),
        )
        self.assertEqual("genomes", COLLECTIONS[9][0])

    async def test_guided_genome_add_and_remove_use_appended_collection_callback(self):
        draft = await self.prepared()
        await handle_import_callback(
            Message(), self.services, 101, "iadd", [str(draft.draft_id), str(draft.version), "9"]
        )
        await self.send("Шаринган")
        await self.send("2 томоэ")
        draft = await self.draft()
        self.assertEqual([{"name": "Шаринган", "stage": "2 томоэ"}], draft.payload["snapshot"]["genomes"])
        await handle_import_callback(
            Message(), self.services, 101, "iremove", [str(draft.draft_id), str(draft.version), "9", "0"]
        )
        self.assertEqual([], (await self.draft()).payload["snapshot"]["genomes"])

    async def test_text_upload_keeps_original_whitespace_in_stored_source(self):
        await begin_import(Message(), self.services, 101)
        original = "\n  ИМЯ: Куби\n\tБиография: текст с пробелами  \n\n"
        await self.send(original)
        with self.manager.engine.connect() as connection:
            key = connection.execute(sa.select(DossierSource.storage_key)).scalar_one()
        self.assertEqual(await self.store.read(key), original.encode("utf-8"))

    async def test_instance_extension_and_feature_choice_need_no_json_or_database_ids(self):
        draft = await self.prepared()
        snapshot = draft.payload["snapshot"]
        snapshot["inventory"] = [{"key": "kunai", "name": "Кунай", "quantity": "1", "location": "carried"}]
        snapshot["features"] = [{"name": "Особый талант", "feature_type": "unique_talent"}]
        draft = await self.services.dossiers.update_draft(
            telegram_id=101, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.version
        )
        old_revision = draft.version
        await handle_import_callback(
            Message(), self.services, 101, "iext", [str(draft.draft_id), str(draft.version), "0", "0"]
        )
        draft = await self.draft()
        self.assertEqual(draft.payload["snapshot"]["schema_version"], 2)
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        field_index = next(
            index
            for index, field in enumerate(fields)
            if field.path == "inventory.0.sealing_profile.source_feature_key"
        )
        message = Message()
        await handle_import_callback(
            message, self.services, 101, "ifield", [str(draft.draft_id), str(draft.version), str(field_index)]
        )
        self.assertIn("Особый талант", str(message.answers[-1][1]["reply_markup"]))
        await self.send("Особый талант")
        snapshot = (await self.draft()).payload["snapshot"]
        self.assertEqual(
            snapshot["inventory"][0]["sealing_profile"]["source_feature_key"], snapshot["features"][0]["key"]
        )
        self.assertIsNone(snapshot["inventory"][0]["is_container"])
        with self.assertRaises(ConflictError):
            await handle_import_callback(
                Message(), self.services, 101, "iext", [str(draft.draft_id), str(old_revision), "0", "0"]
            )

    async def test_collection_menus_and_empty_sections_offer_a_return_to_preview(self):
        draft = await self.prepared()
        for action, selection in (
            ("iadd", []),
            ("iremove", []),
            ("iremove", ["3"]),
            ("iremove", ["8"]),
            ("iadd", ["8"]),
            ("iext", []),
        ):
            with self.subTest(action=action, selection=selection):
                message = Message()
                await handle_import_callback(
                    message, self.services, 101, action, [str(draft.draft_id), str(draft.version), *selection]
                )
                text, kwargs = message.answers[-1]
                callbacks = [button.callback_data for row in kwargs["reply_markup"].inline_keyboard for button in row]
                self.assertIn(f"sw:iview:{draft.draft_id}", callbacks)
                self.assertTrue(any(entity.type == "bold" for entity in kwargs["entities"]))
                self.assertTrue(text.strip())

    async def test_field_prompt_displays_current_labels_while_preserving_canonical_choices(self):
        draft = await self.prepared()
        snapshot = draft.payload["snapshot"]
        snapshot["features"] = [{"name": "<b>Печать & 🐱</b>", "feature_type": "seal", "is_active": True}]
        draft = await self.services.dossiers.update_draft(
            telegram_id=101, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.version
        )
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        for path, current, canonical in (
            ("features.0.feature_type", "Печать", "seal"),
            ("features.0.is_active", "Да", "да"),
        ):
            with self.subTest(path=path):
                index = next(index for index, field in enumerate(fields) if field.path == path)
                message = Message()
                await handle_import_callback(
                    message, self.services, 101, "ifield", [str(draft.draft_id), str(draft.version), str(index)]
                )
                text, kwargs = message.answers[-1]
                self.assertIn(f"Текущее значение: {current}", text)
                self.assertIn("«—»", text)
                conversation = await self.services.conversations.get(telegram_id=101)
                self.assertIn([current, canonical], conversation.payload["choices"])
                self.assertIsNone(kwargs["parse_mode"])

    async def test_adding_sources_warns_about_reset_and_can_return_to_existing_preview(self):
        draft = await self.prepared()
        message = Message()
        await handle_import_callback(message, self.services, 101, "icollect", [str(draft.draft_id), str(draft.version)])
        text, kwargs = message.answers[-1]
        self.assertIn("заново", text)
        self.assertIn("исправлен", text)
        self.assertIn("Готово", text)
        callbacks = [button.callback_data for row in kwargs["reply_markup"].inline_keyboard for button in row]
        self.assertIn(f"sw:iview:{draft.draft_id}", callbacks)
        conversation = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(conversation.step, "import_collect")


if __name__ == "__main__":
    unittest.main()
