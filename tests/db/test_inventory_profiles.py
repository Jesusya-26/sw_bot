"""Database constraints for container and puppet component catalog profiles."""

import unittest
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.database.models.inventory import ItemTemplate
from sw_bot.database.models.inventory_profiles import ContainerProfile, PuppetComponentProfile
from tests.business.storage import SqlManager


class InventoryProfileTests(unittest.TestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")

    def add_template(self, connection, code):
        return connection.execute(
            sa.insert(ItemTemplate).values(code=code, name=code).returning(ItemTemplate.item_template_id)
        ).scalar_one()

    def test_physical_container_defaults_preserve_ordinary_item_storage(self):
        with self.manager.engine.begin() as connection:
            template_id = self.add_template(connection, "bag")
            connection.execute(
                sa.insert(ContainerProfile).values(item_template_id=template_id, storage_kind="physical")
            )
            profile = connection.execute(sa.select(ContainerProfile)).mappings().one()
        self.assertEqual("weight", profile["capacity_unit"])
        self.assertEqual(1, profile["compartment_count"])
        self.assertTrue(profile["allows_items"])
        for name in ("allows_characters", "allows_remains", "allows_techniques", "supports_stasis", "is_prepared"):
            self.assertFalse(profile[name], name)
        self.assertIsNone(profile["paper_grade"])

    def test_prepared_sealing_profiles_support_confirmed_target_capabilities(self):
        with self.manager.engine.begin() as connection:
            for grade in ("sheet", "medium", "large"):
                template_id = self.add_template(connection, grade)
                connection.execute(
                    sa.insert(ContainerProfile).values(
                        item_template_id=template_id,
                        storage_kind="sealing",
                        paper_grade=grade,
                        allows_characters=True,
                        allows_remains=True,
                        allows_techniques=True,
                        supports_stasis=True,
                        is_prepared=True,
                        max_technique_rank="B",
                        technique_specialization="attack",
                        can_cut=False,
                        max_occupants=1,
                        rule_code="prepared-attack",
                    )
                )
            self.assertEqual(3, connection.scalar(sa.select(sa.func.count()).select_from(ContainerProfile)))

    def test_projectile_compartments_have_their_own_capacity_unit(self):
        with self.manager.engine.begin() as connection:
            template_id = self.add_template(connection, "launcher")
            connection.execute(
                sa.insert(ContainerProfile).values(
                    item_template_id=template_id,
                    storage_kind="physical",
                    capacity_unit="projectile",
                    compartment_count=10,
                )
            )
            self.assertEqual(10, connection.scalar(sa.select(ContainerProfile.compartment_count)))

    def test_invalid_container_profiles_are_rejected_by_database_constraints(self):
        invalid = (
            {"storage_kind": "unknown"},
            {"storage_kind": None},
            {"capacity_unit": "slots"},
            {"capacity_unit": None},
            {"compartment_count": 0},
            {"compartment_count": -1},
            {"storage_kind": "sealing"},
            {"paper_grade": "sheet"},
            {"storage_kind": "sealing", "paper_grade": "huge"},
            {"is_prepared": True},
            {"max_technique_rank": "B"},
            {"technique_specialization": "attack"},
            {"allows_techniques": True, "max_technique_rank": "X"},
            {"allows_techniques": True, "technique_specialization": "unknown"},
            {"supports_stasis": True},
            {"max_occupants": 0},
            {"max_occupants": -1},
        )
        for index, changes in enumerate(invalid):
            with self.subTest(changes=changes), self.manager.engine.begin() as connection:
                template_id = self.add_template(connection, f"invalid-container-{index}")
                values = {"item_template_id": template_id, "storage_kind": "physical", **changes}
                with self.assertRaises(sa.exc.IntegrityError):
                    connection.execute(sa.insert(ContainerProfile).values(**values))

    def test_component_profiles_preserve_installation_and_material_requirements(self):
        with self.manager.engine.begin() as connection:
            body_id = self.add_template(connection, "wood-body")
            upgrade_id = self.add_template(connection, "body-upgrade")
            connection.execute(
                sa.insert(PuppetComponentProfile).values(
                    item_template_id=body_id,
                    component_kind="body",
                    slot_cost=3,
                    material_code="strong-wood",
                    armor_points=Decimal(4),
                )
            )
            connection.execute(
                sa.insert(PuppetComponentProfile).values(
                    item_template_id=upgrade_id,
                    component_kind="mechanism",
                    slot_cost=1,
                    units_per_installation=Decimal(5),
                    mount_scope="body",
                    requires_component_template_id=body_id,
                    requires_matching_body_material=True,
                    projectile_speed=Decimal(0),
                    agility_bonus=0,
                    melee_actions_bonus=0,
                    max_per_puppet=1,
                    immobilizes_when_deployed=True,
                )
            )
            profile = (
                connection.execute(
                    sa.select(PuppetComponentProfile).where(PuppetComponentProfile.item_template_id == upgrade_id)
                )
                .mappings()
                .one()
            )
        self.assertEqual(Decimal(5), profile["units_per_installation"])
        self.assertEqual(body_id, profile["requires_component_template_id"])
        self.assertTrue(profile["requires_matching_body_material"])
        self.assertTrue(profile["immobilizes_when_deployed"])

    def test_component_defaults_allow_all_supported_component_kinds(self):
        kinds = ("body", "mobility", "mobility_upgrade", "mechanism", "chakra_core", "extra_limb", "other")
        with self.manager.engine.begin() as connection:
            for kind in kinds:
                template_id = self.add_template(connection, kind)
                connection.execute(
                    sa.insert(PuppetComponentProfile).values(
                        item_template_id=template_id, component_kind=kind, slot_cost=1
                    )
                )
            profiles = connection.execute(sa.select(PuppetComponentProfile)).mappings().all()
        self.assertEqual(len(kinds), len(profiles))
        for profile in profiles:
            self.assertEqual(Decimal(1), profile["units_per_installation"])
            self.assertEqual("any", profile["mount_scope"])
            self.assertFalse(profile["requires_matching_body_material"])
            self.assertFalse(profile["immobilizes_when_deployed"])

    def test_invalid_component_profiles_are_rejected_by_database_constraints(self):
        invalid = (
            {"component_kind": "unknown"},
            {"component_kind": None},
            {"slot_cost": 0},
            {"slot_cost": -1},
            {"units_per_installation": 0},
            {"units_per_installation": -1},
            {"mount_scope": "mouth"},
            {"armor_points": -1},
            {"agility": 0},
            {"agility": -1},
            {"melee_actions": 0},
            {"melee_actions": -1},
            {"agility_bonus": -1},
            {"melee_actions_bonus": -1},
            {"max_per_puppet": 0},
            {"projectile_speed": -1},
        )
        for index, changes in enumerate(invalid):
            with self.subTest(changes=changes), self.manager.engine.begin() as connection:
                template_id = self.add_template(connection, f"invalid-component-{index}")
                values = {"item_template_id": template_id, "component_kind": "mechanism", "slot_cost": 1, **changes}
                with self.assertRaises(sa.exc.IntegrityError):
                    connection.execute(sa.insert(PuppetComponentProfile).values(**values))

    def test_component_cannot_require_itself(self):
        with self.manager.engine.begin() as connection:
            template_id = self.add_template(connection, "self-requiring")
            with self.assertRaises(sa.exc.IntegrityError):
                connection.execute(
                    sa.insert(PuppetComponentProfile).values(
                        item_template_id=template_id,
                        component_kind="mechanism",
                        slot_cost=1,
                        requires_component_template_id=template_id,
                    )
                )

    def test_profiles_restrict_deleting_their_catalog_templates(self):
        for model, values in (
            (ContainerProfile, {"storage_kind": "physical"}),
            (PuppetComponentProfile, {"component_kind": "body", "slot_cost": 1}),
        ):
            with self.subTest(model=model.__name__), self.manager.engine.begin() as connection:
                template_id = self.add_template(connection, model.__tablename__)
                connection.execute(sa.insert(model).values(item_template_id=template_id, **values))
                with self.assertRaises(sa.exc.IntegrityError):
                    connection.execute(sa.delete(ItemTemplate).where(ItemTemplate.item_template_id == template_id))

    def test_profile_foreign_keys_are_explicitly_restrictive(self):
        for model in (ContainerProfile, PuppetComponentProfile):
            foreign_key = next(iter(model.__table__.c.item_template_id.foreign_keys))
            self.assertEqual("inventory.item_templates.item_template_id", foreign_key.target_fullname)
            self.assertEqual("RESTRICT", foreign_key.ondelete)
        dependency = next(iter(PuppetComponentProfile.__table__.c.requires_component_template_id.foreign_keys))
        self.assertEqual("inventory.puppet_component_profiles.item_template_id", dependency.target_fullname)
        self.assertEqual("RESTRICT", dependency.ondelete)


if __name__ == "__main__":
    unittest.main()
