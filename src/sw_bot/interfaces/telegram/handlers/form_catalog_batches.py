"""Bounded catalog uploads and explicit per-record batch decisions."""

from copy import deepcopy
from pathlib import PurePosixPath

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.integrations.documents.extract import DocumentExtractionError, extract_text
from sw_bot.messages import text as copy_text

from .catalog_admin_ui import KIND_TITLES, PAGE_SIZE, require_admin, screen, value_text
from .catalog_batch_sources import download_source, raw_row_prompt, read_raw_row
from .source_uploads import MAX_UPLOAD_BYTES, BoundedUploadBuffer

# Adapter entry points keep the message, services, trusted actor, and dialogue arguments explicit.
# pylint: disable=too-many-arguments,too-many-positional-arguments


OPERATION_LABELS = {
    "create": copy_text("form_catalog_batches.text_01"),
    "update": copy_text("form_catalog_batches.text_02"),
    "conflict": copy_text("form_catalog_batches.text_03"),
    "invalid": copy_text("form_catalog_batches.text_04"),
    "skip": copy_text("form_catalog_batches.text_05"),
    "unchanged": copy_text("form_catalog_batches.text_06"),
}


def batch_body(batch):
    """Render the import batch summary from its current review state."""
    counts = ", ".join(f"{OPERATION_LABELS.get(key, key)}: {value}" for key, value in batch["summary"].items())
    return copy_text("form_catalog_batches.batch_body.text_01", value=len(batch["entries"]), counts=counts)


def entry_body(entry, labels=None):
    """Render a batch entry and its available comparison details."""
    body = f"{entry['name']} · {OPERATION_LABELS.get(entry['operation'], entry['operation'])}"
    if entry.get("issues"):
        body += "\n" + "\n".join(str(issue) for issue in entry["issues"])
    changes = entry.get("changes", [])
    if changes:
        body += "\n\n" + "\n\n".join(
            copy_text(
                "form_catalog_batches.entry_body.text_01",
                value=(labels or {}).get(change["path"], change["path"]),
                value_2=value_text(change["before"], change["path"]),
                value_3=value_text(change["after"], change["path"]),
            )
            for change in changes
        )
    return body


def entry_summary(entry):
    """Summarize one batch row for the import queue keyboard."""
    body = f"{entry['name']} · {OPERATION_LABELS.get(entry['operation'], entry['operation'])}"
    body += copy_text("form_catalog_batches.entry_summary.text_01", value=len(entry.get("changes", [])))
    if entry.get("issues"):
        body += "\n" + str(entry["issues"][0])[:180]
    return body


async def show_batch(message, services, telegram_id, data, batch, previous=None, *, offset=0):
    """Open a catalog batch at the requested page with its review actions."""
    data = {
        "kind": data["kind"],
        "batch_id": batch["batch_id"],
        "batch_version": batch["version"],
        "batch_offset": offset,
    }
    page = batch["entries"][offset : offset + PAGE_SIZE]
    body = batch_body(batch) + "\n\n" + "\n\n".join(entry_summary(entry) for entry in page)
    values = [
        (
            f"{entry['name'][:58]} · {OPERATION_LABELS.get(entry['operation'], entry['operation'])}"[:80],
            {"action": "batch_entry", "index": entry["index"]},
        )
        for entry in page
    ]
    if offset:
        values.append(
            (
                copy_text("form_catalog_batches.show_batch.text_01"),
                {"action": "batch_page", "offset": max(0, offset - PAGE_SIZE)},
            )
        )
    if offset + PAGE_SIZE < len(batch["entries"]):
        values.append(
            (
                copy_text("form_catalog_batches.show_batch.text_02"),
                {"action": "batch_page", "offset": offset + PAGE_SIZE},
            )
        )
    if batch["can_apply"]:
        values.append((copy_text("form_catalog_batches.show_batch.text_03"), {"action": "batch_preview"}))
    values.extend(
        [
            (copy_text("form_catalog_batches.show_batch.text_04"), {"action": "batch_download_source"}),
            (copy_text("form_catalog_batches.show_batch.text_05"), {"action": "batch_source"}),
            (copy_text("form_catalog_admin.show_card.text_04"), {"action": "list"}),
        ]
    )
    await screen(
        message,
        services,
        telegram_id,
        data,
        copy_text("form_catalog_batches.show_batch.text_07") + KIND_TITLES[data["kind"]],
        body,
        values,
        previous,
    )


async def source_question(message, services, telegram_id, data, previous=None):
    """Ask the reviewer for the next source record or file."""
    example = {
        "item": copy_text("form_catalog_batches.source_question.text_01"),
        "combat": copy_text("form_catalog_batches.source_question.text_02"),
        "social": copy_text("form_catalog_batches.source_question.text_03"),
        "clan": copy_text("form_catalog_batches.source_question.text_04"),
        "element": copy_text("form_catalog_batches.source_question.text_05"),
    }[data["kind"]]
    body = (
        copy_text("form_catalog_batches.source_question.text_06")
        + example
        + copy_text("form_catalog_batches.source_question.text_07")
    )
    values = [(copy_text("form_catalog_admin.show_card.text_04"), {"action": "list"})]
    await screen(
        message,
        services,
        telegram_id,
        {"kind": data["kind"]},
        copy_text("form_catalog_admin.show_entries.text_05"),
        body,
        values,
        previous,
        step="catalog_admin_batch_source",
    )


async def confirm_update(message, services, telegram_id, state, value, batch):
    """Present the pending catalog batch action for confirmation."""
    data = state.payload
    entry = next(row for row in batch["entries"] if row["index"] == value["index"])
    target = await services.catalog_admin.get_entry(
        telegram_id=telegram_id,
        kind=data["kind"],
        entry_id=value["entry_id"],
    )
    preview = await services.catalog_admin.preview_entry(
        telegram_id=telegram_id,
        kind=data["kind"],
        values=entry["values"],
        entry_id=target["entry_id"],
        expected_revision=target["revision"],
    )
    specs = await services.catalog_admin.describe_fields(telegram_id=telegram_id, kind=data["kind"])
    labels = {spec["path"]: spec["label"] for spec in specs}
    reviewed = {**entry, "operation": "update", "changes": preview["changes"], "issues": preview["issues"]}
    body = copy_text(
        "form_catalog_batches.confirm_update.text_01", name=target["name"], value=target.get("usage_count", 0)
    ) + entry_body(reviewed, labels)
    values = (
        []
        if preview["issues"]
        else [
            (
                copy_text("form_catalog_batches.confirm_update.text_02"),
                {**value, "action": "batch_decide", "operation": "update", "target_revision": target["revision"]},
            )
        ]
    )
    values.append((copy_text("dossier_pages.dossier_page.text_01"), {"action": "batch_entry", "index": entry["index"]}))
    await screen(
        message,
        services,
        telegram_id,
        data,
        copy_text("form_catalog_batches.confirm_update.text_04"),
        body,
        values,
        state,
    )


async def batch_entry_card(message, services, telegram_id, state, value, batch):
    """Show the review screen for one catalog batch entry."""
    data = state.payload
    entry = next(row for row in batch["entries"] if row["index"] == value["index"])
    labels = {
        spec["path"]: spec["label"]
        for spec in await services.catalog_admin.describe_fields(telegram_id=telegram_id, kind=data["kind"])
    }
    candidates = entry.get("candidates", [])
    start = value.get("candidate_offset", 0)
    values = [
        (copy_text("form_catalog_batches.batch_entry_card.text_01"), {"action": "batch_edit", "index": entry["index"]}),
        (copy_text("form_catalog_batches.batch_entry_card.text_02"), {"action": "batch_raw", "index": entry["index"]}),
    ] + [
        (
            (
                copy_text("form_catalog_batches.batch_entry_card.text_03", value=index + 1, name=candidate["name"])
                if len(candidates) > 1
                else copy_text("form_catalog_batches.batch_entry_card.text_04", name=candidate["name"])
            )[:80],
            {"action": "batch_update_question", "index": entry["index"], "entry_id": candidate["entry_id"]},
        )
        for index, candidate in enumerate(candidates[start : start + PAGE_SIZE], start)
    ]
    if start:
        values.append(
            (
                copy_text("form_catalog_batches.batch_entry_card.text_05"),
                {"action": "batch_entry", "index": entry["index"], "candidate_offset": max(0, start - PAGE_SIZE)},
            )
        )
    if start + PAGE_SIZE < len(candidates):
        values.append(
            (
                copy_text("form_catalog_batches.batch_entry_card.text_06"),
                {"action": "batch_entry", "index": entry["index"], "candidate_offset": start + PAGE_SIZE},
            )
        )
    if isinstance(entry.get("entry_id"), int) and not isinstance(entry["entry_id"], bool) and entry["entry_id"] > 0:
        values.append(
            (
                copy_text("form_catalog_batches.batch_entry_card.text_07"),
                {"action": "batch_update_question", "index": entry["index"], "entry_id": entry["entry_id"]},
            )
        )
    values.extend(
        [
            (
                copy_text("form_catalog_batches.batch_entry_card.text_08"),
                {"action": "batch_decide", "index": entry["index"], "operation": "skip"},
            ),
            (
                copy_text("form_catalog_admin.show_card.text_02"),
                {"action": "batch_page", "offset": data.get("batch_offset", 0)},
            ),
        ]
    )
    await screen(
        message,
        services,
        telegram_id,
        data,
        copy_text("form_catalog_batches.batch_entry_card.text_10"),
        entry_body(entry, labels),
        values,
        state,
    )


async def choose_batch(message, services, telegram_id, state, value):
    # Draft decisions never write catalog rows; the final apply is its own transition.
    # pylint: disable=too-many-branches
    """Route a persisted choice to the corresponding batch review step."""
    data = deepcopy(state.payload)
    action = value["action"]
    if action == "batch_recent":
        batches = await services.catalog_admin.latest_batches(telegram_id=telegram_id, limit=5)
        values = [
            (
                f"{batch.get('source_name', 'Пакет')} · {len(batch['entries'])} записей"[:80],
                {"action": "batch_resume", "batch_id": batch["batch_id"]},
            )
            for batch in batches
        ]
        values.append((copy_text("form_catalog_admin.show_entries.text_06"), {"action": "catalogs"}))
        await screen(
            message,
            services,
            telegram_id,
            data,
            copy_text("form_catalog_batches.choose_batch.text_02"),
            copy_text("form_catalog_batches.choose_batch.text_03"),
            values,
            state,
        )
        return
    if action == "batch_resume":
        batch = await services.catalog_admin.get_batch(telegram_id=telegram_id, batch_id=value["batch_id"])
        await show_batch(message, services, telegram_id, {"kind": batch["entries"][0]["kind"]}, batch, state)
        return
    if action == "batch_source":
        await source_question(message, services, telegram_id, data, state)
        return
    batch = await services.catalog_admin.get_batch(telegram_id=telegram_id, batch_id=data["batch_id"])
    if batch["version"] != data["batch_version"]:
        raise ConflictError(copy_text("form_catalog_batches.choose_batch.text_04"))
    if action == "batch_page":
        await show_batch(message, services, telegram_id, data, batch, state, offset=value["offset"])
    elif action == "batch_download_source":
        await download_source(message, services, telegram_id, data["batch_id"])
    elif action == "batch_raw":
        entry = next(row for row in batch["entries"] if row["index"] == value["index"])
        await raw_row_prompt(message, services, telegram_id, state, entry)
    elif action == "batch_entry":
        await batch_entry_card(message, services, telegram_id, state, value, batch)
    elif action == "batch_update_question":
        await confirm_update(message, services, telegram_id, state, value, batch)
    elif action == "batch_decide":
        batch = await services.catalog_admin.choose_batch_entry(
            telegram_id=telegram_id,
            batch_id=data["batch_id"],
            index=value["index"],
            operation=value["operation"],
            entry_id=value.get("entry_id"),
            expected_version=data["batch_version"],
            expected_target_revision=value.get("target_revision"),
        )
        await show_batch(message, services, telegram_id, data, batch, state, offset=data.get("batch_offset", 0))
    elif action == "batch_preview":
        body = (
            batch_body(batch)
            + "\n\n"
            + "\n\n".join(
                entry_summary(entry) for entry in batch["entries"] if entry["operation"] not in {"skip", "unchanged"}
            )
        )
        await screen(
            message,
            services,
            telegram_id,
            data,
            copy_text("form_catalog_batches.choose_batch.text_05"),
            body,
            [
                (copy_text("form_catalog_batches.choose_batch.text_06"), {"action": "batch_apply"}),
                (
                    copy_text("form_catalog_batches.choose_batch.text_07"),
                    {"action": "batch_page", "offset": data.get("batch_offset", 0)},
                ),
            ],
            state,
        )
    elif action == "batch_apply":
        result = await services.catalog_admin.apply_batch(
            telegram_id=telegram_id,
            batch_id=data["batch_id"],
            expected_version=data["batch_version"],
        )
        body = copy_text(
            "form_catalog_batches.choose_batch.text_08",
            created=result["created"],
            updated=result["updated"],
            skipped=result["skipped"],
        )
        await screen(
            message,
            services,
            telegram_id,
            {"kind": data["kind"]},
            copy_text("form_catalog_batches.choose_batch.text_09"),
            body,
            [
                (copy_text("form_catalog_admin.show_card.text_04"), {"action": "list"}),
                (copy_text("form_catalog_batches.choose_batch.text_11"), {"action": "batch_source"}),
            ],
            state,
        )
    else:
        raise ApplicationValidationError(copy_text("form_catalog_batches.choose_batch.text_12"))


async def message_catalog_batch(message, services, telegram_id, state, text=None):
    """Process source input from the catalog batch form."""
    await require_admin(services, telegram_id)
    filename = "text"
    document = getattr(message, "document", None)
    if document is not None:
        filename = document.file_name or ""
        extension = PurePosixPath(filename.replace("\\", "/")).suffix.casefold()
        if extension not in {".json", ".csv", ".txt", ".docx", ".pdf"}:
            raise ApplicationValidationError(copy_text("form_catalog_batches.message_catalog_batch.text_01"))
        if document.file_size is not None and document.file_size > MAX_UPLOAD_BYTES:
            raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_02"))
        buffer = BoundedUploadBuffer()
        await message.bot.download(document, destination=buffer)
        content = buffer.getvalue()
        try:
            text = content.decode("utf-8-sig") if extension in {".json", ".csv"} else extract_text(content, filename)
        except (UnicodeError, DocumentExtractionError) as exc:
            raise ApplicationValidationError(str(exc)) from exc
    text = text if text is not None else message.text
    if not isinstance(text, str) or not text.strip():
        raise ApplicationValidationError(copy_text("form_catalog_batches.message_catalog_batch.text_03"))
    batch = await services.catalog_admin.preview_batch(
        telegram_id=telegram_id,
        kind=state.payload["kind"],
        source_text=text,
        source_name=filename,
    )
    await show_batch(message, services, telegram_id, state.payload, batch, state)


async def handle_catalog_admin_upload(message, services, telegram_id, state):
    """Handle a file submitted while a catalog import form is active."""
    if (
        state is None
        or state.step not in {"catalog_admin_batch_source", "catalog_admin_batch_raw"}
        or getattr(message, "document", None) is None
    ):
        return False
    if state.step == "catalog_admin_batch_raw":
        await message_catalog_batch_raw(message, services, telegram_id, state)
    else:
        await message_catalog_batch(message, services, telegram_id, state)
    return True


async def message_catalog_batch_raw(message, services, telegram_id, state, text=None):
    """Parse a replacement source row for the selected catalog batch entry."""
    await require_admin(services, telegram_id)
    source = await read_raw_row(message, text)
    batch = await services.catalog_admin.update_batch_source_row(
        telegram_id=telegram_id,
        batch_id=state.payload["batch_id"],
        index=state.payload["raw_row_index"],
        source_record=source,
        expected_version=state.payload["batch_version"],
    )
    await show_batch(
        message, services, telegram_id, state.payload, batch, state, offset=state.payload.get("batch_offset", 0)
    )
