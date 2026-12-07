"""Exercise the shared printable dossier contract against stored character variants."""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.integrations.documents.extract import extract_text
from sw_bot.interfaces.documents.dossier import DossierExportRenderer
from sw_bot.interfaces.documents.raw_dossier import raw_dossier_revision, raw_dossier_text, review_raw_dossier
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.modules.dossiers.editing import STAT_LABELS
from sw_bot.modules.workflow.storage import utcnow
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager
from tests.ui.mini_app_fixture import seed


class RawDossierMatrixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        seed(self.manager)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.renderer = DossierExportRenderer()

    async def dossier(self, telegram_id=801, character_id=41):
        return await self.services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)

    async def preview(self, dossier, text, *, scope=None, telegram_id=801, character_id=41):
        adapter = None
        if scope:
            source = raw_dossier_text(dossier.sections, scope)
            revision = raw_dossier_revision(source, dossier.sections, scope)
            adapter = partial(review_raw_dossier, scope=scope, revision=revision)
        return await self.services.dossier_changes.preview_target(
            telegram_id=telegram_id, character_id=character_id, text=text, player_export=adapter
        )

    def seed_reference_profiles(self, conn):
        path = Path(__file__).parents[1] / "fixtures" / "dossiers" / "synthetic_pair.json"
        profiles = json.loads(path.read_text(encoding="utf-8"))["characters"]
        stat_ids = dict(conn.execute(sa.select(db.StatType.code, db.StatType.stat_type_id)).all())
        for character_id, source in enumerate(profiles, 45):
            user_id = 800 + character_id
            conn.execute(sa.insert(db.TelegramUser).values(user_id=user_id, telegram_id=user_id, first_name="Игрок"))
            conn.execute(
                sa.insert(db.ShinobipassMembership).values(user_id=user_id, expires_at=utcnow() + timedelta(days=30))
            )
            conn.execute(
                sa.insert(db.Character).values(
                    character_id=character_id,
                    user_id=user_id,
                    name=source["name"],
                    age=source["age"],
                    height_cm=Decimal(source["height_cm"]),
                    weight_kg=Decimal(source["weight_kg"]),
                    village_id=1,
                    rank_id=1,
                    status="active",
                )
            )
            conn.execute(
                sa.insert(db.CharacterWallet).values(character_id=character_id, balance_ryo=source["wallet_ryo"])
            )
            conn.execute(
                sa.insert(db.CharacterBattleStatistic).values(character_id=character_id, **source["battle_statistics"])
            )
            conn.execute(
                sa.insert(db.CharacterReputation).values(
                    character_id=character_id, village_id=1, value=Decimal(source["reputation"])
                )
            )
            for rank, (successes, failures) in source["mission_statistics"].items():
                conn.execute(
                    sa.insert(db.CharacterMissionStatistic).values(
                        character_id=character_id, mission_rank=rank, success_count=successes, failure_count=failures
                    )
                )
            for code, values in source["stats"].items():
                if code not in stat_ids:
                    stat_ids[code] = len(stat_ids) + 10
                    conn.execute(
                        sa.insert(db.StatType).values(
                            stat_type_id=stat_ids[code],
                            code=code,
                            name=STAT_LABELS[code],
                            kind="chakra_control" if code.endswith("_control") else "talent",
                            sort_order=stat_ids[code],
                        )
                    )
                conn.execute(
                    sa.insert(db.CharacterStat).values(
                        character_id=character_id,
                        stat_type_id=stat_ids[code],
                        base_value=Decimal(values[0]),
                        bonus_value=Decimal(values[1]),
                        temporary_value=Decimal(values[2]),
                    )
                )

    async def test_round_trip_across_distinct_dossiers_and_section_scopes(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.ShinobipassMembership).values(user_id=802, expires_at=utcnow() + timedelta(days=30))
            )
            conn.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 42)
                .values(
                    age=17,
                    height_cm="162.50",
                    weight_kg="48.125",
                    origin_post_urls=["https://example.test/a", "https://example.test/b"],
                )
            )
            conn.execute(
                sa.insert(db.CharacterFeature).values(
                    character_id=43,
                    feature_type="injury",
                    name="Старый шрам",
                    description="Первый абзац.\n\nВторой абзац.",
                )
            )
            conn.execute(sa.insert(db.CharacterWallet).values(character_id=43, balance_ryo=0))
            conn.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=100, character_id=43, item_template_id=5, location="storage", quantity=1
                )
            )
            conn.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=101, character_id=43, item_template_id=4, parent_item_id=100, quantity=25
                )
            )
            conn.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=44, combat_technique_id=52, status="learning"
                )
            )
            self.seed_reference_profiles(conn)
        for telegram_id, character_id in ((801, 41), (802, 42), (803, 43), (804, 44), (845, 45), (846, 46)):
            dossier = await self.dossier(telegram_id, character_id)
            for scope in ("all", *DOSSIER_CATEGORIES):
                with self.subTest(character=character_id, scope=scope):
                    source = raw_dossier_text(dossier.sections, scope)
                    text = "\ufeff" + source.replace("\n", "\r\n")
                    result = await self.preview(
                        dossier, text, scope=scope, telegram_id=telegram_id, character_id=character_id
                    )
                    self.assertEqual([], result["changes"])
            with self.subTest(character=character_id, scope="target file"):
                text = self.renderer.render(dossier, "txt").decode("utf-8")
                self.assertEqual(
                    [],
                    (await self.preview(dossier, text, telegram_id=telegram_id, character_id=character_id))["changes"],
                )

    async def test_profile_wallet_stats_and_reputation_edits_in_both_flows(self):
        dossier = await self.dossier()
        cases = (
            ("overview", "Возраст: 21", "Возраст: 22", "profile", 22),
            ("overview", "Рост, см: 168", "Рост, см: 169,5", "profile", "169.5"),
            (
                "overview",
                "https://example.test/origin",
                "https://example.test/new-origin",
                "profile",
                ["https://example.test/new-origin"],
            ),
            ("equipment", "153200 рё", "153 199 рё", "wallet", 153199),
            ("stats", "Чакра: 60 (+3)", "Чакра: 60 (−2)", "stat", -2),
            ("statistics", "Коноха: 12", "Коноха: 13", "reputation", 13),
        )
        for flow in ("raw", "target"):
            for scope, old, new, kind, expected in cases:
                with self.subTest(flow=flow, value=new):
                    source = raw_dossier_text(dossier.sections, scope if flow == "raw" else "all")
                    self.assertIn(old, source)
                    result = await self.preview(
                        dossier, source.replace(old, new), scope=scope if flow == "raw" else None
                    )
                    (change,) = result["changes"]
                    self.assertEqual(kind, change["effect"]["kind"])
                    self.assertEqual(str(expected), str(change["after"]).removesuffix(".000"))

    async def test_printable_edits_mission_and_battle_counts(self):
        dossier = await self.dossier()
        for scope in ("statistics", None):
            with self.subTest(scope=scope):
                source = raw_dossier_text(dossier.sections, scope or "all")
                desired = source.replace("победы — 4", "победы — 7").replace(
                    "D: выполнено 3 | провалено 0", "D: выполнено 5 | провалено 1"
                )
                self.assertNotEqual(source, desired)
                result = await self.preview(dossier, desired, scope=scope)
                self.assertEqual(
                    {(None, "wins", 7), ("D", "success_count", 5), ("D", "failure_count", 1)},
                    {
                        (row["effect"]["mission_rank"], row["effect"]["counter"], row["after"])
                        for row in result["changes"]
                    },
                )

    async def test_printable_import_changes_seal_owner_and_precise_unmodified_stack(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 4).values(weight=1))
            conn.execute(
                sa.update(db.CombatTechnique).where(db.CombatTechnique.combat_technique_id == 52).values(rank="B")
            )
            conn.execute(sa.update(db.SealedTechnique).values(is_artisan_prepared=True))
        dossier = await self.dossier()
        for scope in ("equipment", None):
            with self.subTest(scope=scope):
                source = raw_dossier_text(dossier.sections, scope or "all")
                old = "Владелец техники: Юки Сай (Нин = 4)"
                self.assertIn(old, source)
                self.assertIn("Аэродинамический кунай ×10", source)
                desired = source.replace(old, "Владелец техники: Кадзэ Хару (Нин = 4,25)").replace(
                    "Аэродинамический кунай ×10", "Аэродинамический кунай ×12"
                )
                result = await self.preview(dossier, desired, scope=scope)
                changes = {row["effect"]["inventory_item_id"]: row for row in result["changes"]}
                self.assertEqual({2, 4}, changes.keys())
                self.assertEqual(12, changes[2]["after"]["quantity"])
                self.assertEqual(44, changes[4]["after"]["sealed_technique"]["technique_owner_character_id"])

        request = await self.services.dossier_changes.submit_target(
            telegram_id=801, character_id=41, text=desired, proof=result["proof"], reason="Проверка импорта"
        )
        await self.services.workflow.approve_request(telegram_id=803, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                12, conn.scalar(sa.select(db.InventoryItem.quantity).where(db.InventoryItem.inventory_item_id == 2))
            )
            row = (
                conn.execute(sa.select(db.SealedTechnique).where(db.SealedTechnique.consumed_at.is_(None)))
                .mappings()
                .one()
            )
            self.assertEqual(
                (44, 51, 52), (row["technique_owner_character_id"], row["technique_id"], row["sealing_technique_id"])
            )

    async def test_printable_technique_additions_disambiguate_by_rank_and_keep_catalog_private(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=54, name="Присутствие Пустоты", rank="A", access_reviewed=True
                )
            )
            conn.execute(
                sa.insert(db.SocialTechnique).values(social_technique_id=36, name="Сбор сведений", access_reviewed=True)
            )
        dossier = await self.dossier()
        cases = (
            ("combat", "Присутствие Пустоты [А]", "combat_technique_id", 54),
            ("social", "Сбор сведений", "social_technique_id", 36),
        )
        for scope, name, key, identifier in cases:
            source = raw_dossier_text(dossier.sections, scope)
            for flow in (scope, None):
                with self.subTest(scope=scope, flow=flow):
                    result = await self.preview(dossier, source + f"\n• {name}\n", scope=flow)
                    (row,) = result["changes"]
                    self.assertEqual(("grant", identifier), (row["effect"]["action"], row["effect"][key]))
        source = raw_dossier_text(dossier.sections, "combat")
        for entry in ("Присутствие Пустоты", "Закрытая техника [D]", "#53 Закрытая техника [D]"):
            for scope in ("combat", None):
                with self.subTest(entry=entry, scope=scope), self.assertRaises(ApplicationValidationError):
                    await self.preview(dossier, source + f"\n• {entry}\n", scope=scope)

    async def test_stat_modifiers_can_be_cleared_or_filled_without_treating_unknowns_as_zero(self):
        dossier = await self.dossier()
        source = raw_dossier_text(dossier.sections, "stats")
        for name, old, wanted, component, value in (
            ("Чакра", "60 (+3)", "60", "bonus", 0),
            ("Ниндзюцу", "60 (+3)", "60 (+3; временно −2)", "temporary", -2),
            ("Ян", "60 (+3)", "61 (+3)", "base", 61),
        ):
            for scope in ("stats", None):
                with self.subTest(stat=name, scope=scope):
                    result = await self.preview(
                        dossier, source.replace(f"{name}: {old}", f"{name}: {wanted}"), scope=scope
                    )
                    (row,) = result["changes"]
                    self.assertEqual((component, value), (row["effect"]["component"], row["after"]))

    async def test_printable_genome_stage_and_another_profile_change_can_travel_together(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.Element)
                .where(db.Element.element_id == 34)
                .values(
                    stages=[
                        {"code": "one", "name": "Первая стадия", "description": "Начальная стадия."},
                        {"code": "two", "name": "Вторая стадия", "description": "Следующая стадия."},
                    ]
                )
            )
            conn.execute(
                sa.insert(db.Element).values(
                    element_id=35,
                    code="test_genome",
                    name="Серебряный глаз",
                    kind="kekkei_genkai",
                    stages=[{"code": "one", "name": "Первая стадия", "description": "Начало."}],
                )
            )
            conn.execute(sa.insert(db.CharacterElement).values(character_id=41, element_id=35, stage_code="one"))
        dossier = await self.dossier()
        source = raw_dossier_text(dossier.sections, "overview")
        self.assertIn("Бьякуган (Первая стадия)", source)
        desired = source.replace("Бьякуган (Первая стадия)", "Бьякуган (Вторая стадия)").replace(
            "Возраст: 21", "Возраст: 22"
        )
        for scope in ("overview", None):
            with self.subTest(scope=scope):
                result = await self.preview(dossier, desired, scope=scope)
                self.assertEqual({"profile", "element"}, {row["effect"]["kind"] for row in result["changes"]})
                self.assertEqual(
                    ["two"],
                    [row["effect"]["stage_code"] for row in result["changes"] if row["effect"]["kind"] == "element"],
                )
                with self.assertRaises(ApplicationValidationError):
                    await self.preview(dossier, desired.replace("Вторая стадия", "Неизвестная стадия"), scope=scope)

    async def test_invalid_printable_edits_are_rejected_in_both_flows(self):
        dossier = await self.dossier()
        for scope, old, new in (
            ("overview", "Возраст: 21", "Возраст: завтра"),
            ("overview", "Имя: Хаяси Мидори", "Имя: Хаяси Мидори\nВозраст: 20"),
            ("equipment", "153200 рё", "-1 рё"),
            ("equipment", "×10", "×10\nЗапись #23"),
            ("equipment", "Аэродинамический кунай ×10", "Аэродинамический кунай ×0"),
            ("equipment", "Аэродинамический кунай ×10", "Аэродинамический кунай ×5\nАэродинамический кунай ×5"),
            ("equipment", "Юки Сай (Нин = 4)", "Кадзэ Хару (Нин = 4,1254)"),
            ("stats", "Чакра: 60 (+3)", "Чакра: 60 (+3) = 100"),
            ("stats", "снаряжение −5", "снаряжение +5"),
            ("statistics", "победы — 4", "победы — -1"),
            ("statistics", "победы — 4", "победы — 2147483648"),
            ("statistics", "D: выполнено", "S: выполнено"),
            ("statistics", "Седьмой отряд", "Восьмой отряд"),
            ("combat", "активация — 10", "активация — 1"),
            ("features", "Первый уровень восприятия.", "Другое описание наследуемой особенности."),
        ):
            for flow in (scope, None):
                with self.subTest(value=new, flow=flow), self.assertRaises(ApplicationValidationError):
                    source = raw_dossier_text(dossier.sections, scope)
                    self.assertIn(old, source)
                    await self.preview(dossier, source.replace(old, new), scope=flow)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))

    async def test_grouped_instances_require_a_concrete_item_selection(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.InventoryItem).values(
                    character_id=41, inventory_item_id=100, item_template_id=4, parent_item_id=1, quantity=5
                )
            )
        dossier = await self.dossier()
        source = raw_dossier_text(dossier.sections, "equipment")
        self.assertIn("Аэродинамический кунай ×15", source)
        for scope in ("equipment", None):
            with self.subTest(scope=scope), self.assertRaises(ApplicationValidationError):
                await self.preview(
                    dossier, source.replace("Аэродинамический кунай ×15", "Аэродинамический кунай ×12"), scope=scope
                )

    async def test_full_dossier_reports_all_seven_sections_in_one_preview(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.SocialTechnique).values(social_technique_id=36, name="Сбор сведений", access_reviewed=True)
            )
        dossier = await self.dossier()
        text = raw_dossier_text(dossier.sections, "all")
        replacements = (
            ("Возраст: 21", "Возраст: 22"),
            ("153200 рё", "153201 рё"),
            ("📋 Социальные техники", "• Запечатывание вспомогательных техник [C]\n\n📋 Социальные техники"),
            ("• Переговоры", "• Переговоры\n\n• Сбор сведений"),
            ("Чакра: 60 (+3)", "Чакра: 61 (+3)"),
            ("победы — 4", "победы — 5"),
            ("Слышит движение в лесу.", "Слышит движение.\n\nРаспознаёт шаги."),
        )
        for old, new in replacements:
            self.assertIn(old, text)
            text = text.replace(old, new)
        effects = {"profile", "wallet", "technique", "stat", "statistics", "feature"}
        for scope in ("all", None):
            with self.subTest(scope=scope):
                result = await self.preview(dossier, text, scope=scope)
                self.assertEqual(7, len(result["changes"]))
                self.assertEqual(effects, {row["effect"]["kind"] for row in result["changes"]})
                if scope:
                    self.assertEqual(
                        set(DOSSIER_CATEGORIES.values()), {row["section"] for row in result["display_changes"]}
                    )

    async def test_raw_line_and_shared_character_limits_reject_oversized_input(self):
        dossier = await self.dossier()
        text = raw_dossier_text(dossier.sections, "features")
        for scope, suffix in (("features", "\n" * 5000), ("features", "я" * 250_000), (None, "я" * 250_000)):
            with self.subTest(scope=scope, length=len(suffix)), self.assertRaises(ApplicationValidationError):
                await self.preview(dossier, text + suffix, scope=scope)

    async def test_rich_official_file_formats_round_trip(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.CharacterFeature).values(
                    description=(
                        "Слышит движение в лесу. Распознаёт шаги на тропе и замечает следы на мокрой траве. " * 24
                        + "\n\nФинальный абзац после переноса страницы."
                    )
                )
            )
        dossier = await self.dossier()
        edited_dossier = replace(
            dossier, sections={**dossier.sections, "profile": {**dossier.sections["profile"], "age": 24}}
        )
        for extension in ("txt", "docx", "pdf"):
            with self.subTest(format=extension):
                exported = self.renderer.render(dossier, extension)
                original = extract_text(exported, f"dossier.{extension}", strip_page_numbers=True)
                result = await self.preview(dossier, original)
                self.assertEqual([], result["changes"])
                # Edit the source document, then run the same extraction path as the uploaded file.
                edited = self.renderer.render(edited_dossier, extension)
                result = await self.preview(
                    dossier, extract_text(edited, f"dossier.{extension}", strip_page_numbers=True)
                )
                self.assertEqual([("age", 24)], [(row["effect"]["field"], row["after"]) for row in result["changes"]])
