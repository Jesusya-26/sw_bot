"""Typed boundary for import forms persisted by the conversation service."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from sw_bot.application.errors import ConflictError
from sw_bot.messages import text as copy_text

if TYPE_CHECKING:
    from sw_bot.bootstrap.services import ApplicationServices
    from sw_bot.modules.conversations.service import Conversation
    from sw_bot.modules.workflow.contracts import DraftDTO


def _integer(value: Any, minimum: int = 0) -> int:
    """Read a nonnegative integer from persisted editor data."""
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ValueError("Invalid persisted index")
    return value


@dataclass(frozen=True)
class AddEntry:
    """The unfinished collection entry, before it is added to the dossier."""

    section_index: int
    field_index: int
    entry: dict[str, Any] | str
    target_item_index: int | None = None


@dataclass(frozen=True)
class ImportState:
    """Decode legacy JSON keys once while retaining the persisted form contract."""

    draft_id: int
    version: int
    path: str | None = None
    addition: AddEntry | None = None
    choices: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ImportState:
        """Reject corrupt references as a stale form, without leaking implementation errors."""
        try:
            if not isinstance(payload, dict):
                raise TypeError("Invalid persisted form")
            draft_id = _integer(payload["draft_id"], 1)
            version = _integer(payload["version"], 1)
            path = payload.get("path")
            if path is not None and not isinstance(path, str):
                raise ValueError("Invalid persisted path")
            addition = cls._addition(payload) if "section_index" in payload else None
            choices = tuple(tuple(pair) for pair in payload.get("choices", ()))
            if any(len(pair) != 2 or any(not isinstance(value, str) for value in pair) for pair in choices):
                raise ValueError("Invalid persisted choices")
            return cls(draft_id, version, path, addition, choices)
        except (KeyError, TypeError, ValueError) as exc:
            raise ConflictError(copy_text("dialog._require_addition.text_01")) from exc

    @staticmethod
    def _addition(payload: dict[str, Any]) -> AddEntry:
        """Decode the current multi-step collection entry from persisted form data."""
        target = payload.get("target_item_index")
        if target is not None:
            target = _integer(target)
        entry = payload["entry"]
        if not isinstance(entry, (dict, str)):
            raise ValueError("Invalid unfinished entry")
        return AddEntry(_integer(payload["section_index"]), _integer(payload["field_index"]), deepcopy(entry), target)

    def to_payload(self) -> dict[str, Any]:
        """Return an independent JSON payload using existing persisted key names."""
        payload: dict[str, Any] = {"draft_id": self.draft_id, "version": self.version}
        if self.path is not None:
            payload["path"] = self.path
        if self.addition is not None:
            payload.update(asdict(self.addition))
        if self.choices:
            payload["choices"] = [list(pair) for pair in self.choices]
        return payload


async def load_draft(
    services: ApplicationServices, telegram_id: int, draft_id: int, version: int | None = None
) -> DraftDTO:
    """Reload ownership and revision before every operation that uses editor state."""
    draft = await services.dossiers.get_draft(telegram_id=telegram_id, draft_id=draft_id)
    if draft is None or draft.is_closed:
        raise ConflictError(copy_text("state.load_draft.text_01"))
    if version is not None and draft.version != version:
        raise ConflictError(copy_text("state.load_draft.text_02"))
    return draft


async def save_state(
    services: ApplicationServices,
    telegram_id: int,
    step: str,
    state: ImportState,
    previous: Conversation | None = None,
) -> Conversation:
    """Persist a typed form with optimistic locking when continuing an existing dialog."""
    current = previous or await services.conversations.get(telegram_id=telegram_id)
    payload = state.to_payload()
    saved = current.payload if current else {}
    if current and current.step in {"notification_recipients", "notification_recipient_input"}:
        origin = saved.get("origin", {})
        saved = origin.get("payload", {}) if origin.get("kind") == "import" else {}
    if saved.get("draft_id") == state.draft_id:
        payload.update({key: saved[key] for key in ("recipient_user_ids", "recipient_labels") if key in saved})
    return await services.conversations.set(
        telegram_id=telegram_id,
        step=step,
        payload=payload,
        expected_revision=previous.revision if previous is not None else None,
    )
