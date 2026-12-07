"""Exercise the Mini App's catalog patches against real application services."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import sqlalchemy as sa
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.interfaces.http.admin_catalog import catalog_fields, catalog_preview, catalog_save
from sw_bot.interfaces.http.admin_workspace import AdminWorkspace, WorkspaceCommand
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.test_catalog_administration import CatalogAdministrationFixture


class MiniAppCatalogEditorTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "catalog-editor-test"}))

    def request(self, body=None):
        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode()}

        app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(services=self.services)))
        return Request({"type": "http", "headers": [], "app": app}, receive)

    async def preview(self, kind, body, *, telegram_id=101):
        result = await catalog_preview(self.request(body), Response(), telegram_id, kind)
        self.assertEqual([], result["issues"])
        return result

    async def save(self, kind, reviewed):
        return await catalog_save(self.request(reviewed), Response(), 101, kind)

    async def test_mini_app_hides_legacy_controls_and_preserves_values_on_edit(self):
        item = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {"name": "Тубус", "is_container": True, "capacity": "3", "is_active": False},
                "container_profile": {"storage_kind": "physical", "compartment_count": 4},
                "puppet_component_profile": {"component_kind": "mechanism", "units_per_installation": "2"},
            },
        )
        schema = await catalog_fields(self.request(), Response(), 101, "item")
        spec = {entry["path"]: entry for entry in schema["fields"]}
        self.assertEqual("Количество слотов", spec["puppet_component_profile.slot_cost"]["label"])
        self.assertEqual(
            "Необходимый компонент", spec["puppet_component_profile.requires_component_template_id"]["label"]
        )
        self.assertEqual("Размер", spec["fields.sealing_size_class"]["label"])
        self.assertNotIn("help", spec["fields.sealing_size_class"])
        self.assertIn("activity", {entry["key"] for entry in schema["listing"]["filters"]})
        for field in (
            "fields.is_active",
            "container_profile.compartment_count",
            "puppet_component_profile.armor_points",
        ):
            self.assertNotIn(field, spec)
        body = {"entry_id": str(item["entry_id"]), "expected_revision": item["revision"]}
        with self.assertRaises(HTTPException):
            await self.preview("item", {**body, "values": {"fields": {"is_active": True}}})
        preview = await self.preview("item", {**body, "values": {"puppet_component_profile": {"slot_cost": "3"}}})
        await self.save("item", preview["reviewed"])
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=item["entry_id"])
        self.assertFalse(saved["values"]["fields"]["is_active"])
        self.assertEqual(4, saved["values"]["container_profile"]["compartment_count"])
        self.assertEqual("2", saved["values"]["puppet_component_profile"]["units_per_installation"])
        self.assertEqual(3, saved["values"]["puppet_component_profile"]["slot_cost"])

    async def test_unique_item_editor_accepts_multiple_selected_users(self):
        item = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {
                    "name": "Парная реликвия",
                    "catalog_kind": "unique",
                    "owner_user_id": 1,
                    "description": "Одна модель для двух персонажей.",
                    "weight": "1",
                }
            },
        )
        schema = await catalog_fields(self.request(), Response(), 101, "item")
        spec = next(field for field in schema["fields"] if field["path"] == "fields.additional_user_ids")
        self.assertEqual("owner_users", spec["type"])
        body = {"entry_id": str(item["entry_id"]), "expected_revision": item["revision"]}
        preview = await self.preview("item", {**body, "values": {"fields": {"additional_user_ids": ["2"]}}})
        await self.save("item", preview["reviewed"])
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=item["entry_id"])
        self.assertEqual(["2"], saved["values"]["fields"]["additional_user_ids"])

    async def test_origin_catalog_fields_include_existing_types_and_roles(self):
        schema = await catalog_fields(self.request(), Response(), 101, "clan")
        spec = next(field for field in schema["fields"] if field["path"] == "fields.affiliation_kind")
        self.assertEqual(
            {
                "clan": "Клан",
                "family": "Семья",
                "cult": "Культ",
                "community": "Сообщество",
                "none": "Без клана",
                "role": "Особая роль",
            },
            {choice["value"]: choice["label"] for choice in spec["choices"]},
        )

    async def test_hidden_mechanics_are_optional_and_supported_only_for_origins_and_genomes(self):
        for kind in ("clan", "element"):
            schema = await catalog_fields(self.request(), Response(), 101, kind)
            paths = [field["path"] for field in schema["fields"]]
            self.assertEqual(paths.index("fields.bonuses") + 1, paths.index("fields.hidden_mechanics"))
        with self.assertRaises(ApplicationValidationError):
            normalize_definition(
                "element",
                {
                    "fields": {
                        "name": "Огонь",
                        "kind": "basic_element",
                        "hidden_mechanics": "Секрет",
                    }
                },
            )
        created = await self.service.save_entry(
            telegram_id=101,
            kind="element",
            values={
                "fields": {
                    "name": "Испытательный геном",
                    "kind": "kekkei_genkai",
                    "hidden_mechanics": "Механика",
                }
            },
        )
        updated = await self.service.save_entry(
            telegram_id=101,
            kind="element",
            entry_id=created["entry_id"],
            expected_revision=created["revision"],
            values={"fields": {"hidden_mechanics": "  "}},
        )
        self.assertIsNone(updated["values"]["fields"]["hidden_mechanics"])

    async def test_presets_are_available_only_for_items_and_combat(self):
        schemas = {
            kind: await catalog_fields(self.request(), Response(), 101, kind)
            for kind in ("item", "combat", "social", "clan", "element")
        }
        for kind in ("social", "clan", "element"):
            self.assertEqual([], schemas[kind]["presets"])
        combat_fields = {field["path"] for field in schemas["combat"]["fields"]}
        self.assertNotIn("fields.author_character_id", combat_fields)
        self.assertIn("fields.owner_character_id", combat_fields)
        access_group = {
            field["group"]
            for field in schemas["social"]["fields"]
            if field["path"] in {"fields.clan_id", "fields.owner_character_id"}
        }
        self.assertEqual({"Доступ к изучению"}, access_group)
        puppet = next(preset["values"] for preset in schemas["item"]["presets"] if preset["id"] == "puppet-component")
        puppet["fields"]["name"] = "Манжета"
        item = await self.save("item", (await self.preview("item", {"values": puppet}))["reviewed"])
        self.assertEqual("other", item["values"]["puppet_component_profile"]["component_kind"])
        self.assertEqual("1", item["values"]["puppet_component_profile"]["slot_cost"])
        for preset in schemas["combat"]["presets"]:
            with self.subTest(preset=preset["id"]):
                values = preset["values"]
                values["fields"]["name"] = "Новая техника"
                await self.preview("combat", {"values": values})

    async def test_unreviewed_combat_copy_keeps_access_private_until_explicit_review(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Character).values(character_id=9, user_id=2, name="Куро", status="active"))
        original = await self.service.save_entry(
            telegram_id=101,
            kind="combat",
            values={
                "fields": {
                    "name": "Исходная техника",
                    "rank": "D",
                    "technique_type": "support",
                    "technique_subtype": "mode",
                    "activation_chakra_cost": "12",
                    "maintenance_chakra_cost": "4",
                    "owner_character_id": 9,
                }
            },
        )
        body = {
            "copy_from": str(original["entry_id"]),
            "copy_revision": original["revision"],
            "values": {
                "fields": {
                    "name": "Копия",
                    "rank": "A",
                    "activation_chakra_cost": "26",
                    "maintenance_chakra_cost": None,
                }
            },
        }
        with self.assertRaises(ConflictError):
            await self.preview("combat", {**body, "copy_revision": "0" * 64})
        with self.assertRaises(AccessDeniedError):
            await self.preview("combat", {**body, "confirm_access": True}, telegram_id=102)
        preview = await self.preview("combat", body)
        self.assertIn("Куро", {field["value"] for field in preview["access"]})
        private = await self.save("combat", preview["reviewed"])
        self.assertTrue(private["access_pending"])
        self.assertEqual("26", private["values"]["fields"]["activation_chakra_cost"])
        self.assertEqual("13", private["values"]["fields"]["maintenance_chakra_cost"])
        review = await self.preview(
            "combat",
            {
                "entry_id": private["entry_id"],
                "expected_revision": private["revision"],
                "confirm_access": True,
                "values": {},
            },
        )
        reviewed = await self.save("combat", review["reviewed"])
        self.assertFalse(reviewed["access_pending"])
        self.assertEqual("9", reviewed["values"]["fields"]["owner_character_id"])
        unchanged = await self.service.get_entry(telegram_id=101, kind="combat", entry_id=original["entry_id"])
        self.assertEqual(original["revision"], unchanged["revision"])

    async def test_removed_mini_app_catalog_tools_section_cannot_be_opened_or_resumed(self):
        with self.assertRaises(ValidationError):
            WorkspaceCommand.model_validate({"section": "catalog-tools"})
        await self.services.conversations.set(telegram_id=101, step="catalog_admin_search", payload={})
        result = await AdminWorkspace().run(self.services, 101, WorkspaceCommand())
        self.assertNotIn("catalog-tools", result["sections"])
        self.assertIsNone(result["input"])
        self.assertEqual([], result["cards"])
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual("catalog_admin_search", state.step)
