"""Review author links independently from the signatures accepted into a dossier."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.authors import author_name, is_self_author
from sw_bot.modules.catalogs.service import resolve, validate_resolutions
from sw_bot.modules.dossiers.approval import ImportContext
from sw_bot.modules.dossiers.contracts import ITEM_FIELDS
from sw_bot.modules.dossiers.inventory_import import _filling
from tests.business.test_catalog_batch import CatalogFixture


def modified_item(key, author):
    return {
        "key": key,
        "name": "Кунай",
        "quantity": "1",
        "location": "carried",
        "modifications": [
            {"name": "Печать", "modification_type": "seal", "description": "Работа автора.", "author": author}
        ],
    }


class AuthorNameTests(unittest.TestCase):
    def test_only_explicit_stat_annotation_is_removed_for_identity(self):
        self.assertEqual("Куби", author_name("Куби (Нин=3)"))
        self.assertEqual("Tetsu", author_name("Tetsu [Nin = 3.5]"))
        self.assertEqual("Куби (Номи)", author_name("Куби (Номи)"))
        self.assertEqual("Куби Номи", author_name("Куби Номи"))
        self.assertFalse(is_self_author("Куби (Нин=3)", "Куби Номи"))
        self.assertTrue(is_self_author("КУБИ (Нин=3)", "Куби"))

    def test_explicit_choice_controls_self_attribution(self):
        self.assertTrue(is_self_author("Куби (Нин=3)", "Куби Номи", {"self": True}))
        self.assertFalse(is_self_author("Куби (Нин=3)", "Куби", {"unlinked": True}))
        self.assertFalse(is_self_author("Куби", "Куби", {"existing_id": 7}))

    def test_resolution_modes_are_exclusive_and_typed(self):
        for choice in ({"self": True}, {"unlinked": True}, {"existing_id": 2}):
            self.assertEqual({"author": choice}, validate_resolutions({"author": choice}))
        for choice in ({"self": True, "unlinked": True}, {"existing_id": 1, "self": True}, {"self": 1}):
            with self.subTest(choice=choice), self.assertRaises(ApplicationValidationError):
                validate_resolutions({"author": choice})


class AuthorAttributionTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def test_stat_annotation_matches_actual_external_character_and_retains_id(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Character).values(character_id=7, user_id=2, name="Бэнико", village_id=1))
        async with self.manager.transaction() as connection:
            self.assertEqual(
                7,
                await resolve(connection, "author", "Бэнико (Нин=5)", "author", {}, metadata={"self_name": "Куби"}),
            )

    async def test_ambiguous_short_self_name_needs_confirmation_and_batch_links_created_owner(self):
        request, card = await self.prepared(
            [modified_item("first", "Куби (Нин=3)"), modified_item("second", "Куби (Нин=3)")]
        )
        snapshot = deepcopy(card.snapshot)
        snapshot["profile"]["name"] = "КУБИ НОМИ"
        draft = await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        references = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        authors = [row for row in references if row["kind"] == "author"]
        self.assertEqual(2, len(authors))
        self.assertTrue(all(not row["resolved"] and row["allow_self"] and row["allow_unlinked"] for row in authors))
        selected = await self.services.catalogs.confirm_entries(
            telegram_id=102,
            request_id=request.request_id,
            paths=[row["path"] for row in authors],
            author_self=True,
            expected_version=draft.version,
        )
        self.assertEqual(draft.version + 1, selected.version)
        accepted = await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=selected.version
        )
        with self.manager.engine.connect() as connection:
            rows = connection.execute(sa.select(db.ItemModification)).mappings().all()
            self.assertEqual(2, len(rows))
            self.assertTrue(all(row["author_character_id"] == accepted.result_character_id for row in rows))
            self.assertTrue(all(row["author_label"] == "Куби (Нин=3)" for row in rows))
            self.assertEqual(1, connection.execute(sa.select(sa.func.count()).select_from(db.Character)).scalar_one())

    async def test_external_unregistered_signatures_survive_acceptance_and_projection(self):
        labels = ["Бэнико (Нин=5)", "Тэтсу (Нин=4)"]
        request, card = await self.prepared([modified_item(str(index), label) for index, label in enumerate(labels)])
        original = deepcopy(card.snapshot)
        version = card.version
        for index in range(len(labels)):
            draft = await self.services.catalogs.confirm_entry(
                telegram_id=102,
                request_id=request.request_id,
                path=f"inventory.{index}.modifications.0.author",
                author_unlinked=True,
                expected_version=version,
            )
            version = draft.version
        accepted = await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=version
        )
        with self.manager.engine.connect() as connection:
            rows = (
                connection.execute(sa.select(db.ItemModification).order_by(db.ItemModification.item_modification_id))
                .mappings()
                .all()
            )
            self.assertEqual(labels, [row["author_label"] for row in rows])
            self.assertTrue(all(row["author_character_id"] is None for row in rows))
            self.assertEqual(1, connection.execute(sa.select(sa.func.count()).select_from(db.Character)).scalar_one())
            self.assertEqual(original, connection.execute(sa.select(db.DossierImport.snapshot)).scalar_one())
        view = await self.services.character_queries.get_dossier(
            telegram_id=101, character_id=accepted.result_character_id
        )
        self.assertTrue(
            all(item["modifications"][0]["author_character_id"] is None for item in view.sections["inventory"])
        )
        self.assertEqual([5, 4], [item["modifications"][0]["author_ninjutsu"] for item in view.sections["inventory"]])

    async def test_unlinked_override_does_not_turn_an_exact_name_into_self(self):
        request, card = await self.prepared([modified_item("one", "Куби (Нин=3)")])
        draft = await self.services.catalogs.confirm_entry(
            telegram_id=102,
            request_id=request.request_id,
            path="inventory.0.modifications.0.author",
            author_unlinked=True,
            expected_version=card.version,
        )
        await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=draft.version
        )
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.execute(sa.select(db.ItemModification.author_character_id)).scalar_one())

    async def test_external_prepared_filling_retains_signature_without_a_character(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    name="Искра", rank="C", technique_type="attack", access_reviewed=True
                )
            )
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
                    is_prepared=True,
                )
            )
        signature = "Бэнико (Нин=5)"
        request, card = await self.prepared(
            [
                {
                    "key": "scroll",
                    "name": "Свиток",
                    "quantity": "1",
                    "location": "carried",
                    "sealed_technique": {"technique": {"name": "Искра", "rank": "C"}, "sealed_by": signature},
                }
            ]
        )
        references = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        author = next(row for row in references if row["kind"] == "author")
        self.assertTrue(author["allow_unlinked"])
        selected = await self.services.catalogs.confirm_entry(
            telegram_id=102,
            request_id=request.request_id,
            path=author["path"],
            author_unlinked=True,
            expected_version=card.version,
        )
        accepted = await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=selected.version
        )
        with self.manager.engine.connect() as connection:
            filling = connection.execute(sa.select(db.SealedTechnique)).mappings().one()
            self.assertIsNone(filling["sealed_by_character_id"])
            self.assertEqual(signature, filling["sealed_by_label"])
            self.assertEqual(1, connection.execute(sa.select(sa.func.count()).select_from(db.Character)).scalar_one())
        view = await self.services.character_queries.get_dossier(
            telegram_id=101, character_id=accepted.result_character_id
        )
        self.assertIsNone(view.sections["inventory"][0]["sealed_technique"]["sealed_by"])
        self.assertEqual(5, view.sections["inventory"][0]["sealed_technique"]["sealed_by_ninjutsu"])

    async def test_legacy_inventory_preserves_self_and_external_author_signatures(self):
        labels = ["Мастер (Нин=3)", "Бэнико (Нин=5)"]
        request, card = await self.prepared([modified_item(str(index), label) for index, label in enumerate(labels)])
        snapshot = deepcopy(card.snapshot)
        snapshot["schema_version"] = 1
        snapshot["inventory"] = [{key: item[key] for key in ITEM_FIELDS} for item in snapshot["inventory"]]
        draft = await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        for index, mode in enumerate(({"author_self": True}, {"author_unlinked": True})):
            draft = await self.services.catalogs.confirm_entry(
                telegram_id=102,
                request_id=request.request_id,
                path=f"inventory.{index}.modifications.0.author",
                expected_version=draft.version,
                **mode,
            )
        accepted = await self.services.moderation.approve_request(
            telegram_id=102, request_id=request.request_id, expected_version=draft.version
        )
        with self.manager.engine.connect() as connection:
            rows = (
                connection.execute(sa.select(db.ItemModification).order_by(db.ItemModification.item_modification_id))
                .mappings()
                .all()
            )
            self.assertEqual(labels, [row["author_label"] for row in rows])
            self.assertEqual([accepted.result_character_id, None], [row["author_character_id"] for row in rows])

    async def test_personal_sealing_rejects_unlinked_actor_without_creating_any_character(self):
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    connection,
                    "author",
                    "Внешний мастер (Нин=5)",
                    "inventory.0.sealed_technique.sealed_by",
                    {"inventory.0.sealed_technique.sealed_by": {"unlinked": True}},
                    metadata={"self_name": "Куби", "requires_self": True},
                )
            self.assertIsNone(
                await resolve(
                    connection,
                    "author",
                    "Куби (Нин=3)",
                    "inventory.0.sealed_technique.sealed_by",
                    {"inventory.0.sealed_technique.sealed_by": {"self": True}},
                    metadata={"self_name": "Куби Номи", "requires_self": True},
                )
            )
            self.assertEqual(
                0, (await connection.execute(sa.select(sa.func.count()).select_from(db.Character))).scalar_one()
            )

    async def test_personal_materialization_rejects_missing_or_other_actor_before_writing(self):
        path = "inventory.0.sealed_technique.sealed_by"
        async with self.manager.transaction() as connection:
            for author, actor_id in ((None, None), ("Бэнико (Нин=5)", None), ("Другой персонаж", 7)):
                context = ImportContext(connection, 1, 1, {path: actor_id})
                item = {
                    "sealing_profile": {"source_feature_key": "talent"},
                    "sealed_technique": {"sealed_by": author, "source_feature_key": None},
                }
                with self.subTest(author=author), self.assertRaises(ApplicationValidationError):
                    await _filling(context, {"profile": {"name": "Куби"}}, item, 1, 0)
            self.assertEqual(
                0, (await connection.execute(sa.select(sa.func.count()).select_from(db.SealedTechnique))).scalar_one()
            )

    async def test_personal_reference_rejects_existing_external_actor_during_preview(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Character).values(character_id=7, user_id=2, name="Бэнико", village_id=1))
        path = "inventory.0.sealed_technique.sealed_by"
        metadata = {"self_name": "Куби Номи", "requires_self": True}
        async with self.manager.transaction() as connection:
            for reference, choice in (
                ("Бэнико (Нин=5)", {}),
                ("Бэнико", {"existing_id": 7}),
                ("Куби Номи", {"existing_id": 7}),
            ):
                with (
                    self.subTest(reference=reference, choice=choice),
                    self.assertRaises(ApplicationValidationError) as caught,
                ):
                    await resolve(connection, "author", reference, path, {path: choice}, metadata=metadata)
                self.assertIn(path, caught.exception.public_message)
                self.assertIn("персонаж этого досье", caught.exception.public_message)
            for reference, choice in (
                ("КУБИ НОМИ (Нин=3)", {}),
                ("Куби (Нин=3)", {"self": True}),
            ):
                with self.subTest(reference=reference, choice=choice):
                    self.assertIsNone(
                        await resolve(connection, "author", reference, path, {path: choice}, metadata=metadata)
                    )

    async def test_author_modes_cannot_resolve_other_catalogs_or_conflicting_choices(self):
        request, card = await self.prepared()
        for kwargs in (
            {"author_self": True},
            {"author_unlinked": True},
            {"author_self": True, "existing_id": 1},
            {"author_unlinked": True, "existing_id": 1},
            {"author_self": "yes"},
            {"create_new": True, "existing_id": 1},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ApplicationValidationError):
                await self.services.catalogs.confirm_entry(
                    telegram_id=102,
                    request_id=request.request_id,
                    path="inventory.0.name",
                    expected_version=card.version,
                    **kwargs,
                )
