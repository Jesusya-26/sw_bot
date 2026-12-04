"""One reviewed definition serves both learned and prepared sealed techniques."""

import unittest
from copy import deepcopy
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from tests.business.test_catalog_batch import CatalogFixture


class CatalogGroupingIntegrationTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def prepared_pair(self, sealed_rank="C"):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=2, code="scroll", name="Свиток", is_container=True, capacity="10"
                )
            )
            connection.execute(
                sa.insert(db.ContainerProfile).values(
                    item_template_id=2,
                    storage_kind="sealing",
                    paper_grade="medium",
                    allows_items=False,
                    allows_techniques=True,
                    max_technique_rank="C",
                    technique_specialization="attack",
                )
            )
        request, card = await self.prepared(
            [
                {
                    "key": "scroll",
                    "name": "Свиток",
                    "quantity": "1",
                    "location": "carried",
                    "sealed_technique": {"technique": {"name": "Искра", "rank": sealed_rank}},
                }
            ]
        )
        snapshot = deepcopy(card.snapshot)
        snapshot["techniques"] = [
            {
                "kind": "combat",
                "name": "Искра",
                "rank": "C",
                "technique_type": "attack",
                "chakra_control_required": "2.5",
                "description": "Полное описание изученной техники.",
                "status": "known",
            }
        ]
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        return request, card

    async def test_batch_proposal_creates_one_rich_definition_for_learned_and_sealed_uses(self):
        request, card = await self.prepared_pair()
        paths = ["techniques.0.name", "inventory.0.sealed_technique.technique"]
        selected = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=paths,
            create_new=True,
            expected_version=card.version,
        )
        self.assertEqual(selected.version, card.version + 1)
        self.assertEqual(selected.payload["resolutions"][paths[0]], selected.payload["resolutions"][paths[1]])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                0, connection.execute(sa.select(sa.func.count()).select_from(db.CombatTechnique)).scalar_one()
            )
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        self.assertEqual(preview.snapshot, card.snapshot)

        await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=selected.version
        )

        with self.manager.engine.connect() as connection:
            technique = connection.execute(sa.select(db.CombatTechnique)).mappings().one()
            learned_id = connection.execute(sa.select(db.CharacterCombatTechnique.combat_technique_id)).scalar_one()
            sealed_id = connection.execute(sa.select(db.SealedTechnique.technique_id)).scalar_one()
        self.assertEqual(technique["combat_technique_id"], learned_id)
        self.assertEqual(learned_id, sealed_id)
        self.assertEqual(technique["rank"], "C")
        self.assertEqual(technique["technique_type"], "attack")
        self.assertEqual(technique["activation_chakra_cost"], Decimal("8"))
        self.assertIsNone(technique["maintenance_chakra_cost"])
        self.assertEqual(technique["chakra_control_required"], Decimal("2.5"))
        self.assertEqual(technique["description"], "Полное описание изученной техники.")

    async def test_batch_rejects_conflicting_learned_and_sealed_ranks_without_saving(self):
        request, card = await self.prepared_pair(sealed_rank="D")
        with self.assertRaises(ApplicationValidationError):
            await self.services.catalogs.confirm_entries(
                telegram_id=102,
                request_id=request.request_id,
                paths=["techniques.0.name", "inventory.0.sealed_technique.technique"],
                create_new=True,
                expected_version=card.version,
            )
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(current.version, card.version)
        self.assertEqual(current.resolutions, {})
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                0, connection.execute(sa.select(sa.func.count()).select_from(db.CombatTechnique)).scalar_one()
            )


if __name__ == "__main__":
    unittest.main()
