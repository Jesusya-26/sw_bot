"""Contracts for concrete assemblies and durable containment history."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models
from tests.business.storage import SqlManager


class CompositeInventoryTest(unittest.TestCase):
    def test_models_are_registered_with_real_foreign_keys(self):
        names = (
            "PuppetAssembly",
            "PuppetPart",
            "PuppetInstallation",
            "PuppetChakraCore",
            "CharacterRemains",
            "ContainedCharacter",
            "SealedItem",
            "SealedTechnique",
        )
        for name in names:
            with self.subTest(name=name):
                table = getattr(models, name).__table__
                self.assertEqual("inventory", table.schema)
                self.assertTrue(table.foreign_keys)
                self.assertFalse(any(isinstance(c.type, sa.JSON) for c in table.columns))

    def test_legacy_item_defaults_to_storage_and_root_cannot_be_mounted(self):
        manager = SqlManager()
        with manager.engine.begin() as conn:
            conn.execute(sa.insert(models.ItemTemplate).values(item_template_id=1, code="old", name="Old"))
            conn.execute(
                sa.insert(models.InventoryItem).values(
                    inventory_item_id=1, character_id=1, item_template_id=1, location="carried"
                )
            )
            row = conn.execute(sa.select(models.InventoryItem.placement_kind)).scalar_one()
            self.assertEqual("stored", row)
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(sa.update(models.InventoryItem).values(placement_kind="mounted"))

    def test_one_active_placement_and_refill_history(self):
        manager = SqlManager()
        with manager.engine.begin() as conn:
            conn.execute(sa.insert(models.ContainedCharacter).values(character_id=5, container_item_id=1))
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(sa.insert(models.ContainedCharacter).values(character_id=5, container_item_id=2))
            conn.execute(sa.update(models.ContainedCharacter).values(released_at=sa.func.current_timestamp()))
            conn.execute(sa.insert(models.ContainedCharacter).values(character_id=5, container_item_id=2))
            conn.execute(sa.insert(models.SealedTechnique).values(container_item_id=3, technique_id=1))
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(sa.insert(models.SealedTechnique).values(container_item_id=3, technique_id=2))
            conn.execute(sa.update(models.SealedTechnique).values(consumed_at=sa.func.current_timestamp()))
            conn.execute(sa.insert(models.SealedTechnique).values(container_item_id=3, technique_id=2))

    def test_chakra_selection_is_complete_and_distinct(self):
        manager = SqlManager()
        with manager.engine.begin() as conn:
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(
                    sa.insert(models.PuppetChakraCore).values(inventory_item_id=1, source_character_id=2, element_id=1)
                )
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(
                    sa.insert(models.PuppetChakraCore).values(
                        inventory_item_id=1,
                        source_character_id=2,
                        element_id=1,
                        technique_1_id=1,
                        technique_2_id=1,
                        technique_3_id=2,
                    )
                )
            conn.execute(
                sa.insert(models.PuppetChakraCore).values(
                    inventory_item_id=1,
                    source_character_id=2,
                    element_id=1,
                    technique_1_id=1,
                    technique_2_id=2,
                    technique_3_id=3,
                )
            )

    def test_parent_deletion_cannot_cascade_into_contents(self):
        parent_fk = next(
            fk
            for fk in models.InventoryItem.__table__.foreign_key_constraints
            if fk.name == "inventory_items_parent_same_character_fk"
        )
        self.assertEqual("RESTRICT", parent_fk.ondelete)

    def test_deployment_preserves_ownership_but_cannot_be_nested(self):
        manager = SqlManager()
        with manager.engine.begin() as conn:
            conn.execute(
                sa.insert(models.InventoryItem).values(
                    inventory_item_id=1, character_id=5, item_template_id=1, location="carried", is_deployed=True
                )
            )
            self.assertEqual(5, conn.execute(sa.select(models.InventoryItem.character_id)).scalar_one())
            with self.assertRaises(sa.exc.IntegrityError):
                conn.execute(sa.update(models.InventoryItem).values(parent_item_id=2, location=None))
