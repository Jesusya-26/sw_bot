"""Personal inventory proposals use typed forms and stable feature references."""

import unittest

from sw_bot.interfaces.telegram.editor.fields import choices_for
from sw_bot.modules.dossiers import editing
from sw_bot.modules.dossiers.contracts import DossierSnapshot


class InstanceEditingTests(unittest.TestCase):
    def snapshot(self):
        return DossierSnapshot.from_dict(
            {
                "features": [{"name": "Особый талант", "feature_type": "unique_talent"}],
                "inventory": [{"key": "kunai", "name": "Кунай", "quantity": "1"}],
            }
        )

    def test_initialize_profile_promotes_legacy_without_changing_its_catalog(self):
        original = self.snapshot()
        changed = editing.set_inventory_extension(original, 0, "sealing_profile", True)
        self.assertEqual(changed.schema_version, 2)
        self.assertEqual(changed.inventory[0]["catalog_name"], "Кунай")
        self.assertIsNone(changed.inventory[0]["is_container"])
        self.assertEqual(original.schema_version, 1)
        fields = {field.path for field in editing.editable_fields(changed)}
        self.assertIn("inventory.0.sealing_profile.source_feature_key", fields)
        self.assertNotIn("features.0.key", fields)

    def test_scalar_edits_remain_typed_and_feature_reference_is_stable(self):
        changed = editing.set_inventory_extension(self.snapshot(), 0, "sealing_profile", True)
        feature_key = changed.features[0]["key"]
        for path, value in (
            ("inventory.0.sealing_profile.source_feature_key", feature_key),
            ("inventory.0.sealing_profile.capacity", "10,5"),
            ("inventory.0.sealing_profile.compartment_count", "1"),
            ("inventory.0.sealing_profile.allows_items", "да"),
            ("inventory.0.sealing_profile.carrier_size_class", "small"),
        ):
            changed = editing.set_field(changed, path, value)
        profile = changed.inventory[0]["sealing_profile"]
        self.assertEqual(profile["capacity"], "10.5")
        self.assertEqual(profile["compartment_count"], 1)
        self.assertIs(profile["allows_items"], True)
        self.assertEqual(profile["source_feature_key"], feature_key)
        self.assertEqual(profile["equivalent_paper_grade"], "sheet")

    def test_referenced_feature_cannot_be_removed_and_nested_reference_can_be_initialized(self):
        changed = editing.set_inventory_extension(self.snapshot(), 0, "sealing_profile", True)
        changed = editing.set_field(
            changed, "inventory.0.sealing_profile.source_feature_key", changed.features[0]["key"]
        )
        with self.assertRaisesRegex(ValueError, "используется"):
            editing.require_feature_removable(changed, 0)
        changed = editing.set_inventory_extension(changed, 0, "sealing_profile.sealing_technique", True)
        self.assertIn("name", changed.inventory[0]["sealing_profile"]["sealing_technique"])
        changed = editing.set_inventory_extension(changed, 0, "sealing_profile", False)
        editing.require_feature_removable(changed, 0)

    def test_parent_choices_use_the_selected_storage_channel(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "inventory": [
                    {"key": "kunai", "name": "Кунай", "sealing_profile": {}},
                    {"key": "host", "name": "Протез", "mount_host": {}},
                    {"key": "bag", "name": "Сумка", "is_container": True},
                    {"key": "child", "name": "Снаряд", "placement_kind": "sealed"},
                ],
            }
        )
        path = "inventory.3.parent_key"
        self.assertEqual({value for _, value in choices_for(snapshot, path)}, {"—", "kunai", "bag"})
        mounted = editing.set_field(snapshot, "inventory.3.placement_kind", "mounted")
        self.assertEqual({value for _, value in choices_for(mounted, path)}, {"—", "host"})
        stored = editing.set_field(snapshot, "inventory.3.placement_kind", "stored")
        self.assertEqual({value for _, value in choices_for(stored, path)}, {"—", "bag"})


if __name__ == "__main__":
    unittest.main()
