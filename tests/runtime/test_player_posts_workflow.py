"""Exercise the player's batch and evidence forms through the Mini App routes."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.runtime import test_dossier_workspace as workspace

POSTS = "/app/player/requests/posts"
DOSSIER = "/app/player/dossier"


class PlayerPostsWorkflowTests(unittest.IsolatedAsyncioTestCase):
    setUp = workspace.DossierWorkspaceTests.setUp
    request = workspace.DossierWorkspaceTests.request
    forms_command = workspace.DossierWorkspaceTests.forms_command

    def batch(self, *urls, key="post-batch"):
        return {
            "character_id": "41",
            "submission_key": key,
            "urls": list(urls),
            "post_type": "solo",
            "purpose": "equipment",
            "comment": "Покупки в оружейной",
        }

    async def test_batch_uses_one_request_and_retries_without_extra_notifications(self):
        command = self.batch("https://example.test/first#top", "https://example.test/second")
        result = await self.request(POSTS, command)
        self.assertEqual(result, await self.request(POSTS, command))
        await self.request(POSTS, {**command, "purpose": "stats"}, expected=409)
        for invalid, status in (
            (self.batch("https://example.test/third", "https://example.test/second", key="overlap"), 409),
            (self.batch("https://example.test/third", "давайте без ссылки", key="broken"), 400),
            (self.batch("https://example.test/third#1", "https://example.test/third#2", key="duplicate"), 400),
            (self.batch(*(f"https://example.test/{n}" for n in range(21)), key="limit"), 422),
        ):
            with self.subTest(key=invalid["submission_key"]):
                await self.request(POSTS, invalid, expected=status)
        await self.request(POSTS, command, telegram_id=802, expected=403)
        await self.request(POSTS, command, telegram_id=803, expected=403)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))
            notifications = (
                conn.execute(
                    sa.select(db.NotificationOutbox.recipient_user_id).where(
                        db.NotificationOutbox.event_type == "request_submitted"
                    )
                )
                .scalars()
                .all()
            )
            self.assertTrue(notifications)
            self.assertEqual(len(notifications), len(set(notifications)))
        details = await self.request("/app/player/requests/" + result["request"]["id"])
        self.assertEqual(
            {
                "post_urls": ["https://example.test/first", "https://example.test/second"],
                "post_purpose": "Снаряжение и покупки",
            },
            {row["field"]: row["value"] for row in details["details"] if row["field"] in {"post_urls", "post_purpose"}},
        )

    async def test_telegram_aliases_cannot_inflate_the_post_counter(self):
        source = "https://t.me/c/12345/42"
        alias = "https://telegram.me/c/12345/11/42?single#preview"
        other = "https://t.me/example_channel/13"
        stats = "/app/player/account/statistics"
        initial = (await self.request(stats))["posts"]
        await self.request(POSTS, self.batch(source, alias, key="within-batch"), expected=400)
        submitted = await self.request(POSTS, self.batch(alias, other))
        request_id = int(submitted["request"]["id"])
        await self.request(POSTS, self.batch(source, key="while-pending"), expected=409)
        pending = (await self.request(stats))["posts"]
        self.assertEqual(initial["pending"] + 2, pending["pending"])
        for _ in range(2):
            await self.services.workflow.approve_request(telegram_id=803, request_id=request_id)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.CharacterPost)
                .where(db.CharacterPost.normalized_url == source)
                .values(
                    normalized_url=alias,
                )
            )
        await self.request(POSTS, self.batch(source, key="after-approval"), expected=409)
        after = (await self.request(stats))["posts"]
        self.assertEqual(initial["pending"], after["pending"])
        self.assertEqual(initial["approved"] + 2, after["approved"])

    async def test_approved_post_is_a_source_for_form_and_raw_requests(self):
        posts = await self.request(POSTS, self.batch("https://example.test/purchase", "https://example.test/arsenal"))
        sources = DOSSIER + "/post-sources"
        self.assertEqual([], (await self.request(sources))["items"])
        request_id = int(posts["request"]["id"])
        for _ in range(2):
            await self.services.workflow.approve_request(telegram_id=803, request_id=request_id)
        post, previous = (await self.request(sources))["items"]
        self.assertEqual("Снаряжение и покупки", post["purpose"])
        self.assertEqual([previous], (await self.request(sources + "?before=" + post["id"]))["items"])
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                [request_id, request_id], conn.execute(sa.select(db.CharacterPost.source_request_id)).scalars().all()
            )
        await self.request(sources, telegram_id=802, expected=403)

        forms = await self.forms_command()
        raw = await self.request(DOSSIER + "/raw?section=overview")
        raw_command = {
            "character_id": raw["character_id"],
            "section": "overview",
            "revision": raw["revision"],
            "text": raw["text"].replace("Возраст: 21", "Возраст: 22"),
            "submission_key": "raw-post-source",
        }
        for mode, command in (("changes", forms), ("raw", raw_command)):
            with self.subTest(mode=mode):
                path = DOSSIER + "/" + mode
                preview = await self.request(path + "/preview", command)
                submission = {**command, "proof": preview["proof"]}
                await self.request(path + "/submit", {**submission, "basis_post_id": "99999"}, expected=400)
                saved = await self.request(path + "/submit", {**submission, "basis_post_id": post["id"]})
                details = await self.request("/app/player/requests/" + saved["request"]["id"])
                self.assertEqual({"label": "Пост-основание", "value": post["url"]}, details["details"][0])
                with self.manager.engine.connect() as conn:
                    reference = conn.scalar(
                        sa.select(db.Request.basis_post_id).where(db.Request.request_id == int(saved["request"]["id"]))
                    )
                self.assertEqual(int(post["id"]), reference)

    async def test_new_post_links_and_dossier_changes_share_one_approval(self):
        forms = await self.forms_command()
        path = DOSSIER + "/changes"
        preview = await self.request(path + "/preview", forms)
        links = ["https://example.test/combined-purchase", "https://example.test/combined-wallet"]
        finished = await self.request(path + "/submit", {**forms, "proof": preview["proof"], "post_urls": links})
        request_id = int(finished["request"]["id"])
        stats = "/app/player/account/statistics"
        self.assertEqual(2, (await self.request(stats))["posts"]["pending"])
        details = await self.request(f"/app/player/requests/{request_id}")
        self.assertIn({"label": "Новые посты", "value": links}, details["details"])
        await self.request(POSTS, self.batch(links[1]), expected=409)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))
            self.assertEqual(0, conn.scalar(sa.select(sa.func.count()).select_from(db.CharacterPost)))
        await self.services.workflow.approve_request(telegram_id=803, request_id=request_id)
        totals = (await self.request(stats))["posts"]
        self.assertEqual((0, 2), (totals["pending"], totals["approved"]))
        with self.manager.engine.connect() as conn:
            rows = conn.execute(sa.select(db.CharacterPost.url, db.CharacterPost.source_request_id)).all()
            self.assertEqual([(link, request_id) for link in links], rows)
            self.assertEqual(153215, conn.scalar(sa.select(db.WalletTransaction.balance_after_ryo)))
