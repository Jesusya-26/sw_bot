"""Personal activity includes archived characters and keeps other players' data private."""

from datetime import datetime, timezone
from unittest import IsolatedAsyncioTestCase

import sqlalchemy as sa

from sw_bot.application.errors import CharacterNotFoundError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.characters.queries import CharacterReadService
from tests.business.storage import SqlManager


class PlayerStatisticsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        manager = SqlManager(
            table_names=(
                "auth.telegram_users",
                "auth.village_admins",
                "shinobi.characters",
                "workflow.requests",
                "workflow.request_payloads",
                "workflow.post_request_details",
                "shinobi.character_posts",
                "shinobi.character_battle_statistics",
                "shinobi.battles",
                "shinobi.battle_participants",
                "shinobi.character_mission_statistics",
                "shinobi.missions",
                "shinobi.mission_participants",
            )
        )
        self.addCleanup(manager.engine.dispose)
        self.queries = CharacterReadService(OperationFactory(manager))
        self.date = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [dict(user_id=user_id, telegram_id=100 + user_id, is_superadmin=user_id == 1) for user_id in (1, 2, 3)],
            )
            connection.execute(
                sa.insert(db.Character),
                [
                    dict(character_id=character_id, name=name, status=status, user_id=owner)
                    for character_id, name, status, owner in (
                        (11, "Текущий", "active", 1),
                        (12, "Погибший", "dead", 1),
                        (13, "Замороженный", "archived", 1),
                        (14, "Чужой", "active", 2),
                        (15, "Не одобрен", "pending", 1),
                    )
                ],
            )
            self.seed_posts(connection)
            self.seed_outcomes(connection)

    def seed_posts(self, connection):
        """Use both the submission queue and the approved post ledger."""
        for request_id, owner, character, status in (
            (21, 1, 11, "approved"),
            (22, 1, 12, "pending"),
            (23, 1, 13, "rejected"),
            (24, 2, 14, "pending"),
            (25, 2, 11, "pending"),
            (26, 1, 11, "cancelled"),
        ):
            url = f"https://example.com/{request_id}"
            connection.execute(
                sa.insert(db.Request).values(
                    request_id=request_id,
                    request_type="post",
                    status=status,
                    submitter_user_id=owner,
                    subject_character_id=character,
                    reviewer_user_id=2 if status in {"approved", "rejected"} else None,
                    decided_at=self.date if status != "pending" else None,
                )
            )
            connection.execute(
                sa.insert(db.PostRequestDetail).values(
                    request_id=request_id,
                    character_id=character,
                    url=url,
                    posted_at=self.date,
                    post_type="solo",
                )
            )
        connection.execute(
            sa.insert(db.RequestPayload),
            [
                dict(
                    request_id=21,
                    snapshot={
                        "post_purpose": "stats",
                        "post_urls": ["https://example.com/21", "https://example.com/21-more"],
                    },
                ),
                dict(
                    request_id=22,
                    snapshot={
                        "post_purpose": "other",
                        "post_urls": [f"https://example.com/22{suffix}" for suffix in ("", *range(12))],
                    },
                ),
            ],
        )
        connection.execute(
            sa.insert(db.CharacterPost),
            [
                dict(
                    post_id=post_id,
                    character_id=owner,
                    post_type="co_role",
                    status="approved",
                    url=url,
                    normalized_url=url,
                    posted_at=self.date,
                    source_request_id=source_id,
                )
                for post_id, owner, url, source_id in (
                    (31, 11, "https://example.com/21", 21),
                    (32, 13, "https://example.com/old", None),
                    (33, 14, "https://example.com/foreign", None),
                    (34, 15, "https://example.com/unapproved", None),
                    (35, 11, "https://example.com/21-more", 21),
                )
            ],
        )

    def seed_outcomes(self, connection):
        """Keep counters with legacy totals and detail-only outcomes in the same fixture."""
        connection.execute(
            sa.insert(db.CharacterBattleStatistic),
            [
                dict(character_id=11, wins=5, losses=0, draws=0),
                dict(character_id=14, wins=99, losses=0, draws=0),
            ],
        )
        connection.execute(sa.insert(db.Battle).values(battle_id=41, title="Поединок", status="completed"))
        connection.execute(
            sa.insert(db.BattleParticipant),
            [
                dict(battle_id=41, character_id=11, result="win"),
                dict(battle_id=41, character_id=12, result="loss"),
                dict(battle_id=41, character_id=14, result="draw"),
            ],
        )
        connection.execute(
            sa.insert(db.CharacterMissionStatistic).values(
                character_id=11,
                mission_rank="D",
                success_count=4,
                failure_count=0,
            )
        )
        connection.execute(
            sa.insert(db.Mission),
            [
                dict(mission_id=51, title="Патруль", mission_rank="D", status="completed"),
                dict(mission_id=52, title="Доставка", mission_rank="A", status="failed"),
                dict(mission_id=53, title="Тренировка", mission_rank="C", status="in_progress"),
            ],
        )
        connection.execute(
            sa.insert(db.MissionParticipant),
            [
                dict(mission_id=51, character_id=11, result="success"),
                dict(mission_id=52, character_id=13, result="failure"),
                dict(mission_id=53, character_id=13, result="unknown"),
            ],
        )

    async def test_summary_keeps_historical_counters_and_restricts_staff_to_their_own_characters(self):
        summary = await self.queries.get_player_statistics(telegram_id=101)
        self.assertEqual(
            [(11, "active"), (13, "archived"), (12, "dead")],
            [(character["character_id"], character["status"]) for character in summary["characters"]],
        )
        self.assertEqual({"approved": 3, "pending": 13, "rejected": 1, "cancelled": 1}, summary["posts"])
        self.assertEqual({"win": 5, "loss": 1, "draw": 0, "unknown": 0}, summary["battles"])
        self.assertEqual({"D": {"success": 4, "failure": 0}, "A": {"success": 0, "failure": 1}}, summary["missions"])
        for character_id in (14, 15):
            with self.assertRaises(CharacterNotFoundError):
                await self.queries.get_player_statistics(telegram_id=101, character_id=character_id)
            with self.assertRaises(CharacterNotFoundError):
                await self.queries.get_player_statistics_history(
                    telegram_id=101, kind="posts", character_id=character_id
                )

    async def test_individual_scope_and_history_include_dead_and_archived_characters(self):
        archived = await self.queries.get_player_statistics(telegram_id=101, character_id=13)
        self.assertEqual(1, archived["posts"]["approved"])
        self.assertEqual(0, archived["posts"]["pending"])
        rows = (await self.queries.get_player_statistics_history(telegram_id=101, kind="missions", character_id=13))[
            "items"
        ]
        self.assertEqual({"Доставка", "Тренировка"}, {row["title"] for row in rows})
        battle = (await self.queries.get_player_statistics_history(telegram_id=101, kind="battles", character_id=12))[
            "items"
        ]
        self.assertEqual(
            [("Поединок", "loss", "Погибший")], [(row["title"], row["result"], row["character_name"]) for row in battle]
        )

    async def test_post_history_has_purpose_and_does_not_repeat_the_approved_request(self):
        page = await self.queries.get_player_statistics_history(telegram_id=101, kind="posts")
        self.assertEqual(12, len(page["items"]))
        self.assertEqual(12, page["next_offset"])
        rest = await self.queries.get_player_statistics_history(telegram_id=101, kind="posts", offset=12)
        self.assertEqual(6, len(rest["items"]))
        self.assertIsNone(rest["next_offset"])
        combined = page["items"] + rest["items"]
        self.assertEqual(18, len({row["url"] for row in combined}))
        rows = [row for row in combined if row["url"] == "https://example.com/21"]
        self.assertEqual([("approved", "Изменение статов")], [(row["status"], row["purpose"]) for row in rows])
        empty = await self.queries.get_player_statistics_history(telegram_id=103, kind="posts")
        self.assertEqual({"items": [], "next_offset": None}, empty)
