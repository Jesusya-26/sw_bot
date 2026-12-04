"""Submitted and reviewed dossier navigation against real authorization services."""

import unittest
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers.application import on_callback
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager
from tests.telegram.test_import_flow import Message


class Callback:
    def __init__(self, message, data, telegram_id):
        self.message, self.data = message, data
        self.from_user = SimpleNamespace(id=telegram_id)
        self.message.chat = SimpleNamespace(id=telegram_id, type="private")
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


def saved_snapshot():
    """Provide hand-chosen values whose omission makes a visible section incomplete."""
    return DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "<Куби & Лис>", "village": "Коноха", "rank": "Генин", "notes": "Полная заметка"},
            "stats": [{"code": "chakra", "base": "60", "bonus": "2", "temporary": "-1"}],
            "classes": ["Боец", "Боец"],
            "elements": ["Огонь"],
            "features": [
                {
                    "key": "gift",
                    "name": "Талант",
                    "feature_type": "unique_talent",
                    "description": "Полное правило таланта",
                }
            ],
            "reputations": [{"village": "Коноха", "value": "25"}],
            "techniques": [
                {
                    "kind": "combat",
                    "name": "Техника огня",
                    "rank": "C",
                    "status": "learning",
                    "training_posts": 3,
                    "description": "Полное правило техники",
                }
            ],
            "inventory": [
                {
                    "key": "bag",
                    "name": "Сумка",
                    "quantity": "1",
                    "is_container": True,
                    "location": "carried",
                    "description": "Правило сумки",
                },
                {
                    "key": "blade",
                    "name": "Клинок",
                    "parent_key": "bag",
                    "quantity": "2",
                    "placement_kind": "stored",
                    "description": "Полное правило клинка",
                    "modifications": [
                        {
                            "name": "Гравировка",
                            "modification_type": "craft",
                            "description": "Полное правило гравировки",
                            "author": "Мастер",
                        }
                    ],
                },
                {
                    "key": "scroll",
                    "name": "Свиток",
                    "quantity": "1",
                    "location": "carried",
                    "sealed_technique": {
                        "technique": {"name": "Запечатанный огонь", "rank": "C"},
                        "sealing_technique": {"name": "Печать огня", "rank": "B"},
                        "sealed_by": "Печатник",
                    },
                },
            ],
            "wallet_ryo": 1250,
            "battle_statistics": {"wins": 4, "losses": 2, "draws": 1},
            "mission_statistics": [{"rank": "D", "successes": 5, "failures": 1}],
            "unrecognized_blocks": ["Нераспознанное правило <печать> & условие"],
        }
    ).to_dict()


class RequestDossierViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = Message()
        self.snapshot = saved_snapshot()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser), [{"user_id": index, "telegram_id": 100 + index} for index in range(1, 5)]
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 7, "code": "konoha", "name": "Коноха"},
                    {"village_id": 8, "code": "kiri", "name": "Кири"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageAdmin), [{"user_id": 2, "village_id": 7}, {"user_id": 4, "village_id": 8}]
            )
            connection.execute(sa.insert(db.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            connection.execute(
                sa.insert(db.Request).values(
                    request_id=1,
                    request_type="character_profile",
                    submitter_user_id=1,
                    subject_village_id=7,
                    submission_key="saved-dossier",
                )
            )
            connection.execute(
                sa.insert(db.DossierImport).values(request_id=1, schema_version=2, snapshot=self.snapshot)
            )

    async def callback(self, action, *parts, telegram_id=101):
        query = Callback(self.message, ":".join(("sw", action, *map(str, parts))), telegram_id)
        await on_callback(query, self.services)
        return query

    def content(self):
        return "\n".join(text for text, _ in self.message.answers)

    def buttons(self):
        return [button for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard for button in row]

    def persisted_state(self):
        with self.manager.engine.connect() as connection:
            return tuple(
                tuple(connection.execute(sa.select(model.__table__)).mappings().all())
                for model in (db.Request, db.DossierImport, db.WorkflowDraft, db.Character)
            )

    async def test_social_sections_use_full_catalog_rules_for_submitted_reviewed_and_draft_views(self):
        snapshot = deepcopy(self.snapshot)
        snapshot["techniques"] = [{"kind": "social", "name": "Убеждение", "description": "Краткая запись"}]
        full = "Полное правило общения.\nОграничения: Только один раз за сцену."
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.SocialTechnique).values(name="Убеждение", description=full))
            connection.execute(sa.update(db.DossierImport).values(snapshot=snapshot))
            connection.execute(
                sa.insert(db.WorkflowDraft).values(
                    draft_id=20, owner_user_id=1, draft_kind="import", step="preview", payload={"snapshot": snapshot}
                )
            )
        before = self.persisted_state()
        for action, target, telegram_id in (("dsec", 1, 101), ("rvsec", 1, 102), ("draftsec", 20, 101)):
            with self.subTest(action=action):
                self.message.answers.clear()
                await self.callback(action, target, "social", telegram_id=telegram_id)
                self.assertIn("Полное правило общения.", self.content())
                self.assertIn("Только один раз за сцену.", self.content())
                self.assertNotIn("Краткая запись", self.content())
        self.assertEqual(before, self.persisted_state())

    async def test_draft_uses_the_same_categories_without_mutating_its_payload(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.WorkflowDraft).values(
                    draft_id=20,
                    owner_user_id=1,
                    draft_kind="import",
                    step="preview",
                    payload={"snapshot": self.snapshot},
                )
            )
        before = self.persisted_state()
        await self.callback("draftview", 20)
        self.assertIn("Черновик досье", self.content())
        self.assertIn("sw:draftsec:20:equipment", {button.callback_data for button in self.buttons()})
        self.message.answers.clear()
        await self.callback("draftsec", 20, "equipment")
        self.assertIn("1250", self.content())
        self.assertEqual(self.persisted_state(), before)
        self.message.answers.clear()
        with self.assertRaises(AccessDeniedError):
            await self.callback("draftview", 20, telegram_id=103)

    async def test_accepted_character_categories_recheck_ownership(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=12,
                    user_id=1,
                    village_id=7,
                    rank_id=1,
                    name="Герой",
                    status="active",
                    is_active=True,
                )
            )
        await self.callback("sec", 12, "equipment")
        self.assertIn("Кошелёк", self.content())
        self.assertIn("инвентарь", self.content())
        self.message.answers.clear()
        with self.assertRaises(AccessDeniedError):
            await self.callback("sec", 12, "equipment", telegram_id=103)

    async def test_owner_menu_links_all_sections_and_preserves_workflow(self):
        before = self.persisted_state()
        await self.callback("dview", 1)
        self.assertIn("Отправленное досье", self.content())
        callbacks = {button.callback_data for button in self.buttons()}
        self.assertTrue(
            {
                "sw:dsec:1:overview",
                "sw:dsec:1:equipment",
                "sw:dsec:1:combat",
                "sw:dsec:1:social",
                "sw:dsec:1:stats",
                "sw:dsec:1:statistics",
                "sw:dsec:1:unrecognized",
                "sw:req:1",
            }.issubset(callbacks)
        )
        self.assertTrue(all(len(row) <= 2 for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard))
        self.assertEqual(self.persisted_state(), before)

    async def test_categories_offer_ordered_neighbors_separately_from_page_navigation(self):
        await self.callback("dsec", 1, "overview")
        buttons = {button.text: button.callback_data for button in self.buttons()}
        self.assertEqual(buttons.get("Следующий раздел →"), "sw:dsec:1:equipment")
        self.assertNotIn("← Предыдущий раздел", buttons)
        self.message.answers.clear()
        await self.callback("dsec", 1, "features")
        buttons = {button.text: button.callback_data for button in self.buttons()}
        self.assertEqual(buttons.get("← Предыдущий раздел"), "sw:dsec:1:statistics")
        self.assertNotIn("Следующий раздел →", buttons)

    async def test_combat_view_fills_catalog_fields_without_changing_submitted_material(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=67, name="Катон", code="katon-control", kind="chakra_control", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=42,
                    name="ТЕХНИКА ОГНЯ",
                    access_reviewed=True,
                    rank="C",
                    technique_type="attack",
                    activation_chakra_cost=12,
                    maintenance_chakra_cost=2,
                    maintenance_enabled=True,
                    attack_speed="superfast",
                    chakra_control_required=3,
                    chakra_control_stat_id=67,
                    description="Описание в каталоге",
                )
            )
        before = self.persisted_state()
        await self.callback("dsec", 1, "combat")
        self.assertIn("Атакующая", self.content())
        self.assertIn("Контроль чакры: Катон", self.content())
        self.assertNotIn("Контроль чакры: 3", self.content())
        self.assertIn("активация — 8", self.content())
        self.assertIn("поддержание — 4", self.content())
        self.assertIn("Скорость: Супербыстрая", self.content())
        self.assertIn("Описание в каталоге", self.content())
        self.assertIn("Справочник: найдена", self.content())
        self.assertEqual(self.persisted_state(), before)

    async def test_unknown_combat_technique_is_explicitly_marked(self):
        await self.callback("dsec", 1, "combat")
        self.assertIn("В справочнике не найдена", self.content())

    async def test_saved_sections_keep_rules_but_render_equipment_compactly(self):
        cases = {
            "profile": ("<Куби & Лис>", "Полная заметка"),
            "stats": ("60", "+2", "−1"),
            "development": ("Боец, Боец", "Огонь"),
            "features": ("Талант", "Полное правило таланта"),
            "reputation": ("Коноха", "25"),
            "techniques": ("Техника огня", "Полное правило техники", "Изучается: 3"),
            "inventory": (
                "Сумка",
                "  • Клинок",
                "Гравировка",
                "Автор: ???",
                "Запечатанный огонь",
                "Автор запечатывания: ???",
            ),
            "wallet": ("1250",),
            "statistics": ("победы — 4", "выполнено 5", "провалено 1"),
            "unrecognized": ("Нераспознанное правило <печать> & условие",),
        }
        before = self.persisted_state()
        for section, expected in cases.items():
            with self.subTest(section=section):
                self.message.answers.clear()
                await self.callback("dsec", 1, section)
                for text in expected:
                    self.assertIn(text, self.content())
                if section == "inventory":
                    self.assertNotIn("Полное правило клинка", self.content())
                    self.assertNotIn("Полное правило гравировки", self.content())
                self.assertIn("sw:dview:1", {button.callback_data for button in self.buttons()})
                self.assertTrue(all(kwargs.get("parse_mode") is None for _, kwargs in self.message.answers))
        self.assertEqual(self.persisted_state(), before)

    async def test_review_reads_current_reviewer_snapshot_without_changing_submitted_data(self):
        changed = deepcopy(self.snapshot)
        changed["features"][0]["description"] = "Исправленное правило администратора"
        await self.services.moderation.save_review_draft(telegram_id=102, request_id=1, snapshot=changed)
        before = self.persisted_state()
        await self.callback("rvsec", 1, "features", telegram_id=102)
        self.assertIn("Досье на рассмотрении", self.content())
        self.assertIn("Исправленное правило администратора", self.content())
        self.assertNotIn("Полное правило таланта", self.content())
        self.assertIn("sw:review:1", {button.callback_data for button in self.buttons()})
        self.message.answers.clear()
        await self.callback("dsec", 1, "features")
        self.assertIn("Полное правило таланта", self.content())
        self.assertNotIn("Исправленное правило администратора", self.content())
        self.assertEqual(self.persisted_state(), before)

    async def test_long_literal_dossier_text_is_read_one_lossless_page_at_a_time(self):
        text = ("<полное> & описание 😀\n" * 550).strip()
        self.snapshot["unrecognized_blocks"] = [text]
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.DossierImport).values(snapshot=self.snapshot))
        await self.callback("dsec", 1, "unrecognized")
        pages = []
        for page in range(20):
            self.assertEqual(len(self.message.answers), 1)
            chunk, kwargs = self.message.answers[0]
            body = chunk.partition("\n\n")[2]
            pages.append(body)
            self.assertLessEqual(len(body.encode("utf-16-le")) // 2, 3300)
            self.assertLessEqual(len(chunk.encode("utf-16-le")) // 2, 3500)
            self.assertIsNone(kwargs.get("parse_mode"))
            buttons = {button.text: button.callback_data for button in self.buttons()}
            self.assertIn("Досье по разделам", buttons)
            if page:
                self.assertEqual(buttons["Назад"], f"sw:dsec:1:unrecognized:{page - 1}")
            if "Далее" not in buttons:
                break
            self.assertEqual(buttons["Далее"], f"sw:dsec:1:unrecognized:{page + 1}")
            self.message.answers.clear()
            await self.callback("dsec", 1, "unrecognized", page + 1)
        self.assertGreater(len(pages), 1)
        self.assertEqual("".join(pages), text)

    async def test_forged_reviewer_callbacks_do_not_expose_dossier(self):
        for telegram_id in (101, 103, 104):
            for action, parts in (("rvview", (1,)), ("rvsec", (1, "profile"))):
                with self.subTest(telegram_id=telegram_id, action=action):
                    with self.assertRaises(AccessDeniedError):
                        await self.callback(action, *parts, telegram_id=telegram_id)
                    self.assertEqual(self.message.answers, [])

    async def test_current_scope_is_rechecked_for_each_section(self):
        await self.callback("rvview", 1, telegram_id=102)
        self.message.answers.clear()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        with self.assertRaises(AccessDeniedError):
            await self.callback("rvsec", 1, "profile", telegram_id=102)
        self.assertEqual(self.message.answers, [])

    async def test_other_players_cannot_read_submitted_dossier(self):
        with self.assertRaises(AccessDeniedError):
            await self.callback("dsec", 1, "profile", telegram_id=103)
        self.assertEqual(self.message.answers, [])

    async def test_malformed_callbacks_show_stale_button_without_dossier(self):
        for action, parts in (
            ("dview", ()),
            ("dview", (1, "extra")),
            ("dsec", (1,)),
            ("dsec", (1, "unknown")),
            ("dsec", (0, "profile")),
            ("dsec", ("١", "profile")),
            ("rvsec", (1, "__dict__")),
            ("rvview", ("-1",)),
            ("dsec", (1, "profile", "-1")),
            ("dsec", (1, "profile", "x")),
            ("dsec", (1, "profile", "999")),
            ("rvsec", (1, "profile", "0", "extra")),
        ):
            with self.subTest(action=action, parts=parts):
                query = await self.callback(action, *parts)
                self.assertIn("отправьте /start", query.answers[-1][0])
                self.assertEqual(self.message.answers, [])

    async def test_ordinary_profile_change_is_not_mistaken_for_import(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=1, user_id=1, village_id=7, rank_id=1, name="Существующий", status="active"
                )
            )
        request = await self.services.workflow.submit_profile_change(
            telegram_id=101, character_id=1, changes={"name": "Новое имя"}, submission_key="profile-change"
        )
        for action, telegram_id in (("dview", 101), ("rvview", 102)):
            with self.subTest(action=action):
                with self.assertRaises(ApplicationValidationError):
                    await self.callback(action, request.request_id, telegram_id=telegram_id)
                self.assertEqual(self.message.answers, [])

    async def test_invalid_saved_snapshot_is_rejected_before_rendering(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.DossierImport).values(snapshot={"schema_version": 9, "profile": {"name": "Секрет"}})
            )
        query = await self.callback("dview", 1)
        self.assertIn("отправьте /start", query.answers[-1][0])
        self.assertEqual(self.message.answers, [])

    async def test_source_only_snapshot_keeps_unrecognized_text_accessible(self):
        snapshot = DossierSnapshot.from_dict({"unrecognized_blocks": ["Только исходное правило <&>"]}).to_dict()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.DossierImport).values(schema_version=1, snapshot=snapshot))
        await self.callback("dview", 1)
        self.assertIn("sw:dsec:1:unrecognized", {button.callback_data for button in self.buttons()})
        self.message.answers.clear()
        await self.callback("dsec", 1, "unrecognized")
        self.assertIn("Только исходное правило <&>", self.content())

    async def test_closed_review_uses_finalized_snapshot_instead_of_original(self):
        finalized = deepcopy(self.snapshot)
        finalized["features"][0]["description"] = "Одобренное правило"
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Request).values(
                    status="approved", reviewer_user_id=2, decided_at=datetime.now(timezone.utc)
                )
            )
            connection.execute(
                sa.insert(db.ApprovedDossier).values(
                    request_id=1, schema_version=2, snapshot={"snapshot": finalized, "effects": []}
                )
            )
        before = self.persisted_state()
        await self.callback("rvsec", 1, "features", telegram_id=102)
        self.assertIn("Рассмотренное досье", self.content())
        self.assertIn("Одобренное правило", self.content())
        self.assertNotIn("Полное правило таланта", self.content())
        self.assertNotIn("Досье на рассмотрении", self.content())
        self.message.answers.clear()
        await self.callback("dsec", 1, "features")
        self.assertIn("Полное правило таланта", self.content())
        self.assertEqual(self.persisted_state(), before)

    async def test_closed_review_without_finalized_snapshot_explains_original_fallback(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Request).values(
                    status="rejected", reviewer_user_id=2, decided_at=datetime.now(timezone.utc)
                )
            )
        await self.callback("rvsec", 1, "features", telegram_id=102)
        self.assertIn("Отправленное досье", self.content())
        self.assertIn("Отклонена", self.content())
        self.assertIn("Сохранённой версии рассмотрения нет", self.content())
        self.assertNotIn("Досье на рассмотрении", self.content())


if __name__ == "__main__":
    unittest.main()
