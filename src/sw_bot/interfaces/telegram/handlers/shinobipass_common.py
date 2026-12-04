"""Persistent subscription forms share current identity and revision-bound confirmations."""

import os
from datetime import timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.controls import number, version_number
from sw_bot.messages import text as copy_text
from sw_bot.shared.errors.common import AccessDeniedError


def configured_app_url(path: str) -> str | None:
    """Resolve a Mini App page on the configured dossier editor's HTTPS origin."""
    try:
        url = urlsplit(os.getenv("DOSSIER_EDITOR_URL", ""))
    except ValueError:
        return None
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        return None
    return urlunsplit((url.scheme, url.netloc, path, "", ""))


def configured_model_url() -> str | None:
    """Select the viewer through the query so Telegram can use the hash for launch parameters."""
    base = configured_app_url("/app/player")
    return base + "?view=model" if base else None


def date_label(value):
    """Display subscription deadlines in the community's Moscow timezone."""
    return value.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M МСК") if value else "—"


async def require_admin(services, telegram_id):
    """Authorize before exposing administration forms as well as before writing."""
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not actor.is_superadmin:
        raise AccessDeniedError(actor.user_id, "shinobipass")


async def begin(services, telegram_id, step, payload, *, previous=None, prompt=None):
    # pylint: disable=too-many-arguments
    """Persist only the current form and its scoped resume instruction."""
    if prompt:
        payload = {**payload, "_prompt": {"step": step, "text": prompt, "title": "SHINOBIPASS", "labels": []}}
    return await services.conversations.set(
        telegram_id=telegram_id,
        step=step,
        payload=payload,
        expected_revision=previous.revision if previous else None,
    )


def confirmation_rows(state, back="sw:pass"):
    """Bind every irreversible form action to the conversation version shown to the user."""
    return [
        [(copy_text("shinobipass.confirm"), f"sw:pass:confirm:{state.draft_id}:{state.revision}")],
        [(copy_text("common.back"), back)],
    ]


async def confirmation(services, telegram_id, parts):
    """Reject forged or stale buttons before dispatching the stored action."""
    if len(parts) != 3:
        raise ValueError("invalid subscription confirmation")
    state = await services.conversations.get(telegram_id=telegram_id)
    if (
        state is None
        or not state.step.startswith("pass_")
        or not state.step.endswith("_confirm")
        or state.draft_id != number(parts[1])
        or state.revision != version_number(parts[2])
    ):
        raise ConflictError(copy_text("shinobipass.retry_conflict"))
    return state


async def clear_form(services, telegram_id):
    """Leave membership forms without deleting another module's persistent draft."""
    state = await services.conversations.get(telegram_id=telegram_id)
    if state and state.step.startswith("pass_"):
        await services.conversations.clear(telegram_id=telegram_id)


async def dossier_appearance(services, telegram_id, character_id):
    """Keep read-only presenters usable with transports that do not install optional presentation services."""
    subscription = getattr(services, "shinobipass", None)
    return (
        await subscription.appearance.get(telegram_id=telegram_id, character_id=character_id) if subscription else None
    )
