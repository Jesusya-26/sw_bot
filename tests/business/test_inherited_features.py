"""Current catalog memberships expose descriptive abilities without granting effects."""

# SQLAlchemy provides SQL functions through a dynamic namespace.
# pylint: disable=not-callable

import unittest

import sqlalchemy as sa

from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.lookup import lookup
from sw_bot.modules.catalogs.player_browser import catalog_entry
from sw_bot.modules.characters.inherited_features import project_inherited_features
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


def ability(description, conditions=()):
    return {
        "name": "Возможность",
        "description": description,
        "conditions": list(conditions),
        "acquisition": "conditional",
    }


class InheritedFeatureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = CharacterReadService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}],
            )
            connection.execute(
                sa.insert(db.Clan),
                [
                    {
                        "clan_id": 21,
                        "name": "Первый",
                        "abilities": [ability("Копирование техники.", ["Только в бою."])],
                    },
                    {"clan_id": 22, "name": "Второй", "abilities": [ability("Иное наследие.")]},
                ],
            )
            connection.execute(
                sa.insert(db.Element).values(
                    element_id=31,
                    code="hyoton",
                    name="Лёд",
                    kind="kekkei_genkai",
                    abilities=[ability("Ледяные техники замедляют цель.", ["Доступен вместо обычной стихии."])],
                    source_url="https://telegra.ph/ice",
                    source_sha256="a" * 64,
                )
            )
            connection.execute(sa.insert(db.Character).values(character_id=11, user_id=1, name="Первый", clan_id=21))
            connection.execute(sa.insert(db.CharacterElement).values(character_id=11, element_id=31))
            connection.execute(
                sa.insert(db.CharacterFeature).values(
                    character_id=11,
                    name="Личная черта",
                    feature_type="other",
                    description="Собственная особенность.",
                )
            )

    async def dossier(self):
        return await self.service.get_dossier(telegram_id=101, character_id=11)

    async def test_current_memberships_add_one_group_each_with_visible_conditions(self):
        dossier = await self.dossier()
        features = dossier.sections["features"]
        self.assertEqual(3, len(features))
        self.assertEqual("Личная черта", features[0]["name"])
        clan, element = features[1:]
        self.assertEqual("Способности клана «Первый»", clan["name"])
        self.assertEqual("Особенности улучшенного генома «Лёд»", element["name"])
        self.assertIn("Копирование техники.", clan["description"])
        self.assertIn("Условия:", clan["description"])
        self.assertIn("Только в бою.", clan["description"])
        self.assertIn("Доступен вместо обычной стихии.", element["description"])
        self.assertTrue(clan["inherited"])
        self.assertEqual("clan", clan["origin_kind"])
        self.assertEqual("clan", clan["feature_type"])
        self.assertEqual("element", element["origin_kind"])
        self.assertEqual("other", element["feature_type"])
        self.assertEqual("https://telegra.ph/ice", element["source_url"])
        self.assertEqual("a" * 64, element["source_sha256"])

    async def test_hidden_mechanics_are_scoped_in_catalog_and_dossier(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 7, "name": "Коноха", "code": "leaf"},
                    {"village_id": 8, "name": "Ива", "code": "stone"},
                ],
            )
            conn.execute(
                sa.update(db.Clan).where(db.Clan.clan_id == 21).values(village_id=7, hidden_mechanics="Секрет клана")
            )
            conn.execute(
                sa.update(db.Element).where(db.Element.element_id == 31).values(hidden_mechanics="Секрет генома")
            )
            conn.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 11)
                .values(village_id=7, status="active", is_active=True)
            )
            conn.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=7))
        async with self.manager.transaction() as conn:
            for kind, identifier, label in (("clan", 21, "Первый"), ("element", 31, "Лёд")):
                for user, root, villages, allowed in (
                    (1, False, [], True),
                    (99, True, [], True),
                    (99, False, [7], True),
                    (99, False, [8], False),
                    (99, False, [], False),
                ):
                    actor = Actor(user, False, root, frozenset(villages))
                    entry = await catalog_entry(conn, actor, kind, identifier)
                    self.assertEqual(allowed, "hidden_mechanics" in entry, (kind, user, root, villages))
                self.assertNotIn("hidden_mechanics", (await lookup(conn, kind, label))[0])
        for telegram_id in (101, 102):
            dossier = await self.service.get_dossier(telegram_id=telegram_id, character_id=11)
            self.assertEqual(3, len(dossier.sections["features"]))
            self.assertIn("Скрытые механики\nСекрет клана", dossier.sections["features"][1]["description"])
            self.assertIn("Скрытые механики\nСекрет генома", dossier.sections["features"][2]["description"])
            self.assertNotIn("hidden_mechanics", str(dossier.sections["development"]))

    async def test_reads_never_copy_features_or_grant_stats_and_techniques(self):
        statements = []

        def capture(_connection, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        sa.event.listen(self.manager.engine, "before_cursor_execute", capture)
        try:
            first = await self.dossier()
            second = await self.dossier()
        finally:
            sa.event.remove(self.manager.engine, "before_cursor_execute", capture)
        self.assertEqual(first.sections["features"], second.sections["features"])
        self.assertFalse(
            any(statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for statement in statements)
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(1, connection.scalar(sa.select(sa.func.count()).select_from(db.CharacterFeature)))
            self.assertEqual(0, connection.scalar(sa.select(sa.func.count()).select_from(db.CharacterStat)))
            self.assertEqual(0, connection.scalar(sa.select(sa.func.count()).select_from(db.CharacterCombatTechnique)))

    async def test_catalog_edits_change_projection_without_historical_copies(self):
        await self.dossier()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Clan).where(db.Clan.clan_id == 21).values(abilities=[ability("Новое правило.")])
            )
            connection.execute(
                sa.update(db.Element)
                .where(db.Element.element_id == 31)
                .values(abilities=[ability("Изменённая механика льда.")])
            )
        dossier = await self.dossier()
        text = "\n".join(feature["description"] for feature in dossier.sections["features"])
        self.assertIn("Новое правило.", text)
        self.assertIn("Изменённая механика льда.", text)
        self.assertNotIn("Копирование техники.", text)

    async def test_dossier_uses_current_plain_rules_for_clan_and_genome(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Clan).where(db.Clan.clan_id == 21).values(bonuses="Проверенное правило клана.")
            )
            connection.execute(
                sa.update(db.Element).where(db.Element.element_id == 31).values(bonuses="Проверенное правило льда.")
            )
        dossier = await self.dossier()
        text = "\n".join(feature["description"] for feature in dossier.sections["features"])
        self.assertIn("Проверенное правило клана.", text)
        self.assertIn("Проверенное правило льда.", text)
        self.assertNotIn("Копирование техники.", text)
        self.assertNotIn("Ледяные техники замедляют", text)

    async def test_changing_membership_removes_old_projection_and_does_not_grant_eligible_genome(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(clan_id=22))
            connection.execute(sa.delete(db.CharacterElement).where(db.CharacterElement.character_id == 11))
            connection.execute(
                sa.update(db.Clan)
                .where(db.Clan.clan_id == 22)
                .values(related_elements=[{"code": "hyoton", "conditions": ["После обучения."]}])
            )
        features = (await self.dossier()).sections["features"]
        inherited = [feature for feature in features if feature.get("inherited")]
        self.assertEqual(1, len(inherited))
        self.assertIn("Иное наследие.", inherited[0]["description"])
        self.assertNotIn("Ледяные", inherited[0]["description"])
        self.assertEqual(22, inherited[0]["origin_id"])
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(clan_id=None))
        self.assertEqual(["Личная черта"], [feature["name"] for feature in (await self.dossier()).sections["features"]])

    async def test_private_membership_abilities_require_existing_character_access(self):
        with self.assertRaises(AccessDeniedError):
            await self.service.get_dossier(telegram_id=102, character_id=11)


class InheritedFeatureFormattingTests(unittest.TestCase):
    def test_plain_bonuses_override_archived_abilities_without_repeating_article(self):
        features = project_inherited_features(
            {
                "clan_id": 1,
                "name": "Семья",
                "description": "История семьи.",
                "bonuses": "Новое правило.\n\nТолько после признания.",
                "abilities": [ability("Архивное правило.")],
            },
            [],
        )
        self.assertEqual("Новое правило.\n\nТолько после признания.", features[0]["description"])

    def test_empty_plain_bonuses_do_not_restore_archived_rules(self):
        features = project_inherited_features(
            {"clan_id": 1, "name": "Семья", "bonuses": "", "abilities": [ability("Архивное правило.")]}, []
        )
        self.assertEqual([], features)

    def test_plain_stage_projection_shows_selected_stage_once(self):
        features = project_inherited_features(
            None,
            [
                {
                    "element_id": 1,
                    "name": "Шаринган",
                    "kind": "kekkei_genkai",
                    "bonuses": "1 томоэ: +5 Восприятие.\n\n2 томоэ: +10 Восприятие.",
                    "stage_code": "tomoe_2",
                    "stages": [
                        {"code": "tomoe_1", "name": "1 томоэ", "description": "1 томоэ: +5 Восприятие."},
                        {"code": "tomoe_2", "name": "2 томоэ", "description": "2 томоэ: +10 Восприятие."},
                    ],
                }
            ],
        )
        self.assertIn("Текущая стадия: 2 томоэ", features[0]["description"])
        self.assertEqual(1, features[0]["description"].count("+10 Восприятие"))
        self.assertNotIn("Стадии из справочника", features[0]["description"])

    def test_conditions_are_visible_once_and_empty_definitions_are_omitted(self):
        features = project_inherited_features(
            {
                "clan_id": 1,
                "name": "Семья",
                "affiliation_kind": "family",
                "abilities": [
                    ability("Будущие возможности. Только после признания.", ["Только после признания."]),
                    ability("Дополнение.", ["Только после признания."]),
                ],
            },
            [{"element_id": 2, "name": "Нет правил", "abilities": []}],
        )
        self.assertEqual(1, len(features))
        self.assertIn("семьи", features[0]["name"])
        self.assertEqual(1, features[0]["description"].count("Только после признания."))


if __name__ == "__main__":
    unittest.main()
