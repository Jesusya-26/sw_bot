"""Turn a player's desired section values into ordinary reviewable effects."""

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database.models import Character, ItemTemplate, Village
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.item_names import item_name_candidates, name_tokens, named_candidates
from sw_bot.modules.catalogs.technique_access import TECHNIQUES, character_visibility, require_access, visibility
from sw_bot.modules.characters.dossier_projection import DossierProjection
from sw_bot.modules.dossiers.target_text import PROFILE
from sw_bot.modules.economy.effect_handlers.validation import decimal_value
from sw_bot.modules.inventory.changes_state import read_state
from sw_bot.modules.inventory.modification_changes import CRAFT_TYPES, OWNER_FIELDS
from sw_bot.modules.workflow.profiles import check_player_fields, player_profile_candidate
from sw_bot.modules.workflow.proposals import project_proposal
from sw_bot.modules.workflow.section_fields import (
    MAX_COUNT,
    feature_fields,
    feature_groups,
    item_groups,
    number,
    numeric,
    stage_groups,
    statistics_groups,
    stats_groups,
    technique_groups,
)
from sw_bot.modules.workflow.storage import one
from sw_bot.modules.workflow.target_dossier import target_game_proof
from sw_bot.shared.text import uppercase_initial

SECTIONS = {
    "stats": ("Характеристики", ("stats",), None),
    "equipment": ("Снаряжение", ("wallet",), "item"),
    "combat": ("Боевые техники", ("techniques",), "combat"),
    "social": ("Социальные техники", ("techniques",), "social"),
    "genomes": ("Стадии способностей", ("development",), None),
    "features": ("Особенности", ("features",), "feature"),
    "statistics": ("Статистика", ("statistics", "reputation"), None),
}
SEALING_LOOKUPS = frozenset({"sealed-payload", "sealing-operation"})


class SectionFieldError(ApplicationValidationError):
    """One or more editable values need attention."""

    def __init__(self, fields):
        """Attach per-field validation messages for inline display in the editor."""
        super().__init__("Проверь выделенные поля.")
        self.fields = fields


@dataclass(frozen=True)
class SectionEdit:
    """A bounded patch against the values the player opened."""

    character_id: int
    section: str
    revision: str
    changes: dict
    additions: list
    reason: str
    submission_key: str


def fingerprint(value):
    """Identify equivalent section values independently of JSON object key order."""
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


async def section_snapshot(connection, actor, character, section, *, review=False):
    """Load the editable controls for a single section."""
    _, sections, kind = SECTIONS[section]
    data = await DossierProjection(connection, actor, character).build(sections)
    character_id = str(character["character_id"])
    details = {}
    if section == "equipment":
        inventory = await read_state(connection, character["character_id"])
        details["inventory_state"] = inventory["state_token"]
        groups = item_groups(inventory["items"], data["wallet"]["balance_ryo"])
    elif section == "stats":
        groups = stats_groups(data["stats"])
    elif section == "genomes":
        groups = stage_groups(data["development"])
    elif section == "features":
        details["addition_fields"] = feature_fields("", {})
        groups = feature_groups(data["features"])
    elif section == "statistics":
        groups = statistics_groups(data["statistics"], data["reputation"])
    else:
        groups = technique_groups(data["techniques"][section], section)
    return {
        "character_id": character_id,
        "section": section,
        "revision": fingerprint([character_id, section, groups, details]),
        "groups": groups,
        "add_kind": kind,
        **details,
        **(
            {"inventory_items": {row["inventory_item_id"]: row for row in inventory["items"]}}
            if review and section == "equipment"
            else {}
        ),
    }


def _item_visibility(character):
    """Expose personal records only to the current character's account."""
    return sa.or_(ItemTemplate.catalog_kind != "unique", ItemTemplate.owner_user_id == character["user_id"])


def _author_scope(actor, character):
    """Include active roster names already visible in the subject's village."""
    scope = visible_character(actor)
    if character["village_id"] is not None:
        scope = sa.or_(scope, Character.village_id == character["village_id"])
    return sa.and_(Character.status == "active", scope)


async def search_section_catalog(connection, actor, character, kind, query, *, administrative=False):
    """Return a limited list of definitions that the character can actually select."""
    wanted = name_tokens(query)
    if not wanted:
        return []
    review_access = administrative and actor.is_superadmin and kind in TECHNIQUES
    if kind == "item":
        rows = await item_name_candidates(connection, query, _item_visibility(character), limit=24)
        identifier = "item_template_id"
    elif kind == "author":
        key = Character.character_id
        identifier = key.key
        rows = await named_candidates(
            connection,
            sa.select(key, Character.name, Village.name.label("village"))
            .outerjoin(Village, Character.village_id == Village.village_id)
            .where(_author_scope(actor, character)),
            key,
            query,
            limit=24,
        )
    else:
        technique_kind = "combat" if kind in SEALING_LOOKUPS else kind
        model, key = TECHNIQUES[technique_kind]
        identifier = key.key
        scope = (
            await visibility(connection, actor, kind=technique_kind)
            if administrative and kind in SEALING_LOOKUPS
            else character_visibility(character, kind=technique_kind, include_unreviewed=review_access)
        )
        rows = await named_candidates(
            connection,
            sa.select(model).where(scope),
            key,
            query,
            limit=24,
            ranked=True,
        )
    literal = [row for row in rows if name_key(row["name"]) == name_key(query)]
    exact = literal or [row for row in rows if name_tokens(row["name"]) == wanted]
    best = exact[0][identifier] if len(exact) == 1 else None
    return [
        {
            "id": str(row[identifier]),
            "name": row["name"],
            "exact": row[identifier] == best and (not review_access or row["access_reviewed"]),
            "details": f"Ранг {row['rank']}" if row.get("rank") else row.get("village") or "",
            **({"access_pending": True} if review_access and not row["access_reviewed"] else {}),
        }
        for row in rows
    ]


def _desired(field, value):
    """Validate the desired value against the editable field's input type."""
    kind = field["type"]
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ApplicationValidationError("Выбери один из вариантов.")
        return value
    if value in ("", None) and field.get("nullable"):
        return None
    if not isinstance(value, str):
        raise ApplicationValidationError("Проверь значение поля.")
    if kind == "choice":
        if not any(option["value"] == value for option in field["options"]):
            raise ApplicationValidationError("Выбери значение из списка.")
        return value
    if kind in {"text", "textarea"}:
        value = value.strip()
        if not value and field.get("nullable"):
            return None
        if not value or len(value) > field["max_length"] or "\x00" in value:
            raise ApplicationValidationError(f"Введи текст до {field['max_length']} знаков.")
        return value
    if field["step"] == "1":
        if not re.fullmatch(r"[+-]?[0-9]+", value.strip()) or len(value) > 24:
            raise ApplicationValidationError("Введи целое число.")
        result = int(value)
    else:
        result = _decimal(value)
        if field["step"] == "0.01" and result != result.quantize(Decimal("0.01")):
            raise ApplicationValidationError("Введи не больше двух знаков после запятой.")
    if "min" in field and result < field["min"]:
        raise ApplicationValidationError(f"Значение должно быть не меньше {field['min']}.")
    if "max" in field and result > field["max"]:
        raise ApplicationValidationError(f"Значение должно быть не больше {field['max']}.")
    return result


def _decimal(value):
    """Accept exact game decimals without exponent notation."""
    value = value.strip().replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", value):
        raise ApplicationValidationError("Введи число с точностью до трёх знаков после запятой.")
    return Decimal(decimal_value(value))


def _basic_effect(key, old, desired, edit):
    """Translate a single-valued edit into its ordinary game effect."""
    if key == "wallet":
        return {"kind": "wallet", "amount_ryo": desired - old, "expected_balance_ryo": old}
    kind, identifier, *components = key.split(":")
    if kind == "element":
        if not edit.reason:
            raise ApplicationValidationError(
                "Укажи основание для смены стадии и приложи ссылки на тренировочные посты, если они нужны."
            )
        return {
            "kind": "element",
            "action": "update",
            "element_id": int(identifier),
            "expected_stage_code": old,
            "stage_code": desired,
        }
    if kind == "stat":
        effect = {"kind": kind, "stat_type_id": int(identifier), "component": components[0]}
        expected = number(old) if old is not None else None
        if old is not None and desired is not None and abs(desired - old) < 10**9:
            return {**effect, "delta": number(desired - old), "expected_value": expected}
        return {
            **effect,
            "mode": "set",
            "expected_value": expected,
            "value": number(desired) if desired is not None else None,
        }
    if kind == "reputation":
        return {
            "kind": "reputation",
            "village_id": int(identifier),
            "delta": number(desired - old),
            "expected_value": number(old),
        }
    return {
        "kind": "statistics",
        "mission_rank": identifier if kind == "mission" else None,
        "counter": components[0] if kind == "mission" else identifier,
        "expected_count": old,
        "count": desired,
    }


def _saved(field):
    """Read the comparable canonical value of an existing descriptor."""
    value = field["value"]
    if value == "":
        return None
    if field["type"] == "number":
        return int(value) if field["step"] == "1" else Decimal(value)
    return value


def _display(field, value):
    """Use a field's visible labels in the moderation diff."""
    if field["type"] == "boolean":
        return "Да" if value else "Нет"
    if field["type"] == "choice":
        return next((option["label"] for option in field["options"] if option["value"] == number(value)), None) or (
            "Стадия не указана" if field["key"].startswith("element:") else "Не указано"
        )
    if field.get("search_kind"):
        if number(value) == field["value"] and field.get("selection_label"):
            return field["selection_label"]
        return "Не указано"
    return number(value) if value is not None else "Не указано"


def _difference(field, title, old, desired):
    """Describe the precise field change using human-readable labels."""
    return {
        "label": title if field["key"].startswith("element:") else f"{title} · {field['label']}",
        "before": _display(field, old),
        "after": _display(field, desired),
    }


async def _addition(connection, character, snapshot, entry):
    """Resolve a selected definition through current catalog visibility."""
    kind = snapshot["add_kind"]
    if kind == "feature":
        wanted = {field["key"]: _desired(field, entry.get(field["key"])) for field in snapshot["addition_fields"]}
        wanted["description"] = uppercase_initial(wanted["description"])
        return (
            {"kind": "feature", "action": "add", **wanted},
            [
                {
                    "label": wanted["name"],
                    "before": "Нет в досье",
                    "after": (
                        f"{_display(snapshot['addition_fields'][0], wanted['feature_type'])} · {wanted['description']}"
                    ),
                }
            ],
        )
    identifier = int(entry["id"])
    if kind == "item":
        if entry.keys() - {"id", "quantity"}:
            raise ApplicationValidationError("Проверь данные нового предмета.")
        row = await one(
            connection,
            ItemTemplate,
            ItemTemplate.item_template_id == identifier,
            ItemTemplate.is_active.is_(True),
            _item_visibility(character),
        )
        quantity = _decimal(entry.get("quantity", "1"))
        if quantity <= 0:
            raise ApplicationValidationError("Количество нового предмета должно быть больше нуля.")
        effect = {
            "kind": "inventory",
            "action": "add",
            "item_template_id": identifier,
            "quantity": number(quantity),
            "expected_state": snapshot["inventory_state"],
        }
        after = number(quantity)
    else:
        model, key = TECHNIQUES[kind]
        row = await one(connection, model, key == identifier, character_visibility(character, kind=kind))
        status = entry.get("learning_status", "known")
        effect = {
            "kind": "technique",
            "action": "grant",
            "technique_kind": kind,
            key.key: identifier,
            "learning_status": status,
        }
        after = "Изучается" if status == "learning" else "Изучена"
        if entry.get("initial_training_posts") not in ("", None):
            if kind != "combat":
                raise ApplicationValidationError("Тренировочные посты учитываются для боевых техник.")
            field = numeric(
                "initial_training_posts", "Тренировочные посты", None, minimum=0, maximum=MAX_COUNT, step="1"
            )
            count = _desired(field, entry["initial_training_posts"])
            effect["initial_training_posts"] = count
            after = f"{after} · Тренировочные посты {count}"
    if row is None:
        raise ApplicationValidationError("Эта запись справочника больше недоступна персонажу.")
    return effect, [{"label": row["name"], "before": "Нет в досье", "after": after}]


def _record_diff(group, edited, fields):
    """Translate changed controls to field-level before and after labels."""
    return [_difference(fields[key], group["title"], _saved(fields[key]), value) for key, value in edited.items()]


async def _catalog_difference(connection, actor, character, field, title, value, *, administrative=False):
    """Describe a changed field and include the resolved catalog label where applicable."""
    change = _difference(field, title, _saved(field), value)
    kind = field.get("search_kind")
    if kind and value is not None:
        if kind in SEALING_LOOKUPS:
            model, identifier_key = TECHNIQUES["combat"]
            scope = (
                await visibility(connection, actor, kind="combat")
                if administrative
                else character_visibility(character, kind="combat")
            )
        else:
            model, identifier_key, scope = {
                "author": (Character, Character.character_id, _author_scope(actor, character)),
                "item": (ItemTemplate, ItemTemplate.item_template_id, _item_visibility(character)),
            }[kind]
        selected = await one(connection, model, identifier_key == value, scope)
        if selected is None:
            raise ApplicationValidationError("Выбранная запись больше недоступна.")
        change["after"] = selected["name"]
    return change


async def _modification_effect(connection, actor, character, group, fields, edited):
    """Group edited modification fields into inventory patches and preview differences."""
    patches, differences = {}, []
    for key in tuple(edited):
        if key.startswith("mod_"):
            _, identifier, part = key.split("_", 2)
            patches.setdefault(identifier, {})[part] = edited.pop(key)
    title = group["title"]
    changes = []
    for identifier, patch in patches.items():
        key = f"mod_{identifier}_"
        if identifier == "new":
            if not all(patch.get(field) for field in ("kind", "name", "description")):
                raise ApplicationValidationError("Для новой модификации укажи вид, название и описание.")
            if patch["kind"] in CRAFT_TYPES and any(patch.get(field) is None for field in OWNER_FIELDS):
                raise ApplicationValidationError("Укажи владельца ремесленной техники и его Ниндзюцу.")
            label = f"{title} · {patch['name']}"
            differences.append({"label": label, "before": "Нет", "after": patch["description"]})
            changed_fields = OWNER_FIELDS
        else:
            label = f"{title} · {fields[key + 'name']['value']}"
            if patch.get("remove"):
                changes.append({"id": int(identifier), "remove": True})
                differences.append({"label": label, "before": "Установлена", "after": "Снята"})
                continue
            changed_fields = tuple(patch)
            patch["id"] = int(identifier)
        for part in changed_fields:
            if part in patch:
                differences.append(
                    await _catalog_difference(connection, actor, character, fields[key + part], label, patch[part])
                )
        changes.append({part: number(value) if isinstance(value, Decimal) else value for part, value in patch.items()})
    return changes, differences


def _feature_effect(identifier, group, edited, fields):
    """Update or retire one personal feature with a checked original snapshot."""
    expected = {key: fields[key]["value"] for key in ("feature_type", "name", "description")}
    effect = {"kind": "feature", "feature_id": identifier, "expected_state": expected}
    if edited.get("remove"):
        return {**effect, "action": "remove"}, [{"label": group["title"], "before": "В досье", "after": "Снята"}]
    return {**effect, "action": "update", **edited}, _record_diff(group, edited, fields)


def _technique_effect(section, identifier, group, edited, fields):
    """Apply state and posts together to one acquired technique."""
    effect = {
        "kind": "technique",
        "technique_kind": section,
        f"{section}_technique_id": identifier,
    }
    if "status" in fields:
        effect["expected_state"] = {key: _saved(fields[key]) for key in ("status", "training_posts") if key in fields}
    if edited.get("remove"):
        return {**effect, "action": "remove"}, [{"label": group["title"], "before": "В досье", "after": "Убрана"}]
    return {**effect, "action": "update", "changes": edited}, _record_diff(group, edited, fields)


def _refresh_placement(edited, row, items):
    """Derive companion placement fields when moving an item between root and a container."""
    prior = {
        key: row.get(key)
        for key in (
            "parent_item_id",
            "location",
            "compartment_index",
            "equipment_slot",
            "is_deployed",
        )
    }
    final = {**prior, **edited}
    if "parent_item_id" in edited:
        if parent := final["parent_item_id"]:
            final["location"] = None
            final["compartment_index"] = _automatic_compartment(items[parent], items)
        elif final["location"] is None:
            final["location"] = "carried"
    elif edited.get("location") is not None:
        final["parent_item_id"] = None
    if final["parent_item_id"] is None:
        if final["location"] is None:
            raise ApplicationValidationError("Выбери контейнер или укажи место хранения.")
        final["compartment_index"] = None
    if final["location"] != "equipped":
        final["equipment_slot"] = None
    if final["location"] != "carried":
        final["is_deployed"] = False
    return {
        **{k: v for k, v in edited.items() if k not in prior},
        **{key: final[key] for key, old in prior.items() if old != final[key]},
    }


def _automatic_compartment(container, items):
    """Prefer a free compartment on legacy containers with multiple chambers."""
    profile = container.get("container_profile") or {}
    count = profile.get("compartment_count", 1)
    if count <= 1:
        return None
    parent_id = container["inventory_item_id"]
    occupants = [row.get("compartment_index") for row in container.get("contained_characters", ())]
    occupied = {
        row.get("compartment_index") or 1 for row in items.values() if row.get("parent_item_id") == parent_id
    } | {index or 1 for index in occupants}
    for candidate in range(1, count + 1):
        if candidate not in occupied:
            return candidate
    channels = (
        row
        for row in (container.get("usage") or {}).get("channels", ())
        if row["kind"] == "physical" and row.get("compartment_index") and row["unit"] == profile["capacity_unit"]
    )
    best = min(channels, key=lambda row: (not row["complete"], row["used"], row["compartment_index"]), default=None)
    return best["compartment_index"] if best else 1


async def _item_effect(connection, actor, character, identifier, group, edited, fields, snapshot):
    """Validate instance references and attach the canonical inventory revision."""
    effect = {"kind": "inventory", "inventory_item_id": identifier, "expected_state": snapshot["inventory_state"]}
    if edited.get("quantity") == 0:
        return (
            {**effect, "action": "remove", "quantity": fields["quantity"]["value"]},
            [{"label": group["title"], "before": fields["quantity"]["value"], "after": "Списан"}],
        )
    if "parent_item_id" in fields:
        items = snapshot["inventory_items"]
        edited = _refresh_placement(
            {
                key: int(value) if key == "parent_item_id" and value is not None else value
                for key, value in edited.items()
            },
            items[identifier],
            items,
        )
    modifications, modification_diff = await _modification_effect(connection, actor, character, group, fields, edited)
    administrative = snapshot["administrative"]
    if "sealing_technique_id" in edited and not administrative:
        await require_access(connection, edited["sealing_technique_id"], character["character_id"], kind="combat")
    patch = {key: number(value) if isinstance(value, Decimal) else value for key, value in edited.items()}
    for key in (
        "parent_item_id",
        "technique_id",
        "sealing_technique_id",
        "technique_owner_character_id",
        "sealed_by_character_id",
    ):
        if patch.get(key) is not None:
            patch[key] = int(patch[key])
    if modifications:
        patch["modifications"] = modifications
    if not patch:
        raise ApplicationValidationError("Значения предмета не изменились.")
    diff = []
    for key, value in edited.items():
        if key not in fields:
            continue
        diff.append(
            await _catalog_difference(
                connection, actor, character, fields[key], group["title"], value, administrative=administrative
            )
        )
    return {**effect, "action": "update", "changes": patch}, [*diff, *modification_diff]


async def _record_effect(connection, actor, character, edit, snapshot, group, fields, changed):
    """Collect all fields of a record into one reviewed update."""
    prefix, identifier, _ = next(iter(changed)).split(":")
    edited = {key.rsplit(":", 1)[1]: value for key, value in changed.items()}
    original = {key.rsplit(":", 1)[1]: field for key, field in fields.items()}
    if prefix == "feature":
        return _feature_effect(int(identifier), group, edited, original)
    if prefix == "technique":
        return _technique_effect(edit.section, int(identifier), group, edited, original)
    return await _item_effect(
        connection,
        actor,
        character,
        int(identifier),
        group,
        edited,
        original,
        snapshot,
    )


async def _section_changes(connection, actor, character, edit, snapshot):
    """Collect the proposed effects and errors associated with individual controls."""
    valid = {field["key"] for group in snapshot["groups"] for field in group["fields"]}
    if edit.changes.keys() - valid or (edit.additions and not snapshot["add_kind"]):
        raise ApplicationValidationError("В заявке есть поля, которые нельзя менять в этом разделе.")
    pairs, errors = [], {}
    for group in snapshot["groups"]:
        fields = {field["key"]: field for field in group["fields"]}
        changed = {}
        for key in fields:
            if key not in edit.changes:
                continue
            field, value = fields[key], edit.changes[key]
            if field["value"] == value:
                continue
            try:
                desired = _desired(field, value)
                if key.startswith("feature:") and key.endswith(":description"):
                    desired = uppercase_initial(desired)
                if desired != _saved(field):
                    changed[key] = desired
            except ApplicationValidationError as failure:
                errors[key] = failure.public_message
        if not changed:
            continue
        key = next(iter(changed))
        if key.startswith(("feature:", "technique:", "item:")):
            try:
                pairs.append(await _record_effect(connection, actor, character, edit, snapshot, group, fields, changed))
            except ApplicationValidationError as failure:
                errors[key] = failure.public_message
        else:
            for key, desired in changed.items():
                field, old = fields[key], _saved(fields[key])
                try:
                    effect = _basic_effect(key, old, desired, edit)
                    pairs.append((effect, [_difference(field, group["title"], old, desired)]))
                except ApplicationValidationError as failure:
                    errors[key] = failure.public_message
    for index, entry in enumerate(edit.additions):
        try:
            pairs.append(await _addition(connection, character, snapshot, entry))
        except ApplicationValidationError as failure:
            errors[f"add:{entry.get('id', index)}"] = failure.public_message
    if errors:
        raise SectionFieldError(errors)
    if not pairs:
        raise ApplicationValidationError("В заявке нет изменений.")
    return pairs


async def review_section(connection, actor, character, edit, *, lock=False, administrative=False):
    """Detect differences and validate them as one proposal without creating a request."""
    snapshot = await section_snapshot(connection, actor, character, edit.section, review=True)
    if snapshot["revision"] != edit.revision:
        raise ConflictError("Раздел досье изменился. Открой его заново и проверь правки.")
    pairs = await _section_changes(connection, actor, character, edit, {**snapshot, "administrative": administrative})
    effects = [effect for effect, _ in pairs]
    changes = [change for _, differences in pairs for change in differences]
    _, verified = await project_proposal(
        connection,
        actor,
        edit.character_id,
        [{**effect, "character_id": edit.character_id} for effect in effects],
        lock=lock,
        administrative=administrative,
    )
    proposal = [row["effect"] for row in verified]
    proof = fingerprint(
        {
            "actor": actor.user_id,
            "character": snapshot["character_id"],
            "section": edit.section,
            "revision": edit.revision,
            "effects": proposal,
            "changes": changes,
            "reason": edit.reason,
            "submission_key": edit.submission_key,
        }
    )
    return proposal, list(changes), proof


async def raw_owner_effects(connection, actor, character, owners):
    """Resolve named owners and validate the same fields as the equipment form."""
    updates = {}
    for item, modification, name, ninjutsu in owners:
        matches = await search_section_catalog(connection, actor, character, "author", name)
        exact = [entry for entry in matches if entry["exact"]]
        if len(exact) != 1:
            raise ApplicationValidationError(f"Владелец «{name}» не найден однозначно среди доступных персонажей.")
        prefix = f"item:{item}:" + (f"mod_{modification}_" if modification is not None else "")
        updates.update({prefix + OWNER_FIELDS[0]: exact[0]["id"], prefix + OWNER_FIELDS[1]: ninjutsu})
    snapshot = await section_snapshot(connection, actor, character, "equipment", review=True)
    edit = SectionEdit(character["character_id"], "equipment", snapshot["revision"], updates, [], "", "")
    try:
        pairs = await _section_changes(connection, actor, character, edit, {**snapshot, "administrative": False})
    except SectionFieldError as failure:
        raise ApplicationValidationError(next(iter(failure.fields.values()))) from None
    return [effect for effect, _ in pairs]


@dataclass(frozen=True)
class DossierEdit:
    """A player's profile and section patches for a single moderated request."""

    character_id: int
    sections: tuple[SectionEdit, ...]
    profile_version: int | None
    profile: dict
    reason: str
    submission_key: str


async def review_dossier(connection, actor, character, edit, *, lock=False):
    """Validate all patches and project gameplay effects together."""
    pairs, differences, profile, errors = [], [], {}, {}
    seen = set()
    for section in edit.sections:
        if section.character_id != edit.character_id or section.section not in SECTIONS or section.section in seen:
            raise ApplicationValidationError("Проверь, какие разделы включены в заявку.")
        seen.add(section.section)
        snapshot = await section_snapshot(connection, actor, character, section.section, review=True)
        if snapshot["revision"] != section.revision:
            raise ConflictError(f"Раздел «{SECTIONS[section.section][0]}» изменился. Обнови его и проверь правки.")
        try:
            changes = await _section_changes(
                connection, actor, character, section, {**snapshot, "administrative": False}
            )
        except SectionFieldError as failure:
            errors.update({f"{section.section}/{key}": text for key, text in failure.fields.items()})
            continue
        pairs.extend(changes)
        differences.extend({**row, "section": SECTIONS[section.section][0]} for _, rows in changes for row in rows)
    if errors:
        raise SectionFieldError(errors)
    if edit.profile:
        check_player_fields(edit.profile)
        _, changes = player_profile_candidate(character, edit.profile_version, edit.profile)
        for field, (before, after) in changes.items():
            values = {
                "before": str(before) if isinstance(before, Decimal) else before,
                "after": str(after) if isinstance(after, Decimal) else after,
            }
            profile[field] = values
            differences.append({"label": f"Профиль · {PROFILE[field]}", "section": "Профиль", **values})
    if not differences:
        raise ApplicationValidationError("В заявке нет изменений.")
    projected = []
    if pairs:
        _, projected = await project_proposal(
            connection,
            actor,
            edit.character_id,
            [{**effect, "character_id": edit.character_id} for effect, _ in pairs],
            lock=lock,
        )
    target = {"target_dossier": True, "target_game_proof": await target_game_proof(connection, projected)}
    if profile:
        target.update(target_profile=profile, expected_profile_version=edit.profile_version)
    proof = fingerprint([actor.user_id, asdict(edit), target, differences])
    return [row["effect"] for row in projected], differences, target, proof
