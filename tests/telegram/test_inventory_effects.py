"""Equipment changes are named, compact and contain no internal transport fields."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.handlers.form_common import describe_effect_changes, describe_effects
from sw_bot.interfaces.telegram.handlers.review_changes import review_change_text
from sw_bot.interfaces.telegram.inventory_effects import InventoryEffectPresenter


class InventoryEffectPresentationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.items = [
            {"inventory_item_id": 7, "item_template_id": 1, "name": "Кунай", "quantity": "3", "location": "carried"},
            {"inventory_item_id": 8, "item_template_id": 2, "name": "Рюкзак", "quantity": "1", "location": "equipped"},
            {
                "inventory_item_id": 9,
                "item_template_id": 1,
                "name": "Кунай",
                "quantity": "1",
                "location": "carried",
                "retired_at": datetime.now(timezone.utc),
            },
        ]
        self.services = SimpleNamespace(
            inventory_changes=SimpleNamespace(
                get_inventory=AsyncMock(return_value={"items": self.items, "state_token": "f" * 64})
            ),
            character_queries=SimpleNamespace(
                get_dossier=AsyncMock(
                    return_value=SimpleNamespace(name="Куби", sections={"development": {"classes": []}, "features": []})
                )
            ),
            catalogs=SimpleNamespace(get_entry=AsyncMock(side_effect=self.catalog)),
        )

    @staticmethod
    async def catalog(*, kind, entry_id, **_kwargs):
        return {
            "name": {
                ("item", 1): "Кунай",
                ("item", 2): "Рюкзак",
                ("item", 3): "Сюрикен",
                ("combat", 5): "Запечатывание атак",
            }[(kind, entry_id)],
            "rank": "A",
        }

    def effect(self, action="update", **patch):
        return {
            "kind": "inventory",
            "character_id": 1,
            "action": action,
            "inventory_item_id": 7,
            "expected_state": "f" * 64,
            "changes": {},
            **patch,
        }

    async def test_effect_labels_resolve_retired_names_parent_and_catalog_replacement(self):
        effects = [
            self.effect(
                changes={
                    "item_template_id": 3,
                    "parent_item_id": 8,
                    "location": None,
                    "placement_kind": "stored",
                    "condition": "damaged",
                    "durability": "50",
                }
            ),
            self.effect("remove", inventory_item_id=9, quantity="1"),
        ]
        text = await describe_effects(self.services, 101, effects)
        for expected in ("Снаряжение", "Куби", "Кунай", "Сюрикен", "Рюкзак", "Изменить", "Списать", "Повреждено", "50"):
            self.assertIn(expected, text)
        for internal in ("expected_state", "parent_item_id", "item_template_id", "durability", "f" * 64):
            self.assertNotIn(internal, text)
        self.services.inventory_changes.get_inventory.assert_awaited_once_with(
            telegram_id=101, character_id=1, include_retired=True
        )
        self.services.character_queries.get_dossier.assert_awaited_once()

    async def test_before_after_list_groups_concrete_additions_without_stale_usage(self):
        effect = self.effect("add", inventory_item_id=None, item_template_id=1, quantity="2")
        after = [
            {
                "inventory_item_id": -index,
                "item_template_id": 1,
                "name": "Кунай",
                "quantity": "1",
                "location": "carried",
                "usage": {"stale": "DO NOT SHOW"},
            }
            for index in (1, 2)
        ]
        text = await describe_effect_changes(self.services, 101, [{"effect": effect, "before": None, "after": after}])
        self.assertIn("До:\nнет", text)
        self.assertIn("После:\nКунай ×2", text)
        self.assertNotIn("DO NOT SHOW", text)
        self.assertNotIn("stale", text)
        self.assertNotIn("inventory_item_id", text)

    async def test_full_writeoff_preserves_name_but_marks_after_as_retired(self):
        before = dict(self.items[0])
        after = {**before, "retired_at": datetime.now(timezone.utc)}
        text = await describe_effect_changes(
            self.services, 101, [{"effect": self.effect("remove"), "before": before, "after": after}]
        )
        self.assertIn("До:\nКунай ×3", text)
        self.assertIn("После:\nКунай ×3 — списано", text)
        self.assertNotIn("retired_at", text)

    async def test_sealing_operation_is_named_without_exposing_json(self):
        effect = self.effect(changes={"sealing_technique_id": 5})
        text = await describe_effects(self.services, 101, [effect])
        self.assertIn("Техника запечатывания: Запечатывание атак [A]", text)
        self.assertNotIn("sealing_technique_id", text)

    async def test_review_only_compares_changed_sealed_technique_attribution(self):
        effect = self.effect(changes={"technique_owner_character_id": 2, "technique_owner_ninjutsu": "4"})
        before = {
            **self.items[0],
            "condition": None,
            "durability": None,
            "sealed_technique": {
                "technique": {"name": "Копьё Бога Грома", "rank": "A"},
                "sealing_technique": {"name": "Запечатывание атак", "rank": "A"},
                "sealed_by_name": "Куби",
                "sealed_by_ninjutsu": "3",
            },
        }
        after = {
            **before,
            "sealed_technique": {
                **before["sealed_technique"],
                "technique_owner_name": "Шираюки Бенико",
                "technique_owner_ninjutsu": "4",
            },
        }
        presenter = await InventoryEffectPresenter.load(self.services, 101, [effect])
        group = await presenter.comparison({"effect": effect, "before": before, "after": after})
        self.assertEqual(
            group["rows"],
            [
                {
                    "label": "Владелец техники",
                    "before": "—",
                    "after": "Шираюки Бенико (Ниндзюцу 4)",
                }
            ],
        )
        self.assertEqual(
            review_change_text([group], "Куби"), "Кунай\n• Владелец техники — — → Шираюки Бенико (Ниндзюцу 4)"
        )

    async def test_non_inventory_effect_keeps_existing_rendering_and_does_not_load_inventory(self):
        text = await describe_effects(self.services, 101, [{"kind": "wallet", "character_id": 1, "amount_ryo": 5}])
        self.assertIn("Вид: Рё", text)
        self.assertIn("Изменение рё: 5", text)
        self.services.inventory_changes.get_inventory.assert_not_awaited()

    async def test_fifty_equivalent_writeoffs_have_one_compact_preview(self):
        self.items[:] = [
            {"inventory_item_id": index, "item_template_id": 1, "name": "Кунай", "quantity": "1", "location": "carried"}
            for index in range(1, 51)
        ]
        effects = [
            self.effect("remove", inventory_item_id=item["inventory_item_id"], quantity="1") for item in self.items
        ]
        text = await describe_effects(self.services, 101, effects)
        self.assertEqual(text.count("Списать: Кунай ×1"), 1)
        self.assertIn("Операций: 50", text)
        self.assertLess(len(text), 300)
        changes = [
            {"effect": effect, "before": item, "after": {**item, "retired_at": datetime.now(timezone.utc)}}
            for effect, item in zip(effects, self.items)
        ]
        preview = await describe_effect_changes(self.services, 101, changes)
        self.assertEqual(preview.count("До:"), 1)
        self.assertIn("Операций: 50", preview)
        self.assertLess(len(preview), 500)
