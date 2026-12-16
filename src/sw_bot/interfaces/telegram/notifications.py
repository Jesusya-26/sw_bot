"""Telegram adapter for the durable application outbox."""

import asyncio
import time
from datetime import datetime

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from sw_bot.interfaces.telegram.handlers.shinobipass_common import configured_model_url, date_label
from sw_bot.interfaces.telegram.observability.metrics import WorkerMetrics
from sw_bot.interfaces.telegram.presentation import split_text
from sw_bot.interfaces.telegram.publication_text import parts
from sw_bot.interfaces.telegram.style import card, formatted_parts
from sw_bot.messages import text as copy_text
from sw_bot.modules.notifications import events
from sw_bot.modules.notifications.service import PermanentDeliveryError, RetryableDeliveryError
from sw_bot.modules.shinobipass.publications import EVENT
from sw_bot.observability.utils import exception_fields


def _access_notice(event_type, payload):
    """Render account and gallery events with links to their relevant destination."""
    if event_type == events.ADMIN_GRANTED:
        village = payload.get("village")
        body = (
            copy_text("notifications.admin.village", village=village)
            if village
            else copy_text("notifications.admin.global")
        )
        button = InlineKeyboardButton(text=copy_text("notifications.admin.button"), callback_data="sw:admin")
        return copy_text("notifications.admin.title"), body, button
    if event_type == events.MODEL_AVAILABLE:
        app_url = configured_model_url()
        destination = {"web_app": WebAppInfo(url=app_url)} if app_url else {"callback_data": "sw:pass:model"}
        button = InlineKeyboardButton(text=copy_text("notifications.model.button"), **destination)
        body = copy_text("notifications.model.body", character=payload["character"])
        return copy_text("notifications.model.title"), body, button
    if event_type in {events.PASS_GRANTED, events.PASS_EXPIRED, events.PASS_REVOKED}:
        button = InlineKeyboardButton(text=copy_text("notifications.pass.button"), callback_data="sw:pass")
        if event_type == events.PASS_GRANTED:
            expiry = date_label(datetime.fromisoformat(payload["expires_at"]))
            body = copy_text("notifications.pass.granted", expiry=expiry)
        elif event_type == events.PASS_EXPIRED:
            body = copy_text("notifications.pass.expired")
        else:
            body = copy_text("notifications.pass.revoked")
        return "SHINOBIPASS", body, button
    return None


def _game_keyboard(job, event_type):
    """Build the actions carried by existing request and mission notifications."""
    markup = None
    mission_id = job.payload.get("mission_id")
    if isinstance(mission_id, int) and not isinstance(mission_id, bool) and 0 < mission_id < 2**63:
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=copy_text("notifications.make_sender.sender.text_01"),
                        callback_data=f"sw:mission:{mission_id}",
                    )
                ]
            ]
        )
    elif job.request_id is not None:
        action = "review" if event_type == "questionnaire_submitted" else "req"
        rows = []
        destination = job.payload.get("next_action")
        if event_type == "request_approved" and isinstance(destination, dict):
            if destination.get("kind") == "upload_dossier":
                rows.append(
                    [InlineKeyboardButton(text=copy_text("application.show_start.text_17"), callback_data="sw:istart")]
                )
            character_id = destination.get("character_id")
            if (
                destination.get("kind") == "open_character"
                and isinstance(character_id, int)
                and not isinstance(character_id, bool)
                and 0 < character_id < 2**63
            ):
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=copy_text("presentation.main_keyboard.text_01"),
                            callback_data=f"sw:char:{character_id}",
                        )
                    ]
                )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                *rows,
                [
                    InlineKeyboardButton(
                        text=copy_text("notifications.make_sender.sender.text_02"),
                        callback_data=f"sw:{action}:{job.request_id}",
                    )
                ],
            ]
        )
    return markup


def make_sender(bot):
    """Build the asynchronous delivery adapter used by the outbox worker."""

    async def sender(job):
        """Turn a stored notification into a Telegram message and optional keyboard."""
        event_type = getattr(job, "event_type", None)
        access = _access_notice(event_type, job.payload)
        markup = InlineKeyboardMarkup(inline_keyboard=[[access[2]]]) if access else _game_keyboard(job, event_type)
        titles = {
            "request_submitted": (copy_text("notifications.make_sender.sender.text_03"), copy_text("icons.extra_28")),
            "questionnaire_submitted": (copy_text("questionnaire.queue"), copy_text("icons.extra_28")),
            "request_approved": (copy_text("notifications.make_sender.sender.text_04"), copy_text("icons.success")),
            "request_rejected": (copy_text("notifications.make_sender.sender.text_05"), copy_text("icons.extra_29")),
            "mission_published": (copy_text("notifications.make_sender.sender.text_06"), copy_text("icons.mission")),
            "mission_created": (copy_text("missions.created_notice_title"), copy_text("icons.mission")),
            "mission_assigned": (copy_text("notifications.make_sender.sender.text_07"), copy_text("icons.mission")),
            "mission_started": (copy_text("notifications.make_sender.sender.text_08"), copy_text("icons.mission")),
            "mission_cancelled": (copy_text("notifications.make_sender.sender.text_09"), copy_text("icons.mission")),
            "mission_completed": (copy_text("notifications.make_sender.sender.text_10"), copy_text("icons.mission")),
            events.TEAM_ROSTER_CHANGED: (copy_text("notifications.team.title"), ""),
        }
        title, icon = titles.get(event_type, (copy_text("notifications.make_sender.sender.text_11"), ""))
        fallback = (
            copy_text("notifications.make_sender.sender.text_12", request_id=job.request_id)
            if job.request_id is not None
            else copy_text("notifications.make_sender.sender.text_13")
        )
        text = card(access[0], access[1]) if access else card(title, job.payload.get("text") or fallback, icon=icon)
        hint = copy_text("notifications.make_sender.sender.text_14") if job.request_id is not None else ""
        limit = 3500 - len(hint.encode("utf-16-le")) // 2
        if len(split_text(text, limit)) > 1:
            text = split_text(text, limit - 1)[0].rstrip() + "…"
        text += hint
        try:
            if event_type == EVENT:
                for text, entities in parts(job.payload):
                    await bot.send_message(job.telegram_id, text=text, entities=entities, parse_mode=None)
                return
            await bot.send_message(job.telegram_id, **formatted_parts(text)[0], reply_markup=markup)
        except TelegramRetryAfter as exc:
            raise RetryableDeliveryError(exc.retry_after) from exc
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            raise PermanentDeliveryError(type(exc).__name__) from exc

    return sender


async def run_worker(bot, services, logger, metrics: WorkerMetrics | None = None):
    """Poll the outbox and deliver notifications until shutdown is signalled."""
    sender = make_sender(bot)
    terms_scheduled = False
    while True:
        try:
            if not terms_scheduled:
                await services.notifications.schedule_current_terms()
                terms_scheduled = True
            await services.notifications.run_once(sender)
        except Exception as exc:  # pylint: disable=broad-except
            if metrics is not None:
                metrics.observe("notification_outbox")
            await logger.aerror("notification worker iteration failed", **exception_fields(exc))
        else:
            if metrics is not None:
                metrics.observe("notification_outbox", timestamp=time.time())
        await asyncio.sleep(5)


async def stop_worker(task: asyncio.Task) -> None:
    """Stop the outbox task and wait for its current work to finish."""
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
