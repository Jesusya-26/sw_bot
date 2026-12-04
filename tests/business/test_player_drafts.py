"""Player profile drafts survive membership changes and respect exact revisions."""

from datetime import timedelta
from unittest import IsolatedAsyncioTestCase

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, CharacterNotFoundError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.characters.player_drafts import PlayerProfileDraftService
from sw_bot.modules.conversations.service import ConversationService
from sw_bot.modules.shinobipass.access import utcnow
from tests.business.storage import SqlManager


class PlayerDraftTests(IsolatedAsyncioTestCase):
    async def test_draft_survives_expiry_and_stale_actions_preserve_newer_edits(self):
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        operations = OperationFactory(manager)
        service = PlayerProfileDraftService(operations)
        bot = ConversationService(operations)
        with manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=501))
            connection.execute(sa.insert(db.Character).values(character_id=2, user_id=1, name="Кэй", status="active"))
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(user_id=1, expires_at=utcnow() + timedelta(days=1))
            )
        await bot.set(telegram_id=501, step="other_form", payload={"text": "Сохранилось в боте"})
        draft = {
            "character_id": "2",
            "profile_version": 1,
            "changes": {"age": 19},
            "submission_key": "557a891a-eb63-4689-91ea-bb289d5c5b7b",
        }
        with self.assertRaises(CharacterNotFoundError):
            await service.save(telegram_id=501, draft={**draft, "character_id": "3"}, expected=None)
        first = await service.save(telegram_id=501, draft=draft, expected=None)
        with manager.engine.begin() as connection:
            connection.execute(sa.update(db.ShinobipassMembership).values(expires_at=utcnow() - timedelta(days=1)))
        with self.assertRaises(ApplicationValidationError):
            await service.get(telegram_id=501)
        with manager.engine.begin() as connection:
            connection.execute(sa.update(db.ShinobipassMembership).values(expires_at=utcnow() + timedelta(days=1)))
        self.assertEqual(first, await service.get(telegram_id=501))
        latest = await service.save(
            telegram_id=501,
            draft={**draft, "changes": {"age": 20}},
            expected=(first["id"], first["revision"]),
        )
        with self.assertRaises(ConflictError):
            await service.discard(telegram_id=501, expected=(first["id"], first["revision"]))
        self.assertEqual(latest, await service.get(telegram_id=501))
        await service.discard(telegram_id=501, expected=(latest["id"], latest["revision"]))
        self.assertIsNone(await service.get(telegram_id=501))
        self.assertEqual("other_form", (await bot.get(telegram_id=501)).step)
