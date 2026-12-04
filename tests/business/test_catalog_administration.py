"""Exercise shared catalog administration through real application transactions."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class CatalogAdministrationFixture:
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": True},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": False},
                ],
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="home", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))

    @property
    def service(self):
        return self.services.catalog_admin

    async def create_item(self):
        return await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {
                    "name": "Сенбон",
                    "weight": "0.1",
                    "projectiles_per_unit": "0.1",
                    "is_container": False,
                    "description": "Описание",
                }
            },
        )


class CatalogAdministrationTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    async def test_unique_item_owner_is_searchable_by_character_name_only_for_superadmin(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=9, user_id=2, name="Лесной шиноби", status="active", village_id=1
                )
            )
        catalogs = self.services.catalogs
        matches = await catalogs.search_entries(telegram_id=101, kind="item_owner", query="шиноби")
        self.assertEqual([{"user_id": 2, "name": "Лесной шиноби"}], matches)
        self.assertEqual(matches[0], await catalogs.get_entry(telegram_id=101, kind="item_owner", entry_id=2))
        with self.assertRaises(ApplicationValidationError):
            await catalogs.search_entries(telegram_id=102, kind="item_owner", query="шиноби")

    async def test_village_admin_cannot_manage_shared_definitions(self):
        with self.assertRaises(AccessDeniedError):
            await self.service.search_entries(telegram_id=102, kind="item")
        with self.assertRaises(AccessDeniedError):
            await self.service.save_entry(telegram_id=102, kind="social", values={"fields": {"name": "Техника"}})

    async def test_editor_covers_both_item_profiles_without_legacy_settings(self):
        fields = await self.service.describe_fields(telegram_id=101, kind="item")
        paths = [field["path"] for field in fields]
        category = paths.index("fields.category")
        self.assertEqual(paths[category + 1 : category + 3], ["fields.weapon_class", "fields.armor_points"])
        self.assertIn("container_profile.compartment_count", paths)
        self.assertIn("puppet_component_profile.agility", paths)
        self.assertNotIn("fields.is_stackable", paths)
        self.assertNotIn("container_profile.capacity_unit", paths)
        self.assertNotIn("puppet_component_profile.slot_cost", paths)

    async def test_delete_uses_the_reviewed_revision_and_preserves_audit_history(self):
        item = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {"name": "Сумка", "is_container": True, "capacity": "10"},
                "container_profile": {"storage_kind": "physical"},
            },
        )
        arguments = {"kind": "item", "entry_id": item["entry_id"], "expected_revision": item["revision"]}
        with self.assertRaises(AccessDeniedError):
            await self.service.delete_entry(telegram_id=102, **arguments)
        with self.assertRaises(ConflictError):
            await self.service.delete_entry(telegram_id=101, **{**arguments, "expected_revision": "stale"})
        await self.service.delete_entry(telegram_id=101, **arguments)
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.ItemTemplate.item_template_id)))
            self.assertIsNone(connection.scalar(sa.select(db.ContainerProfile.item_template_id)))
            last = (
                connection.execute(sa.select(db.CatalogChange).order_by(db.CatalogChange.catalog_change_id.desc()))
                .mappings()
                .first()
            )
            self.assertEqual(last["before"]["fields"]["name"], "Сумка")
            self.assertEqual(last["after"], {})

    async def test_force_delete_detaches_technique_and_hides_definition_with_import_history(self):
        combat = await self.service.save_entry(
            telegram_id=101, kind="combat", values={"fields": {"name": "Пепельная пелена"}}
        )
        entry_id = combat["entry_id"]
        arguments = {"telegram_id": 101, "kind": "combat", "entry_id": entry_id}
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=31, user_id=2, name="Шираюки Бенико", status="active", village_id=1
                )
            )
            connection.execute(
                sa.insert(db.CombatTechniqueImport).values(
                    source_key="import-key",
                    combat_technique_id=entry_id,
                    source_sha256="1" * 64,
                    definition_sha256="2" * 64,
                    snapshot={"title": "Старый свиток", "alias_keys": ["пелена"]},
                )
            )
            connection.execute(
                sa.insert(db.Request).values(
                    request_id=26,
                    request_type="manual_adjustment",
                    status="approved",
                    submitter_user_id=2,
                    subject_character_id=31,
                    submitter_comment="Освоение",
                    reviewer_user_id=1,
                    decided_at=sa.func.now(),
                )
            )
            connection.execute(
                sa.insert(db.RequestTechniqueEffect).values(
                    request_id=26,
                    character_id=31,
                    technique_kind="combat",
                    action="grant",
                    combat_technique_id=entry_id,
                )
            )
        initial = await self.service.deletion_dependencies(**arguments)
        self.assertEqual({"dossier": 0, "history": 2, "blocked": 0}, initial["counts"])
        labels = {part["label"] for group in initial["groups"] for part in group["entries"]}
        self.assertIn("Старый свиток", labels)
        self.assertIn("Шираюки Бенико · Заявка №26 (принята)", labels)
        delete = {**arguments, "expected_revision": combat["revision"]}
        with self.assertRaises(ApplicationValidationError):
            await self.service.delete_entry(**delete)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(character_id=31, combat_technique_id=entry_id)
            )
        with self.assertRaises(ConflictError):
            await self.service.delete_entry(**delete, impact_revision=initial["revision"])
        current = await self.service.deletion_dependencies(**arguments)
        dossier = next(group for group in current["groups"] if group["scope"] == "dossier")
        self.assertEqual("Шираюки Бенико", dossier["entries"][0]["label"])
        await self.service.delete_entry(**delete, impact_revision=current["revision"])
        self.assertEqual([], (await self.service.search_entries(telegram_id=101, kind="combat"))["entries"])
        for name in ("Пепельная пелена", "Пелена"):
            self.assertEqual(
                [], await self.services.catalogs.resolve_reference(telegram_id=101, kind="combat", reference=name)
            )
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.CharacterCombatTechnique.character_id)))
            self.assertEqual(entry_id, connection.scalar(sa.select(db.CombatTechniqueImport.combat_technique_id)))
            self.assertEqual(entry_id, connection.scalar(sa.select(db.RequestTechniqueEffect.combat_technique_id)))
            deletion = (
                connection.execute(
                    sa.select(db.CatalogChange.after).order_by(db.CatalogChange.catalog_change_id.desc())
                )
                .scalars()
                .first()
            )
            self.assertTrue(deletion["removed"])
            self.assertEqual(31, deletion["detached"]["character_combat_techniques"][0]["character_id"])

    async def test_force_delete_retires_simple_inventory_items(self):
        entry = await self.create_item()
        entry_id = entry["entry_id"]
        arguments = {"telegram_id": 101, "kind": "item", "entry_id": entry_id}
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=31, user_id=2, name="Шираюки Бенико", status="active", village_id=1
                )
            )
            for location in ("carried", "equipped"):
                connection.execute(
                    sa.insert(db.InventoryItem).values(character_id=31, item_template_id=entry_id, location=location)
                )
        report = await self.service.deletion_dependencies(**arguments)
        self.assertEqual({"dossier": 2, "history": 0, "blocked": 0}, report["counts"])
        await self.service.delete_entry(
            **arguments, expected_revision=entry["revision"], impact_revision=report["revision"]
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                0,
                connection.scalar(
                    sa.select(sa.func.count())
                    .select_from(db.InventoryItem)
                    .where(db.InventoryItem.retired_at.is_(None))
                ),
            )
            self.assertFalse(connection.scalar(sa.select(db.ItemTemplate.is_active)))

    async def test_occupied_inventory_blocks_removal_without_detaching_other_items(self):
        bag = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {"name": "Сумка", "is_container": True, "capacity": "10"},
                "container_profile": {"storage_kind": "physical"},
            },
        )
        item = await self.create_item()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=31, user_id=2, name="Шираюки Бенико", status="active", village_id=1
                )
            )
            for identifier in (1, 2):
                connection.execute(
                    sa.insert(db.InventoryItem).values(
                        inventory_item_id=identifier,
                        character_id=31,
                        item_template_id=bag["entry_id"],
                        location="carried",
                    )
                )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=3, character_id=31, item_template_id=item["entry_id"], parent_item_id=2
                )
            )
        arguments = {"telegram_id": 101, "kind": "item", "entry_id": bag["entry_id"]}
        report = await self.service.deletion_dependencies(**arguments)
        self.assertEqual({"dossier": 1, "history": 0, "blocked": 1}, report["counts"])
        with self.assertRaises(ApplicationValidationError):
            await self.service.delete_entry(
                **arguments, expected_revision=bag["revision"], impact_revision=report["revision"]
            )
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                [None, None, None], connection.execute(sa.select(db.InventoryItem.retired_at)).scalars().all()
            )

    async def test_force_delete_detaches_element_and_its_derived_control(self):
        element = await self.service.save_entry(
            telegram_id=101,
            kind="element",
            values={"fields": {"code": "spring", "name": "Весна", "kind": "basic_element", "has_chakra_control": True}},
        )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=31, user_id=2, name="Шираюки Бенико", status="active", village_id=1
                )
            )
            stat = connection.scalar(
                sa.select(db.StatType.stat_type_id).where(db.StatType.element_id == element["entry_id"])
            )
            connection.execute(sa.insert(db.CharacterElement).values(character_id=31, element_id=element["entry_id"]))
            connection.execute(sa.insert(db.CharacterStat).values(character_id=31, stat_type_id=stat, base_value=15))
        arguments = {"telegram_id": 101, "kind": "element", "entry_id": element["entry_id"]}
        report = await self.service.deletion_dependencies(**arguments)
        self.assertEqual({"dossier": 2, "history": 0, "blocked": 0}, report["counts"])
        await self.service.delete_entry(
            **arguments, expected_revision=element["revision"], impact_revision=report["revision"]
        )
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.Element.element_id).where(db.Element.code == "spring")))
            self.assertIsNone(connection.scalar(sa.select(db.CharacterStat.character_id)))

    async def test_preview_is_read_only_and_save_keeps_history_and_unknowns(self):
        values = {"fields": {"name": "Неизвестный предмет", "is_container": False}}
        preview = await self.service.preview_entry(telegram_id=101, kind="item", values=values)
        self.assertEqual([], preview["issues"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                0, connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one()
            )
        entry = await self.service.save_entry(telegram_id=101, kind="item", values=values)
        self.assertIsNone(entry["values"]["fields"]["weight"])
        self.assertIsNone(entry["values"]["fields"]["price_ryo"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                1, connection.execute(sa.select(sa.func.count()).select_from(db.CatalogChange)).scalar_one()
            )

    async def test_stale_edit_cannot_overwrite_newer_definition(self):
        original = await self.create_item()
        changed = deepcopy(original["values"])
        changed["fields"]["description"] = "Новая версия"
        await self.service.save_entry(
            telegram_id=101,
            kind="item",
            entry_id=original["entry_id"],
            expected_revision=original["revision"],
            values=changed,
        )
        with self.assertRaises(ConflictError):
            await self.service.save_entry(
                telegram_id=101,
                kind="item",
                entry_id=original["entry_id"],
                expected_revision=original["revision"],
                values=original["values"],
            )

    async def test_invalid_or_unrepresentable_numeric_cannot_be_saved(self):
        for value in ("NaN", "Infinity", "0.0001", "1000000000", "-1"):
            with self.subTest(value=value), self.assertRaises(ApplicationValidationError):
                await self.service.save_entry(
                    telegram_id=101, kind="item", values={"fields": {"name": "Предмет", "weight": value}}
                )

    async def test_batch_requires_explicit_name_conflict_and_applies_once(self):
        item = await self.create_item()
        source = '[{"name":"Сенбон","weight":"0.2"},{"name":"Новое","weight":"1"}]'
        batch = await self.service.preview_batch(telegram_id=101, kind="item", source_text=source)
        self.assertFalse(batch["can_apply"])
        self.assertEqual("conflict", batch["entries"][0]["operation"])
        batch = await self.service.choose_batch_entry(
            telegram_id=101,
            batch_id=batch["batch_id"],
            index=0,
            operation="update",
            entry_id=item["entry_id"],
            expected_version=batch["version"],
        )
        result = await self.service.apply_batch(
            telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"]
        )
        self.assertEqual((1, 1, 0), (result["created"], result["updated"], result["skipped"]))
        repeated = await self.service.apply_batch(
            telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"]
        )
        self.assertEqual(result, repeated)
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=item["entry_id"])
        self.assertEqual("0.2", saved["values"]["fields"]["weight"])
        self.assertEqual("Описание", saved["values"]["fields"]["description"])

    async def test_multiple_previews_keep_their_own_source(self):
        first = await self.service.preview_batch(telegram_id=101, kind="item", source_text='[{"name":"Первое"}]')
        second = await self.service.preview_batch(telegram_id=101, kind="item", source_text='[{"name":"Второе"}]')
        self.assertNotEqual(first["batch_id"], second["batch_id"])
        self.assertEqual(
            ["Второе", "Первое"],
            [batch["entries"][0]["name"] for batch in await self.service.latest_batches(telegram_id=101)],
        )
        self.assertEqual(first, await self.service.get_batch(telegram_id=101, batch_id=first["batch_id"]))

    async def test_batch_is_atomic_when_an_existing_target_changes(self):
        item = await self.create_item()
        batch = await self.service.preview_batch(
            telegram_id=101, kind="item", source_text='[{"name":"Первое"},{"name":"Сенбон","weight":"0.2"}]'
        )
        batch = await self.service.choose_batch_entry(
            telegram_id=101,
            batch_id=batch["batch_id"],
            index=1,
            operation="update",
            entry_id=item["entry_id"],
            expected_version=batch["version"],
        )
        new_values = deepcopy(item["values"])
        new_values["fields"]["weight"] = "0.3"
        await self.service.save_entry(
            telegram_id=101,
            kind="item",
            entry_id=item["entry_id"],
            expected_revision=item["revision"],
            values=new_values,
        )
        with self.assertRaises(ConflictError):
            await self.service.apply_batch(
                telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"]
            )
        result = await self.service.search_entries(telegram_id=101, kind="item", query="Первое")
        self.assertEqual([], result["entries"])
