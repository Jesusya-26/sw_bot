import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.business.storage import SqlManager


class ElementStageContractTests(unittest.TestCase):
    def test_catalog_does_not_assign_a_character_stage_implicitly(self):
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        with manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=9001))
            connection.execute(sa.insert(db.Character).values(character_id=1, user_id=1, name="Тест"))
            connection.execute(
                sa.insert(db.Element).values(
                    element_id=1,
                    code="eyes",
                    name="Глаза",
                    kind="kekkei_genkai",
                    is_dojutsu=True,
                    stages=[{"code": "rank_1", "name": "1 ранг", "description": "Условия"}],
                )
            )
            connection.execute(sa.insert(db.CharacterElement).values(character_id=1, element_id=1))
            self.assertIsNone(connection.execute(sa.select(db.CharacterElement.stage_code)).scalar_one())
            connection.execute(sa.update(db.CharacterElement).values(stage_code="rank_1"))
            self.assertEqual(connection.execute(sa.select(db.CharacterElement.stage_code)).scalar_one(), "rank_1")

    def test_stage_contract_rejects_duplicate_codes_and_malformed_data(self):
        from sw_bot.modules.catalogs.element_stages import validate_stages

        valid = {
            "code": "tomoe_1",
            "name": "1 томоэ",
            "description": "Текст",
            "conditions": [],
            "aliases": [],
            "source": {"node_path": "4"},
        }
        validate_stages([valid])
        for value in (
            {},
            [valid, valid],
            [{**valid, "code": ""}],
            [{**valid, "name": " "}],
            [{**valid, "conditions": [1]}],
            [{**valid, "source": []}],
            [{**valid, "aliases": [None]}],
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_stages(value)


if __name__ == "__main__":
    unittest.main()
