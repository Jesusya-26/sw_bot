"""The Mini App exposes the same restricted set in search and direct reads."""

import json
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa
from fastapi import FastAPI

from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.http.player_catalog import router
from sw_bot.interfaces.http.web_session import issue_session
from sw_bot.modules.shinobipass.access import utcnow
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class PlayerCatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SqlManager()
        self.addCleanup(self.store.engine.dispose)
        self.app = FastAPI()
        self.app.state.runtime = SimpleNamespace(services=create_services(self.store, documents=MemoryDocumentStore()))
        self.app.include_router(router)
        self.secret = "player-catalog-test"
        with self.store.engine.begin() as conn:
            for user in range(1, 6):
                conn.execute(
                    sa.insert(db.TelegramUser).values(user_id=user, telegram_id=100 + user, is_superadmin=user == 4)
                )
            conn.execute(sa.insert(db.ShinobipassMembership).values(user_id=1, expires_at=utcnow() + timedelta(days=1)))
            conn.execute(sa.insert(db.ShinobipassMembership).values(user_id=5, expires_at=utcnow() + timedelta(days=1)))
            for clan_id in (1, 2):
                conn.execute(sa.insert(db.Clan).values(clan_id=clan_id, name=f"Клан {clan_id}"))
            for user in (1, 2, 4):
                conn.execute(
                    sa.insert(db.Character).values(
                        character_id=user,
                        user_id=user,
                        clan_id=user if user < 3 else None,
                        name=f"Шиноби {user}",
                        status="active",
                    )
                )
            conn.execute(sa.insert(db.Element).values(element_id=1, code="fire", name="Огонь", kind="basic_element"))
            conn.execute(
                sa.insert(db.Element).values(
                    element_id=2, code="water", name="Вода", kind="basic_element", is_active=False
                )
            )
            conn.execute(sa.insert(db.CharacterElement).values(character_id=1, element_id=1))
            conn.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1,
                    code="fire_control",
                    name="Контроль Огня",
                    kind="chakra_control",
                    element_id=1,
                    sort_order=1,
                )
            )
            for identifier, label, restrictions in (
                (1, "Открытая", {}),
                (2, "Клановая", {"clan_id": 1}),
                (3, "Чужая", {"owner_character_id": 2}),
                (4, "Непроверенная", {"access_reviewed": False}),
                (5, "Стихийная", {"chakra_control_stat_id": 1}),
                (6, "Смешанная", {"owner_character_id": 1, "clan_id": 2}),
            ):
                conn.execute(
                    sa.insert(db.CombatTechnique).values(
                        **{
                            "combat_technique_id": identifier,
                            "name": f"{label} техника",
                            "rank": "D",
                            "access_reviewed": True,
                            "technique_type": "attack",
                            "description": f"Описание {label}",
                            **restrictions,
                        }
                    )
                )
            for identifier, owner, reviewed in ((1, None, True), (2, 1, True), (3, 2, True), (4, None, False)):
                conn.execute(
                    sa.insert(db.SocialTechnique).values(
                        social_technique_id=identifier,
                        name=f"Общение {identifier}",
                        category="tactical",
                        owner_character_id=owner,
                        access_reviewed=reviewed,
                    )
                )
            for identifier, owner, active in ((1, None, True), (2, 1, True), (3, 2, True), (4, None, False)):
                conn.execute(
                    sa.insert(db.ItemTemplate).values(
                        item_template_id=identifier,
                        code=f"item-{identifier}",
                        name=f"Кунай {identifier}",
                        category="weapon",
                        owner_user_id=owner,
                        catalog_kind="unique" if owner else "standard",
                        is_active=active,
                    )
                )

    async def get(self, suffix, *, query="", user=1):
        headers = []
        if user is not None:
            token = issue_session(100 + user, self.secret, now=int(time.time()))
            headers.append((b"authorization", f"Bearer {token}".encode()))
        send = AsyncMock()
        receive = AsyncMock(return_value={"type": "http.request", "body": b"", "more_body": False})
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": self.secret}):
            await self.app(
                {
                    "type": "http",
                    "scheme": "http",
                    "method": "GET",
                    "root_path": "",
                    "path": f"/app/player/reference/{suffix}",
                    "query_string": query.encode(),
                    "headers": headers,
                },
                receive,
                send,
            )
        start, body = (call.args[0] for call in send.await_args_list)
        return start["status"], dict(start["headers"]), json.loads(body["body"])

    async def test_access_rules_apply_to_list_search_and_detail(self):
        for kind, allowed, hidden in (
            ("combat", {"1", "2", "5"}, "3"),
            ("social", {"1", "2"}, "3"),
            ("item", {"1", "2"}, "3"),
            ("element", {"1"}, "2"),
        ):
            with self.subTest(kind=kind):
                status, headers, body = await self.get(kind)
                self.assertEqual(status, 200)
                self.assertIn(b"no-store", headers[b"cache-control"])
                self.assertEqual(allowed, {row["id"] for row in body["entries"]})
                self.assertEqual(await self.get(f"{kind}/{hidden}"), await self.get(f"{kind}/1000"))
        status, _, entry = await self.get("combat/5")
        self.assertEqual(status, 200)
        self.assertIn({"label": "Контроль чакры", "value": "Контроль Огня"}, entry["fields"])
        self.assertNotIn("chakra_control_stat_id", entry)
        status, _, result = await self.get("item", query="q=%D0%9A%D0%A3%D0%9D%D0%90%D0%99&category=weapon&sort=desc")
        self.assertEqual(status, 200)
        self.assertEqual(["2", "1"], [row["id"] for row in result["entries"]])

    async def test_subscription_and_staff_account_in_player_mode(self):
        self.assertEqual((await self.get("item", user=None))[0], 401)
        self.assertEqual((await self.get("item", user=3))[0], 403)
        for user in (4, 5):
            for catalog in ("combat", "social", "item"):
                status, _, body = await self.get(catalog, user=user)
                self.assertEqual(status, 200)
                self.assertEqual(["1"], [row["id"] for row in body["entries"]])
        with self.store.engine.begin() as conn:
            conn.execute(sa.delete(db.ShinobipassMembership).where(db.ShinobipassMembership.user_id == 1))
        self.assertEqual((await self.get("combat/5"))[0], 403)
