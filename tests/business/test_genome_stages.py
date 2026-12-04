"""Resolve only explicit genome stages and preserve legacy KKG memberships."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.dossiers.approval import ImportContext, _import_progression, apply_import, validate_import
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.genomes import resolve_genome_stages, stage_code
from tests.business.storage import SqlManager


class GenomeStageResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Element).values(
                    element_id=1,
                    code="sharingan",
                    name="Шаринган",
                    kind="kekkei_genkai",
                    is_dojutsu=True,
                    stages=[{"code": "tomoe_2", "name": "2 томоэ", "aliases": ["Два томоэ"]}],
                )
            )
            connection.execute(
                sa.insert(db.Element).values(element_id=2, code="katon", name="Катон", kind="basic_element")
            )

    async def check(self, name="Шаринган", stage=None, element_id=1):
        async with self.manager.transaction() as connection:
            return await resolve_genome_stages(
                connection,
                {"genomes": [{"name": name, "stage": stage}], "elements": []},
                {"genomes.0.name": element_id},
            )

    async def test_exact_codes_names_and_explicit_aliases_resolve_without_progression(self):
        for stage in ("tomoe_2", "2 томоэ", "Два томоэ"):
            with self.subTest(stage=stage):
                stages, issues = await self.check(stage=stage)
                self.assertEqual([], issues)
                self.assertEqual("tomoe_2", stages["genomes.0.name"])
        stages, issues = await self.check()
        self.assertEqual([], issues)
        self.assertIsNone(stages["genomes.0.name"])
        self.assertEqual(
            "first",
            stage_code(
                [{"code": "first", "name": "Первая"}, {"code": "second", "name": "Вторая", "aliases": ["first"]}],
                "first",
            ),
        )

    async def test_unknown_stage_and_non_genome_target_have_precise_blocking_paths(self):
        _, issues = await self.check(stage="2")
        self.assertTrue(any("genomes.0.stage" in issue for issue in issues))
        _, issues = await self.check(name="Катон", element_id=2)
        self.assertTrue(any("genomes.0.name" in issue for issue in issues))

    async def test_unknown_stage_blocks_both_approval_validation_and_materialization(self):
        snapshot = DossierSnapshot.from_dict(
            {"profile": {"name": "Тест"}, "genomes": [{"name": "Шаринган", "stage": "четвёртая"}]}
        ).to_dict()
        actor = Actor(2, False, True, frozenset())
        row = {"submitter_user_id": 1, "request_id": 1}
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}],
            )
            # Preserve the legacy submitted-import boundary while testing the genome-stage veto.
            connection.execute(
                sa.insert(db.Request).values(
                    request_id=1,
                    request_type="character_profile",
                    submitter_user_id=1,
                )
            )
            connection.execute(
                sa.insert(db.DossierImport).values(
                    request_id=1,
                    schema_version=snapshot["schema_version"],
                    snapshot=snapshot,
                    registration_request_id=None,
                )
            )
        async with self.manager.transaction() as connection:
            issues = await validate_import(connection, actor, row, {"snapshot": snapshot, "resolutions": {}})
            self.assertTrue(any("genomes.0.stage" in issue for issue in issues))
            with self.assertRaises(ApplicationValidationError) as rejected:
                await apply_import(connection, actor, row, snapshot, {})
            self.assertIn("genomes.0.stage", rejected.exception.public_message)
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.scalar(sa.select(sa.func.count()).select_from(db.Character)))

    async def test_duplicate_legacy_and_genome_references_are_not_materialized_twice(self):
        async with self.manager.transaction() as connection:
            _, issues = await resolve_genome_stages(
                connection,
                {"genomes": [{"name": "Шаринган", "stage": "2 томоэ"}], "elements": ["Шаринган"]},
                {"genomes.0.name": 1, "elements.0": 1},
            )
        self.assertTrue(any("genomes.0.name" in issue for issue in issues))

    async def test_import_stores_canonical_stage_and_legacy_membership_renders_as_genome(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101))
            connection.execute(sa.insert(db.Character).values(character_id=11, user_id=1, name="Тест"))
        snapshot = {
            "stats": [],
            "classes": [],
            "elements": [],
            "genomes": [{"name": "Шаринган", "stage": "2 томоэ"}],
            "features": [],
            "reputations": [],
        }
        async with self.manager.transaction() as connection:
            canonical, issues = await resolve_genome_stages(connection, snapshot, {"genomes.0.name": 1})
            self.assertFalse(issues)
            context = ImportContext(connection, 11, 1, {"genomes.0.name": 1}, genome_stages=canonical)
            await _import_progression(context, snapshot)
        service = CharacterReadService(OperationFactory(self.manager))
        dossier = await service.get_dossier(telegram_id=101, character_id=11)
        self.assertEqual([], dossier.sections["development"]["elements"])
        self.assertEqual("2 томоэ", dossier.sections["development"]["genomes"][0]["stage_name"])
        self.assertIn("Текущая стадия: 2 томоэ", dossier.sections["features"][0]["description"])
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.CharacterElement).values(stage_code=None))
        legacy = await service.get_dossier(telegram_id=101, character_id=11)
        self.assertEqual("Шаринган", legacy.sections["development"]["genomes"][0]["name"])
        self.assertIsNone(legacy.sections["development"]["genomes"][0]["stage_code"])


if __name__ == "__main__":
    unittest.main()
