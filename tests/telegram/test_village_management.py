"""Village management previews changes and commits them through scoped services."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.village_management import choose_village_management
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore


class VillageManagementFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_gallery_does_not_discard_unsaved_building_changes(self):
        state = await self.services.conversations.set(
            telegram_id=102,
            step="village_manage",
            payload={"village_id": 7, "section": "buildings", "entry_id": 44, "changes": {"name": "Новое название"}},
        )
        with self.assertRaises(ApplicationValidationError):
            await choose_village_management(self.message, self.services, 102, state, "files")
        current = await self.services.conversations.get(telegram_id=102)
        self.assertEqual({"name": "Новое название"}, current.payload["changes"])

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock())
        with self.manager.engine.begin() as c:
            c.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 7)
                .values(budget_ryo=100, budget_confirmed_at=sa.func.now(), base_farms=7, base_mines=5)
            )

    def buttons(self):
        return [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]

    async def choose(self, label):
        button = next(b for b in self.buttons() if b.text == label)
        _, action, *parts = button.callback_data.split(":")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 102, action, parts))

    async def enter(self, text):
        state = await self.services.conversations.get(telegram_id=102)
        self.message.text = text
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 102, state))

    async def open(self):
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 102, "vmanage", ["7"]))

    async def test_player_and_foreign_village_admin_cannot_open_management(self):
        with self.assertRaises(AccessDeniedError):
            await forms.handle_form_callback(self.message, self.services, 101, "vmanage", ["7"])
        with self.assertRaises(AccessDeniedError):
            await forms.handle_form_callback(self.message, self.services, 102, "vmanage", ["8"])

    async def test_profile_changes_only_after_preview_reason_and_save(self):
        await self.open()
        await self.choose("Информация")
        await self.choose("Название")
        await self.enter("Новая Коноха")
        with self.manager.engine.connect() as c:
            self.assertEqual(
                "Коноха", c.execute(sa.select(db.Village.name).where(db.Village.village_id == 7)).scalar_one()
            )
        await self.choose("Предпросмотр")
        await self.enter("Уточнение названия")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            self.assertEqual(
                "Новая Коноха", c.execute(sa.select(db.Village.name).where(db.Village.village_id == 7)).scalar_one()
            )

    async def test_treasury_changes_are_recorded_with_reason(self):
        await self.open()
        await self.choose("Казна")
        await self.choose("Начисление / списание")
        await self.enter("-25")
        await self.choose("Предпросмотр")
        await self.enter("Расход на ремонт")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            self.assertEqual(
                75, c.execute(sa.select(db.Village.budget_ryo).where(db.Village.village_id == 7)).scalar_one()
            )
            row = c.execute(sa.select(db.VillageBudgetTransaction)).mappings().one()
            self.assertEqual(-25, row["amount_ryo"])
            self.assertEqual("Расход на ремонт", row["description"])

    async def test_document_creation_preserves_literal_link(self):
        await self.open()
        await self.choose("Документы")
        await self.choose("Добавить")
        await self.choose("Название")
        await self.enter("Договор")
        await self.choose("Описание")
        await self.enter("Условия: https://example.org/document")
        await self.choose("Предпросмотр")
        await self.enter("Новый договор")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            row = c.execute(sa.select(db.VillageDocument)).mappings().one()
            self.assertIn("https://example.org/document", row["body"])

    async def test_open_form_cannot_be_used_after_admin_rights_are_revoked(self):
        await self.open()
        await self.choose("Информация")
        with self.manager.engine.begin() as c:
            c.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        with self.assertRaises(AccessDeniedError):
            await self.choose("Название")

    async def test_back_from_delete_preview_allows_edit_without_deleting_document(self):
        with self.manager.engine.begin() as c:
            c.execute(
                sa.insert(db.VillageDocument).values(
                    village_document_id=1,
                    village_id=7,
                    import_key="native:test",
                    title="Правила",
                    body="Сохранённый текст",
                    kind="document",
                )
            )
        await self.open()
        await self.choose("Документы")
        await self.choose("Правила")
        await self.choose("Удалить запись")
        await self.enter("Запись больше не нужна")
        await self.choose("Назад")
        await self.choose("Название")
        await self.enter("Уточнённые правила")
        await self.choose("Предпросмотр")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            row = c.execute(sa.select(db.VillageDocument)).mappings().one()
            self.assertEqual("Уточнённые правила", row["title"])
            self.assertEqual("Сохранённый текст", row["body"])
            audit = c.execute(sa.select(db.VillageChange)).mappings().one()
            self.assertFalse(audit["after"].get("delete", False))

    async def test_member_pages_keep_other_members_when_editing_last_page(self):
        with self.manager.engine.begin() as c:
            c.execute(sa.insert(db.Team).values(team_id=1, village_id=7, name="Команда", status="active"))
            c.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": 100 + n, "telegram_id": 1000 + n} for n in range(17)],
            )
            c.execute(
                sa.insert(db.Character),
                [
                    {
                        "character_id": 100 + n,
                        "user_id": 100 + n,
                        "village_id": 7,
                        "name": f"Участник {n:02d}",
                        "status": "active",
                        "is_active": False,
                    }
                    for n in range(17)
                ],
            )
            c.execute(
                sa.insert(db.TeamMember),
                [{"team_id": 1, "character_id": 100 + n, "role": "Разведчик"} for n in range(17)],
            )
        await self.open()
        await self.choose("Команды")
        await self.choose("Команда")
        await self.choose("Состав")
        self.assertEqual(8, sum(button.text.startswith("Участник ") for button in self.buttons()))
        await self.choose("Следующая страница")
        self.assertEqual(8, sum(button.text.startswith("Участник ") for button in self.buttons()))
        await self.choose("Следующая страница")
        self.assertEqual(["Участник 16"], [b.text for b in self.buttons() if b.text.startswith("Участник ")])
        await self.choose("Предыдущая страница")
        self.assertEqual(8, sum(button.text.startswith("Участник ") for button in self.buttons()))
        await self.choose("Следующая страница")
        await self.choose("Участник 16")
        await self.choose("Изменить роль")
        await self.enter("Медик")
        await self.choose("Назад")
        await self.choose("Предпросмотр")
        await self.enter("Уточнение роли")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            roles = dict(c.execute(sa.select(db.TeamMember.character_id, db.TeamMember.role)).all())
            self.assertEqual(17, len(roles))
            self.assertEqual("Медик", roles[116])
            self.assertEqual({"Разведчик"}, {role for character_id, role in roles.items() if character_id != 116})

    async def test_oversized_reason_stays_editable_and_corrected_reason_is_saved(self):
        await self.open()
        await self.choose("Информация")
        await self.choose("Название")
        await self.enter("Новая Коноха")
        await self.choose("Предпросмотр")
        with self.assertRaises(ApplicationValidationError):
            await self.enter("я" * 2001)
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual("village_manage_input", state.step)
        self.assertEqual("reason", state.payload["field"])
        await self.enter("Первоначальная причина")
        await self.choose("Назад")
        await self.choose("Причина изменения")
        await self.enter("Уточнённая причина")
        await self.choose("Сохранить")
        with self.manager.engine.connect() as c:
            self.assertEqual(
                "Новая Коноха", c.execute(sa.select(db.Village.name).where(db.Village.village_id == 7)).scalar_one()
            )
            self.assertEqual("Уточнённая причина", c.execute(sa.select(db.VillageChange.reason)).scalar_one())
