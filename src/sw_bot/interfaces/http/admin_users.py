"""List accounts and manage their roles and SHINOBIPASS from the Mini App."""

from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, RootModel, StringConstraints, model_validator

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model
from sw_bot.modules.administration.service import UserListFilters
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app/admin/api/users", include_in_schema=False)
AccountId = Annotated[int, Path(gt=0, lt=2**63)]
PAGE_SIZE = 20


class AccountChange(BaseModel):
    """Set one account-level permission or the account's status."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["block", "reviewer"]
    enabled: bool


class VillageChange(BaseModel):
    """Assign or remove administration of a specific village."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["village"]
    village_id: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
    enabled: bool

    @model_validator(mode="after")
    def check_village(self):
        """Bound references to the range supported by the village catalog."""
        if int(self.village_id) >= 2**63:
            raise ValueError("Invalid village.")
        return self


class MembershipChange(BaseModel):
    """Grant an audited term or remove the current independent term."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["grant-pass", "revoke-pass"]
    days: Annotated[int, Field(ge=1, le=3650)] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    operation_key: Annotated[str, StringConstraints(pattern=r"^[a-f0-9-]{36}$")]

    @model_validator(mode="after")
    def check_term(self):
        """Require a duration for grants and no duration for revocations."""
        if (self.kind == "grant-pass") != (self.days is not None):
            raise ValueError("Invalid term.")
        return self


# pylint: disable-next=too-few-public-methods
class UserChange(RootModel[Annotated[AccountChange | VillageChange | MembershipChange, Field(discriminator="kind")]]):
    """Accept exactly one explicit, validated action for a named account."""


@contextmanager
def _account_errors(*, missing="Пользователь не найден."):
    """Keep record identifiers out of messages shown in the Mini App."""
    try:
        yield
    except AccessDeniedError as exc:
        raise HTTPException(403, "Управлять пользователями может только суперадминистратор.", headers=PRIVATE) from exc
    except EntityNotFoundById as exc:
        raise HTTPException(404, missing, headers=PRIVATE) from exc


def _account(entry):
    """Project only the names and role flags used in the account workspace."""
    return {
        "id": str(entry["user_id"]),
        "name": " ".join(filter(None, (entry.get("first_name"), entry.get("last_name")))).strip(),
        "username": entry["username"],
        "blocked": entry["is_blocked"],
        "superadmin": entry["is_superadmin"],
        "reviewer": entry["is_questionnaire_reviewer"],
        "village_admin": entry["is_village_admin"],
        "village_names": entry.get("village_names", ()),
    }


@router.get("")
async def list_users(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    q: Annotated[str, Query(max_length=128)] = "",
    cursor: Annotated[int, Query(ge=0, lt=2**63)] = 0,
    role: Literal["superadmin", "village_admin", "reviewer", "player"] | None = None,
    status: Literal["active", "blocked"] | None = None,
    village_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    membership: Literal["active", "inactive"] | None = None,
):
    """Page through the account directory without exposing Telegram identifiers."""
    response.headers.update(PRIVATE)
    administration = request.app.state.runtime.services.administration
    with _account_errors():
        users = await administration.list_users(
            telegram_id=telegram_id,
            cursor=cursor,
            search=q,
            limit=PAGE_SIZE + 1,
            filters=UserListFilters(role=role, status=status, village_id=village_id, membership=membership),
        )
        villages = await administration.user_directory_villages(telegram_id=telegram_id)
    return {
        "items": [_account(asdict(user)) for user in users[:PAGE_SIZE]],
        "villages": villages,
        "next_cursor": str(users[PAGE_SIZE - 1].user_id) if len(users) > PAGE_SIZE else None,
    }


@router.get("/{user_id}")
async def get_user(request: Request, response: Response, telegram_id: PlayerIdentity, user_id: AccountId):
    """Show current status and assignments along with available villages."""
    response.headers.update(PRIVATE)
    services = request.app.state.runtime.services
    with _account_errors():
        user = await services.administration.get_user(telegram_id=telegram_id, user_id=user_id)
        status = await services.shinobipass.status(telegram_id=telegram_id, user_id=user_id)
        villages = await services.administration.user_directory_villages(telegram_id=telegram_id)
    return {
        "user": _account(
            {
                **user,
                "is_village_admin": bool(user["villages"]),
                "village_names": sorted((item["name"] for item in user["villages"]), key=str.casefold),
            }
        ),
        "villages": villages,
        "assigned_villages": [
            {"id": str(item["village_id"]), "name": item["name"]}
            for item in sorted(user["villages"], key=lambda item: item["name"].casefold())
        ],
        "membership": {"active": status.active, "source": status.source, "expires_at": status.expires_at},
    }


@router.patch("/{user_id}", status_code=204)
async def change_user(request: Request, telegram_id: PlayerIdentity, user_id: AccountId):
    """Reuse the role gates, membership audit and notifications of the bot commands."""
    change = (await read_json_model(request, UserChange, maximum=8_000, invalid="Проверь поля формы.")).root
    services = request.app.state.runtime.services
    account = services.administration
    target = {"telegram_id": telegram_id, "user_id": user_id}
    with _account_errors(missing="Пользователь или деревня больше недоступны."):
        if change.kind == "block":
            await (account.block_user if change.enabled else account.unblock_user)(**target)
        elif change.kind == "reviewer":
            setter = account.grant_questionnaire_reviewer if change.enabled else account.revoke_questionnaire_reviewer
            await setter(**target)
        elif change.kind == "village":
            setter = account.grant_village_admin if change.enabled else account.revoke_village_admin
            await setter(**target, village_id=int(change.village_id))
        else:
            audit = {"reason": change.reason, "operation_key": change.operation_key}
            if change.kind == "grant-pass":
                await services.shinobipass.grant(**target, **audit, days=change.days)
            else:
                await services.shinobipass.revoke(**target, **audit)
    return Response(status_code=204, headers=PRIVATE)
