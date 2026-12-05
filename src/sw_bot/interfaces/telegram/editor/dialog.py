"""Guided dossier field and collection editing, independent of upload handling."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from aiogram.types import Message

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.presentation import inline
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.conversations.service import Conversation
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import (
    INVENTORY_EXTENSIONS,
    LABELS,
    STAT_LABELS,
    editable_fields,
    inventory_extension_choices,
    require_feature_removable,
    set_field,
    set_inventory_extension,
)
from sw_bot.modules.workflow.contracts import DraftDTO

from .callbacks import ImportCallback, callback_data
from .fields import COLLECTIONS, PAGE_SIZE, converted_text, reference_choices_for
from .state import AddEntry, ImportState, load_draft, save_state

MODIFICATION_COLLECTION_INDEX = next(index for index, (name, _, _) in enumerate(COLLECTIONS) if name == "modifications")

if TYPE_CHECKING:
    from sw_bot.bootstrap.services import ApplicationServices


class DossierEditor:
    """Bind one Telegram interaction to the shared, revision-checked dossier service."""

    def __init__(
        self,
        message: Message,
        services: ApplicationServices,
        telegram_id: int,
        preview: Callable[[int], Awaitable[None]],
    ):
        """Bind one editor session to the current message, services and acting user."""
        self.message = message
        self.services = services
        self.telegram_id = telegram_id
        self._preview = preview

    async def handle(self, callback: ImportCallback, draft: DraftDTO) -> None:
        """Route validated editor buttons after ownership and draft revision checks."""
        action, values = callback.action, callback.values
        if draft.payload.get("snapshot") is None:
            raise ApplicationValidationError(copy_text("dialog.DossierEditor.handle.text_01"))
        if action == "ifields":
            await self.show_fields(draft, values[2])
        elif action == "ifield":
            await self.edit_field(draft, values[2])
        elif action == "iadd":
            if len(values) == 2:
                await self._collections(draft, "iadd", copy_text("dialog.DossierEditor.handle.text_02"))
            else:
                await self.start_add(draft, values[2])
        elif action == "imodtarget":
            await self.start_add(draft, MODIFICATION_COLLECTION_INDEX, values[2])
        elif action == "iremove":
            await self.remove(draft, values[2:])
        elif action == "iext":
            await self.extensions(draft, values[2:])
        elif action == "iextpage":
            await self.extensions(draft, (), page=values[2])

    async def extensions(self, draft: DraftDTO, selection: tuple[int, ...], *, page: int = 0) -> None:
        """Initialize typed inventory proposals before their scalar fields are edited."""
        snapshot = DossierSnapshot.from_dict(draft.payload["snapshot"])
        prefix = (draft.draft_id, draft.version)
        if not selection:
            start = page * PAGE_SIZE
            if page and start >= len(snapshot.inventory):
                raise ValueError(copy_text("dialog.DossierEditor.extensions.text_01"))
            buttons = [
                [(item["name"][:80], callback_data("iext", *prefix, index))]
                for index, item in enumerate(snapshot.inventory[start : start + PAGE_SIZE], start)
            ]
            if page:
                buttons.append(
                    [(copy_text("dossier_pages.dossier_page.text_01"), callback_data("iextpage", *prefix, page - 1))]
                )
            if start + PAGE_SIZE < len(snapshot.inventory):
                buttons.append(
                    [(copy_text("dossier_pages.dossier_page.text_02"), callback_data("iextpage", *prefix, page + 1))]
                )
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(
                    copy_text("dialog.DossierEditor.extensions.text_05"),
                    (
                        copy_text("dialog.DossierEditor.extensions.text_06")
                        if snapshot.inventory
                        else copy_text("dialog.DossierEditor.extensions.text_07")
                    ),
                ),
                inline(buttons),
            )
            return
        item_index = selection[0]
        if not 0 <= item_index < len(snapshot.inventory):
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_08"))
        item = snapshot.inventory[item_index]
        if len(selection) == 1:
            buttons = [
                [(label, callback_data("iext", *prefix, item_index, index))]
                for label, index, _ in inventory_extension_choices(item)
            ]
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_09"), callback_data("ifields", *prefix, 0))]
            )
            buttons.append([(copy_text("dialog.DossierEditor.extensions.text_10"), callback_data("iext", *prefix))])
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(
                    copy_text("dialog.DossierEditor.extensions.text_12"),
                    copy_text("dialog.DossierEditor.extensions.text_13", name=item["name"]),
                ),
                inline(buttons),
            )
            return
        if not 0 <= selection[1] < len(INVENTORY_EXTENSIONS):
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_14"))
        selected = next((entry for entry in inventory_extension_choices(item) if entry[1] == selection[1]), None)
        if selected is None:
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_15"))
        changed = set_inventory_extension(snapshot, item_index, INVENTORY_EXTENSIONS[selection[1]][0], selected[2])
        await self._commit(draft, changed.to_dict())

    async def show_fields(self, draft: DraftDTO, page: int) -> None:
        """Present a bounded page of editable snapshot paths."""
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        start = page * PAGE_SIZE
        if start >= len(fields) and page:
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_01"))
        buttons = [
            [(field.label[:80], callback_data("ifield", draft.draft_id, draft.version, index))]
            for index, field in enumerate(fields[start : start + PAGE_SIZE], start)
        ]
        navigation = []
        if page:
            navigation.append(
                (
                    copy_text("dossier_pages.dossier_page.text_01"),
                    callback_data("ifields", draft.draft_id, draft.version, page - 1),
                )
            )
        if start + PAGE_SIZE < len(fields):
            navigation.append(
                (
                    copy_text("dossier_pages.dossier_page.text_02"),
                    callback_data("ifields", draft.draft_id, draft.version, page + 1),
                )
            )
        if navigation:
            buttons.append(navigation)
        buttons.append([(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))])
        await send_text(
            self.message,
            card(
                copy_text("dialog.DossierEditor.show_fields.text_05"),
                copy_text(
                    "dialog.DossierEditor.show_fields.text_06",
                    value=page + 1,
                    value_2=max(1, (len(fields) + PAGE_SIZE - 1) // PAGE_SIZE),
                ),
                icon=copy_text("icons.edit"),
            ),
            inline(buttons),
        )

    async def edit_field(self, draft: DraftDTO, index: int) -> None:
        """Persist a field selection before waiting for a value."""
        fields = editable_fields(DossierSnapshot.from_dict(draft.payload["snapshot"]))
        if index >= len(fields):
            raise ValueError(copy_text("dialog.DossierEditor.edit_field.text_01"))
        field = fields[index]
        state = ImportState(draft.draft_id, draft.version, path=field.path)
        conversation = await save_state(self.services, self.telegram_id, "import_edit", state)
        await self._prompt(conversation, state, field.label, field.value)

    async def _prompt(self, conversation: Conversation, state: ImportState, label: str, current: object = None) -> None:
        """Show the current input prompt with its revision-bound navigation buttons."""
        draft = await load_draft(self.services, self.telegram_id, state.draft_id, state.version)
        snapshot = DossierSnapshot.from_dict(draft.payload["snapshot"])
        path = state.path or _add_path(state.addition)
        state = replace(
            state, choices=tuple(await reference_choices_for(self.services, self.telegram_id, snapshot, path))
        )
        conversation = await save_state(self.services, self.telegram_id, conversation.step, state, conversation)
        buttons = [
            [(title[:80], callback_data("ianswer", conversation.draft_id, conversation.revision, index))]
            for index, (title, _) in enumerate(state.choices)
        ]
        buttons.append([(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))])
        current_value = (
            copy_text("inventory_effects._value.text_02")
            if current is True
            else copy_text("inventory_effects.compact_effect_blocks.text_02") if current is False else str(current)
        )
        current_text = (
            copy_text("dossier_view._text.text_01")
            if current is None
            else next((title for title, value in state.choices if str(value) == current_value), current_value)
        )
        instruction = (
            copy_text("dialog.DossierEditor._prompt.text_05")
            if state.choices
            else copy_text("dialog.DossierEditor._prompt.text_06")
        )
        progress = ""
        if state.addition is not None:
            addition = state.addition
            progress = copy_text(
                "dialog.DossierEditor._prompt.text_07",
                value=addition.field_index + 1,
                value_2=len(COLLECTIONS[addition.section_index][2]),
            )
        await send_text(
            self.message,
            card(
                label,
                copy_text(
                    "dialog.DossierEditor._prompt.text_08",
                    progress=progress,
                    current_text=current_text,
                    instruction=instruction,
                ),
                icon=copy_text("icons.edit"),
            ),
            inline(buttons),
        )

    async def start_add(self, draft: DraftDTO, section_index: int, target_item_index: int | None = None) -> None:
        """Start an unfinished entry, selecting its parent item for modifications."""
        if not 0 <= section_index < len(COLLECTIONS):
            raise ValueError(copy_text("review_editor.editor_entries.text_01"))
        section, title, _ = COLLECTIONS[section_index]
        items = draft.payload["snapshot"]["inventory"]
        if section == "modifications" and target_item_index is None:
            buttons = [
                [(item["name"][:80], callback_data("imodtarget", draft.draft_id, draft.version, index))]
                for index, item in enumerate(items)
            ]
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(
                    copy_text("dialog.DossierEditor.start_add.text_03"),
                    (
                        copy_text("dialog.DossierEditor.start_add.text_04")
                        if items
                        else copy_text("dialog.DossierEditor.extensions.text_07")
                    ),
                ),
                inline(buttons),
            )
            return
        entry = {"key": "item-" + uuid4().hex[:16]} if section == "inventory" else {}
        if section == "features" and draft.payload["snapshot"].get("schema_version") == 2:
            entry["key"] = "feature-" + uuid4().hex[:16]
        if section == "modifications":
            if target_item_index is None or not 0 <= target_item_index < len(items):
                raise ValueError(copy_text("dialog.DossierEditor.extensions.text_08"))
            entry = {"properties": {}}
        state = ImportState(
            draft.draft_id, draft.version, addition=AddEntry(section_index, 0, entry, target_item_index)
        )
        conversation = await save_state(self.services, self.telegram_id, "import_add", state)
        await self._prompt(conversation, state, copy_text("dialog.DossierEditor.start_add.text_07", title=title))

    async def answer(self, callback: ImportCallback) -> None:
        """Resolve a choice against the exact persisted conversation revision."""
        conversation = await self.services.conversations.get(telegram_id=self.telegram_id)
        draft_id, revision, index = callback.values
        if (
            conversation is None
            or conversation.step not in ("import_add", "import_edit")
            or conversation.draft_id != draft_id
            or conversation.revision != revision
        ):
            raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))
        state = ImportState.from_payload(conversation.payload)
        if index >= len(state.choices):
            raise ValueError(copy_text("dialog.DossierEditor.answer.text_02"))
        await self.accept_text(conversation, state.choices[index][1], state=state)

    async def accept_text(self, conversation: Conversation, text: str, *, state: ImportState | None = None) -> None:
        """Apply a field value, or advance the unfinished collection entry."""
        state = state or ImportState.from_payload(conversation.payload)
        draft = await load_draft(self.services, self.telegram_id, state.draft_id, state.version)
        snapshot = DossierSnapshot.from_dict(draft.payload["snapshot"])
        path = state.path or _add_path(state.addition)
        text = converted_text(snapshot, path, text, state.choices)
        if conversation.step == "import_edit":
            await self._commit(draft, _set_field(snapshot, path, text).to_dict())
        else:
            await self._save_add(conversation, state, snapshot, text)

    async def _save_add(
        self, conversation: Conversation, state: ImportState, snapshot: DossierSnapshot, text: str
    ) -> None:
        """Validate one field of a new entry and commit it when the form is complete."""
        addition = _require_addition(state.addition)
        section, title, fields = COLLECTIONS[addition.section_index]
        addition = replace(addition, entry=_updated_entry(snapshot, addition, text))
        next_index = _next_field(addition)
        if next_index < len(fields):
            state = replace(state, addition=replace(addition, field_index=next_index), choices=())
            conversation = await save_state(self.services, self.telegram_id, "import_add", state, conversation)
            await self._prompt(conversation, state, f"{title} · {LABELS.get(fields[next_index], 'Название')}")
            return
        final = snapshot.to_dict()
        _entries(final, section, addition.target_item_index).append(addition.entry)
        await self._commit(state, final)

    async def _commit(self, draft: DraftDTO | ImportState, snapshot: dict) -> None:
        """Save the edited snapshot at the expected revision and reopen its preview."""
        changed = await self.services.dossiers.update_draft(
            telegram_id=self.telegram_id,
            draft_id=draft.draft_id,
            snapshot=snapshot,
            expected_revision=draft.version,
        )
        await self._preview(changed.draft_id)

    async def _collections(self, draft: DraftDTO, action: str, title: str) -> None:
        """List the dossier collections supported by the selected edit action."""
        buttons = [
            [(label, callback_data(action, draft.draft_id, draft.version, index))]
            for index, (_, label, _) in enumerate(COLLECTIONS)
        ]
        buttons.append([(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))])
        await send_text(
            self.message, card(title, copy_text("dialog.DossierEditor._collections.text_02")), inline(buttons)
        )

    async def remove(self, draft: DraftDTO, selection: tuple[int, ...]) -> None:
        """Select a collection and entry without allowing a dangling container link."""
        if not selection:
            await self._collections(draft, "iremove", copy_text("dialog.DossierEditor.remove.text_01"))
            return
        if selection[0] >= len(COLLECTIONS):
            raise ValueError(copy_text("review_editor.editor_entries.text_01"))
        section, title, _ = COLLECTIONS[selection[0]]
        if section == "modifications":
            await self._remove_modification(draft, selection[1:])
            return
        if len(selection) > 2:
            raise ValueError(copy_text("callbacks.ImportCallback.parse.text_01"))
        entries = draft.payload["snapshot"].get(section, [])
        if len(selection) == 1:
            buttons = [
                [
                    (
                        _entry_title(entry, index)[:80],
                        callback_data("iremove", draft.draft_id, draft.version, selection[0], index),
                    )
                ]
                for index, entry in (
                    sorted(enumerate(entries), key=lambda pair: rank_order(pair[1]))
                    if section == "techniques"
                    else enumerate(entries)
                )
            ]
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(
                    copy_text("dialog.DossierEditor.remove.text_05", title=title),
                    (
                        copy_text("dialog.DossierEditor.remove.text_06")
                        if entries
                        else copy_text("dialog.DossierEditor.remove.text_07")
                    ),
                ),
                inline(buttons),
            )
            return
        index = selection[1]
        if index >= len(entries):
            raise ValueError(copy_text("dialog.DossierEditor.remove.text_08"))
        if section == "inventory" and any(item["parent_key"] == entries[index]["key"] for item in entries):
            raise ApplicationValidationError(copy_text("dialog.DossierEditor.remove.text_09"))
        if section == "features":
            try:
                require_feature_removable(DossierSnapshot.from_dict(draft.payload["snapshot"]), index)
            except ValueError as exc:
                raise ApplicationValidationError(str(exc)) from exc
        snapshot = deepcopy(draft.payload["snapshot"])
        removed = snapshot[section].pop(index)
        if section == "inventory":
            for puppet in snapshot.get("puppets", ()):
                puppet["module_keys"] = [key for key in puppet["module_keys"] if key != removed["key"]]
        await self._commit(draft, snapshot)

    async def _remove_modification(self, draft: DraftDTO, selection: tuple[int, ...]) -> None:
        """Select an item and remove one of its modifications from the draft."""
        items = draft.payload["snapshot"]["inventory"]
        if not selection:
            buttons = [
                [
                    (
                        item["name"][:80],
                        callback_data("iremove", draft.draft_id, draft.version, MODIFICATION_COLLECTION_INDEX, index),
                    )
                ]
                for index, item in enumerate(items)
                if item["modifications"]
            ]
            body = (
                copy_text("dialog.DossierEditor.start_add.text_04")
                if buttons
                else copy_text("dialog.DossierEditor._remove_modification.text_02")
            )
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(copy_text("dialog.DossierEditor._remove_modification.text_04"), body),
                inline(buttons),
            )
            return
        if selection[0] >= len(items):
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_08"))
        modifications = items[selection[0]]["modifications"]
        if len(selection) == 1:
            buttons = [
                [
                    (
                        entry["name"][:80],
                        callback_data(
                            "iremove", draft.draft_id, draft.version, MODIFICATION_COLLECTION_INDEX, selection[0], index
                        ),
                    )
                ]
                for index, entry in enumerate(modifications)
            ]
            buttons.append(
                [(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))]
            )
            await send_text(
                self.message,
                card(
                    copy_text("dialog.DossierEditor._remove_modification.text_04"),
                    copy_text("dialog.DossierEditor._remove_modification.text_08", name=items[selection[0]]["name"])
                    + (
                        copy_text("dialog.DossierEditor._remove_modification.text_09")
                        if modifications
                        else copy_text("dialog.DossierEditor._remove_modification.text_10")
                    ),
                ),
                inline(buttons),
            )
            return
        if selection[1] >= len(modifications):
            raise ValueError(copy_text("dialog.DossierEditor._remove_modification.text_11"))
        snapshot = deepcopy(draft.payload["snapshot"])
        snapshot["inventory"][selection[0]]["modifications"].pop(selection[1])
        await self._commit(draft, snapshot)


def _entry_title(entry: dict | str, index: int) -> str:
    """Name a draft entry using its display identity or its position."""
    if isinstance(entry, str):
        return entry
    return str(
        entry.get("name")
        or STAT_LABELS.get(entry.get("code"), entry.get("code"))
        or entry.get("rank")
        or entry.get("village")
        or copy_text("dialog._entry_title.text_01", value=index + 1)
    )


def _require_addition(addition: AddEntry | None) -> AddEntry:
    """Require the persisted addition to belong to the requested form step."""
    if addition is None or not 0 <= addition.section_index < len(COLLECTIONS):
        raise ConflictError(copy_text("dialog._require_addition.text_01"))
    if not 0 <= addition.field_index < len(COLLECTIONS[addition.section_index][2]):
        raise ConflictError(copy_text("dialog._require_addition.text_01"))
    return addition


def _add_path(addition: AddEntry | None) -> str:
    """Build the editable path of the field currently being entered."""
    addition = _require_addition(addition)
    section, _, fields = COLLECTIONS[addition.section_index]
    field = fields[addition.field_index]
    return f"{section}.0.{field}" if field != "value" or section == "reputations" else f"{section}.0"


def _set_field(snapshot: DossierSnapshot, path: str, text: str) -> DossierSnapshot:
    """Apply an editor value and translate validation failures into application errors."""
    try:
        return set_field(snapshot, path, text)
    except ValueError as exc:
        raise ApplicationValidationError(str(exc)) from exc


def _entries(snapshot: dict, section: str, target_item_index: int | None) -> list:
    """Find the mutable collection for a new entry, including item modifications."""
    if section == "modifications":
        if target_item_index is None or not 0 <= target_item_index < len(snapshot["inventory"]):
            raise ConflictError(copy_text("dialog._entries.text_01"))
        return snapshot["inventory"][target_item_index]["modifications"]
    return snapshot[section]


def _updated_entry(snapshot: DossierSnapshot, addition: AddEntry, text: str) -> dict | str:
    """Validate a field in the context of a complete snapshot and return the updated entry."""
    section, _, fields = COLLECTIONS[addition.section_index]
    if section in ("classes", "elements"):
        if not text.strip() or text == "—":
            raise ApplicationValidationError(copy_text("dialog._updated_entry.text_01"))
        return text.strip()
    payload = snapshot.to_dict()
    entries = _entries(payload, section, addition.target_item_index)
    index = len(entries)
    entries.append(addition.entry)
    path = f"{section}.{index}.{fields[addition.field_index]}"
    if section == "modifications":
        path = f"inventory.{addition.target_item_index}.modifications.{index}.{fields[addition.field_index]}"
    updated = _set_field(DossierSnapshot.from_dict(payload), path, text).to_dict()
    return _entries(updated, section, addition.target_item_index)[index]


def _next_field(addition: AddEntry) -> int:
    """Find the next applicable field, skipping fields irrelevant to the chosen entry type."""
    section, _, fields = COLLECTIONS[addition.section_index]
    index = addition.field_index + 1
    if section == "inventory":
        while index < len(fields):
            field = fields[index]
            if (field in ("location", "equipment_slot") and addition.entry.get("parent_key")) or (
                field == "equipment_slot" and addition.entry.get("location") != "equipped"
            ):
                index += 1
            else:
                break
    return index
