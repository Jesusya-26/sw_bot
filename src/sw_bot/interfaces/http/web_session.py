"""Authenticate web application requests independently of the client surface."""

import hmac
import os
import re
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from sw_bot.interfaces.http.telegram_launch import verified_telegram_id

router = APIRouter(prefix="/app", include_in_schema=False)
SESSION_AGE = 8 * 3600


def _signature(payload: str, secret: str) -> str:
    """Use a dedicated signing context for browser sessions."""
    key = hmac.digest(b"ShinobiWayWebSession/v1", secret.encode(), "sha256")
    return hmac.digest(key, payload.encode(), "sha256").hex()


def issue_session(telegram_id: int, secret: str, *, now: int) -> str:
    """Create an expiring credential for an already verified identity."""
    payload = f"{telegram_id}.{now + SESSION_AGE}"
    return payload + "." + _signature(payload, secret)


def session_identity(token: str, secret: str, *, now: int) -> int:
    """Verify the signature before trusting the account id or expiry."""
    if not secret or not re.fullmatch(r"[1-9][0-9]{0,18}\.[0-9]{1,12}\.[0-9a-f]{64}", token):
        raise ValueError("Invalid session")
    payload, signature = token.rsplit(".", 1)
    if not hmac.compare_digest(signature, _signature(payload, secret)):
        raise ValueError("Invalid session")
    user_id, expires = map(int, payload.split("."))
    if not now < expires <= now + SESSION_AGE or user_id >= 2**63:
        raise ValueError("Expired session")
    return user_id


@router.post("/session")
async def telegram_session(response: Response, init_data: Annotated[str, Header(alias="X-Telegram-Init-Data")] = ""):
    """Exchange fresh Telegram launch data for a web app session."""
    secret = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    now = int(time.time())
    try:
        user_id = verified_telegram_id(init_data, secret, now=now)
    except ValueError:
        raise HTTPException(401, "Открой приложение из бота в Telegram ещё раз.") from None
    response.headers["Cache-Control"] = "private, no-store"
    return {"token": issue_session(user_id, secret, now=now)}


def _web_identity(authorization: Annotated[str, Header()] = "") -> int:
    """Identify the caller without depending on Telegram context in individual screens."""
    scheme, _, token = authorization.partition(" ")
    try:
        if scheme.lower() != "bearer":
            raise ValueError
        return session_identity(token, os.environ.get("TELEGRAM_BOT_TOKEN", ""), now=int(time.time()))
    except ValueError:
        raise HTTPException(401, "Сессия закончилась. Открой приложение из бота заново.") from None


WebIdentity = Annotated[int, Depends(_web_identity)]


def _optional_web_identity(authorization: Annotated[str, Header()] = "") -> int | None:
    """Identify a signed caller when an anonymous route receives a session."""
    return _web_identity(authorization) if authorization else None


OptionalWebIdentity = Annotated[int | None, Depends(_optional_web_identity)]
