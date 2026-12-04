"""Exercise native dossier proposals and catalog matching with stored game data."""

import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.http.player_dossier_content import dossier_sections
from sw_bot.modules.catalogs.service import lookup
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.shinobipass.access import utcnow
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.section_edits import SectionEdit, SectionFieldError
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class PlayerSectionEditsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SqlManager()
        self.addCleanup(self.store.engine.dispose)
        operations = OperationFactory(self.store)
        self.sections = DossierChangeService(operations)
        self.workflow = WorkflowService(operations)
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": False},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": True},
                    {"user_id": 3, "telegram_id": 103, "is_superadmin": False},
                ],
            )
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(
                    user_id=1,
                    expires_at=utcnow() + timedelta(days=2),
                )
            )
            connection.execute(
                sa.insert(db.Character),
                [
                    {"character_id": 11, "user_id": 1, "name": "Игрок", "status": "active"},
                    {"character_id": 13, "user_id": 3, "name": "Другой игрок", "status": "active"},
                ],
            )
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=7,
                    name="Чакра",
                    code="chakra",
                    kind="talent",
                    sort_order=1,
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11,
                    stat_type_id=7,
                    base_value=20,
                    bonus_value=0,
                    temporary_value=0,
                )
            )
            connection.execute(
                sa.insert(db.ItemTemplate),
                [
                    {
                        "item_template_id": 4,
                        "code": "kunai",
                        "name": "Боевой кунай",
                        "weight": 10,
                        "catalog_kind": "standard",
                        "owner_user_id": None,
                    },
                    {
                        "item_template_id": 5,
                        "code": "kunai-chp",
                        "name": "Боевой кунай (с ЧП)",
                        "weight": 10,
                        "catalog_kind": "standard",
                        "owner_user_id": None,
                    },
                    {
                        "item_template_id": 6,
                        "code": "secret-kunai",
                        "name": "Боевой кунай (личный)",
                        "weight": 10,
                        "catalog_kind": "unique",
                        "owner_user_id": 3,
                    },
                ],
            )

    async def edit(self, section="stats", *, changes=None, additions=None):
        snapshot = await self.sections.player_section(telegram_id=101, character_id=11, section=section)
        return SectionEdit(11, section, snapshot["revision"], changes or {}, additions or [], "", "browser-edit")

    async def test_ability_stage_changes_only_after_approval(self):
        stages = [
            {"code": "rank_1", "name": "1 ранг", "description": "Обзор чакры в радиусе 15 м."},
            {"code": "rank_2", "name": "2 ранг", "description": "Обзор чакры в радиусе 25 м."},
        ]
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Element).values(
                    element_id=14,
                    code="byakugan",
                    name="Бьякуган",
                    kind="kekkei_genkai",
                    is_dojutsu=True,
                    stages=stages,
                )
            )
            connection.execute(
                sa.insert(db.CharacterElement).values(character_id=11, element_id=14, stage_code="rank_1")
            )
        edit = await self.edit("genomes", changes={"element:14:stage": "rank_2"})
        with self.assertRaises(SectionFieldError):
            await self.sections.preview_player_section(telegram_id=101, edit=edit)
        edit = replace(edit, reason="Тренировочные посты https://t.me/example/1 и https://t.me/example/2")
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertEqual(diff, [{"label": "Бьякуган", "before": "1 ранг", "after": "2 ранг"}])
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        with self.store.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.CharacterElement.stage_code)), "rank_1")
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.store.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.CharacterElement.stage_code)), "rank_2")
            effect = connection.execute(sa.select(db.RequestElementEffect)).mappings().one()
            self.assertEqual((effect["expected_stage_code"], effect["stage_code"]), ("rank_1", "rank_2"))

    async def test_section_uses_current_values_and_leaves_changes_pending_for_review(self):
        edit = await self.edit(changes={"stat:7:base": "21,125"})
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertEqual(("20", "21.125"), (diff[0]["before"], diff[0]["after"]))
        with self.store.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sa.func.count()).select_from(db.Request)).scalar_one())
        sent = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        retry = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        self.assertEqual((sent.status, sent.request_id), ("pending", retry.request_id))
        self.assertEqual(sent.payload["player_section_changes"], diff)
        self.assertEqual(sent.payload["effects"][0]["delta"], "1.125")
        with self.store.engine.connect() as connection:
            self.assertEqual(Decimal("20"), connection.execute(sa.select(db.CharacterStat.base_value)).scalar_one())
        self.assertEqual(
            "approved", (await self.workflow.approve_request(telegram_id=102, request_id=sent.request_id)).status
        )
        with self.store.engine.connect() as connection:
            self.assertEqual(Decimal("21.125"), connection.execute(sa.select(db.CharacterStat.base_value)).scalar_one())
        with self.assertRaises(ConflictError):
            await self.sections.submit_player_section(telegram_id=101, edit=replace(edit, reason="Другое"), proof=proof)

    async def test_errors_stale_diff_and_role_boundaries(self):
        edit = await self.edit(changes={"stat:7:base": "-2"})
        with self.assertRaises(SectionFieldError) as invalid:
            await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertIn("stat:7:base", invalid.exception.fields)
        valid = replace(edit, changes={"stat:7:base": "22"})
        _, proof = await self.sections.preview_player_section(telegram_id=101, edit=valid)
        with self.assertRaises(ConflictError):
            await self.sections.submit_player_section(
                telegram_id=101,
                edit=replace(valid, changes={"stat:7:base": "30"}),
                proof=proof,
            )
        with self.assertRaises(AccessDeniedError):
            await self.sections.player_section(telegram_id=102, character_id=11, section="stats")
        with self.assertRaises(ApplicationValidationError):
            await self.sections.player_section(telegram_id=103, character_id=13, section="stats")
        with self.store.engine.begin() as connection:
            connection.execute(sa.update(db.CharacterStat).values(base_value=30))
        with self.assertRaises(ConflictError):
            await self.sections.submit_player_section(telegram_id=101, edit=valid, proof=proof)

    async def approve(self, edit):
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        return diff, await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_stat_bonuses_distinguish_zero_and_unset(self):
        with self.store.engine.begin() as connection:
            connection.execute(sa.update(db.CharacterStat).values(bonus_value=None, temporary_value=2))
        edit = await self.edit(changes={"stat:7:bonus": "0", "stat:7:temporary": ""})
        _, request = await self.approve(edit)
        self.assertEqual(request.status, "approved")
        with self.store.engine.connect() as connection:
            stat = connection.execute(sa.select(db.CharacterStat)).mappings().one()
            self.assertEqual((stat["bonus_value"], stat["temporary_value"]), (Decimal(0), None))

    async def test_feature_update_combines_fields_and_retires_only_the_personal_record(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterFeature).values(
                    feature_id=14, character_id=11, feature_type="injury", name="Шрам", description="Старый шрам."
                )
            )
        edit = await self.edit(
            "features",
            changes={"feature:14:name": "Знак", "feature:14:description": "На ладони."},
            additions=[{"feature_type": "title", "name": "Проводник", "description": "Знает тропы."}],
        )
        _, request = await self.approve(edit)
        self.assertEqual(request.status, "approved")
        remove = await self.edit("features", changes={"feature:14:remove": True})
        await self.approve(replace(remove, submission_key="retire-feature"))
        dossier = await CharacterReadService(OperationFactory(self.store)).get_dossier(
            telegram_id=101, character_id=11, sections=("features",)
        )
        self.assertEqual([row["name"] for row in dossier.sections["features"]], ["Проводник"])
        cards = next(section for section in dossier_sections(dossier.sections) if section["key"] == "features")
        self.assertEqual([row["title"] for row in cards["groups"]], ["Проводник"])
        with self.store.engine.connect() as connection:
            rows = connection.execute(sa.select(db.CharacterFeature).order_by(db.CharacterFeature.name)).mappings()
            self.assertEqual(
                [(row["name"], row["description"], row["is_active"]) for row in rows],
                [("Знак", "На ладони.", False), ("Проводник", "Знает тропы.", True)],
            )

    async def test_statistics_proposal_writes_the_selected_counters(self):
        edit = await self.edit(
            "statistics",
            changes={"battle:wins": "3", "battle:draws": "0", "mission:B:success_count": "2"},
        )
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertEqual(len(diff), 3)
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        with self.store.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.CharacterBattleStatistic.wins)))
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.store.engine.connect() as connection:
            battle = connection.execute(sa.select(db.CharacterBattleStatistic)).mappings().one()
            mission = connection.execute(sa.select(db.CharacterMissionStatistic)).mappings().one()
            self.assertEqual((battle["wins"], battle["losses"], battle["draws"]), (3, None, 0))
            self.assertEqual(
                (mission["mission_rank"], mission["success_count"], mission["failure_count"]), ("B", 2, None)
            )
            self.assertEqual(connection.scalar(sa.select(sa.func.count()).select_from(db.Mission)), 0)

    async def test_a_counter_changed_after_submission_cannot_be_overwritten(self):
        edit = await self.edit("statistics", changes={"battle:wins": "3"})
        _, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        with self.store.engine.begin() as connection:
            connection.execute(sa.insert(db.CharacterBattleStatistic).values(character_id=11, wins=5))
        with self.assertRaises((ApplicationValidationError, ConflictError)):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.store.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.CharacterBattleStatistic.wins)), 5)

    async def test_equipment_preview_combines_instance_fields_and_binds_current_inventory(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=42,
                    character_id=11,
                    item_template_id=4,
                    location="carried",
                    quantity=2,
                    condition="worn",
                    durability=Decimal("73.25"),
                )
            )
        edit = await self.edit(
            "equipment",
            changes={"item:42:quantity": "3", "item:42:location": "storage"},
        )
        _, request = await self.approve(edit)
        self.assertEqual(len(request.payload["effects"]), 1)
        with self.store.engine.connect() as connection:
            row = connection.execute(sa.select(db.InventoryItem)).mappings().one()
            self.assertEqual((row["quantity"], row["condition"], row["durability"]), (3, "worn", Decimal("73.25")))
            self.assertEqual(row["location"], "storage")
            self.assertEqual(
                connection.scalar(sa.select(db.ItemTemplate.name).where(db.ItemTemplate.item_template_id == 4)),
                "Боевой кунай",
            )

    async def test_equipment_groups_equal_items_inside_their_actual_container(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=8,
                    code="bag",
                    name="Сумка",
                    is_container=True,
                    capacity=50,
                    weight=1,
                )
            )
            for identifier in (41, 42):
                connection.execute(
                    sa.insert(db.InventoryItem).values(
                        inventory_item_id=identifier,
                        character_id=11,
                        item_template_id=8,
                        location="storage",
                    )
                )
            for identifier, parent in ((51, 41), (52, 41), (53, 42)):
                connection.execute(
                    sa.insert(db.InventoryItem).values(
                        inventory_item_id=identifier,
                        character_id=11,
                        item_template_id=4,
                        parent_item_id=parent,
                    )
                )
        snapshot = await self.sections.player_section(telegram_id=101, character_id=11, section="equipment")
        groups = {group["item_id"]: group for group in snapshot["groups"] if "item_id" in group}
        self.assertEqual(groups["51"]["bundle"], groups["52"]["bundle"])
        self.assertEqual(groups["51"]["bundle"]["quantity"], "2")
        self.assertIsNone(groups["53"]["bundle"])
        self.assertEqual((groups["51"]["category"], groups["51"]["parent_id"]), ("storage", "41"))
        fields = {field["label"]: field for field in groups["51"]["fields"]}
        self.assertFalse({"Состояние", "Прочность, %", "Отсек", "Место экипировки"} & fields.keys())
        labels = [option["label"] for option in fields["Контейнер"]["options"]]
        self.assertIn("Сумка · В хранилище · экземпляр 1 · Боевой кунай × 2", labels)
        self.assertIn("Сумка · В хранилище · экземпляр 2 · Боевой кунай × 1", labels)

        edit = await self.edit("equipment", changes={"item:53:parent_item_id": "41"})
        await self.approve(edit)
        updated = await self.sections.player_section(telegram_id=101, character_id=11, section="equipment")
        moved = next(group for group in updated["groups"] if group.get("item_id") == "53")
        self.assertEqual((moved["parent_id"], moved["bundle"]["quantity"]), ("41", "3"))

    async def test_sealed_technique_owner_is_selected_and_reviewed_by_name(self):
        with self.store.engine.begin() as connection:
            connection.execute(sa.insert(db.Village).values(village_id=8, code="leaf", name="Коноха"))
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id.in_([11, 13])).values(village_id=8)
            )
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 13).values(name="Бенико"))
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": 31, "name": "Запечатывание", "rank": "C", "access_reviewed": True},
                    {"combat_technique_id": 32, "name": "Техника внутри", "rank": "D", "access_reviewed": True},
                ],
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=42,
                    character_id=11,
                    item_template_id=4,
                    location="carried",
                    quantity=1,
                )
            )
            connection.execute(
                sa.insert(db.SealedTechnique).values(
                    container_item_id=42,
                    technique_id=32,
                    sealing_technique_id=31,
                    is_artisan_prepared=True,
                    technique_owner_character_id=11,
                    technique_owner_ninjutsu=3,
                    sealed_by_character_id=11,
                    sealed_by_ninjutsu=3,
                )
            )
        matches = await self.sections.player_catalog(telegram_id=101, character_id=11, kind="author", query="бенико")
        self.assertEqual(matches, [{"id": "13", "name": "Бенико", "exact": True, "details": "Коноха"}])
        edit = await self.edit("equipment", changes={"item:42:technique_owner_character_id": "13"})
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertEqual((diff[0]["before"], diff[0]["after"]), ("Игрок", "Бенико"))
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.store.engine.connect() as connection:
            owner = connection.scalar(
                sa.select(db.SealedTechnique.technique_owner_character_id).where(
                    db.SealedTechnique.consumed_at.is_(None)
                )
            )
        self.assertEqual(owner, 13)

    async def test_sealed_payload_and_sealing_operation_are_distinct_edits(self):
        with self.store.engine.begin() as connection:
            for identifier, name, rank in (
                (31, "Запечатывание атак", "A"),
                (32, "Лазерный луч", "B"),
                (33, "Глиняный саван", "B"),
                (34, "Другая техника запечатывания", "A"),
            ):
                connection.execute(
                    sa.insert(db.CombatTechnique).values(
                        combat_technique_id=identifier,
                        name=name,
                        rank=rank,
                        access_reviewed=True,
                    )
                )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=42,
                    character_id=11,
                    item_template_id=4,
                    location="carried",
                )
            )
            connection.execute(
                sa.insert(db.SealedTechnique).values(
                    container_item_id=42,
                    technique_id=32,
                    sealing_technique_id=31,
                    is_artisan_prepared=True,
                    technique_owner_label="Тэцу (Нин=4)",
                    technique_owner_ninjutsu=4,
                    sealed_by_character_id=11,
                    sealed_by_ninjutsu=3,
                )
            )
            connection.execute(
                sa.insert(db.ItemModification).values(
                    inventory_item_id=42,
                    modification_type="seal",
                    name="Лазерный луч [B]",
                    description="запечатанной техникой «Лазерный луч [B]»",
                )
            )
        snapshot = await self.sections.player_section(telegram_id=101, character_id=11, section="equipment")
        group = next(group for group in snapshot["groups"] if group.get("item_id") == "42")
        fields = {field["key"].rsplit(":", 1)[-1]: field for field in group["fields"]}
        self.assertEqual("Лазерный луч", fields["technique_id"]["selection_label"])
        self.assertEqual("Запечатывание атак", fields["sealing_technique_id"]["selection_label"])
        self.assertEqual("Тэцу", fields["technique_owner_character_id"]["selection_label"])
        self.assertEqual("4", fields["technique_owner_ninjutsu"]["value"])
        self.assertEqual("Техника внутри · Лазерный луч", group["description"])
        self.assertTrue(any("Отметка из старого досье" in field.get("subgroup", "") for field in group["fields"]))

        edit = await self.edit(
            "equipment", changes={"item:42:technique_id": "33", "item:42:sealing_technique_id": "34"}
        )
        diff, _ = await self.approve(edit)
        self.assertEqual({"Глиняный саван", "Другая техника запечатывания"}, {change["after"] for change in diff})
        with self.store.engine.connect() as connection:
            row = (
                connection.execute(sa.select(db.SealedTechnique).where(db.SealedTechnique.consumed_at.is_(None)))
                .mappings()
                .one()
            )
            self.assertEqual(
                (33, 34, Decimal(4)),
                (row["technique_id"], row["sealing_technique_id"], row["technique_owner_ninjutsu"]),
            )
            self.assertEqual(
                1,
                connection.scalar(
                    sa.select(sa.func.count())
                    .select_from(db.SealedTechnique)
                    .where(db.SealedTechnique.consumed_at.is_not(None))
                ),
            )

    async def test_technique_status_and_training_are_updated_together(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique).values(combat_technique_id=31, name="Вихрь", access_reviewed=True)
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=31, status="learning", training_posts=None
                )
            )
        edit = await self.edit("combat", changes={"technique:31:status": "known", "technique:31:training_posts": "4"})
        await self.approve(edit)
        with self.store.engine.connect() as connection:
            row = connection.execute(sa.select(db.CharacterCombatTechnique)).mappings().one()
            self.assertEqual((row["status"], row["training_posts"]), ("known", 4))

    async def test_inventory_modifications_are_reviewed_with_the_owned_item(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=42,
                    character_id=11,
                    item_template_id=4,
                    location="carried",
                    quantity=1,
                )
            )
            connection.execute(
                sa.insert(db.ItemModification).values(
                    item_modification_id=8,
                    inventory_item_id=42,
                    modification_type="custom",
                    name="Накладка",
                    description="Прежнее описание",
                    properties={"revision_marker": "keep"},
                )
            )
            connection.execute(
                sa.insert(db.ItemModification).values(
                    item_modification_id=9,
                    inventory_item_id=42,
                    modification_type="technique",
                    name="Зыбучие пески",
                    description="Записана в старом досье",
                )
            )
        edit = await self.edit(
            "equipment",
            changes={
                "item:42:mod_8_description": "Новое описание",
                "item:42:mod_9_technique_owner_character_id": "11",
                "item:42:mod_9_technique_owner_ninjutsu": "4",
                "item:42:mod_new_kind": "craft",
                "item:42:mod_new_name": "Обмотка",
                "item:42:mod_new_description": "Плотная обмотка рукояти",
                "item:42:mod_new_technique_owner_character_id": "11",
                "item:42:mod_new_technique_owner_ninjutsu": "3.25",
            },
        )
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=edit)
        self.assertIn("Обмотка", str(diff))
        self.assertIn(
            {"label": "Боевой кунай · Зыбучие пески · Владелец техники", "before": "Не указано", "after": "Игрок"}, diff
        )
        request = await self.sections.submit_player_section(telegram_id=101, edit=edit, proof=proof)
        with self.store.engine.connect() as connection:
            self.assertEqual(
                connection.scalar(
                    sa.select(db.ItemModification.description).where(db.ItemModification.item_modification_id == 8)
                ),
                "Прежнее описание",
            )
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.store.engine.connect() as connection:
            rows = {row["name"]: row for row in connection.execute(sa.select(db.ItemModification)).mappings()}
            self.assertEqual(rows["Накладка"]["description"], "Новое описание")
            self.assertEqual(rows["Накладка"]["properties"], {"revision_marker": "keep"})
            self.assertEqual(rows["Обмотка"]["properties"], {"permanent": True, "power_multiplier": "0.5"})
            for name, ninjutsu in (("Обмотка", Decimal("3.25")), ("Зыбучие пески", Decimal(4))):
                self.assertEqual(rows[name]["technique_owner_character_id"], 11)
                self.assertEqual(rows[name]["technique_owner_ninjutsu"], ninjutsu)
        dossier = await CharacterReadService(OperationFactory(self.store)).get_dossier(
            telegram_id=101, character_id=11, sections=("inventory",)
        )
        cards = next(section for section in dossier_sections(dossier.sections) if section["key"] == "equipment")
        knife = next(group for group in cards["groups"] if group.get("title") == "Боевой кунай")
        self.assertIn("Игрок (Нин = 4)", knife["text"])

    async def test_staff_section_uses_a_valid_retry_key_and_current_admin_scope(self):
        snapshot = await self.sections.player_section(
            telegram_id=102,
            character_id=11,
            section="statistics",
            administrative=True,
        )
        edit = SectionEdit(11, "statistics", snapshot["revision"], {"battle:wins": "3"}, [], "", "staff-adjust")
        with self.assertRaises(AccessDeniedError):
            await self.sections.preview_player_section(telegram_id=101, edit=edit, administrative=True)
        _, proof = await self.sections.preview_player_section(telegram_id=102, edit=edit, administrative=True)
        request = await self.sections.submit_player_section(
            telegram_id=102,
            edit=edit,
            proof=proof,
            administrative=True,
        )
        retry = await self.sections.submit_player_section(
            telegram_id=102,
            edit=edit,
            proof=proof,
            administrative=True,
        )
        self.assertEqual((request.status, request.request_id), ("pending", retry.request_id))

    async def test_reordered_item_name_matches_base_and_lists_available_variants(self):
        async with self.store.transaction() as connection:
            matched = await lookup(connection, "item", "кунай (боевой)")
        self.assertEqual([4], [item["item_template_id"] for item in matched])
        rows = await self.sections.player_catalog(telegram_id=101, character_id=11, kind="item", query="кунай (боевой)")
        self.assertEqual([("4", True), ("5", False)], [(row["id"], row["exact"]) for row in rows])
        hidden = await self.edit(section="equipment", additions=[{"id": "6", "quantity": "1"}])
        with self.assertRaises(SectionFieldError) as invalid:
            await self.sections.preview_player_section(telegram_id=101, edit=hidden)
        self.assertIn("add:6", invalid.exception.fields)
        valid = replace(hidden, additions=[{"id": "4", "quantity": "2"}])
        additions, proof = await self.sections.preview_player_section(telegram_id=101, edit=valid)
        sent = await self.sections.submit_player_section(telegram_id=101, edit=valid, proof=proof)
        self.assertEqual(("Боевой кунай", "2"), (additions[0]["label"], additions[0]["after"]))
        self.assertEqual(4, sent.payload["effects"][0]["item_template_id"])

    async def test_combat_and_social_requests_use_only_reviewed_techniques_for_this_character(self):
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": 31, "name": "Огненный вихрь", "access_reviewed": True},
                    {"combat_technique_id": 32, "name": "Огненный вихрь второй", "access_reviewed": False},
                ],
            )
            connection.execute(
                sa.insert(db.SocialTechnique).values(
                    social_technique_id=21,
                    name="Переговоры",
                    access_reviewed=True,
                )
            )
            connection.execute(
                sa.insert(db.CharacterSocialTechnique).values(
                    character_id=11,
                    social_technique_id=21,
                    status="known",
                )
            )
        rows = await self.sections.player_catalog(telegram_id=101, character_id=11, kind="combat", query="вихрь")
        self.assertEqual(["31"], [row["id"] for row in rows])
        combat = await self.edit(section="combat", additions=[{"id": "31"}])
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=combat)
        self.assertEqual("Огненный вихрь", diff[0]["label"])
        sent = await self.sections.submit_player_section(telegram_id=101, edit=combat, proof=proof)
        self.assertEqual(
            ("combat", "grant"),
            (
                sent.payload["effects"][0]["technique_kind"],
                sent.payload["effects"][0]["action"],
            ),
        )
        social = replace(
            await self.edit(section="social", changes={"technique:21:remove": True}), submission_key="remove-social"
        )
        diff, proof = await self.sections.preview_player_section(telegram_id=101, edit=social)
        self.assertEqual("Переговоры", diff[0]["label"])
        sent = await self.sections.submit_player_section(telegram_id=101, edit=social, proof=proof)
        self.assertEqual(
            ("social", "remove"),
            (
                sent.payload["effects"][0]["technique_kind"],
                sent.payload["effects"][0]["action"],
            ),
        )
