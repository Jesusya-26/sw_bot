"""Translate edits in the bot's printable dossier while preserving its presentation-only data."""

import json
import re
from collections import defaultdict
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import zip_longest

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, _inventory, render_dossier_category
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.dossiers.target_text import (
    BATTLE_LABELS,
    HEADINGS,
    MISSION_LABELS,
    PROFILE,
    STAT_COMPONENTS,
    cell,
)
from sw_bot.modules.workflow.target_dossier import FEATURE_TYPES

_EMPTY = "Данных пока нет."
_ITEM = re.compile(r"• (.+?) ×(\d+(?:[.,]\d+)?)(.*)")
_NUMBER = r"[+−-]?\d{1,15}(?:[.,]\d{1,3})?"
_STAT = re.compile(
    rf"• (?P<name>.+): (?P<base>{_NUMBER}|не указано)" rf"(?: \((?P<modifiers>[^()]+)\))?(?: = (?P<total>{_NUMBER}))?"
)
_MODIFIER = re.compile(rf"(?:(временно|снаряжение) )?({_NUMBER})")
_RANKED_NAME = re.compile(r"(.+?)\s*(\[[EDCBASЕВСА]\])", re.I)
_OWNER_LINE = re.compile(r"Владелец техники:\s*(.{1,256}?)\s*\(\s*Нин\s*=\s*(\d{1,7}(?:[.,]\d{1,3})?)\s*\)")
_PDF_GLYPHS = str.maketrans({"📋": "\x00", "−": "\x00", "↳": "\x00", "≥": "\x00"})
_FEATURE_GROUPS = {
    copy_text("dossier_view._features.text_02") + ":": "unique_talent",
    copy_text("dossier_view._features.text_03") + ":": "injury",
    copy_text("dossier_view._features.text_04") + ":": "clan",
    copy_text("dossier_view._features.text_05") + ":": "other",
}


def _lines(text):
    """Ignore presentation whitespace where individual values occupy one line."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _unsupported(category, line):
    """Identify the printed section and line that the converter could not resolve."""
    return ApplicationValidationError(
        f"В разделе «{DOSSIER_CATEGORIES[category]}» не удалось сопоставить строку «{line[:85]}». "
        "Для этой правки используй форму или редактируемое досье."
    )


def _sections(source, headings):
    """Split at exact rendered headings while preserving section body layout."""
    result = {}
    current = None
    for line in source:
        marker = line.strip()
        if marker in headings:
            current = headings[marker]
            if current in result:
                raise ApplicationValidationError("В экспорте два одинаковых раздела.")
            result[current] = []
        elif current is not None:
            result[current].append(line)
        elif marker:
            raise ApplicationValidationError(f"Неизвестная строка перед разделами: «{line[:85]}».")
    if not result:
        raise ApplicationValidationError("В экспорте нет разделов досье.")
    return result


def _pdf_comparison_lines(rendered, extracted):
    """Restore only unambiguous original lines split or degraded in the PDF text layer."""
    originals = defaultdict(set)
    for line in _lines(rendered):
        plain = " ".join(line.split())
        originals[plain].add(line)
        originals[plain.translate(_PDF_GLYPHS)].add(line)
    first_words = defaultdict(list)
    for value in originals:
        if " " in value:
            first_words[value.partition(" ")[0]].append(value)
    pending = []
    i = 0
    while i < len(extracted):
        combined = " ".join(extracted[i].split())
        candidates = first_words[combined.partition(" ")[0]]
        best, end = None, i + 1
        for j in range(i + 1, len(extracted) + 1):
            if len(matches := originals.get(combined, ())) == 1:
                best, end = next(iter(matches)), j
            if j == len(extracted) or not any(value.startswith(combined + " ") for value in candidates):
                break
            combined += " " + " ".join(extracted[j].split())
        pending.append(extracted[i] if best is None else best)
        i = end
    return pending


def _profile_edit(previous, wanted, profile):
    """Map printed profile labels to target fields and guard partial origin lists."""
    field, separator, value = wanted.partition(":")
    if not separator or previous and not previous.startswith(field + ":"):
        raise _unsupported("overview", wanted)
    target = value.strip()
    label = {"Рост, см": "Рост", "Вес, кг": "Вес"}.get(field, field)
    if label in PROFILE.values() and target:
        if label == PROFILE["origin_post_urls"] and len(profile.get("origin_post_urls") or []) > 1:
            raise ApplicationValidationError(
                "У персонажа несколько сохранённых постов о происхождении. "
                "В печатном досье виден только первый, поэтому эту ссылку нельзя заменить здесь."
            )
        return "profile", f"{label}: {target if target == '—' else cell(target)}"
    membership = {"Класс": "Классы", "Стихии": "Стихии"}.get(field)
    if membership:
        return "profile", f"{membership}: {target}"
    raise _unsupported("overview", wanted)


def _genome_edits(previous, wanted, sections):
    """Edit stages of named entries in their printed order without replacing memberships."""
    label = "Улучшенный геном: "
    if not (previous.startswith(label) and wanted.startswith(label)):
        return None
    rows = (sections.get("development") or {}).get("genomes", [])
    edits, remaining = [], wanted.removeprefix(label)
    for index, row in enumerate(rows):
        name = normalize_name(row["name"])
        tail = r", " if index < len(rows) - 1 else r"$"
        if not (match := re.match(rf"{re.escape(name)}(?: \(([^()]+)\))?{tail}", remaining)):
            raise _unsupported("overview", wanted)
        remaining = remaining[match.end() :]
        stage = match[1]
        if stage != (row.get("stage_name") or row.get("stage_code")):
            if not stage:
                raise _unsupported("overview", wanted)
            edits.append(f"#{row['element_id']} {cell(row['name'])} | {cell(stage)}")
    if remaining:
        raise _unsupported("overview", wanted)
    return edits


def _scalar_edit(category, previous, wanted, sections):
    """Only translate editable absolute values whose displayed meaning is unambiguous."""
    if category == "overview":
        return _profile_edit(previous, wanted, sections["profile"])
    if category == "equipment":
        if wanted.startswith("Кошелёк:") and (not previous or previous.startswith("Кошелёк:")):
            match = re.fullmatch(r"Кошелёк:\s*([0-9 ]+)\s*р[ёе]", wanted)
            if match:
                return "wallet", "Баланс: " + match[1].replace(" ", "")
    elif category == "statistics":
        match = re.fullmatch(r"• (.+?): ([+−-]?\d+(?:[.,]\d+)?)", wanted)
        if match and previous.startswith("• " + match[1] + ":"):
            return "reputation", f"{match[1]}: {match[2].replace('−', '-')}"
    raise _unsupported(category, wanted or previous)


def inventory_bindings(sections):
    """Bind rows of the printed inventory to exact instances and technique owners."""
    owners, items = {}, {}
    lines = _inventory(sections.get("inventory", ()), owners, item_lines=items)
    # Position zero in the equipment section is the wallet line.
    positions = {raw: index for index, raw in enumerate((i for i, line in enumerate(lines) if line.strip()), 1)}
    return (
        {positions[i]: target for i, target in items.items()},
        {positions[i]: target for i, target in owners.items()},
    )


def _inventory_edits(original, body, sections, output):
    """Use each row's original placement instead of searching the whole dossier by its name."""
    items, owners = inventory_bindings(sections)
    records = {row["inventory_item_id"]: row for row in sections["inventory"]}
    patches = []
    if len(original) != len(body):
        raise _unsupported("equipment", "изменилась структура списка предметов")
    for index, (previous, wanted) in enumerate(zip(original, body)):
        if previous == wanted:
            continue
        if previous.startswith("Владелец техники:"):
            if index not in owners:
                raise ApplicationValidationError(
                    "Эта строка не привязана к одной технике конкретного предмета. Выбери экземпляр в форме снаряжения."
                )
            if not (match := _OWNER_LINE.fullmatch(wanted)):
                raise ApplicationValidationError("Укажи владельца в формате «Владелец техники: Имя (Нин = 4)».")
            item, modification = owners[index]
            patches.append((item, modification, match[1].strip(), match[2].replace(",", ".")))
            continue
        old_item, new_item = _ITEM.fullmatch(previous), _ITEM.fullmatch(wanted)
        if index in items and old_item and new_item and (old_item[1], old_item[3]) == (new_item[1], new_item[3]):
            if len(items[index]) != 1:
                raise ApplicationValidationError(
                    "Строка объединяет несколько записей. Измени количество в форме снаряжения."
                )
            item = records[items[index][0]]
            name = cell(item.get("custom_name") or item["name"])
            output["inventory"].append(f"#{item['inventory_item_id']} {name} ×{new_item[2]}")
            continue
        section, value = _scalar_edit("equipment", previous, wanted, sections)
        output[section].append(value)
    return patches


def _statistics_edits(previous, wanted):
    """Keep the rank and labels intact while translating the printed counters."""
    battles = copy_text("dossier_view._statistics.text_08")
    if previous.startswith(battles) and wanted.startswith(battles):
        old_fields = previous[len(battles) :].split("; ")
        new_fields = wanted[len(battles) :].split("; ")
        labels = {label.casefold(): label for label in BATTLE_LABELS.values()}
        edits = []
        for old, new in zip_longest(old_fields, new_fields, fillvalue=""):
            key, separator, value = new.partition(" — ")
            if not separator or key not in labels or not old.startswith(key + separator):
                raise _unsupported("statistics", wanted)
            if old != new:
                edits.append(f"{labels[key]}: {value}")
        return edits
    pattern = r"• ([DCBAS]): выполнено (\d+) \| провалено (\d+)"
    before, after = re.fullmatch(pattern, previous), re.fullmatch(pattern, wanted)
    if before and after and before[1] == after[1]:
        return [
            f"Миссии {after[1]} | {label}: {new}"
            for label, old, new in zip(MISSION_LABELS.values(), before.groups()[1:], after.groups()[1:])
            if old != new
        ]
    return None


def _stat_values(line):
    """Read the printed set of modifiers without treating equipment as editable."""
    match = _STAT.fullmatch(line)
    if not match:
        raise _unsupported("stats", line)
    values = {}
    modifiers = match["modifiers"].split("; ") if match["modifiers"] else ()
    for part in modifiers:
        modifier = _MODIFIER.fullmatch(part)
        if not modifier:
            raise _unsupported("stats", line)
        component = {None: "bonus", "временно": "temporary", "снаряжение": "equipment"}[modifier[1]]
        if component in values:
            raise _unsupported("stats", line)
        values[component] = modifier[2]
    values.update(base=match["base"], total=match["total"])
    return match["name"], {
        key: Decimal(value.replace("−", "-").replace(",", "."))
        for key, value in values.items()
        if value and value != "не указано"
    }


def _stats_edits(previous, wanted, sections):
    """Convert displayed components to absolute stored targets and verify any edited sum."""
    old_name, before = _stat_values(previous)
    name, after = _stat_values(wanted)
    candidates = [
        row for row in sections["stats"] if previous in _lines(render_dossier_category("stats", {"stats": [row]}))
    ]
    if name != old_name or len(candidates) != 1 or before.get("equipment") != after.get("equipment"):
        raise _unsupported("stats", wanted)
    row = candidates[0]
    stored = {key: row.get(f"{key}_value") for key in STAT_COMPONENTS}
    stored["temporary"] = row["stored_temporary_value"]
    equipment = row["equipment_temporary_value"]
    desired = dict(stored)
    for part in STAT_COMPONENTS:
        if before.get(part) == after.get(part):
            continue
        if part not in after and (part == "base" or stored[part] is None):
            raise _unsupported("stats", wanted)
        displayed = after.get(part, Decimal(0))
        desired[part] = displayed - equipment if part == "temporary" else displayed
    if before.get("total") != after.get("total"):
        if desired == stored or (
            "total" in after and (None in desired.values() or after["total"] != sum(desired.values(), equipment))
        ):
            raise _unsupported("stats", wanted)
    reference = f"#{row['stat_type_id']} {cell(row['name'])}"
    return [
        f"{reference} | {STAT_COMPONENTS[part]}: {cell(value)}"
        for part, value in desired.items()
        if value != stored[part]
    ]


def _feature_entries(body):
    """Read the printed feature cards and preserve the layout of their descriptions."""
    if _lines(body) == [_EMPTY]:
        return {}
    entries, seen = {}, set()
    group = key = None
    for line in body.splitlines():
        marker = line.strip()
        if marker in _FEATURE_GROUPS:
            group, key = _FEATURE_GROUPS[marker], None
            if group in seen:
                raise _unsupported("features", marker)
            seen.add(group)
        elif marker.startswith("• ") and group:
            key = (group, marker[2:].strip())
            if key in entries:
                raise _unsupported("features", marker)
            entries[key] = []
        elif key:
            entries[key].append(line)
        elif marker:
            raise _unsupported("features", marker)
    return {entry: "\n".join(description).strip() for entry, description in entries.items()}


def _feature_records(rows):
    """Relate each printed feature title and group to its source row."""
    records = {}
    for row in rows:
        group, title = _lines(render_dossier_category("features", {"features": [row]}))[1:3]
        key = (_FEATURE_GROUPS[group], title[2:])
        if key in records:
            raise _unsupported("features", title)
        records[key] = row
    return records


def _features_edits(previous, wanted, sections):
    """Match existing features by their printed type and label before proposing changes."""
    before, after = _feature_entries(previous), _feature_entries(wanted)
    records = _feature_records(sections["features"])
    if before.keys() != records.keys() or before.keys() - after.keys():
        raise _unsupported("features", "названия и группы существующих записей")
    known_names = {name_key(row["name"]) for row in records.values()}
    edits = []
    for key, description in after.items():
        if key in before and before[key] == description:
            continue
        kind, name = key
        if row := records.get(key):
            if not row.get("feature_id") or not row["is_active"]:
                raise _unsupported("features", name)
            reference = f"#{row['feature_id']} {cell(row['name'])}"
            kind = row["feature_type"]
        else:
            if name_key(name) in known_names:
                raise _unsupported("features", name)
            known_names.add(name_key(name))
            reference = _literal_name(name)
        if not description or kind not in FEATURE_TYPES:
            raise _unsupported("features", name)
        edits.append(f"{reference} | {FEATURE_TYPES[kind]} | {cell(description)}")
    return edits


def _literal_name(name):
    """Keep arbitrary displayed names in a target cell rather than its grammar."""
    return json.dumps(name, ensure_ascii=False).replace("|", "\\u007c")


def _techniques(category, body, sections):
    """Match complete existing rendered entries, rejecting altered private/catalog metadata."""
    if body == [_EMPTY]:
        return ["—"]
    if not body:
        raise _unsupported(category, "пустой раздел")
    records = []
    for row in sections["techniques"][category]:
        rendered = render_dossier_category(category, {"techniques": {category: [row]}})
        records.append((_lines(str(rendered))[1:], row))
    output = []
    i = 0
    while i < len(body):
        candidates = [(block, row) for block, row in records if body[i : i + len(block)] == block]
        if len(candidates) > 1:
            raise _unsupported(category, body[i])
        if candidates:
            block, row = candidates[0]
            output.append(f"#{row[category + '_technique_id']} {_literal_name(row['name'])}")
            i += len(block)
        elif body[i].startswith("• "):
            title = body[i][2:].strip()
            ranked = _RANKED_NAME.fullmatch(title) if category == "combat" else None
            name = ranked[1].strip() if ranked else title
            rank = ranked[2][1].upper().translate(str.maketrans("ЕВСА", "EBCA")) if ranked else None
            if any(
                name_key(row["name"]) == name_key(name) and (rank is None or row["rank"] == rank) for _, row in records
            ):
                raise _unsupported(category, body[i])
            escaped = _literal_name(name)
            output.append(f"{escaped} {ranked[2]}" if ranked else escaped)
            i += 1
        else:
            raise _unsupported(category, body[i])
    return output


def _changed_lines(category, original, desired):
    """Keep scalar edits paired with their source lines."""
    matcher = SequenceMatcher(a=original, b=desired, autojunk=False)
    for tag, start, end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        previous, wanted = original[start:end], desired[new_start:new_end]
        if tag == "delete" or tag == "replace" and len(previous) != len(wanted):
            raise _unsupported(category, (previous or wanted)[0])
        yield from zip_longest(previous, wanted, fillvalue="")


def _line_edits(category, original, desired, sections, output):
    """Translate scalar line changes into target section entries."""
    if category == "overview":
        labels = {*PROFILE.values(), "Рост, см", "Вес, кг"}
        seen = set()
        for line in desired:
            label, _, _ = line.partition(":")
            if label in labels and label in seen:
                raise ApplicationValidationError(f"Поле «{label}» указано несколько раз.")
            seen.add(label)
    for previous, wanted in _changed_lines(category, original, desired):
        if category == "stats":
            output[category].extend(_stats_edits(previous, wanted, sections))
        elif category == "overview" and (edits := _genome_edits(previous, wanted, sections)) is not None:
            output["genomes"].extend(edits)
        elif category == "statistics" and (edits := _statistics_edits(previous, wanted)) is not None:
            output[category].extend(edits)
        else:
            section, value = _scalar_edit(category, previous, wanted, sections)
            output[section].append(value)


def normalize_export(text, sections):
    """Compare the supplied native export against current rendered sections, then emit target text."""
    source = text.strip().splitlines()
    title = "Досье " + normalize_name(sections["profile"]["name"])
    if not source or source[0].strip() != title:
        raise ApplicationValidationError("Заголовок экспорта не совпадает с именем выбранного персонажа.")
    originals = {
        category: render_dossier_category(category, sections).partition("\n") for category in DOSSIER_CATEGORIES
    }
    headings = {heading: key for key, (heading, _, _) in originals.items()}
    pdf_headings = {heading.translate(_PDF_GLYPHS): key for heading, key in headings.items() if "📋" in heading}
    from_pdf = any(line.strip() in pdf_headings for line in source[1:])
    if from_pdf:
        headings.update(pdf_headings)
    supplied = _sections(source[1:], headings)
    output = defaultdict(list)
    owners = []
    for category, lines in supplied.items():
        rendered, supplied_text = originals[category][2], "\n".join(lines)
        original, body = _lines(rendered), _lines(supplied_text)
        if from_pdf:
            body = _pdf_comparison_lines(rendered, body)
            if original == body:
                continue
            if category == "features" or any("\x00" in line for line in body):
                raise ApplicationValidationError(
                    "Текстовый слой PDF исказил строки. Для этой правки используй TXT или DOCX."
                )
        if category == "features":
            if rendered.strip() != supplied_text.strip():
                output[category].extend(_features_edits(rendered, supplied_text, sections))
            continue
        if original == body:
            continue
        if category in {"combat", "social"}:
            output[category].extend(_techniques(category, body, sections))
            continue
        if category == "equipment":
            owners = _inventory_edits(original, body, sections, output)
        else:
            _line_edits(category, original, body, sections, output)
    return (
        "\n\n".join(
            "\n".join(
                [
                    HEADINGS[section] if section in {"inventory", "features", "genomes"} else f"[{HEADINGS[section]}]",
                    *lines,
                ]
            )
            for section, lines in output.items()
            if lines
        )
        or "[Профиль]"
    ), owners
