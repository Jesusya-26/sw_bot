"""Render reference groups and matches without importing their editor routes."""

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.authors import author_name
from sw_bot.modules.catalogs.grouping import canonical_reference_metadata, group_references
from sw_bot.modules.inventory.equipment import GROUP_LABELS

from .form_common import LABELS, choose_state, describe

CATALOG_LABELS = {
    "author": copy_text("inventory_display._technique_attribution.text_02"),
    "village": copy_text("dossier_view._overview.text_02"),
    "rank": copy_text("dossier_view._overview.text_03"),
    "clan": copy_text("display_values.text_38"),
    "class": copy_text("style.text_02"),
    "element": copy_text("fields.text_03"),
    "stat": copy_text("dossier_view._stat_line.text_01"),
    "combat": copy_text("form_common.text_11"),
    "social": copy_text("form_common.text_12"),
    "item": copy_text("fields.text_07"),
}
PAGE_SIZE = 8
SECTION_LABELS = {
    **CATALOG_LABELS,
    "item": copy_text("review_catalogs.text_11"),
    "combat": copy_text("dossier_view.text_03"),
    "social": copy_text("dossier_view.text_04"),
    "author": copy_text("review_catalogs.text_14"),
    "class": copy_text("presentation._development.text_01"),
    "element": copy_text("presentation._development.text_02"),
    "stat": copy_text("presentation.text_02"),
}


def reference_identity(reference):
    """Format the canonical identity of a reference or catalog entry."""
    return reference["kind"], reference["reference"], reference.get("metadata", {})


def projectile_factor_gap(reference):
    """Recognize the preflight issue that needs an intrinsic ammunition factor."""
    return reference["kind"] == "item" and "мест в пусковом механизме" in (reference.get("issue") or "").casefold()


def _groups(rows):
    """Unite compatible technique facts while keeping real variants separate."""
    return sorted(group_references(rows), key=lambda ref: (CATALOG_LABELS[ref["kind"]], ref["reference"], ref["path"]))


def excerpt(value, limit=160):
    """Bound literal context by Telegram's UTF-16 unit count."""
    text = " ".join(str(value).split())
    encoded = text.encode("utf-16-le")
    return text if len(encoded) <= limit * 2 else encoded[: (limit - 1) * 2].decode("utf-16-le", "ignore") + "…"


def reference_locations(paths, snapshot):
    """List where matching reference occurrences appear in the dossier."""
    lines = [excerpt(_location(path, snapshot), 140) for path in paths[:3]]
    if len(paths) > 3:
        lines.append(copy_text("review_catalogs._locations.text_01", value=len(paths) - 3))
    return "\n".join(lines)


def _metadata_context(metadata):
    """Render the relevant source and candidate values for comparison."""
    lines = []
    for key, value in metadata.items():
        if value is None:
            continue
        if key == "equipment_group":
            value = GROUP_LABELS.get(value, value)
        lines.append(excerpt(describe({key: value}), 230 if key == "description" else 100))
    if metadata.get("description"):
        lines.append(copy_text("review_catalogs._metadata_context.text_01"))
    return "\n".join(lines)


def _location(path, snapshot):
    """Name a source occurrence without presenting internal array paths to moderators."""
    parts = path.split(".")
    section = parts[0]
    if section == "profile":
        return copy_text("review_checks._subject.text_01") + LABELS.get(
            parts[1], CATALOG_LABELS.get(parts[1], copy_text("review_catalogs._location.text_02"))
        )
    index = int(parts[1])
    if section == "inventory":
        item = snapshot["inventory"][index]
        title = copy_text("review_catalogs._location.text_03", value=index + 1, name=item["name"])
        if len(parts) > 3:
            title += {
                "modifications": copy_text("review_catalogs._location.text_04"),
                "sealing_profile": copy_text("review_catalogs._location.text_05"),
                "sealed_technique": copy_text("review_catalogs._location.text_06"),
            }.get(parts[2], "")
        return title
    labels = {
        "classes": copy_text("presentation._development.text_01"),
        "elements": copy_text("presentation._development.text_02"),
        "genomes": copy_text("display_values.text_19"),
        "stats": copy_text("presentation.text_02"),
        "reputations": copy_text("presentation.text_05"),
        "techniques": copy_text("presentation.text_06"),
    }
    return copy_text("review_catalogs._location.text_13", value=labels.get(section, "Досье"), value_2=index + 1)


def catalog_label(reference):
    """Distinguish a hereditary genome from an ordinary chakra element in review cards."""
    paths = reference.get("paths") or [reference["path"]]
    if reference["kind"] == "element" and all(path.startswith("genomes.") for path in paths):
        return copy_text("display_values.text_19")
    return CATALOG_LABELS[reference["kind"]]


async def references(message, services, telegram_id, request_id, page=0, *, show_all=False, previous=None, kind=None):
    """Page through unresolved names grouped by catalog and identical source facts."""
    # pylint: disable=too-many-arguments,too-many-locals
    if not isinstance(page, int) or isinstance(page, bool) or page < 0:
        raise ApplicationValidationError(copy_text("dialog.DossierEditor.extensions.text_01"))
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    refs = await services.catalogs.list_references(telegram_id=telegram_id, request_id=request_id)
    pending = [ref for ref in refs if not ref["resolved"]]
    all_groups = _groups(refs if show_all else pending)
    kinds = sorted({ref["kind"] for ref in all_groups}, key=lambda key: SECTION_LABELS[key])
    if kind is None and len(kinds) > 1:
        values = [
            (f"{SECTION_LABELS[key]} · {sum(ref['kind'] == key for ref in all_groups)}", {"kind": key}) for key in kinds
        ]
        values += [
            (
                (
                    copy_text("review_catalogs.references.text_02")
                    if show_all
                    else copy_text("review_catalogs.references.text_03")
                ),
                {"show_all": not show_all},
            )
        ]
        await choose_state(
            message,
            services,
            telegram_id,
            "reference",
            {"request_id": request_id, "version": card.version, "snapshot": card.snapshot, "show_all": show_all},
            copy_text(
                "review_catalogs.references.text_04", value=len(all_groups), value_2=len(refs if show_all else pending)
            ),
            values,
            previous,
            title=copy_text("review_catalogs.references.text_05", request_id=request_id),
        )
        return
    grouped = [ref for ref in all_groups if kind is None or ref["kind"] == kind]
    if page and page * PAGE_SIZE >= len(grouped):
        raise ApplicationValidationError(copy_text("dialog.DossierEditor.extensions.text_01"))
    start = page * PAGE_SIZE
    values = []
    for ref in grouped[start : start + PAGE_SIZE]:
        suffix = (
            copy_text("review_catalogs.references.text_07", value=len(ref["paths"])) if len(ref["paths"]) > 1 else ""
        )
        if sum(other["kind"] == ref["kind"] and other["reference"] == ref["reference"] for other in grouped) > 1:
            section, index, *_ = ref["path"].split(".")
            place = {
                "inventory": copy_text("review_catalogs.references.text_08"),
                "techniques": copy_text("review_catalogs.references.text_09"),
                "stats": copy_text("review_catalogs.references.text_10"),
                "reputations": copy_text("review_catalogs.references.text_11"),
                "classes": copy_text("review_catalogs.references.text_12"),
                "elements": copy_text("review_catalogs.references.text_13"),
            }.get(section, copy_text("review_catalogs.references.text_14"))
            suffix += (
                f" · {place} {int(index) + 1}" if index.isdigit() else copy_text("review_catalogs.references.text_15")
            )
        prefix = f"{catalog_label(ref)} · "
        values.append((f"{prefix}{ref['reference'][:75-len(prefix)-len(suffix)]}{suffix}", ref))
    if page:
        values.append((copy_text("dossier_pages.dossier_page.text_01"), {"page": page - 1}))
    if start + PAGE_SIZE < len(grouped):
        values.append((copy_text("dossier_pages.dossier_page.text_02"), {"page": page + 1}))
    values.append(
        (
            (
                copy_text("review_catalogs.references.text_02")
                if show_all
                else copy_text("review_catalogs.references.text_03")
            ),
            {"show_all": not show_all},
        )
    )
    if kind is not None:
        values.append((copy_text("review_catalogs.references.text_20"), {"sections": True}))
    values.append((copy_text("form_effects.handle_effect_callback.text_03"), {"review": True}))
    text = copy_text("review.catalog_intro", value=len(grouped))
    if not grouped:
        text += copy_text("review_catalogs.references.text_23")
    await choose_state(
        message,
        services,
        telegram_id,
        "reference",
        {
            "request_id": request_id,
            "version": card.version,
            "snapshot": card.snapshot,
            "page": page,
            "show_all": show_all,
            "kind": kind,
        },
        text,
        values,
        previous,
        title=copy_text(
            "review_catalogs.references.text_24", value=SECTION_LABELS.get(kind, "Справочники"), request_id=request_id
        ),
    )


async def reference_matches(message, services, telegram_id, payload, query="", previous=None):
    """Show the current mapping and named candidates before any draft change."""
    # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals,too-many-branches,too-many-statements
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=payload["request_id"])
    if payload.get("version", card.version) != card.version:
        raise ConflictError(copy_text("review_catalogs.reference_matches.text_01"))
    refs = await services.catalogs.list_references(telegram_id=telegram_id, request_id=payload["request_id"])
    selected = payload["reference"]
    current = next((ref for ref in refs if ref["path"] == selected["path"]), None)
    if current is None or reference_identity(current) != reference_identity(selected):
        raise ConflictError(copy_text("review_catalogs.reference_matches.text_02"))
    paths = selected.get("paths", [selected["path"]])
    selected_rows = [ref for ref in refs if ref["path"] in paths]
    if len(selected_rows) != len(paths):
        raise ConflictError(copy_text("review_catalogs.reference_matches.text_03"))
    try:
        canonical = canonical_reference_metadata(selected_rows)
    except ValueError as exc:
        raise ConflictError(copy_text("review_catalogs.reference_matches.text_04")) from exc
    ref = {**current, "paths": paths, "canonical_metadata": canonical}
    factor_gap = projectile_factor_gap(ref)
    personal_author = ref["kind"] == "author" and canonical.get("requires_self") is True
    entries = await services.catalogs.search_entries(
        telegram_id=telegram_id,
        kind=ref["kind"],
        query=query or (author_name(ref["reference"]) if ref["kind"] == "author" else ref["reference"]),
        limit=10,
    )
    values = [
        (
            f"Связать с: {entry['name']}"[:70],
            {
                "existing_id": next(entry[key] for key in entry if key.endswith("_id")),
                "name": entry["name"],
            },
        )
        for entry in entries
        if not personal_author
    ]
    if not personal_author:
        values.append((copy_text("form_catalog_admin.show_entries.text_03"), {"search": True}))
    if ref["kind"] == "author":
        values.insert(
            0,
            (
                copy_text(
                    "review_catalogs.reference_matches.text_06", value=excerpt(card.snapshot["profile"]["name"], 28)
                ),
                {"author_self": True},
            ),
        )
        if not any(canonical.get(flag) for flag in ("requires_self", "requires_character")):
            values.append((copy_text("review_catalogs.reference_matches.text_07"), {"author_unlinked": True}))
    elif not factor_gap:
        values.append(
            (
                (
                    copy_text("review_catalogs.reference_matches.text_08")
                    if ref["kind"] == "item"
                    else (
                        (
                            copy_text("technique_proposal.edit")
                            if (ref.get("resolution") or {}).get("create_new")
                            else copy_text("review_catalogs.reference_matches.text_09")
                        )
                        if ref["kind"] in {"combat", "social"}
                        else copy_text("review_catalogs.reference_matches.text_10")
                    )
                ),
                {"create_new": True},
            )
        )
    if factor_gap and (ref.get("resolution") or {}).get("create_new"):
        values.insert(0, (copy_text("review_catalogs.reference_matches.text_11"), {"projectile_factor": True}))
    values.append((copy_text("review_catalogs.reference_matches.text_12"), {"back": True}))
    resolution = ref.get("resolution")
    current_label = copy_text("review_catalogs.reference_matches.text_13")
    if resolution and resolution.get("existing_id"):
        entry = await services.catalogs.get_entry(
            telegram_id=telegram_id,
            kind=ref["kind"],
            entry_id=resolution["existing_id"],
        )
        current_label = entry["name"] + copy_text("review_catalogs.reference_matches.text_14")
    elif resolution and resolution.get("create_new"):
        current_label = (resolution.get("metadata", {}).get("name") or ref["reference"]) + copy_text(
            "review_catalogs.reference_matches.text_15"
        )
    elif resolution and resolution.get("self"):
        current_label = card.snapshot["profile"]["name"] + copy_text("review_catalogs.reference_matches.text_16")
    elif resolution and resolution.get("unlinked"):
        current_label = copy_text("review_catalogs.reference_matches.text_17")
    elif (ref["resolved"] or factor_gap) and len(ref.get("matches", [])) == 1:
        current_label = ref["matches"][0]["name"] + copy_text("review_catalogs.reference_matches.text_18")
    text = (
        _author_context(ref, card.snapshot, current_label)
        if ref["kind"] == "author"
        else (
            copy_text(
                "review_catalogs.reference_matches.text_19",
                value=catalog_label(ref),
                value_2=excerpt(ref["reference"]),
                value_3=excerpt(current_label),
                value_4=len(paths),
            )
            + reference_locations(paths, card.snapshot)
            + (
                copy_text("review_catalogs.reference_matches.text_20") + _metadata_context(canonical)
                if any(value is not None for value in canonical.values())
                else ""
            )
            + (
                copy_text("review_catalogs.reference_matches.text_21") + excerpt(_public_issue(ref["issue"]), 260)
                if ref.get("issue")
                else ""
            )
            + copy_text("review_catalogs.reference_matches.text_22")
            + ("" if factor_gap else copy_text("review_catalogs.reference_matches.text_23"))
            + copy_text("review_catalogs.reference_matches.text_24")
        )
    )
    if not entries and ref["kind"] != "author":
        text += copy_text("review_catalogs.reference_matches.text_25")
    if factor_gap and not (resolution or {}).get("create_new"):
        text += copy_text("review_catalogs.reference_matches.text_26")
    elif ref["kind"] == "item" and not factor_gap:
        text += copy_text("review_catalogs.reference_matches.text_27")
    if len(paths) > 1 and ref["kind"] != "author":
        text += copy_text("review_catalogs.reference_matches.text_28")
    await choose_state(
        message,
        services,
        telegram_id,
        "reference_match",
        {**payload, "reference": ref, "snapshot": card.snapshot, "version": card.version},
        text,
        values,
        previous,
        title=copy_text("review_catalogs.reference_matches.text_29"),
    )


def _author_context(ref, snapshot, current_label):
    """Describe the allowed attribution choices for the referenced author."""
    personal = ref.get("canonical_metadata", {}).get("requires_self")
    instruction = (
        copy_text("review_catalogs._author_context.text_01")
        if personal
        else copy_text("review_catalogs._author_context.text_02")
    )
    return (
        copy_text(
            "review_catalogs._author_context.text_03",
            value=excerpt(ref["reference"]),
            value_2=excerpt(current_label),
            value_3=len(ref["paths"]),
        )
        + instruction
        + copy_text("review_catalogs._author_context.text_04")
        + reference_locations(ref["paths"], snapshot)
    )


def _public_issue(issue):
    """Return the actionable review text without its internal field path."""
    text = issue.split(": ", 1)[-1]
    for key, title in LABELS.items():
        text = text.replace(
            copy_text("review_catalogs._public_issue.text_01", key=key),
            copy_text("review_catalogs._public_issue.text_02", title=title),
        )
    return text


async def confirm_reference(message, services, telegram_id, state, resolution):
    """Apply the displayed group in one draft write and continue with remaining names."""
    data = state.payload
    await services.catalogs.confirm_entries(
        telegram_id=telegram_id,
        request_id=data["request_id"],
        paths=data["reference"].get("paths", [data["reference"]["path"]]),
        expected_version=data["version"],
        **resolution,
    )
    await references(message, services, telegram_id, data["request_id"], previous=state, kind=data.get("kind"))
