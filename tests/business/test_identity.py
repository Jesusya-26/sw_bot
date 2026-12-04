import unittest

import sqlalchemy as sa

from sw_bot.application import policies
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models.auth import TelegramUser
from sw_bot.modules.identity.service import IdentityService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class IdentityV1Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = IdentityService(OperationFactory(self.manager))

    async def test_registration_preserves_blocking_and_administration(self):
        actor = await self.service.ensure_user(telegram_id=101, first_name="Первый")
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(TelegramUser)
                .where(TelegramUser.user_id == actor.user_id)
                .values(is_blocked=True, is_superadmin=True)
            )
        updated = await self.service.ensure_user(telegram_id=101, first_name="Новое имя")
        self.assertTrue(updated.is_blocked)
        self.assertTrue(updated.is_superadmin)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.execute(sa.select(sa.func.count()).select_from(TelegramUser)).scalar_one())
            self.assertEqual("Новое имя", conn.execute(sa.select(TelegramUser.first_name)).scalar_one())

    async def test_new_account_requires_registration_evidence(self):
        await self.service.ensure_user(telegram_id=201)
        state = await self.service.get_onboarding_state(telegram_id=201)
        self.assertEqual("needs_registration", state.state)

    def test_village_administration_remains_limited_to_assigned_villages(self):
        admin = Actor(1, False, False, frozenset({7}))
        policies.require_village_admin(admin, 7)
        with self.assertRaises(AccessDeniedError):
            policies.require_village_admin(admin, 8)
