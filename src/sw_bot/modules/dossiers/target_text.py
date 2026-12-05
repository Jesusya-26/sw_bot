"""Read editable dossier text while retaining which sections the owner actually supplied."""

import json
import re
from decimal import Decimal

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.dossiers.parser import (
    NUMBER,
    PASTED_FORMATTING,
    PUPPET_HEADING,
    parse_dossier,
    parse_inventory_item,
)

HEADINGS = {
    "profile": "Профиль",
    "stats": "Характеристики",
    "wallet": "Кошелёк",
    "reputation": "Репутация",
    "statistics": "Статистика",
    "inventory": "Снаряжение",
    "combat": "Боевые техники",
    "social": "Социальные техники",
    "classes": "Классы",
    "elements": "Стихии",
    "genomes": "Геномы",
    "features": "Особенности",
}
PROFILE = {
    "name": "Имя",
    "age": "Возраст",
    "height_cm": "Рост",
    "weight_kg": "Вес",
    "questionnaire_url": "Анкета",
    "origin_post_urls": "Пост о происхождении",
}
STAT_COMPONENTS = {"base": "База", "bonus": "Постоянный бонус", "temporary": "Временный бонус"}
BATTLE_LABELS = {"wins": "Победы", "losses": "Поражения", "draws": "Ничьи"}
MISSION_LABELS = {"success_count": "Выполнено", "failure_count": "Провалено"}
LISTS = {"classes", "elements", "genomes", "combat", "social", "inventory", "features"}
EMPTY = {"—", "нет", "отсутствует"}

_ALIAS = {name_key(label): key for key, label in HEADINGS.items()}
_ALIAS.update(
    {
        "досье ниндзя": "profile",
        "обзор": "profile",
        "таланты": "stats",
        "навыки": "stats",
        "контроль чакры": "stats",
        "инвентарь": "inventory",
        "кошелек и снаряжение": "inventory",
        "способности и класс": "profile",
    }
)


def cell(value):
    """Serialize free text with literal separators or line breaks on one physical line."""
    if value is None or value == []:
        return "—"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value else "0"
    if isinstance(value, list):
        return " ".join(value)
    text = str(value)
    if any(mark in text for mark in ("\n", "\r", "|", '"')) or text.strip() != text or text in EMPTY:
        return json.dumps(text, ensure_ascii=False).replace("|", "\\u007c")
    return text


def uncell(text):
    """Read a plain or JSON-quoted cell while preserving escaped delimiters in quoted text."""
    text = text.strip()
    if text.startswith('"'):
        try:
            return json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ApplicationValidationError("Не удалось прочитать строку в кавычках.") from exc
    return None if text == "—" else text


def reject(text):
    """Raise a validation error with a message suitable for the dossier editor."""
    raise ApplicationValidationError(text)


def labelled(line):
    """Split a required label and value at the first colon."""
    key, separator, value = line.partition(":")
    if not separator or not key.strip() or not value.strip():
        reject(f"Ожидалась строка «Название: значение». Получено «{line[:100]}».")
    return key.strip(), value.strip()


def _profile_value(label, value):
    """Resolve a display label or accepted alias and parse the corresponding profile value."""
    field = {name_key(v): k for k, v in PROFILE.items()}.get(name_key(label))
    field = field or {
        "фио": "name",
        "имя персонажа": "name",
        "ссылка на анкету": "questionnaire_url",
        "пост о происхождении": "origin_post_urls",
        "посты о происхождении": "origin_post_urls",
    }.get(name_key(label))
    if not field:
        reject(f"Поле «{label}» нельзя изменить этим форматом.")
    value = uncell(value)
    if field in {"age", "height_cm", "weight_kg"} and value is not None:
        suffix = {"age": r"(?:год|года|лет)?", "height_cm": "см?", "weight_kg": "кг?"}[field]
        number = r"[0-9]{1,10}" if field == "age" else r"[0-9]{1,8}(?:[.,][0-9]{1,3})?"
        match = re.fullmatch(rf"({number})(?:\s*{suffix})?", value, re.I)
        if not match:
            reject(f"Проверь значение поля «{label}».")
        # Use the import parser's conversion of Russian decimal separators and age.
        value = parse_dossier(f"{label}: {match[1]}").candidates[0].profile[field]
    if field == "origin_post_urls":
        value = value.split() if value else []
    return field, value


def split_target_puppets(text):
    """Extract additive puppet blocks before normalizing the other target sections."""
    if not isinstance(text, str) or not text.strip() or len(text) > 250_000:
        reject("Пришли непустое досье до 250 000 знаков.")
    ordinary, puppets = [], []
    current = None
    inventory_header = None
    inventory_with_puppets = set()
    for source in text.splitlines():
        line = source.translate(PASTED_FORMATTING).replace("\xa0", " ").strip()
        separator = not line or re.fullmatch(r"[─━═_]+", line)
        if heading := PUPPET_HEADING.fullmatch(line):
            name = (heading[1] or heading[2]).strip()
            if not name or len(name) > 256:
                reject("Укажи название марионетки длиной до 256 знаков.")
            current = {"name": name, "modules": []}
            puppets.append(current)
            if inventory_header is not None:
                inventory_with_puppets.add(inventory_header)
            continue
        bracket = line.startswith("[") and line.endswith("]")
        section = _ALIAS.get(name_key(line[1:-1] if bracket else line.rstrip(":")))
        if bracket or section or re.fullmatch(r"Досье персонажа #\d+", line, re.I) or line.startswith("📋"):
            current = None
            inventory_header = len(ordinary) if section == "inventory" else None
        elif current is None and not separator:
            inventory_with_puppets.discard(inventory_header)
            inventory_header = None
        if current is None or separator:
            ordinary.append(source)
        else:
            entry = re.sub(r"^(?:•\s*|[-*]\s+)", "", line)
            item = parse_inventory_item(entry, len(current["modules"]), "carried", None)
            if not item["name"] or item["modifications"] or item["location"] != "carried":
                reject(f"Укажи название и количество модуля марионетки «{current['name']}».")
            current["modules"].append({"name": item["name"], "quantity": item["quantity"] or "1"})
    if not puppets:
        return text, []
    return "\n".join(line for i, line in enumerate(ordinary) if i not in inventory_with_puppets), puppets


def read_target(text, character_id, *, allow_empty=False):
    """Keep canonical lists authoritative and legacy excerpts additive unless explicitly empty."""
    if not isinstance(text, str) or (not text.strip() and not allow_empty) or len(text) > 250_000:
        reject("Пришли непустое досье до 250 000 знаков.")
    sections, complete, seen_headers = {}, set(), set()
    state = "profile"
    header_started = False
    for source in text.translate(PASTED_FORMATTING).replace("\xa0", " ").splitlines():
        line = source.strip()
        if not line or re.fullmatch(r"[─━═_]+", line):
            continue
        marker = re.fullmatch(r"Досье персонажа #(\d+)", line, re.I)
        if marker:
            if header_started or sections or int(marker[1]) != character_id:
                reject("Файл относится к другому персонажу или содержит несколько досье.")
            header_started = True
            continue
        bracket = line.startswith("[") and line.endswith("]")
        title = name_key(line[1:-1] if bracket else line.rstrip(":"))
        if bracket or title in _ALIAS:
            if title not in _ALIAS:
                reject(f"Неизвестный раздел «{title[:80]}».")
            state = _ALIAS[title]
            if title in seen_headers or bracket and state in sections:
                reject(f"Раздел «{HEADINGS[state]}» указан несколько раз.")
            seen_headers.add(title)
            sections.setdefault(state, [])
            if bracket and state in LISTS:
                complete.add(state)
            continue
        line = re.sub(r"^(?:•|\*|-)\s+", "", line)
        if state == "profile" and ":" in line:
            label, value = labelled(line)
            field = name_key(label)
            if field in {"кошелек", "баланс"}:
                value = re.sub(r"\s*р[ёе]$", "", value, flags=re.I)
                sections.setdefault("wallet", []).append("Баланс: " + value)
                continue
            inline = {
                "классы": "classes",
                "класс": "classes",
                "стихии": "elements",
                "стихия": "elements",
                "улучшенные геномы": "genomes",
                "геномы": "genomes",
            }.get(field)
            if inline:
                if inline in sections:
                    reject(f"Раздел «{HEADINGS[inline]}» указан несколько раз.")
                sections[inline] = [entry.strip() for entry in re.split(r"[,;]", value)]
                complete.add(inline)
                continue
        sections.setdefault(state, []).append(line)
    if not sections and not allow_empty:
        reject("В тексте нет разделов досье.")
    for key, lines in sections.items():
        if key in LISTS and not lines:
            reject(f"Пустой раздел «{HEADINGS[key]}». Чтобы очистить его, явно укажи «—».")
        if key in LISTS and any(name_key(line) in EMPTY for line in lines):
            if len(lines) != 1:
                reject(f"В разделе «{HEADINGS[key]}» пустой список указан вместе с записями.")
            sections[key] = []
            complete.add(key)
    return sections, complete


def profile_values(lines):
    """Read profile fields from labelled lines and reject duplicate fields."""
    values = {}
    for line in lines:
        field, value = _profile_value(*labelled(line))
        if field in values:
            reject(f"Поле «{PROFILE[field]}» указано несколько раз.")
        values[field] = value
    return values


def stat_values(line):
    """Consume complete source lines, including the optional original import modifiers."""
    label, value = labelled(line)
    match = re.fullmatch(rf"({NUMBER})(?:\s*\(\s*({NUMBER})\s*\))?(?:\s+временно:\s*({NUMBER}))?", value, re.I)
    if match and " | " not in label:
        return label, [(component, amount) for component, amount in zip(STAT_COMPONENTS, match.groups()) if amount]
    name, _, component = label.rpartition(" | ")
    part = {name_key(v): k for k, v in STAT_COMPONENTS.items()}.get(name_key(component))
    if not part or not re.fullmatch(NUMBER, value):
        reject(f"Не удалось прочитать характеристику «{line[:100]}».")
    return name, [(part, value)]


def reference(value):
    """Read an optional numeric row ID and a required display name from a list reference."""
    marker = re.fullmatch(r"#([1-9][0-9]{0,18})\s+(.+)", value)
    if value.startswith("#") and not marker:
        reject("Некорректный идентификатор строки досье.")
    name = uncell(marker[2] if marker else value)
    if not name:
        reject("Укажи название записи.")
    return (int(marker[1]) if marker else None), name
