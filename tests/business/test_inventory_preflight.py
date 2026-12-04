"""Catch projectile import failures during the read-only review preview."""

import unittest

import sqlalchemy as sa

from sw_bot.application.identity import Actor
from sw_bot.database import models as m
from sw_bot.modules.dossiers.approval import validate_import
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from tests.business.storage import SqlManager


def projectile_snapshot(*, senbon_quantity="50", kunai_quantity="3"):
    return DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "Тестовый шиноби", "village": "none", "rank": "genin"},
            "inventory": [
                {
                    "key": "launcher",
                    "name": "Пусковой механизм",
                    "quantity": "1",
                    "location": "carried",
                    "is_container": True,
                },
                {
                    "key": "senbon",
                    "name": "Сенбон с парализующим ядом",
                    "quantity": senbon_quantity,
                    "parent_key": "launcher",
                    "placement_kind": "stored",
                    "is_container": False,
                    "weight": "0.1",
                },
                {
                    "key": "kunai",
                    "name": "Аэродинамический кунай",
                    "quantity": kunai_quantity,
                    "parent_key": "launcher",
                    "placement_kind": "stored",
                    "is_container": False,
                },
            ],
        }
    ).to_dict()


class ProjectileImportPreflightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.actor = Actor(user_id=2, is_blocked=False, is_superadmin=True, admin_village_ids=frozenset())
        self.resolutions = {
            "inventory.0.name": {"existing_id": 1},
            "inventory.1.name": {
                "create_new": True,
                "metadata": {
                    "catalog_kind": "special_order",
                    "name": "Сенбон с парализующим ядом",
                    "description": "Игла с парализующим ядом.",
                    "category": "ammo",
                    "weight": "0.1",
                    "is_wearable": False,
                    "is_container": False,
                },
            },
            "inventory.2.name": {"existing_id": 2},
        }
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.TelegramUser),
                [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}],
            )
            # This read-only preflight exercises an immutable import submitted before registration gating.
            connection.execute(
                sa.insert(m.Request).values(
                    request_id=1,
                    request_type="character_profile",
                    submitter_user_id=1,
                )
            )
            connection.execute(
                sa.insert(m.DossierImport).values(
                    request_id=1,
                    schema_version=2,
                    snapshot=projectile_snapshot(),
                    registration_request_id=None,
                )
            )
            connection.execute(sa.insert(m.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            connection.execute(
                sa.insert(m.ItemTemplate),
                [
                    {
                        "item_template_id": 1,
                        "code": "launcher",
                        "name": "Пусковой механизм",
                        "is_container": True,
                        "capacity": "10",
                        "projectiles_per_unit": None,
                    },
                    {
                        "item_template_id": 2,
                        "code": "kunai",
                        "name": "Аэродинамический кунай",
                        "is_container": False,
                        "capacity": None,
                        "projectiles_per_unit": None,
                    },
                ],
            )
            connection.execute(
                sa.insert(m.ContainerProfile).values(
                    item_template_id=1, storage_kind="physical", capacity_unit="projectile"
                )
            )

    async def preview(self, snapshot=None, resolutions=None):
        async with self.manager.transaction() as connection:
            return await validate_import(
                connection,
                self.actor,
                {
                    "request_id": 1,
                    "request_type": "character_profile",
                    "submitter_user_id": 1,
                    "subject_character_id": None,
                    "subject_village_id": None,
                },
                {"snapshot": snapshot or projectile_snapshot(), "resolutions": resolutions or self.resolutions},
            )

    def confirm_factors(self):
        self.resolutions["inventory.1.name"]["metadata"]["projectiles_per_unit"] = "0.1"
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(m.ItemTemplate).where(m.ItemTemplate.item_template_id == 2).values(projectiles_per_unit="1")
            )

    async def test_preview_blocks_missing_proposed_and_existing_factors_without_writes(self):
        statements = []

        def record_sql(_connection, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        sa.event.listen(self.manager.engine, "before_cursor_execute", record_sql)
        try:
            issues = await self.preview()
        finally:
            sa.event.remove(self.manager.engine, "before_cursor_execute", record_sql)

        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT") for statement in statements))
        for path, name in (
            ("inventory.1.name", "Сенбон с парализующим ядом"),
            ("inventory.2.name", "Аэродинамический кунай"),
        ):
            with self.subTest(path=path):
                issue = next((issue for issue in issues if issue.startswith(path + ":")), None)
                self.assertIsNotNone(issue, issues)
                self.assertIn(name, issue)
                self.assertIn("Пусковой механизм", issue)
                self.assertIn("справочник", issue.casefold())
        with self.manager.engine.connect() as connection:
            self.assertEqual(2, connection.scalar(sa.select(sa.func.count()).select_from(m.ItemTemplate)))
            self.assertEqual(0, connection.scalar(sa.select(sa.func.count()).select_from(m.InventoryItem)))

    async def test_confirmed_fractional_and_whole_factors_allow_eight_and_ten_units(self):
        self.confirm_factors()
        for kunai_quantity in ("3", "5"):
            with self.subTest(kunai_quantity=kunai_quantity):
                self.assertEqual([], await self.preview(projectile_snapshot(kunai_quantity=kunai_quantity)))

    async def test_preview_rejects_eleven_units_in_ten_unit_launcher(self):
        self.confirm_factors()

        issues = await self.preview(projectile_snapshot(kunai_quantity="6"))

        self.assertEqual(1, len(issues), issues)
        self.assertTrue(issues[0].startswith("inventory.0:"), issues)
        self.assertIn("Пусковой механизм", issues[0])
        self.assertIn("11", issues[0])
        self.assertIn("10", issues[0])

    async def test_unknown_launcher_capacity_is_reported_on_the_parent(self):
        self.confirm_factors()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(m.ItemTemplate).where(m.ItemTemplate.item_template_id == 1).values(capacity=None)
            )

        issues = await self.preview()

        self.assertEqual(1, len(issues), issues)
        self.assertTrue(issues[0].startswith("inventory.0:"), issues)
        self.assertIn("справочник", issues[0].casefold())

    async def test_projectile_compartments_require_a_valid_explicit_child_index(self):
        self.confirm_factors()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(m.ContainerProfile).values(compartment_count=2))
        for compartment in (None, 3):
            with self.subTest(compartment=compartment):
                snapshot = projectile_snapshot()
                snapshot["inventory"][1]["compartment_index"] = compartment
                snapshot["inventory"][2]["compartment_index"] = 1
                issues = await self.preview(snapshot)
                self.assertEqual(1, len(issues), issues)
                self.assertTrue(issues[0].startswith("inventory.1.compartment_index:"), issues)

    async def test_capacity_is_counted_per_compartment(self):
        self.confirm_factors()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(m.ContainerProfile).values(compartment_count=2))
        snapshot = projectile_snapshot(senbon_quantity="100", kunai_quantity="10")
        snapshot["inventory"][1]["compartment_index"] = 1
        snapshot["inventory"][2]["compartment_index"] = 2

        self.assertEqual([], await self.preview(snapshot))

    async def test_unknown_factors_in_weight_containers_do_not_block_preview(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(m.ContainerProfile).values(capacity_unit="weight"))

        self.assertEqual([], await self.preview())

    async def test_preview_blocks_nonfinite_existing_and_nonpositive_proposed_factors(self):
        self.resolutions["inventory.1.name"]["metadata"]["projectiles_per_unit"] = "0"
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(m.ItemTemplate)
                .where(m.ItemTemplate.item_template_id == 2)
                .values(projectiles_per_unit="Infinity")
            )

        issues = await self.preview()

        self.assertEqual({"inventory.1.name", "inventory.2.name"}, {issue.split(":", 1)[0] for issue in issues})

    async def test_mounted_children_and_personally_sealed_cargo_do_not_consume_projectiles(self):
        snapshot = projectile_snapshot()
        snapshot["inventory"][0]["mount_host"] = {"slot_capacity": 2, "part_kind": "limb"}
        snapshot["features"] = [
            {
                "key": "talent",
                "name": "Личное хранилище",
                "feature_type": "unique_talent",
                "description": "Личная способность хранить снаряжение.",
                "is_active": True,
            }
        ]
        snapshot["inventory"][0]["sealing_profile"] = {
            "source_feature_key": "talent",
            "allowed_character": "self",
            "carrier_size_class": "small",
            "equivalent_paper_grade": "sheet",
            "capacity": "10",
            "capacity_mode": "bounded",
            "compartment_count": 1,
            "allows_items": True,
            "allows_artifacts": False,
            "allows_characters": False,
            "allows_remains": False,
            "allows_techniques": False,
            "supports_stasis": False,
            "sealing_technique": {"name": "Запечатывание снаряжения", "rank": "A"},
        }
        snapshot["inventory"][1]["placement_kind"] = "mounted"
        snapshot["inventory"][2]["placement_kind"] = "sealed"
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(m.CombatTechnique).values(name="Запечатывание снаряжения", rank="A"))

        self.assertEqual([], await self.preview(snapshot))
