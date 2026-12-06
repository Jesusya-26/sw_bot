"""Compare a supplied target against the owner's current editable dossier fields."""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Callable

import sqlalchemy as sa

from sw_bot.application.errors import CharacterUnavailableError
from sw_bot.application.policies import require_owner
from sw_bot.database import models as db
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.name_search import rank_names
from sw_bot.modules.catalogs.technique_access import TECHNIQUES, character_visibility
from sw_bot.modules.characters.dossier_projection import DossierProjection
from sw_bot.modules.characters.queries import character_profile_query
from sw_bot.modules.dossiers.genomes import stage_code
from sw_bot.modules.dossiers.target_text import (
    BATTLE_LABELS,
    HEADINGS,
    LISTS,
    MISSION_LABELS,
    PROFILE,
    STAT_COMPONENTS,
    cell,
    labelled,
    profile_values,
    read_target,
    reference,
    reject,
    split_target_puppets,
    stat_values,
    uncell,
)
from sw_bot.modules.economy.effect_handlers.statistics import MAX_COUNTER, MISSION_RANKS
from sw_bot.modules.economy.effect_handlers.validation import decimal_value
from sw_bot.modules.inventory.changes_state import read_state
from sw_bot.modules.workflow.access import load_character_context
from sw_bot.modules.workflow.profiles import profile_snapshot
from sw_bot.modules.workflow.proposals import project_proposal
from sw_bot.modules.workflow.section_fields import STAT_FIELDS
from sw_bot.modules.workflow.target_puppets import resolve_target_puppets, target_puppet_preview

ID_FIELDS = {
    "stats": "stat_type_id",
    "reputation": "village_id",
    "inventory": "inventory_item_id",
    "combat": "combat_technique_id",
    "social": "social_technique_id",
    "classes": "character_class_id",
    "elements": "element_id",
    "genomes": "element_id",
    "features": "feature_id",
}
FEATURE_TYPES = {
    "unique_talent": "Талант",
    "injury": "Травма",
    "seal": "Печать",
    "curse": "Проклятие",
    "blessing": "Благословение",
    "title": "Титул",
    "other": "Другое",
}
STAT_COLUMNS = {component: column for component, _, column in STAT_FIELDS}
STATUS = {"known": "Изучена", "learning": "Изучается", "sealed": "Запечатана"}


async def owned_character(connection, actor, character_id, *, lock=False):
    """Load an active character after enforcing ownership and optionally taking a row lock."""
    row = await load_character_context(connection, actor, character_id, lock=lock)
    require_owner(actor, row["user_id"], entity="character", entity_id=character_id)
    if row["status"] != "active":
        raise CharacterUnavailableError(character_id)
    return row


def proposal_proof(changes):
    """Hash the displayed before/after values without a simulated retirement's clock time."""
    stable = []
    for change in changes:
        row = dict(change)
        effect = row["effect"]
        after = row.get("after")
        if effect["kind"] == "inventory" and effect["action"] == "remove" and isinstance(after, dict):
            if after.get("retired_at") is not None:
                row["after"] = {**after, "retired_at": True}
        stable.append(row)
    return digest(stable)


def digest(value):
    """Hash a canonical JSON representation for reproducible preview proofs."""
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


async def target_game_proof(connection, changes):
    """Bind absolute targets to their projections and to any removed element acquisition."""
    memberships = []
    for row in changes:
        effect = row["effect"]
        if effect["kind"] == "element" and effect["action"] == "remove":
            membership = (
                (
                    await connection.execute(
                        sa.select(db.CharacterElement).where(
                            db.CharacterElement.character_id == effect["character_id"],
                            db.CharacterElement.element_id == effect["element_id"],
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            memberships.append(dict(membership) if membership is not None else None)
    return digest([proposal_proof(changes), memberships])


async def target_data(connection, actor, character, wanted, *, projected=None):
    """Reuse the printed memberships when interpreting a complete exported list."""
    projection = {
        "classes": "development",
        "elements": "development",
        "genomes": "development",
        "combat": "techniques",
        "social": "techniques",
    }
    sections = tuple(dict.fromkeys(projection.get(key, key) for key in wanted))
    data = projected if projected is not None else await DossierProjection(connection, actor, character).build(sections)
    result = {**data, **data.get("development", {}), **data.get("techniques", {})}
    if "stats" in result:
        # The editable component belongs to the character. The printable one includes equipment.
        result["stats"] = [{**row, "temporary_value": row["stored_temporary_value"]} for row in result["stats"]]
    if "features" in result:
        result["features"] = [r for r in result["features"] if r.get("feature_id") and r["is_active"]]
    if "classes" in result:
        result["classes"] = [r for r in result["classes"] if r["is_active"]]
    return result


def _name(row):
    """Use an inventory row's custom display name when one is present."""
    return row.get("custom_name") or row["name"]


def _row_label(section, row):
    """Write a stable row reference with the section-specific ID and escaped display name."""
    return f"#{row[ID_FIELDS[section]]} {cell(_name(row))}"


def _render_section(section, data):
    """Render one dossier section using the text format accepted by the editor."""
    if section == "profile":
        return [f"{label}: {cell(data.get(key))}" for key, label in PROFILE.items()]
    if section == "wallet":
        return [f"Баланс: {cell(data['balance_ryo'])}"] if data["balance_ryo"] is not None else []
    if section == "statistics":
        battles = [
            f"{label}: {row[key]}"
            for row in data["battles"]
            for key, label in BATTLE_LABELS.items()
            if row[key] is not None
        ]
        missions = [
            f"Миссии {row['mission_rank']} | {label}: {row[key]}"
            for row in data["missions"]
            for key, label in MISSION_LABELS.items()
            if row[key] is not None
        ]
        return battles + missions
    lines = []
    for row in sorted(data, key=lambda r: r[ID_FIELDS[section]]):
        label = _row_label(section, row)
        if section == "stats":
            for part, column in STAT_COLUMNS.items():
                if row.get(column) is not None:
                    lines.append(f"{label} | {STAT_COMPONENTS[part]}: {cell(row[column])}")
        elif section == "reputation":
            if row["value"] is not None:
                lines.append(f"{label}: {cell(row['value'])}")
        elif section == "inventory":
            lines.append(f"{label} ×{cell(row['quantity'])}")
        elif section in TECHNIQUES:
            entry = label
            if row["status"] is not None:
                entry += f" | {STATUS[row['status']]}"
            if section == "combat" and row.get("training_posts") is not None:
                entry += f" | {row['training_posts']}"
            lines.append(entry)
        elif section == "features":
            lines.append(f"{label} | {FEATURE_TYPES[row['feature_type']]} | {cell(row['description'])}")
        elif section in {"elements", "genomes"} and row.get("stage_code"):
            lines.append(f"{label} | {cell(row.get('stage_name') or row['stage_code'])}")
        else:
            lines.append(label)
    return lines


def render_target(character, data):
    """Serialize the character's editable dossier sections into a round-trip text document."""
    blocks = [f"Досье персонажа #{character['character_id']}"]
    for section, label in HEADINGS.items():
        lines = _render_section(section, data[section])
        if lines or section in LISTS:
            blocks.append("\n".join([f"[{label}]", *(lines or ["—"])]))
    return "\n\n".join(blocks)


def _match(rows, section, ref, *, required=False):
    """Match a row by ID and name, or by a unique name when no ID is supplied."""
    ident, name = reference(ref)
    if ident:
        matches = [r for r in rows if r[ID_FIELDS[section]] == ident]
        if not matches or name_key(_name(matches[0])) != name_key(name):
            reject(f"Строка #{ident} «{name[:70]}» не совпадает с текущим досье.")
    else:
        matches = [
            r
            for r in rows
            if name_key(_name(r)) == name_key(name) or name_key(str(r.get("code", ""))) == name_key(name)
        ]
    if len(matches) > 1:
        reject(f"Название «{name[:70]}» неоднозначно. Используй строку с номером из редактируемого досье.")
    if required and not matches:
        reject(f"В досье нет записи «{name[:70]}».")
    return matches[0] if matches else None


def _numeric(value):
    """Parse a signed decimal with at most three fractional digits and bounded magnitude."""
    if not re.fullmatch(r"[+-]?\d{1,12}(?:[.,]\d{1,3})?", value):
        reject("Введи число с точностью до трёх знаков после запятой.")
    return Decimal(decimal_value(value.replace(",", ".")))


def _statistics_effects(lines, data):
    """Correct recorded counters with the same optimistic check used by the forms."""
    battles = next(iter(data["battles"]), {})
    missions = {row["mission_rank"]: row for row in data["missions"]}
    names = {name.casefold(): key for key, name in (BATTLE_LABELS | MISSION_LABELS).items()}
    effects, seen = [], set()
    for line in lines:
        label, value = labelled(line)
        prefix, separator, label = label.rpartition(" | ")
        rank = prefix.removeprefix("Миссии ") if separator else None
        counter = names.get(label.casefold())
        if rank is not None and (prefix != f"Миссии {rank}" or rank not in MISSION_RANKS):
            reject("Неизвестный ранг миссии.")
        if counter not in (BATTLE_LABELS if rank is None else MISSION_LABELS):
            reject("Неизвестный счётчик статистики.")
        if (rank, counter) in seen:
            reject(f"Счётчик «{label}» указан несколько раз.")
        seen.add((rank, counter))
        if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > MAX_COUNTER:
            reject("Счётчик должен быть неотрицательным целым числом.")
        count = int(value)
        before = (battles if rank is None else missions.get(rank, {})).get(counter)
        if before != count:
            effects.append(
                {
                    "kind": "statistics",
                    "mission_rank": rank,
                    "counter": counter,
                    "expected_count": before,
                    "count": count,
                }
            )
    return effects


def _scalars(section, lines, data):
    """Translate edited scalar lines into effects in comparison with the current values."""
    changes, seen = [], set()
    for line in lines:
        if section == "wallet":
            name, amount = labelled(line)
            if name_key(name) not in {"баланс", "кошелек"} or not re.fullmatch(r"\d{1,19}", amount):
                reject("Баланс указывается целым числом рё.")
            value = int(amount)
            if value >= 2**63:
                reject("Слишком большой баланс.")
            parts = [("wallet", value, data["balance_ryo"], {"kind": "wallet"})]
        elif section == "stats":
            name, values = stat_values(line)
            row = _match(data, section, name, required=True)
            parts = [
                (
                    (row["stat_type_id"], part),
                    _numeric(value),
                    row[STAT_COLUMNS[part]],
                    {"kind": "stat", "component": part, "stat_type_id": row["stat_type_id"]},
                )
                for part, value in values
            ]
        else:
            name, value = labelled(line)
            row = _match(data, section, name, required=True)
            parts = [
                (
                    row["village_id"],
                    _numeric(value),
                    row["value"],
                    {"kind": "reputation", "village_id": row["village_id"]},
                )
            ]
        for key, value, before, effect in parts:
            if key in seen:
                reject(f"Значение «{name[:70]}» указано несколько раз.")
            seen.add(key)
            if before is None and section == "stats":
                changes.append({**effect, "mode": "set", "expected_value": None, "value": cell(value)})
                continue
            if before is None:
                reject(f"В досье не задано исходное значение «{name[:70]}».")
            if value != before:
                effect.update(
                    {"amount_ryo": value - before} if section == "wallet" else {"delta": cell(value - before)}
                )
                changes.append(effect)
    return changes


async def _catalog(connection, character, section):
    """Load the visible catalog entries available for additions in the requested dossier section."""
    if section == "inventory":
        model = db.ItemTemplate
        filters = [
            model.is_active.is_(True),
            sa.or_(model.catalog_kind != "unique", model.owner_user_id == character["user_id"]),
        ]
    elif section in TECHNIQUES:
        model, _ = TECHNIQUES[section]
        filters = [character_visibility(character, kind=section)]
    elif section == "classes":
        model, filters = db.ShinobiClass, [db.ShinobiClass.is_active.is_(True)]
    else:
        model = db.Element
        genome = sa.or_(model.kind == "kekkei_genkai", model.is_dojutsu.is_(True))
        filters = [model.is_active.is_(True), genome if section == "genomes" else sa.not_(genome)]
    key = next(iter(model.__table__.primary_key.columns))
    columns = [key, model.name]
    if section == "combat":
        columns.append(model.rank)
    elif section in {"elements", "genomes"}:
        columns.append(model.stages)
    return (await connection.execute(sa.select(*columns).where(*filters))).mappings().all()


def _remove(section, row):
    """Build the removal effect for an existing row omitted from a complete section."""
    if section in TECHNIQUES:
        return {
            "kind": "technique",
            "action": "remove",
            "technique_kind": section,
            ID_FIELDS[section]: row[ID_FIELDS[section]],
        }
    if section == "inventory":
        return {
            "kind": "inventory",
            "action": "remove",
            "inventory_item_id": row["inventory_item_id"],
            "quantity": cell(row["quantity"]),
        }
    if section == "classes":
        return {
            "kind": "class",
            "action": "remove",
            "class_id": row["class_id"],
            "character_class_id": row["character_class_id"],
        }
    if section == "features":
        return {"kind": "feature", "action": "remove", "feature_id": row["feature_id"]}
    return {"kind": "element", "action": "remove", "element_id": row["element_id"]}


def _entry(section, line):
    """Parse a dossier list line into its stable reference and editable values."""
    parts = [part.strip() for part in line.split(" | ")]
    if not all(parts):
        reject("В записи есть пустая колонка.")
    if section == "inventory":
        match = re.fullmatch(r"(.+?)\s*[×хx]\s*(\d+(?:[.,]\d{1,3})?)", line)
        if not match:
            reject("Для предмета укажи название и количество, например «Кунай ×3».")
        if _numeric(match[2]) <= 0:
            reject("Количество предмета должно быть больше нуля. Для удаления убери его строку из полного списка.")
        return match[1].strip(), {"quantity": cell(_numeric(match[2]))}
    if section == "features":
        if len(parts) != 3:
            reject("Для особенности нужны название, тип и описание через « | ».")
        kind = {name_key(v): k for k, v in FEATURE_TYPES.items()}.get(name_key(parts[1]))
        desc = uncell(parts[2])
        if not kind or not desc:
            reject("Укажи допустимый тип и описание особенности.")
        return parts[0], {"feature_type": kind, "description": desc}
    if section in TECHNIQUES:
        rank = re.fullmatch(r"(.+?)\s*\[([EDCBASЕВСА])\]", parts[0], re.I) if section == "combat" else None
        values = {"rank": rank[2].upper().translate(str.maketrans("ЕВСА", "EBCA"))} if rank else {}
        if len(parts) > (3 if section == "combat" else 2):
            reject("В строке техники указаны лишние данные.")
        if len(parts) >= 2:
            status = {name_key(v): k for k, v in STATUS.items()}.get(name_key(parts[1]))
            if not status:
                reject("Укажи статус техники «Изучена», «Изучается» или «Запечатана».")
            values["status"] = status
        if len(parts) == 3:
            if not re.fullmatch(r"\d{1,10}", parts[2]) or int(parts[2]) >= 2**31:
                reject("Укажи целое неотрицательное число постов изучения.")
            values["posts"] = int(parts[2])
        return (rank[1].strip() if rank else parts[0]), values
    if section in {"elements", "genomes"} and len(parts) == 2:
        return parts[0], {"stage": uncell(parts[1])}
    if len(parts) != 1:
        reject(f"В разделе «{HEADINGS[section]}» строка содержит лишние данные.")
    return parts[0], {}


def _edit_list_row(section, ref, values, current, catalog):
    """Translate one list entry into an add or update effect when its values changed."""
    if section == "inventory":
        if not current:
            return {"kind": "inventory", "action": "add", "item_template_id": catalog["item_template_id"], **values}
        if current["quantity"] != Decimal(values["quantity"]):
            return {
                "kind": "inventory",
                "action": "update",
                "inventory_item_id": current["inventory_item_id"],
                "changes": values,
            }
    elif section == "features":
        if not current:
            return {"kind": "feature", "action": "add", "name": reference(ref)[1], **values}
        changed = {k: v for k, v in values.items() if v != current[k]}
        if changed:
            return {"kind": "feature", "action": "update", "feature_id": current["feature_id"], **changed}
    elif section in TECHNIQUES:
        row = current or catalog
        if values.get("rank") and values["rank"] != row["rank"]:
            reject(f"Ранг техники «{row['name']}» отличается от справочника.")
        base = {"kind": "technique", "technique_kind": section, ID_FIELDS[section]: row[ID_FIELDS[section]]}
        if not current:
            return {
                **base,
                "action": "grant",
                "learning_status": values.get("status", "known"),
                **({"initial_training_posts": values["posts"]} if "posts" in values else {}),
            }
        if "status" in values and values["status"] != row["status"]:
            reject(f"Изменение статуса уже полученной техники «{row['name']}» недоступно.")
        if "posts" in values and values["posts"] != row["training_posts"]:
            if row["training_posts"] is None or values["posts"] < row["training_posts"]:
                reject(f"Текущий прогресс техники «{row['name']}» допускает только увеличение известного числа.")
            return {**base, "action": "progress", "training_posts_delta": values["posts"] - row["training_posts"]}
    else:
        stage = None
        if section in {"elements", "genomes"} and "stage" in values:
            row = current or catalog
            try:
                stage = stage_code(row.get("stages") or [], values["stage"])
            except ValueError as exc:
                reject(f"Для «{row['name']}» выбери стадию из справочника. {exc}")
            if current and stage and stage != current.get("stage_code"):
                return {
                    "kind": "element",
                    "action": "update",
                    "element_id": current["element_id"],
                    "expected_stage_code": current.get("stage_code"),
                    "stage_code": stage,
                }
        if not current:
            if section == "classes":
                return {"kind": "class", "action": "add", "class_id": catalog["class_id"]}
            return {
                "kind": "element",
                "action": "add",
                "element_id": catalog["element_id"],
                **({"stage_code": stage} if stage else {}),
            }
    return None


async def _list_effects(connection, character, section, lines, rows, complete):
    """Compare list lines with saved rows and infer removals only for complete sections."""
    effects, seen, new_names = [], set(), set()
    catalog = None
    for line in lines:
        ref, values = _entry(section, line)
        rank = values.get("rank")
        explicit, _ = reference(ref)
        candidates = [row for row in rows if row["rank"] == rank] if rank and explicit is None else rows
        current = _match(candidates, section, ref)
        selected = None
        if current:
            key = current[ID_FIELDS[section]]
            if key in seen:
                reject(f"Строка «{ref[:70]}» указана несколько раз.")
            seen.add(key)
        else:
            _, name = reference(ref)
            key = name_key(name)
            identity = (key, rank)
            if identity in new_names:
                reject(f"Новая запись «{name[:70]}» указана несколько раз.")
            new_names.add(identity)
            if section != "features":
                if catalog is None:
                    catalog = await _catalog(connection, character, section)
                matches = [
                    r
                    for r in catalog
                    if name_key(r["name"]) == key and ("rank" not in values or values["rank"] == r["rank"])
                ]
                if len(matches) != 1:
                    message = f"Для «{name[:70]}» нет единственного точного совпадения в доступном справочнике."
                    if section in {"inventory", "combat", "social"}:
                        choices = rank_names((row for row in catalog if rank is None or row.get("rank") == rank), name)[
                            :3
                        ]
                        if choices:
                            message += " Возможные варианты: " + ", ".join(row["name"] for row in choices) + "."
                    reject(message)
                selected = matches[0]
        if effect := _edit_list_row(section, ref, values, current, selected):
            effects.append(effect)
    if complete:
        for row in sorted(rows, key=lambda r: r[ID_FIELDS[section]]):
            if row[ID_FIELDS[section]] not in seen:
                effects.append(_remove(section, row))
    return effects


@dataclass(frozen=True)
class TargetExport:
    """Adapters used to normalize exported text and resolve its owner edits."""

    normalize: Callable | None = None
    player: Callable | None = None
    resolve_owners: Callable | None = None


async def _normalize_target_source(connection, actor, character, text, export):
    """Expand a supported printable export against the current printable dossier."""
    if not isinstance(text, str) or len(text) > 250_000 or not (export.normalize or export.player):
        return text, None, [], None
    text = text.lstrip("\ufeff")
    title = text.strip().partition("\n")[0].strip()
    standard = (
        title.startswith("Досье ") and title != "Досье ниндзя" and not re.fullmatch(r"Досье персонажа #\d+", title)
    )
    if not (standard or export.player):
        return text, None, [], None
    labelled_character = (
        (
            await connection.execute(
                character_profile_query().where(db.Character.character_id == character["character_id"])
            )
        )
        .mappings()
        .one()
    )
    whole = await DossierProjection(connection, actor, labelled_character).build(None)
    if export.player:
        source, display_changes, owners = export.player(text, whole)
        return source, display_changes, owners, whole
    source, owners = export.normalize(text, whole)
    return source, None, owners, whole


def _profile_changes(character, lines):
    """Compare the supplied editable profile fields with their normalized saved values."""
    fields = profile_values(lines)
    if "origin_post_urls" in fields and fields["origin_post_urls"] == character["origin_post_urls"]:
        del fields["origin_post_urls"]
    candidate = profile_snapshot(character, fields)
    changes = []
    for field in fields:
        before, after = character[field], candidate[field]
        if field in {"height_cm", "weight_kg"}:
            after = Decimal(after) if after is not None else None
        if before != after:
            changes.append(
                {
                    "effect": {"kind": "profile", "character_id": character["character_id"], "field": field},
                    "before": before,
                    "after": after,
                }
            )
    return changes


async def _target_effects(connection, character, data, sections, complete):
    """Translate the non-profile sections into game effects in document order."""
    effects = []
    for section, lines in sections.items():
        if section in LISTS:
            effects.extend(
                await _list_effects(connection, character, section, lines, data[section], section in complete)
            )
        elif section == "statistics":
            effects.extend(_statistics_effects(lines, data[section]))
        elif section != "profile":
            effects.extend(_scalars(section, lines, data[section]))
    return effects


def _merge_owner_effects(effects, owner_effects):
    """Update an already changed inventory row or append a new effect."""
    updates = {
        effect["inventory_item_id"]: effect
        for effect in effects
        if effect["kind"] == "inventory" and effect["action"] == "update"
    }
    for owner_effect in owner_effects:
        if existing := updates.get(owner_effect["inventory_item_id"]):
            existing["changes"].update(owner_effect["changes"])
            existing["expected_state"] = owner_effect["expected_state"]
        else:
            effects.append(owner_effect)


async def _project_target(connection, actor, character_id, effects, *, lock=False, administrative=False):
    """Pin existing item changes to the current inventory state before projection."""
    if not effects:
        return []
    concrete_items = [effect for effect in effects if effect["kind"] == "inventory" and effect["action"] != "add"]
    if concrete_items:
        inventory = await read_state(connection, character_id)
        for effect in concrete_items:
            effect.setdefault("expected_state", inventory["state_token"])
    _, changes = await project_proposal(
        connection,
        actor,
        character_id,
        [{**effect, "character_id": character_id} for effect in effects],
        lock=lock,
        administrative=administrative,
    )
    return changes


async def compare_target(operation, character, text, export, *, lock=False, administrative=False):
    """Normalize edited text and bind the projected changes to saved character data."""
    connection, actor = operation.connection, operation.actor
    character_id = character["character_id"]
    source, blocks = (text, []) if export.player else split_target_puppets(text)
    source, display_changes, owners, whole = await _normalize_target_source(
        connection, actor, character, source, export
    )
    sections, complete = read_target(source, character_id, allow_empty=bool(blocks))
    data = await target_data(connection, actor, character, sections, projected=whole)
    profile = _profile_changes(character, sections["profile"]) if "profile" in sections else []
    effects = await _target_effects(connection, character, data, sections, complete)
    if owners:
        _merge_owner_effects(effects, await export.resolve_owners(connection, actor, character, owners))
    changes = await _project_target(connection, actor, character_id, effects, lock=lock, administrative=administrative)
    game_proof = await target_game_proof(connection, changes)
    puppets = await resolve_target_puppets(connection, character["user_id"], blocks)
    proof = digest(
        [
            actor.user_id,
            character_id,
            text,
            character["profile_version"] if profile else None,
            proposal_proof(profile),
            game_proof,
        ]
    )
    if puppets:
        proof = digest([proof, puppets])
    if administrative:
        proof = digest(["staff", character["user_id"], proof])
    puppet_changes = [
        {"effect": {"kind": "puppet", "character_id": character_id}, **target_puppet_preview(puppet)}
        for puppet in puppets
    ]
    return {
        "effects": [row["effect"] for row in profile + changes],
        "changes": profile + changes + puppet_changes,
        "proof": proof,
        "game_proof": game_proof,
        **({"puppets": puppets} if puppets else {}),
        **({"display_changes": display_changes} if display_changes is not None else {}),
    }
