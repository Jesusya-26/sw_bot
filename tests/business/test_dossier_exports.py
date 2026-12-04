"""Exports reuse verified current files without weakening dossier access checks."""

import asyncio
import unittest
from copy import deepcopy
from dataclasses import replace

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.characters.exports import DossierExportService
from sw_bot.modules.characters.queries import DossierView
from sw_bot.shared.errors.common import AccessDeniedError


class ExportMemoryCache:
    def __init__(self):
        self.files = {}

    async def read(self, character_id, format):
        return self.files.get((character_id, format))

    async def write(self, character_id, format, entry):
        self.files[character_id, format] = entry

    async def delete(self, character_id, format):
        self.files.pop((character_id, format), None)


class DossierReader:
    def __init__(self):
        self.allowed = True
        self.dossier = DossierView(
            7,
            "Куби Номи",
            1,
            "active",
            1,
            {
                "profile": {"name": "Куби Номи"},
                "stats": [{"name": "Ниндзюцу", "base_value": 3}],
                "techniques": {"combat": [{"name": "Луч", "description": "Старое правило."}]},
            },
        )

    async def get_dossier(self, **kwargs):
        if not self.allowed or kwargs["character_id"] != 7:
            raise AccessDeniedError(kwargs["character_id"], "character")
        return deepcopy(self.dossier)


class CountingRenderer:
    version = "fixture-v1"

    def __init__(self):
        self.calls = 0

    def render(self, dossier, format):
        self.calls += 1
        return str(dossier.sections).encode("utf-8") + format.encode()


class DossierExportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.reader = DossierReader()
        self.cache = ExportMemoryCache()
        self.renderer = CountingRenderer()
        self.service = DossierExportService(self.reader, self.cache, self.renderer)

    async def export(self, format="pdf"):
        return await self.service.export(telegram_id=101, character_id=7, format=format)

    async def test_warm_cache_survives_service_restart_and_keeps_selected_file_type(self):
        first = await self.export()
        service = DossierExportService(self.reader, self.cache, self.renderer)
        again = await service.export(telegram_id=101, character_id=7)
        self.assertEqual(first.content, again.content)
        self.assertEqual(self.renderer.calls, 1)
        self.assertTrue(first.filename.endswith(".pdf"))
        self.assertEqual(first.mime, "application/pdf")

    async def test_warm_cache_never_bypasses_current_character_access(self):
        await self.export()
        self.reader.allowed = False
        with self.assertRaises(AccessDeniedError):
            await self.export()

    async def test_warm_cache_rechecks_access_after_storage_read(self):
        await self.export()
        original_read = self.cache.read

        async def read(character_id, format):
            result = await original_read(character_id, format)
            self.reader.allowed = False
            return result

        self.cache.read = read
        with self.assertRaises(AccessDeniedError):
            await self.export()

    async def test_generated_export_rechecks_access_after_storage_write(self):
        original_write = self.cache.write

        async def write(character_id, format, entry):
            await original_write(character_id, format, entry)
            self.reader.allowed = False

        self.cache.write = write
        with self.assertRaises(AccessDeniedError):
            await self.export()

    async def test_warm_cache_rebuilds_if_dossier_changes_during_storage_read(self):
        await self.export()
        original_read = self.cache.read
        changed = False

        async def read(character_id, format):
            nonlocal changed
            result = await original_read(character_id, format)
            if not changed:
                sections = deepcopy(self.reader.dossier.sections)
                sections["stats"][0]["base_value"] = 7
                self.reader.dossier = replace(self.reader.dossier, sections=sections)
                changed = True
            return result

        self.cache.read = read
        result = await self.export()
        self.assertIn(b"7", result.content)
        self.assertEqual(self.renderer.calls, 2)

    async def test_stat_or_shared_catalog_edit_invalidates_all_previous_formats(self):
        for change in ("stat", "catalog"):
            with self.subTest(change=change):
                await self.export("pdf")
                await self.export("docx")
                sections = deepcopy(self.reader.dossier.sections)
                if change == "stat":
                    sections["stats"][0]["base_value"] += 1
                else:
                    sections["techniques"]["combat"][0]["description"] = "Новое полное правило."
                self.reader.dossier = replace(self.reader.dossier, sections=sections)
                result = await self.export("txt")
                self.assertEqual(set(self.cache.files), {(7, "txt")})
                self.assertIn("Куби Номи", result.content.decode())

    async def test_corrupted_cached_bytes_are_rebuilt(self):
        original = await self.export()
        cached = self.cache.files[7, "pdf"]
        self.cache.files[7, "pdf"] = replace(cached, content=b"corrupted")
        self.assertEqual((await self.export()).content, original.content)
        self.assertEqual(self.renderer.calls, 2)

    async def test_renderer_version_change_rebuilds_unchanged_dossier(self):
        await self.export()
        self.renderer.version = "fixture-v2"
        await self.export()
        self.assertEqual(self.renderer.calls, 2)

    async def test_same_process_concurrent_requests_share_one_generation(self):
        files = await asyncio.gather(self.export(), self.export(), self.export())
        self.assertEqual(len({file.content for file in files}), 1)
        self.assertEqual(self.renderer.calls, 1)

    async def test_unsupported_format_fails_before_any_file_is_cached(self):
        with self.assertRaises(ApplicationValidationError):
            await self.export("html")
        self.assertEqual(self.cache.files, {})
