"""Read-only section navigation for submitted dossiers and authorized review snapshots."""

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.dossier_pages import category_navigation, dossier_page
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.presentation import presentation_for_current
from sw_bot.modules.dossiers.contracts import DossierSnapshot

from .navigation import DOSSIER_SECTION_SELECTION, character_card
from .shinobipass_common import dossier_appearance

_ACTIONS = {"dview", "dsec", "rvview", "rvsec", "draftview", "draftsec"}
_OTHER_SECTION = "unrecognized"
_LEGACY_SECTIONS = {
    "profile": "overview",
    "development": "overview",
    "inventory": "equipment",
    "wallet": "equipment",
    "techniques": "combat",
    "reputation": "statistics",
}
_EDIT_ACTIONS = {
    "overview": (
        ("profile", copy_text("changes.section.profile")),
        ("class", copy_text("changes.section.class")),
        ("element", copy_text("changes.section.element")),
    ),
    "equipment": (
        ("inventory", copy_text("changes.section.inventory")),
        ("wallet", copy_text("changes.section.wallet")),
    ),
    "combat": (("combat", copy_text("changes.section.technique")),),
    "social": (("social", copy_text("changes.section.technique")),),
    "stats": (("stat", copy_text("changes.section.stat")),),
    "statistics": (("reputation", copy_text("changes.section.reputation")),),
    "features": (("feature", copy_text("changes.section.feature")),),
}


def dossier_edit_actions(character_id, category, *, can_manage=False):
    """Add section-specific editors after the private dossier has been authorized."""
    entries = _EDIT_ACTIONS[category]
    if category == "overview" and can_manage:
        entries += (("status", copy_text("changes.section.status")),)
    buttons = [(label, f"sw:chgedit:{character_id}:{kind}:{category}") for kind, label in entries]
    return [buttons[index : index + 2] for index in range(0, len(buttons), 2)]


def _category(section):
    """Keep old dossier buttons usable after regrouping the visible categories."""
    section = _LEGACY_SECTIONS.get(section, section)
    if section not in DOSSIER_CATEGORIES and section != _OTHER_SECTION:
        raise ValueError("invalid dossier category")
    return section


def _import_snapshot(request, payload):
    """Require the canonical import contract instead of accepting profile-change payloads."""
    if (
        request.request_type != "character_profile"
        or not isinstance(request.payload, dict)
        or "schema_version" not in request.payload
    ):
        raise ApplicationValidationError(copy_text("request_dossier._import_snapshot.text_01"))
    return DossierSnapshot.from_dict(payload)


async def _load_dossier(services, telegram_id, request_id, reviewing):
    """Recheck current scope before choosing submitted, draft, or finalized material."""
    if not reviewing:
        request = await services.requests.get_request(telegram_id=telegram_id, request_id=request_id)
        return _import_snapshot(request, request.payload), copy_text("request_dossier._load_dossier.text_01"), ""
    preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    request = preview.request
    if request.status == "pending":
        return _import_snapshot(request, preview.snapshot), copy_text("application.show_start.text_06"), ""
    status = copy_text("request_dossier._load_dossier.text_03", value=VALUE_LABELS.get(request.status, request.status))
    if request.reviewed_payload is not None:
        return (
            _import_snapshot(request, request.reviewed_payload),
            copy_text("request_dossier._load_dossier.text_04"),
            status,
        )
    return (
        _import_snapshot(request, request.payload),
        copy_text("request_dossier._load_dossier.text_01"),
        status + copy_text("request_dossier._load_dossier.text_06"),
    )


def _inventory(snapshot):
    """Resolve local feature keys to names without changing the stored snapshot."""
    names = {feature.get("key"): feature.get("name") for feature in snapshot.features if feature.get("key")}
    items = []
    for item in snapshot.inventory:
        item = dict(item)
        if item.get("sealing_profile"):
            profile = dict(item["sealing_profile"])
            name = names.get(profile.get("source_feature_key"))
            if name:
                profile["source_feature_name"] = name
            item["sealing_profile"] = profile
        items.append(item)
    return items


def _section_text(snapshot, section):
    """Project the transport-independent snapshot into existing readable section shapes."""
    if section == _OTHER_SECTION:
        return card(
            copy_text("request_dossier._section_text.text_01"),
            "\n\n".join(snapshot.unrecognized_blocks) or copy_text("request_dossier._section_text.text_02"),
        )
    return render_dossier_category(_category(section), _snapshot_sections(snapshot))


def _snapshot_sections(snapshot):
    """Project saved data without putting display-only catalog metadata in its contract."""
    return {
        "profile": snapshot.profile,
        "stats": snapshot.stats,
        "development": {"classes": snapshot.classes, "elements": snapshot.elements, "genomes": snapshot.genomes},
        "features": snapshot.features,
        "reputation": snapshot.reputations,
        "techniques": snapshot.techniques,
        "inventory": _inventory(snapshot),
        "wallet": {"wallet_ryo": snapshot.wallet_ryo},
        "statistics": {
            "battle_statistics": snapshot.battle_statistics,
            "mission_statistics": snapshot.mission_statistics,
        },
    }


async def handle_request_dossier_callback(message, services, telegram_id, action, parts) -> bool:
    """Render saved data only after validating the callback and authorizing its request."""
    # Callback context and view navigation stay local to this read-only dispatcher.
    # pylint: disable=too-many-locals
    if action not in _ACTIONS:
        return False
    section_action = action in {"dsec", "rvsec", "draftsec"}
    if len(parts) not in ((2, 3) if section_action else (1,)):
        raise ValueError("invalid dossier callback")
    request_id = number(parts[0])
    section = parts[1] if section_action else None
    page = version_number(parts[2]) if section_action and len(parts) == 3 else 0
    if section is not None:
        _category(section)
    reviewing = action.startswith("rv")
    if action.startswith("draft"):
        draft = await services.dossiers.get_draft(telegram_id=telegram_id, draft_id=request_id)
        if draft is None or draft.payload.get("snapshot") is None:
            raise ApplicationValidationError(copy_text("request_dossier.handle_request_dossier_callback.text_01"))
        snapshot = DossierSnapshot.from_dict(draft.payload["snapshot"])
        title, notice, prefix = copy_text("request_dossier.handle_request_dossier_callback.text_02"), "", "draft"
        back = (copy_text("dialog.DossierEditor.extensions.text_04"), f"sw:iview:{request_id}")
    else:
        snapshot, title, notice = await _load_dossier(services, telegram_id, request_id, reviewing)
        title = copy_text("request_dossier.handle_request_dossier_callback.text_04", title=title, request_id=request_id)
        prefix = "rv" if reviewing else "d"
        back = (
            (copy_text("form_effects.handle_effect_callback.text_03"), f"sw:review:{request_id}")
            if reviewing
            else (copy_text("application._route_callback.text_04"), f"sw:req:{request_id}")
        )
    if section is not None:
        if _category(section) in {"combat", "social"}:
            sections = _snapshot_sections(snapshot)
            sections["techniques"] = await services.catalogs.resolve_technique_views(
                telegram_id=telegram_id, techniques=list(snapshot.techniques)
            )
            rendered = render_dossier_category(_category(section), sections)
        else:
            rendered = _section_text(snapshot, section)
        text, rows = dossier_page(
            rendered,
            context=title + (f"\n{notice}" if notice else ""),
            page=page,
            callback=f"sw:{prefix}sec:{request_id}:{section}",
        )
        rows.extend(category_navigation(_category(section), f"sw:{prefix}sec:{request_id}"))
        rows.append([(copy_text("form_review._review_controls.text_04"), f"sw:{prefix}view:{request_id}"), back])
    else:
        entries = [(label, f"sw:{prefix}sec:{request_id}:{key}") for key, label in DOSSIER_CATEGORIES.items()]
        if snapshot.unrecognized_blocks:
            entries.append(
                (copy_text("request_dossier._section_text.text_01"), f"sw:{prefix}sec:{request_id}:{_OTHER_SECTION}")
            )
        rows = [entries[index : index + 2] for index in range(0, len(entries), 2)]
        rows.append([back])
        body = (f"{notice}\n\n" if notice else "") + copy_text(
            "request_dossier.handle_request_dossier_callback.text_09"
        )
        text = card(title, body, icon=copy_text("icons.techniques"))
    await send(message, text, rows)
    return True


async def handle_character_dossier_callback(message, services, telegram_id, action, parts):
    """Read all data for a combined category under the character's current access scope."""
    if action == "cphoto":
        if len(parts) != 3:
            raise ValueError("invalid character photo page")
        await character_card(
            message,
            services,
            telegram_id,
            number(parts[0]),
            expected_attachment_id=number(parts[1]),
            page=version_number(parts[2]),
        )
        return True
    if action != "sec":
        return False
    if len(parts) not in (2, 3):
        raise ValueError("invalid character category")
    character_id = number(parts[0])
    category = _category(parts[1])
    if category == _OTHER_SECTION:
        raise ValueError("invalid character category")
    if category == "overview" and len(parts) == 2:
        await character_card(message, services, telegram_id, character_id)
        return True
    page = version_number(parts[2]) if len(parts) == 3 else 0
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=DOSSIER_SECTION_SELECTION[category]
    )
    presenting = not in_workspace() and await presentation_for_current(services, telegram_id, character_id)
    text, rows = dossier_page(
        render_dossier_category(
            category, dossier.sections, appearance=await dossier_appearance(services, telegram_id, character_id)
        ),
        context=normalize_name(dossier.name),
        page=page,
        callback=f"sw:sec:{character_id}:{category}",
        spoiler=presenting,
    )
    rows.extend(dossier_edit_actions(character_id, category))
    if category == "equipment":
        rows.append([(copy_text("application._route_callback.text_09"), f"sw:ledger:{character_id}:1")])
    rows.extend(category_navigation(category, f"sw:sec:{character_id}"))
    rows.append([(copy_text("application._route_callback.text_08"), f"sw:char:{character_id}")])
    from .card_media import entity_card  # pylint: disable=import-outside-toplevel

    async with entity_card(
        services, telegram_id, "character", character_id, view_callback=f"sw:sec:{character_id}:{category}:{page}"
    ):
        await send(message, text, rows)
    return True
