"""Safe shared catalog choices on a separate, versioned moderator draft."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class CatalogFixture:
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}],
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="home", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(sa.insert(db.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            seed_approved_registration(connection, owner_user_id=1, village_id=1, reviewer_user_id=2)
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=1, code="kunai", name="Кунай", is_container=False, weight="99"
                )
            )

    async def prepared(self, inventory=None):
        draft = await self.services.dossiers.start_import(telegram_id=101)
        await self.services.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        await self.services.dossiers.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "schema_version": 2,
                "profile": {"name": "Куби", "village": "Коноха", "rank": "Генин"},
                "inventory": inventory
                or [
                    {"key": "first", "name": "Кунай (запечатан)", "catalog_name": "Кунай", "weight": "1"},
                    {"key": "second", "name": "Кунай (крафт)", "catalog_name": "Кунай", "weight": "1"},
                ],
            },
        )
        request = await self.services.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        return request, card


class CatalogBatchTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_technique_fields_and_ownership_are_materialized_with_the_dossier(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 2).values(is_superadmin=True)
            )
            connection.execute(sa.insert(db.Clan).values(clan_id=1, name="Клан Листа", village_id=1))
            connection.execute(
                sa.update(db.CharacterRegistrationRequestDetail).values(
                    clan_id=1, origin_post_urls=["https://example.org/fixture/origin/1"]
                )
            )
        request, card = await self.prepared(
            [{"key": "kunai", "name": "Кунай", "quantity": "1", "weight": "99", "location": "carried"}]
        )
        snapshot = deepcopy(card.snapshot)
        snapshot["profile"]["clan"] = "Клан Листа"
        snapshot["techniques"] = [
            {"name": "Стрела из досье", "kind": "combat", "rank": "C", "status": "known"},
            {"name": "Дипломатия из досье", "kind": "social", "status": "known"},
        ]
        draft = await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        edits = [
            {"name": "Стрела листа", "rank": "A", "description": "новый эффект", "activation_cost_override": "12"},
            {"name": "Дипломатия листа", "is_basic": True, "description": "новое описание"},
        ]
        for index, fields in enumerate(edits):
            path = f"techniques.{index}.name"
            preview = await self.services.catalogs.preview_technique_proposal(
                telegram_id=102,
                request_id=request.request_id,
                path=path,
                expected_version=draft.version,
                metadata={**fields, "clan_id": 1, "owner_dossier": True, "access_reviewed": True},
            )
            draft = await self.services.catalogs.confirm_entries(
                telegram_id=102,
                request_id=request.request_id,
                paths=[path],
                expected_version=draft.version,
                create_new=True,
                metadata=preview,
            )
            self.assertEqual(draft.payload["snapshot"]["techniques"][index]["name"], fields["name"])
        with self.manager.engine.connect() as connection:
            for model in (db.CombatTechnique, db.SocialTechnique):
                self.assertIsNone(connection.execute(sa.select(model)).first())
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(card.can_approve, card.issues)
        await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=draft.version
        )
        with self.manager.engine.connect() as connection:
            character_id = connection.execute(sa.select(db.Character.character_id)).scalar_one()
            combat = connection.execute(sa.select(db.CombatTechnique)).mappings().one()
            social = connection.execute(sa.select(db.SocialTechnique)).mappings().one()
        for technique in (combat, social):
            self.assertEqual(technique["owner_character_id"], character_id)
            self.assertEqual(technique["clan_id"], 1)
            self.assertTrue(technique["access_reviewed"])
        self.assertEqual(
            (combat["name"], combat["rank"], str(combat["activation_chakra_cost"])), ("Стрела листа", "A", "12.000")
        )
        self.assertEqual(social["name"], "Дипломатия листа")
        self.assertTrue(social["is_basic"])

    async def test_unique_definition_and_personal_improvements_are_created_separately(self):
        request, card = await self.prepared(
            [{"key": "token", "name": "Из исходника", "quantity": "1", "location": "carried"}]
        )
        draft = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.0.name"],
            expected_version=card.version,
            create_new=True,
            metadata={
                "catalog_kind": "unique",
                "name": "Личный медальон",
                "description": "Памятная вещь.",
                "category": "other",
                "weight": "1",
                "is_container": False,
                "is_wearable": True,
                "equipment_group": None,
            },
            instance_updates={
                "0": {
                    "modifications": [
                        {
                            "name": "Гравировка",
                            "description": "Знак мастера",
                            "modification_type": "custom",
                            "author": None,
                            "properties": {},
                        }
                    ],
                    "sealed_technique": None,
                }
            },
        )
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=draft.version
        )
        with self.manager.engine.connect() as connection:
            template = (
                connection.execute(sa.select(db.ItemTemplate).where(db.ItemTemplate.name == "Личный медальон"))
                .mappings()
                .one()
            )
            self.assertEqual(template["owner_user_id"], 1)
            self.assertEqual(template["catalog_kind"], "unique")
            self.assertNotIn("Гравировка", template["description"])
            self.assertEqual(connection.execute(sa.select(db.ItemModification.name)).scalar_one(), "Гравировка")
            self.assertEqual(
                connection.execute(sa.select(db.DossierImport.snapshot)).scalar_one()["inventory"][0]["name"],
                "Из исходника",
            )

    async def test_batch_saves_one_version_and_keeps_instance_names_and_submission(self):
        request, card = await self.prepared()
        submitted = deepcopy(card.snapshot)
        result = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.0.name", "inventory.1.name"],
            existing_id=1,
            expected_version=card.version,
        )
        self.assertEqual(card.version + 1, result.version)
        self.assertEqual(
            {"inventory.0.name": {"existing_id": 1}, "inventory.1.name": {"existing_id": 1}},
            result.payload["resolutions"],
        )
        self.assertEqual([row["name"] for row in result.payload["snapshot"]["inventory"]], ["Кунай", "Кунай"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.WorkflowDraft)
                    .where(db.WorkflowDraft.draft_kind == "review")
                ).scalar_one(),
                1,
            )
            self.assertEqual(
                connection.execute(
                    sa.select(db.Request.status).where(db.Request.request_id == request.request_id)
                ).scalar_one(),
                "pending",
            )
            self.assertEqual(connection.execute(sa.select(db.DossierImport.snapshot)).scalar_one(), submitted)
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )

    async def test_reference_projection_includes_metadata_and_base_name(self):
        request, _ = await self.prepared()
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        items = [ref for ref in refs if ref["kind"] == "item"]
        self.assertEqual([ref["reference"] for ref in items], ["Кунай", "Кунай"])
        self.assertEqual(items[0]["metadata"]["weight"], "1")

    async def test_name_only_review_technique_remains_an_editable_validation_issue(self):
        request, card = await self.prepared()
        snapshot = deepcopy(card.snapshot)
        snapshot["techniques"].append({"name": "Новая техника"})
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=card.version,
        )
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(any(issue.startswith("techniques.0.kind:") for issue in preview.issues), preview.issues)
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        self.assertFalse(any(ref["path"] == "techniques.0.name" for ref in refs))

    async def test_batch_rejects_mixed_names_or_metadata_without_saving(self):
        request, card = await self.prepared(
            [
                {"key": "first", "name": "Кунай", "weight": "1"},
                {"key": "second", "name": "Сюрикен", "weight": "1"},
                {"key": "third", "name": "Кунай", "weight": "2"},
            ]
        )
        for paths in (
            ["inventory.0.name", "inventory.1.name"],
            ["inventory.0.name", "inventory.2.name"],
            ["inventory.0.name", "profile.village"],
        ):
            with self.subTest(paths=paths), self.assertRaises(ApplicationValidationError):
                await self.services.catalogs.confirm_entries(
                    telegram_id=102,
                    request_id=request.request_id,
                    paths=paths,
                    existing_id=1,
                    expected_version=card.version,
                )
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(current.version, card.version)
        self.assertEqual(current.resolutions, {})

    async def test_batch_rejects_missing_duplicate_or_stale_paths_and_versions(self):
        request, card = await self.prepared()
        for paths in ([], ["inventory.0.name", "inventory.0.name"], ["inventory.9.name"]):
            with self.subTest(paths=paths), self.assertRaises(ApplicationValidationError):
                await self.services.catalogs.confirm_entries(
                    telegram_id=102,
                    request_id=request.request_id,
                    paths=paths,
                    existing_id=1,
                    expected_version=card.version,
                )
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            expected_version=card.version,
        )
        with self.assertRaises(ConflictError):
            await self.services.catalogs.confirm_entries(
                telegram_id=102,
                request_id=request.request_id,
                paths=["inventory.0.name"],
                existing_id=1,
                expected_version=card.version,
            )

    async def test_batch_requires_explicit_version_and_rechecks_authorization(self):
        request, card = await self.prepared()
        with self.assertRaises(ApplicationValidationError):
            await self.services.catalogs.confirm_entries(
                telegram_id=102,
                request_id=request.request_id,
                paths=["inventory.0.name"],
                existing_id=1,
                expected_version=None,
            )
        with self.assertRaises(AccessDeniedError):
            await self.services.catalogs.confirm_entries(
                telegram_id=101,
                request_id=request.request_id,
                paths=["inventory.0.name"],
                existing_id=1,
                expected_version=card.version,
            )

    async def test_new_group_materializes_one_definition_and_two_distinct_instances(self):
        request, card = await self.prepared(
            [
                {
                    "key": "one",
                    "name": "Новый сенбон (первый)",
                    "catalog_name": "Новый сенбон",
                    "quantity": "1",
                    "location": "carried",
                    "weight": "1",
                },
                {
                    "key": "two",
                    "name": "Новый сенбон (второй)",
                    "catalog_name": "Новый сенбон",
                    "quantity": "1",
                    "location": "carried",
                    "weight": "1",
                },
            ]
        )
        draft = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=["inventory.0.name", "inventory.1.name"],
            create_new=True,
            metadata={
                "catalog_kind": "special_order",
                "name": "Новый сенбон",
                "description": "Метательный снаряд.",
                "category": "ammo",
                "weight": "1",
                "is_wearable": False,
                "is_container": False,
            },
            expected_version=card.version,
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.services.moderation.approve_request(
            telegram_id=102,
            request_id=request.request_id,
            expected_version=draft.version,
        )
        with self.manager.engine.connect() as connection:
            templates = (
                connection.execute(
                    sa.select(db.ItemTemplate.item_template_id).where(db.ItemTemplate.name == "Новый сенбон")
                )
                .scalars()
                .all()
            )
            instances = connection.execute(
                sa.select(
                    db.InventoryItem.inventory_item_id, db.InventoryItem.item_template_id, db.ItemTemplate.name
                ).join(db.ItemTemplate, db.ItemTemplate.item_template_id == db.InventoryItem.item_template_id)
            ).all()
            submitted = connection.execute(sa.select(db.DossierImport.snapshot)).scalar_one()
        self.assertEqual(len(templates), 1)
        self.assertEqual(len(instances), 2)
        self.assertEqual({row.item_template_id for row in instances}, set(templates))
        self.assertEqual(len({row.inventory_item_id for row in instances}), 2)
        self.assertEqual({row.name for row in instances}, {"Новый сенбон"})
        self.assertEqual(
            [item["name"] for item in submitted["inventory"]],
            ["Новый сенбон (первый)", "Новый сенбон (второй)"],
        )
