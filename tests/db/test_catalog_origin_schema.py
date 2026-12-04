"""Catalog evidence contracts and opt-in PostgreSQL constraint checks."""

import ast
import importlib.util
import io
import json
import os
import secrets
import unittest
from pathlib import Path

import asyncpg
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql

from sw_bot.database import models
from sw_bot.database.base import DeclarativeBase

REVISION_PATH = (
    Path(__file__).parents[2] / "src/sw_bot/database/migrations/versions/2026-10-18_e28f95c33012_catalog_origins.py"
)
DSN = os.environ.get("SW_TEST_POSTGRES_DSN") or os.environ.get("SW_INVENTORY_TEST_URL")


def load_revision():
    spec = importlib.util.spec_from_file_location("catalog_origin_revision", REVISION_PATH)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


class CatalogOriginSchemaTests(unittest.TestCase):
    def test_evidence_tables_are_registered_with_typed_target_foreign_keys(self):
        metadata = DeclarativeBase.metadata
        self.assertIn("workflow.catalog_source_documents", set(metadata.tables))
        self.assertIn("workflow.catalog_entry_origins", set(metadata.tables))
        source = models.CatalogSourceDocument.__table__
        origin = models.CatalogEntryOrigin.__table__
        self.assertEqual(["source_document_id"], list(source.primary_key.columns.keys()))
        self.assertIsNotNone(source.c.source_document_id.identity)
        self.assertEqual(["code"], list(origin.primary_key.columns.keys()))
        self.assertTrue(
            any(
                isinstance(constraint, sa.UniqueConstraint) and list(constraint.columns.keys()) == ["source_sha256"]
                for constraint in source.constraints
            )
        )
        expected = {
            "source_document_id": "workflow.catalog_source_documents.source_document_id",
            "item_template_id": "inventory.item_templates.item_template_id",
            "social_technique_id": "shinobi.social_techniques.social_technique_id",
        }
        for name, target in expected.items():
            with self.subTest(column=name):
                foreign_key = next(iter(origin.c[name].foreign_keys))
                self.assertEqual(target, foreign_key.target_fullname)
                self.assertEqual("RESTRICT", foreign_key.ondelete)

    def test_evidence_payloads_and_hashes_are_required(self):
        self.assertTrue(hasattr(models, "CatalogSourceDocument"))
        self.assertTrue(hasattr(models, "CatalogEntryOrigin"))
        for model, names in (
            (models.CatalogSourceDocument, ("payload",)),
            (models.CatalogEntryOrigin, ("candidate", "target_snapshot", "resolution")),
        ):
            for name in names:
                with self.subTest(model=model.__name__, column=name):
                    self.assertIsInstance(model.__table__.c[name].type, postgresql.JSONB)
                    self.assertFalse(model.__table__.c[name].nullable)
        self.assertFalse(models.CatalogSourceDocument.__table__.c.source_sha256.nullable)
        self.assertFalse(models.CatalogEntryOrigin.__table__.c.candidate_sha256.nullable)

    def test_revision_is_frozen_and_renders_without_bound_parameters(self):
        self.assertTrue(REVISION_PATH.is_file(), "catalog origin migration is missing")
        tree = ast.parse(REVISION_PATH.read_text(encoding="utf-8"))
        imports = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertFalse(any("database.models" in name or name.endswith("database.base") for name in imports))
        revision = load_revision()
        self.assertEqual("d94e83b22101", revision.down_revision)
        self.assertEqual("e28f95c33012", revision.revision)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
        )
        with Operations.context(context):
            revision.upgrade()
            revision.downgrade()
        for statement in (*revision._UPGRADE_STATEMENTS, *revision._DOWNGRADE_STATEMENTS):
            self.assertFalse(sa.text(statement)._bindparams, statement[:100])
        self.assertIn("CREATE TABLE workflow.catalog_source_documents", output.getvalue())
        self.assertIn("CREATE TABLE workflow.catalog_entry_origins", output.getvalue())


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL database through SW_TEST_POSTGRES_DSN")
class CatalogOriginPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.addAsyncCleanup(self.rollback)
        if await self.connection.fetchval("SELECT to_regclass('workflow.catalog_source_documents')") is None:
            self.assertTrue(REVISION_PATH.is_file(), "catalog origin migration is missing")
            for statement in load_revision()._UPGRADE_STATEMENTS:
                await self.connection.execute(statement)
        self.source_id = await self.source()
        self.item_id = await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name) VALUES ($1,'Origin test') RETURNING item_template_id",
            secrets.token_hex(12),
        )
        self.social_id = await self.connection.fetchval(
            "INSERT INTO shinobi.social_techniques (name) VALUES ('Origin test') RETURNING social_technique_id"
        )

    async def rollback(self):
        try:
            await self.transaction.rollback()
        finally:
            await self.connection.close()

    async def source(self, **values):
        return await self.connection.fetchval(
            "INSERT INTO workflow.catalog_source_documents (source_sha256,payload) VALUES ($1,$2::jsonb) "
            "RETURNING source_document_id",
            values.get("source_sha256", secrets.token_hex(32)),
            json.dumps(values.get("payload", {"url": "https://example.com/source", "full_text": "Source text"})),
        )

    async def origin(self, **values):
        return await self.connection.fetchval(
            "INSERT INTO workflow.catalog_entry_origins "
            "(code,kind,source_document_id,item_template_id,social_technique_id,candidate_sha256,"
            "candidate,target_snapshot,resolution) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8::jsonb,$9::jsonb) RETURNING code",
            values.get("code", secrets.token_hex(12)),
            values.get("kind", "item_template"),
            values.get("source_document_id", self.source_id),
            values.get("item_template_id", self.item_id),
            values.get("social_technique_id"),
            values.get("candidate_sha256", secrets.token_hex(32)),
            json.dumps(values.get("candidate", {"attributes": {"weight_rule": {"basis": "proposed"}}})),
            json.dumps(values.get("target_snapshot", {"weight": None})),
            json.dumps(values.get("resolution", {"action": "create"})),
        )

    async def rejected(self, action, error=asyncpg.CheckViolationError):
        with self.assertRaises(error):
            async with self.connection.transaction():
                await action()

    async def test_sources_require_unique_lowercase_hashes_and_object_payloads(self):
        checksum = secrets.token_hex(32)
        await self.source(source_sha256=checksum)
        await self.rejected(lambda: self.source(source_sha256=checksum), asyncpg.UniqueViolationError)
        for invalid in ("a" * 63, "A" * 64, "g" * 64):
            await self.rejected(lambda value=invalid: self.source(source_sha256=value))
        await self.rejected(lambda: self.source(payload=[]))

    async def test_origins_preserve_proposals_and_enforce_exactly_one_matching_target(self):
        code = await self.origin()
        row = await self.connection.fetchrow("SELECT * FROM workflow.catalog_entry_origins WHERE code=$1", code)
        self.assertEqual("proposed", json.loads(row["candidate"])["attributes"]["weight_rule"]["basis"])
        self.assertIsNone(json.loads(row["target_snapshot"])["weight"])
        await self.origin(kind="social_technique", item_template_id=None, social_technique_id=self.social_id)
        for values in (
            {"item_template_id": None},
            {"social_technique_id": self.social_id},
            {"kind": "social_technique"},
            {"kind": "catalog_service"},
            {"candidate_sha256": "X" * 64},
            {"candidate": []},
            {"target_snapshot": []},
            {"resolution": []},
        ):
            with self.subTest(values=values):
                await self.rejected(lambda value=values: self.origin(**value))
        await self.rejected(lambda: self.origin(code=code), asyncpg.UniqueViolationError)
        await self.rejected(lambda: self.origin(item_template_id=-1), asyncpg.ForeignKeyViolationError)
        await self.rejected(lambda: self.origin(source_document_id=-1), asyncpg.ForeignKeyViolationError)

    async def test_preserved_evidence_cannot_be_updated_or_deleted(self):
        code = await self.origin()
        for statement, value in (
            ("UPDATE workflow.catalog_source_documents SET payload='{}' WHERE source_document_id=$1", self.source_id),
            ("DELETE FROM workflow.catalog_source_documents WHERE source_document_id=$1", self.source_id),
            ("UPDATE workflow.catalog_entry_origins SET candidate='{}' WHERE code=$1", code),
            ("DELETE FROM workflow.catalog_entry_origins WHERE code=$1", code),
        ):
            with self.subTest(statement=statement):
                await self.rejected(
                    lambda sql=statement, key=value: self.connection.execute(sql, key), asyncpg.RaiseError
                )
        await self.rejected(
            lambda: self.connection.execute(
                "DELETE FROM inventory.item_templates WHERE item_template_id=$1", self.item_id
            ),
            asyncpg.ForeignKeyViolationError,
        )
