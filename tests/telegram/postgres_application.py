"""Telegram dialogs through production services on an explicit disposable PostgreSQL DB."""

import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import sqlalchemy as sa
import structlog

from sw_bot.application.operations import OperationFactory
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.database.config import DBConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.integrations.files.minio import MinioDocumentStore
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.handlers import application
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import approve_registration

DSN = os.environ.get("SW_TEST_POSTGRES_DSN")


class TelegramMessage:
    def __init__(self, telegram_id):
        self.from_user = SimpleNamespace(id=telegram_id, username=None, first_name="Игрок", last_name=None)
        self.chat = SimpleNamespace(id=telegram_id, type="private")
        self.text = None
        self.document = None
        self.answers = []
        self.documents = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))

    async def answer_document(self, document, **kwargs):
        self.documents.append((document, kwargs))

    def button(self, title, *, prefix=False):
        for _, kwargs in reversed(self.answers):
            markup = kwargs.get("reply_markup")
            for row in getattr(markup, "inline_keyboard", []):
                for button in row:
                    if button.text.startswith(title) if prefix else button.text == title:
                        return button.callback_data
        raise AssertionError(
            f"No visible button {title!r}; last response: {self.answers[-1][0] if self.answers else '(none)'}"
        )


class TelegramCallback:
    def __init__(self, message, data):
        self.message, self.from_user, self.data = message, message.from_user, data
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


@unittest.skipUnless(DSN, "requires SW_TEST_POSTGRES_DSN pointing to a disposable migrated database")
class TelegramPostgresApplicationTests(unittest.IsolatedAsyncioTestCase):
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
        self.manager = PostgresConnectionManager(config, None, structlog.get_logger("telegram_ui_test"))
        self.addAsyncCleanup(self.manager.shutdown)
        self.suffix = uuid4().hex[:12]
        self.directory = Path("dist/telegram-v1/ui") / self.suffix
        documents = MemoryDocumentStore()
        if os.getenv("SW_TEST_MINIO_ENDPOINT"):
            documents = MinioDocumentStore(
                endpoint=os.environ["SW_TEST_MINIO_ENDPOINT"],
                access_key=os.environ["SW_TEST_MINIO_ACCESS_KEY"],
                secret_key=os.environ["SW_TEST_MINIO_SECRET_KEY"],
                bucket=os.environ["SW_TEST_MINIO_BUCKET"],
                secure=os.getenv("SW_TEST_MINIO_SECURE", "false").lower() == "true",
            )
            self.addAsyncCleanup(documents.aclose)
            await documents.initialize()
        self.services = create_services(self.manager, documents=documents)
        self.addCleanup(self.cleanup_directory)
        self.player_tg = int(uuid4().hex[:12], 16)
        self.admin_tg = self.player_tg + 1
        self.super_tg = self.player_tg + 2
        self.player = TelegramMessage(self.player_tg)
        self.admin = TelegramMessage(self.admin_tg)
        await application.show_start(self.player, self.services)
        admin = await self.services.identity.ensure_user(telegram_id=self.admin_tg)
        await self.services.administration.bootstrap_superadmin(telegram_id=self.super_tg)
        async with self.manager.transaction() as connection:
            self.village_id = (
                await connection.execute(
                    sa.insert(db.Village)
                    .values(code=f"ui_{self.suffix}", name=f"Деревня UI {self.suffix}")
                    .returning(db.Village.village_id)
                )
            ).scalar_one()
        await self.services.administration.grant_village_admin(
            telegram_id=self.super_tg, user_id=admin.user_id, village_id=self.village_id
        )
        await application.show_start(self.admin, self.services)

    def cleanup_directory(self):
        directory = self.directory.resolve()
        if directory.exists():
            if not directory.is_relative_to(Path("dist/telegram-v1/ui").resolve()):
                raise AssertionError("Unsafe source cleanup directory")
            shutil.rmtree(directory)

    async def tap(self, message, title, *, prefix=False):
        query = TelegramCallback(message, message.button(title, prefix=prefix))
        await application.on_callback(query, self.services)
        self.assertFalse(any(kwargs.get("show_alert") for _, kwargs in query.answers), query.answers)

    async def text(self, message, text):
        message.text = text
        await application.on_message(message, self.services)

    async def review(self, request_id):
        await self.text(self.admin, "Администрирование")
        await self.tap(self.admin, "Очередь заявок")
        await self.tap(self.admin, f"№{request_id} ·", prefix=True)

    async def test_complete_import_catalog_review_read_and_post_reward_dialogs(self):
        reviewer_telegram_id = self.super_tg + 1
        questionnaire_reviewer = await self.services.identity.ensure_user(telegram_id=reviewer_telegram_id)
        await self.services.administration.grant_questionnaire_reviewer(
            telegram_id=self.super_tg, user_id=questionnaire_reviewer.user_id
        )
        await approve_registration(
            OperationFactory(self.manager),
            telegram_id=self.player_tg,
            reviewer_telegram_id=reviewer_telegram_id,
            village_id=self.village_id,
        )
        await application.show_start(self.player, self.services)
        social_name = f"Приём UI {self.suffix}"
        source = (
            f"ИМЯ: Герой UI {self.suffix}\nВозраст: 14 лет\nРост: 170 см\nВес: 58 кг\n"
            f"Деревня: Деревня UI {self.suffix}\nРанг: Генин\nКошелёк: 100 рё\n"
            "СПОСОБНОСТИ И КЛАСС\nСоциальные техники:\n"
            f"• {social_name} — (Атакующая)\nЭффект: проверка импорта.\n"
            "ТАЛАНТЫ\n• Чакра: 60\nРЕПУТАЦИЯ И СТАТИСТИКА\n"
            "Статистика боёв: 1 победа — 0 поражений\nСтатистика миссий:\n• D: выполнено 2 | провалено 0\n"
            "УНИКАЛЬНЫЕ ТАЛАНТЫ И ТРАВМЫ\n• Особенность UI — сохранённое описание."
        )
        await self.tap(self.player, "Загрузить досье")
        await self.text(self.player, source)
        await self.tap(self.player, "Готово")
        await self.tap(self.player, "Отправить на проверку")
        await self.tap(self.player, "Открыть заявку")
        request = next(
            row
            for row in await self.services.requests.list_my_requests(telegram_id=self.player_tg)
            if row.request_type == "character_profile"
        )
        await self.review(request.request_id)
        await self.tap(self.admin, "Справочники")
        await self.tap(self.admin, f"Социальная техника · {social_name}", prefix=True)
        await self.tap(self.admin, "Добавить новую технику")
        await self.tap(self.admin, "Нет")
        await self.tap(self.admin, "Применить к 1 вхожд.")
        await self.tap(self.admin, "К рассмотрению")
        await self.tap(self.admin, "Одобрить показанный результат")
        approved = await self.services.requests.get_request(telegram_id=self.player_tg, request_id=request.request_id)
        self.assertEqual(approved.status, "approved")
        character_id = approved.result_character_id
        self.assertIsNotNone(character_id)
        await self.text(self.player, "Мой персонаж")
        for section, title in DOSSIER_CATEGORIES.items():
            await self.text(self.player, "Мой персонаж")
            await self.tap(self.player, title)
            self.assertIn(title, self.player.answers[-1][0], section)
        await self.text(self.player, "Мои заявки")
        await self.tap(self.player, f"№{request.request_id} ·", prefix=True)
        await self.tap(self.player, "Исходные документы")
        self.assertEqual(self.player.documents[-1][0].data, source.encode())
        await self.text(self.player, "Мой персонаж")
        await self.tap(self.player, "Посты")
        await self.tap(self.player, "Добавить пост")
        await self.tap(self.player, "Одиночный")
        url = f"https://example.org/ui/{self.suffix}"
        await self.text(self.player, url)
        await self.tap(self.player, "Отправить пост")
        post = next(
            row
            for row in await self.services.requests.list_my_requests(telegram_id=self.player_tg)
            if row.request_type == "post"
        )
        await self.review(post.request_id)
        await self.tap(self.admin, "Изменить итог")
        await self.tap(self.admin, "Рё")
        await self.text(self.admin, "+25")
        await self.tap(self.admin, "Предпросмотр и отправка")
        await self.tap(self.admin, "Одобрить показанный результат")
        wallet = await self.services.character_queries.get_wallet(telegram_id=self.player_tg, character_id=character_id)
        self.assertEqual(wallet["balance_ryo"], 125)
        ledger = await self.services.character_queries.list_wallet_transactions(
            telegram_id=self.player_tg, character_id=character_id
        )
        self.assertEqual(sorted(row["amount_ryo"] for row in ledger), [25, 100])
        actor = await self.services.identity.get_actor(telegram_id=self.player_tg)
        async with self.manager.transaction() as connection:
            count = (
                await connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.NotificationOutbox)
                    .where(db.NotificationOutbox.recipient_user_id == actor.user_id)
                )
            ).scalar_one()
        self.assertGreaterEqual(count, 2)
        await self.text(self.player, "Мой персонаж")
        await self.tap(self.player, "Изменить досье")
        await self.tap(self.player, "Заполнить по кнопкам")
        await self.tap(self.player, "Анкета")
        await self.tap(self.player, "Возраст")
        await self.text(self.player, "16")
        await self.tap(self.player, "Предпросмотр и отправка")
        await self.tap(self.player, "Отправить заявку")
        profile_request = next(
            row
            for row in await self.services.requests.list_my_requests(telegram_id=self.player_tg)
            if row.status == "pending"
        )
        await self.review(profile_request.request_id)
        await self.tap(self.admin, "Одобрить показанный результат")
        dossier = await self.services.character_queries.get_dossier(
            telegram_id=self.player_tg, character_id=character_id
        )
        self.assertEqual(dossier.sections["profile"]["age"], 16)
        await self.text(self.admin, "Администрирование")
        await self.tap(self.admin, "Персонажи")
        await self.tap(self.admin, f"Герой UI {self.suffix}", prefix=True)
        await self.tap(self.admin, "Изменить досье")
        await self.tap(self.admin, "Заполнить по кнопкам")
        await self.tap(self.admin, "Ранг, клан и статус")
        await self.tap(self.admin, "Ранг")
        await self.tap(self.admin, "Чунин")
        await self.tap(self.admin, "Предпросмотр и отправка")
        self.assertIn("Чунин", self.admin.answers[-1][0])
        await self.tap(self.admin, "Отправить заявку")
        rank_request = next(
            row
            for row in await self.services.requests.list_my_requests(telegram_id=self.admin_tg)
            if row.status == "pending"
        )
        await self.review(rank_request.request_id)
        await self.tap(self.admin, "Одобрить показанный результат")
        dossier = await self.services.character_queries.get_dossier(
            telegram_id=self.player_tg, character_id=character_id
        )
        self.assertEqual(dossier.sections["profile"]["rank"], "Чунин")
        self.assertTrue(
            all(
                kwargs.get("parse_mode") is None
                for message in (self.player, self.admin)
                for _, kwargs in message.answers
            )
        )


if __name__ == "__main__":
    unittest.main()
