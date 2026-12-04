"""Exercise validation, access, replacement, and live revocation for 3D models."""

import json
import unittest
from datetime import timedelta
from struct import pack
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import sqlalchemy as sa
from fastapi import HTTPException, Request, Response

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.http.character_models import player_model_content, receive_part, upload_model
from sw_bot.modules.characters.glb import validate_model
from sw_bot.modules.characters.model_uploads import PART_BYTES, ModelUpload
from sw_bot.modules.characters.models_3d import CharacterModelService
from sw_bot.modules.shinobipass.access import utcnow
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


def glb(external_image=False, *, buffer_size=36):
    """Build a GLB triangle with a configurable embedded buffer."""
    binary = pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    metadata = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": buffer_size}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(binary)}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]}
        ],
    }
    if external_image:
        metadata["images"] = [{"uri": "https://example.invalid/model-texture.png"}]
    encoded = json.dumps(metadata).encode()
    encoded += b" " * (-len(encoded) % 4)
    return (
        pack("<4sIII4s", b"glTF", 2, 28 + len(encoded) + buffer_size, len(encoded), b"JSON")
        + encoded
        + pack("<I4s", buffer_size, b"BIN\0")
        + binary.ljust(buffer_size, b"\0")
    )


class CharacterModelTests(unittest.IsolatedAsyncioTestCase):
    """Use active characters and subscribed players in separate villages."""

    def setUp(self):
        self.sql = SqlManager()
        self.addCleanup(self.sql.engine.dispose)
        self.documents = MemoryDocumentStore()
        self.models = CharacterModelService(OperationFactory(self.sql), self.documents)
        with self.sql.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": identifier, "telegram_id": identifier, "is_superadmin": identifier == 4}
                    for identifier in range(1, 6)
                ],
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 1, "code": "leaf", "name": "Коноха"},
                    {"village_id": 2, "code": "mist", "name": "Кири"},
                ],
            )
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=3, village_id=1))
            connection.execute(
                sa.insert(db.Character),
                [
                    {"character_id": 13, "user_id": 1, "name": "Бенико", "status": "active", "village_id": 1},
                    {"character_id": 14, "user_id": 2, "name": "Другой игрок", "status": "active", "village_id": 2},
                    {"character_id": 15, "user_id": 4, "name": "Владелец", "status": "active", "village_id": 1},
                    {"character_id": 16, "user_id": 5, "name": "Без подписки", "status": "active", "village_id": 1},
                ],
            )
            connection.execute(
                sa.insert(db.ShinobipassMembership),
                [{"user_id": user_id, "expires_at": utcnow() + timedelta(days=2)} for user_id in (1, 2)],
            )

    def request(self, receive):
        """Connect a request body iterator to the real model service."""
        services = SimpleNamespace(character_models=self.models)
        app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(services=services)))
        return Request({"type": "http", "app": app, "headers": []}, receive)

    async def upload(self, *, revision=0, user=3, character=13):
        """Submit a small inert model through the actual application service."""
        return await self.models.replace(
            telegram_id=user, character_id=character, content=glb(), filename="Beniko.glb", revision=revision
        )

    async def test_visibility_and_replacement_preserve_private_scope(self):
        model = await self.upload()
        self.assertTrue(model["enabled"])
        self.assertEqual("13", (await self.models.player_model(telegram_id=1))["character_id"])
        self.assertIsNone(await self.models.player_model(telegram_id=2))
        with self.assertRaises(EntityNotFoundById):
            await self.models.player_content(telegram_id=2, character_id=13, revision=1)
        self.assertEqual(glb(), await self.models.player_content(telegram_id=1, character_id=13, revision=1))
        hidden = await self.models.set_visibility(telegram_id=3, character_id=13, enabled=False, revision=1)
        self.assertFalse(hidden["enabled"])
        self.assertIsNone(await self.models.player_model(telegram_id=1))
        with self.assertRaises(EntityNotFoundById):
            await self.models.player_content(telegram_id=1, character_id=13, revision=1)
        self.assertEqual(glb(), await self.models.admin_content(telegram_id=3, character_id=13, revision=2))
        with self.assertRaises(ConflictError):
            await self.upload(revision=1)
        self.assertFalse((await self.upload(revision=2))["enabled"])
        self.assertEqual(1, len(self.documents.objects))
        await self.models.set_visibility(telegram_id=3, character_id=13, enabled=True, revision=3)
        self.assertEqual(glb(), await self.models.player_content(telegram_id=1, character_id=13, revision=4))

    async def test_model_notification_goes_to_owner_on_first_publication(self):
        await self.upload()
        await self.upload(revision=1)
        with self.sql.engine.connect() as connection:
            event = connection.execute(
                sa.select(db.NotificationOutbox.recipient_user_id, db.NotificationOutbox.event_type)
            ).one()
        self.assertEqual((1, "character_model_available"), tuple(event))

    async def test_management_does_not_follow_player_or_wider_roster_access(self):
        self.assertEqual(
            ["13"], [model["id"] for model in await self.models.list_targets(telegram_id=3, query="бенико")]
        )
        self.assertNotIn("15", [model["id"] for model in await self.models.list_targets(telegram_id=3, query="")])
        for user, character in ((1, 13), (3, 14), (3, 15)):
            with self.assertRaises(AccessDeniedError):
                await self.upload(user=user, character=character)
        await self.upload(user=4, character=16)
        with self.assertRaises(ApplicationValidationError):
            await self.models.player_model(telegram_id=5)

    async def test_model_hidden_during_storage_read_is_not_returned(self):
        await self.upload()
        read = self.documents.read

        async def hide_before_return(*args, **kwargs):
            result = await read(*args, **kwargs)
            await self.models.set_visibility(telegram_id=3, character_id=13, enabled=False, revision=1)
            return result

        with patch.object(self.documents, "read", side_effect=hide_before_return):
            with self.assertRaises(EntityNotFoundById):
                await self.models.player_content(telegram_id=1, character_id=13, revision=1)

    async def test_model_over_50_mib_uploads_and_downloads_through_the_http_adapter(self):
        content = glb(buffer_size=50 * 1024**2)
        chunks = iter((content[: len(content) // 2], content[len(content) // 2 :]))

        async def receive():
            chunk = next(chunks, None)
            return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}

        request = self.request(receive)
        result = await upload_model(request, Response(), 3, 13, "Beniko.glb", 0)
        self.assertEqual(len(content), result["model"]["byte_size"])
        saved = await player_model_content(request, 1, 13, result["model"]["revision"])
        self.assertEqual(content, saved.body)

    async def test_chunk_upload_resumes_and_only_publishes_once(self):
        original = await self.upload()
        content = glb(buffer_size=2 * PART_BYTES)
        upload_id = uuid4()
        scope = {"telegram_id": 3, "character_id": 13}
        command = ModelUpload(str(upload_id), "Full Beniko.glb", len(content), original["revision"])
        initial = await self.models.begin_upload(**scope, command=command)
        self.assertEqual({"next_part": 0, "part_bytes": PART_BYTES}, initial)
        events = iter(
            (
                {"type": "http.request", "body": content[:100], "more_body": True},
                {"type": "http.disconnect"},
            )
        )

        async def receive():
            return next(events)

        with self.assertRaises(HTTPException) as interrupted:
            await receive_part(self.request(receive), 3, 13, upload_id, 0, Response())
        self.assertEqual(408, interrupted.exception.status_code)
        self.assertEqual(initial, await self.models.begin_upload(**scope, command=command))
        current = await self.models.upload_part(
            **scope, upload_id=str(upload_id), index=0, content=content[:PART_BYTES]
        )
        self.assertEqual(1, current["next_part"])
        resent = await self.models.upload_part(**scope, upload_id=str(upload_id), index=0, content=content[:PART_BYTES])
        self.assertEqual(current, resent)
        self.assertEqual(current, await self.models.begin_upload(**scope, command=command))
        with self.assertRaises(ConflictError):
            await self.models.finish_upload(**scope, upload_id=str(upload_id))
        with self.assertRaises(ConflictError):
            await self.models.finish_upload(telegram_id=4, character_id=13, upload_id=str(upload_id))
        self.assertEqual(glb(), await self.models.player_content(telegram_id=1, character_id=13, revision=1))
        for index in (1, 2):
            await self.models.upload_part(
                **scope,
                upload_id=str(upload_id),
                index=index,
                content=content[index * PART_BYTES : (index + 1) * PART_BYTES],
            )
        updated = await self.models.finish_upload(**scope, upload_id=str(upload_id))
        self.assertEqual(2, updated["revision"])
        self.assertEqual(updated, await self.models.finish_upload(**scope, upload_id=str(upload_id)))
        self.assertEqual(content, await self.models.player_content(telegram_id=1, character_id=13, revision=2))
        with self.sql.engine.connect() as connection:
            self.assertEqual(
                0, connection.execute(sa.select(sa.func.count()).select_from(db.CharacterModelUploadPart)).scalar()
            )

    def test_invalid_format_external_texture_and_truncated_bytes_are_rejected(self):
        self.assertEqual("model.glb", validate_model(glb(), "model.glb"))
        for content, name in ((glb(), "model.blend"), (glb(True), "model.glb"), (glb()[:-1], "model.glb")):
            with self.subTest(name=name, byte_size=len(content)), self.assertRaises(ApplicationValidationError):
                validate_model(content, name)
