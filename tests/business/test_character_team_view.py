"""Current team memberships in authorized character dossier projections."""

import unittest

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, Team, TeamMember, TelegramUser, Village
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class CharacterTeamViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = CharacterReadService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(TelegramUser), [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}]
            )
            connection.execute(sa.insert(Village).values(village_id=7, code="konoha", name="Коноха"))
            connection.execute(
                sa.insert(Character),
                [
                    {"character_id": 11, "user_id": 1, "name": "Первый", "village_id": 7},
                    {"character_id": 12, "user_id": 2, "name": "Второй", "village_id": 7},
                ],
            )
            connection.execute(
                sa.insert(Team),
                [
                    {"team_id": 20, "name": "Разведчики", "status": "active"},
                    {"team_id": 10, "name": "Команда семь", "status": "active"},
                    {"team_id": 30, "name": "Расформированная", "status": "disbanded"},
                    {"team_id": 40, "name": "Другая команда", "status": "active"},
                ],
            )
            connection.execute(
                sa.insert(TeamMember),
                [
                    {"team_id": 20, "character_id": 11, "role": None},
                    {"team_id": 10, "character_id": 11, "role": "Лидер"},
                    {"team_id": 30, "character_id": 11, "role": "Участник"},
                    {"team_id": 40, "character_id": 12, "role": "Участник"},
                ],
            )

    async def test_dossier_contains_all_active_memberships_with_roles(self):
        dossier = await self.service.get_dossier(telegram_id=101, character_id=11)

        self.assertEqual(
            [{"name": "Команда семь", "role": "Лидер"}, {"name": "Разведчики", "role": None}],
            dossier.sections["statistics"].get("teams"),
        )

    async def test_character_without_current_memberships_has_empty_team_list(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(TeamMember).where(TeamMember.character_id == 11))

        dossier = await self.service.get_dossier(telegram_id=101, character_id=11)

        self.assertEqual([], dossier.sections["statistics"].get("teams"))

    async def test_dossier_projects_only_the_name_and_role_of_active_teammates(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Character).values(status="active"))
            connection.execute(sa.insert(TeamMember).values(team_id=10, character_id=12, role="Разведчик"))
        dossier = await self.service.get_dossier(telegram_id=101, character_id=11)
        team = dossier.sections["statistics"]["teams"][0]
        self.assertEqual([{"name": "Второй", "role": "Разведчик"}], team["members"])

    async def test_other_players_cannot_read_memberships_of_a_character(self):
        with self.assertRaises(AccessDeniedError):
            await self.service.get_dossier(telegram_id=102, character_id=11)


if __name__ == "__main__":
    unittest.main()
