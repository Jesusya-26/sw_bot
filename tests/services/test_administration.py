"""Only a superadministrator can manage account privileges."""

import importlib

from sqlalchemy import text

from sw_bot.shared.errors.common import AccessDeniedError
from tests.services.test_read_access import ReadAccessFixture


class AdministrationTests(ReadAccessFixture):
    extra_tables = ("auth.shinobipass_memberships", "workflow.notification_outbox")

    def service(self):
        module = importlib.import_module("sw_bot.modules.administration.service")
        return module.AdministrationService(self.operations)

    async def test_player_cannot_grant_village_roles(self):
        with self.assertRaises(AccessDeniedError):
            await self.service().grant_village_admin(telegram_id=101, user_id=1, village_id=7)

    async def test_superadmin_can_grant_and_revoke_registered_user(self):
        await self.service().grant_village_admin(telegram_id=103, user_id=1, village_id=7)
        with self.engine.connect() as connection:
            self.assertEqual(
                1,
                connection.execute(
                    text("SELECT count(*) FROM village_admins WHERE user_id=1 AND village_id=7")
                ).scalar_one(),
            )
        await self.service().revoke_village_admin(telegram_id=103, user_id=1, village_id=7)
        with self.engine.connect() as connection:
            self.assertEqual(
                0,
                connection.execute(
                    text("SELECT count(*) FROM village_admins WHERE user_id=1 AND village_id=7")
                ).scalar_one(),
            )

    async def test_last_superadmin_cannot_be_blocked(self):
        with self.assertRaises(ValueError):
            await self.service().block_user(telegram_id=103, user_id=3)
        with self.engine.connect() as connection:
            self.assertFalse(
                connection.execute(text("SELECT is_blocked FROM telegram_users WHERE user_id=3")).scalar_one()
            )

    async def test_blocking_user_does_not_change_privileges(self):
        await self.service().block_user(telegram_id=103, user_id=2)
        with self.engine.connect() as connection:
            self.assertTrue(
                connection.execute(text("SELECT is_blocked FROM telegram_users WHERE user_id=2")).scalar_one()
            )
            self.assertEqual(
                1, connection.execute(text("SELECT count(*) FROM village_admins WHERE user_id=2")).scalar_one()
            )
        await self.service().unblock_user(telegram_id=103, user_id=2)
