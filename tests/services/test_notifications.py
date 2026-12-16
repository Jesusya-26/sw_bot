"""Delivery claims are durable and retries cannot acknowledge somebody else's lease."""

import importlib
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from tests.services.test_read_access import ReadAccessFixture


class NotificationTests(ReadAccessFixture):
    extra_tables = ("auth.shinobipass_content",)

    async def test_server_requested_retry_delay_is_respected(self):
        module = importlib.import_module("sw_bot.modules.notifications.service")
        job = (await self.service.claim_batch())[0]
        started = datetime.now(timezone.utc)
        await self.service.schedule_retry(job, module.RetryableDeliveryError(90))
        with self.engine.connect() as connection:
            available = connection.execute(text("SELECT available_at FROM notification_outbox")).scalar_one()
        self.assertGreaterEqual(
            datetime.fromisoformat(available).replace(tzinfo=timezone.utc), started + timedelta(seconds=90)
        )

    def setUp(self):
        super().setUp()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE notification_outbox(outbox_id INTEGER PRIMARY KEY,recipient_user_id INTEGER,request_id INTEGER,event_type TEXT,payload JSON,deduplication_key TEXT,status TEXT,attempts INTEGER,available_at TIMESTAMP,locked_until TIMESTAMP,delivered_at TIMESTAMP,last_error TEXT,created_at TIMESTAMP)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO notification_outbox VALUES(1,1,5,'request_approved','{\"text\":\"Принято <ok>\"}','approved:5:1','pending',0,'2000-01-01',NULL,NULL,NULL,'2000-01-01')"
                )
            )
        module = importlib.import_module("sw_bot.modules.notifications.service")
        self.service = module.NotificationService(self.manager)

    async def test_claim_is_not_repeated_and_is_committed_before_send(self):
        jobs = await self.service.claim_batch()
        self.assertEqual(1, len(jobs))
        self.assertEqual(101, jobs[0].telegram_id)
        self.assertEqual((), await self.service.claim_batch())
        seen = []

        async def sender(job):
            with self.engine.connect() as connection:
                seen.append(
                    connection.execute(text("SELECT status FROM notification_outbox WHERE outbox_id=1")).scalar_one()
                )

        await self.service.deliver(jobs[0], sender)
        self.assertEqual(["processing"], seen)
        with self.engine.connect() as connection:
            self.assertEqual(
                "delivered", connection.execute(text("SELECT status FROM notification_outbox")).scalar_one()
            )

    async def test_failure_is_durable_and_stale_lease_cannot_acknowledge(self):
        job = (await self.service.claim_batch())[0]
        await self.service.schedule_retry(job, RuntimeError("network"))
        with self.engine.begin() as connection:
            self.assertEqual("pending", connection.execute(text("SELECT status FROM notification_outbox")).scalar_one())
            connection.execute(text("UPDATE notification_outbox SET available_at='2000-01-01'"))
        new_job = (await self.service.claim_batch())[0]
        self.assertFalse(await self.service.mark_delivered(job))
        self.assertTrue(await self.service.mark_delivered(new_job))

    async def test_expired_claim_is_recovered(self):
        await self.service.claim_batch()
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE notification_outbox SET locked_until='2000-01-01'"))
        recovered = await self.service.claim_batch()
        self.assertEqual(2, recovered[0].attempts)
