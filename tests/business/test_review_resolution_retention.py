"""Unrelated corrections keep confirmed catalog choices without reusing shifted rows."""

import unittest
from copy import deepcopy

from tests.business.test_catalog_batch import CatalogFixture


class ReviewResolutionRetentionTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def confirmed(self):
        request, card = await self.prepared()
        draft = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.0.name", "inventory.1.name"],
            existing_id=1,
            expected_version=card.version,
        )
        return request, draft

    async def test_profile_correction_preserves_both_catalog_choices(self):
        request, draft = await self.confirmed()
        snapshot = deepcopy(draft.payload["snapshot"])
        snapshot["profile"]["height_cm"] = "170"
        changed = await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=draft.version,
        )
        self.assertEqual(changed.payload["resolutions"], draft.payload["resolutions"])

    async def test_changed_reference_invalidates_only_its_own_choice(self):
        request, draft = await self.confirmed()
        snapshot = deepcopy(draft.payload["snapshot"])
        snapshot["inventory"][0]["catalog_name"] = "Другой предмет"
        changed = await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=draft.version,
        )
        self.assertEqual(changed.payload["resolutions"], {"inventory.1.name": {"existing_id": 1}})

    async def test_shifted_same_named_item_cannot_inherit_another_items_confirmation(self):
        request, draft = await self.confirmed()
        snapshot = deepcopy(draft.payload["snapshot"])
        snapshot["inventory"].pop(0)
        changed = await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=draft.version,
        )
        self.assertEqual(changed.payload["resolutions"], {})
