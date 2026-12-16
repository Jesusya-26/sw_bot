"""Internal account status for the SWAY server. Disabled without a shared key."""

import os
from secrets import compare_digest

from fastapi import Header, HTTPException, Request
from pydantic import BaseModel, Field

from sw_bot.application.errors import BlockedActorError, UnknownActorError
from sw_bot.application.operations import OperationFactory
from sw_bot.interfaces.http.dependencies import connection_manager_dep
from sw_bot.modules.shinobipass.publications import feature_enabled

from .routers import system_router


class Account(BaseModel):
    """Identify a player by the internal ID assigned by ШBot."""

    user_id: int = Field(gt=0, lt=2**63)


@system_router.post("/internal/sway/status", include_in_schema=False)
async def account_status(request: Request, account: Account, x_sway_key: str = Header("")):
    """Return no Telegram or character details."""
    secret = os.environ.get("SWAY_BOT_SECRET", "")
    if not secret or not compare_digest(x_sway_key.encode(), secret.encode()):
        raise HTTPException(403)
    operations = OperationFactory(await connection_manager_dep.from_request(request))
    try:
        async with operations.by_user_id(account.user_id) as operation:
            return {"active": await feature_enabled(operation, "sway")}
    except (BlockedActorError, UnknownActorError):
        return {"active": False}
