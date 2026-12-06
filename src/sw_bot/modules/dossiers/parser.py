"""Deterministic parser for labelled Russian dossiers; unknown text stays visible."""

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_controls import control_reference_name
from sw_bot.modules.catalogs.technique_rules import explicit_attack_speed
from sw_bot.modules.catalogs.technique_taxonomy import normalize_subtype, normalize_type
from sw_bot.modules.inventory.rules import modification_properties

from .contracts import DossierSnapshot, ImportIssue, validate_snapshot

NUMBER = r"[+-]?\d+(?:[.,]\d+)?"
PUPPET_HEADING = re.compile(r'марионет(?:ка|ся)\s+(?:«([^»]+)»|"([^"]+)")\s*:', re.I)
ITEM_LENGTH_NOTE = rf"(?:\s*\({NUMBER}\s+(?i:метр(?:а|ов)?)\))?"
RANK_TRANSLATION = str.maketrans("ЕВСА", "EBCA")
PASTED_FORMATTING = str.maketrans("", "", "\ufeff\u200e\u200f")
TELEGRAM_PREFIX = re.compile(r"(?m)^\[\d{1,2}\.\d{1,2}\.\d{2,4}\s+\d{1,2}:\d{2}(?::\d{2})?\][ \t]+[^:\n]{1,120}:[ \t]*")
TECHNIQUE_RANK = re.compile(r"\[([EDCBASЕВСА](?:\s*[-–—/]\s*[EDCBASЕВСА])?)\]", re.I)
VILLAGES = {
    "коноха": "konoha",
    "конохагакуре": "konoha",
    "суна": "suna",
    "сунагакуре": "suna",
    "кири": "kiri",
    "киригакуре": "kiri",
    "ива": "iwa",
    "ивагакуре": "iwa",
    "шига": "shiga",
    "шигакуре": "shiga",
    "кумо": "kumo",
    "кумогакуре": "kumo",
    "нет": "none",
    "—": "none",
    "отсутствует": "none",
}
RANKS = {
    "ученик академии": "academy_student",
    "генин": "genin",
    "чунин": "chunin",
    "джонин": "jonin",
    "каге": "kage",
}
STAT_CODES = {
    "чакра": "chakra",
    "простая чакра": "simple_chakra_control",
    "харизма": "charisma",
    "ловкость": "agility",
    "восприятие": "perception",
    "интеллект": "intelligence",
    "ниндзюцу": "ninjutsu",
    "тайдзюцу": "taijutsu",
    "гендзюцу": "genjutsu",
    "кендзюцу": "kenjutsu",
    "стойкость": "endurance",
    "инь": "yin_control",
    "ин": "yin_control",
    "ян": "yang_control",
    "футон": "wind_control",
    "райтон": "lightning_control",
    "дотон": "earth_control",
    "катон": "fire_control",
    "суйтон": "water_control",
}
HEADINGS = {
    "досье ниндзя": "profile",
    "профиль": "profile",
    "кошелёк и снаряжение": "inventory",
    "кошелек и снаряжение": "inventory",
    "инвентарь": "inventory",
    "снаряжение": "inventory",
    "способности и класс": "abilities",
    "таланты": "stats",
    "навыки": "stats",
    "контроль чакры": "stats",
    "репутация и статистика": "statistics",
    "статистика миссий": "statistics",
    "уникальные таланты и травмы": "features",
    "особенности": "features",
    "травмы": "injuries",
    "боевые техники": "combat",
    "социальные техники": "social",
    "изучаемые боевые техники": "learning_combat",
    "изучаемые социальные техники": "learning_social",
    "изучаемые техники": "learning_combat",
    "биография": "biography",
    "анкета": "questionnaire_url",
    "ссылка на анкету": "questionnaire_url",
    "пост о происхождении": "origin_post_urls",
    "посты о происхождении": "origin_post_urls",
    "заметки": "notes",
}


@dataclass(frozen=True)
class ParseResult:
    """Parsed character candidates and all path-specific findings in source order."""

    candidates: tuple[DossierSnapshot, ...]
    issues: tuple[ImportIssue, ...]


def _number(value: str) -> str:
    """Normalize an extracted decimal while preserving its numeric value."""
    return format(Decimal(value.replace(",", ".")), "f")


def _clean(value: str) -> str:
    """Remove decorative bullets and surrounding whitespace from an extracted line."""
    return value.strip().strip("•*- \t").strip()


def _normalized(value: str) -> str:
    """Normalize Russian text for exact heading and field comparisons."""
    return value.casefold().replace("ё", "е").strip()


def _name_tokens(value: str) -> set[str]:
    """Extract short stems from the carrier name for matching container headings."""
    value = re.split(r"\s+(?:с|со|из)\s+", _normalized(value), maxsplit=1)[0]
    words = re.findall(r"[а-яa-z]+", value)
    return {word[:4] for word in words if len(word) > 2 and word not in ("техника", "техникой")}


def _has_equipment_seal(item: dict) -> bool:
    """Recognize the operation used to seal equipment, distinct from a technique payload."""
    return any(
        modification["modification_type"] == "seal"
        and re.fullmatch(r"запечатывание\s+снаряжения\s*\[[EDCBASЕВСА]\]", modification["name"], re.I)
        for modification in item["modifications"]
    )


def parse_dossier(text: str) -> ParseResult:
    """Split source text by character, then parse each candidate and report unrecognized fragments."""
    if not isinstance(text, str) or len(text) > 2_000_000 or not text.strip():
        raise ValueError(copy_text("dossiers.parser.parse_dossier.text_01"))
    text = text.translate(PASTED_FORMATTING).replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    text = TELEGRAM_PREFIX.sub("", text)
    # Bullet and decorative headings often share a line after PDF extraction.
    text = re.sub(r"(?<!\n)(?=•)", "\n", text)
    starts = list(re.finditer(r"(?im)^\s*(?:имя|фио|имя персонажа)\s*:", text))
    parts = []
    if len(starts) > 1:
        prefix = text[: starts[0].start()]
        for index, start in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
            parts.append((prefix if index == 0 else "") + text[start.start() : end])
    else:
        parts.append(text)
    parsed = tuple(_parse_candidate(part, index) for index, part in enumerate(parts))
    issues = tuple(issue for _, candidate_issues in parsed for issue in candidate_issues)
    return ParseResult(tuple(candidate for candidate, _ in parsed), issues)


def _parse_candidate(text: str, candidate_index: int) -> tuple[DossierSnapshot, tuple[ImportIssue, ...]]:
    # A single pass retains document order and associates continuation lines with their source entry.
    # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """Associate source lines with sections, inventory parents and their preceding entries."""
    payload: dict[str, Any] = {
        "profile": {},
        "stats": [],
        "classes": [],
        "elements": [],
        "genomes": [],
        "features": [],
        "reputations": [],
        "techniques": [],
        "inventory": [],
        "mission_statistics": [],
        "unrecognized_blocks": [],
    }
    issues = []
    state = "profile"
    previous = None
    location = None
    parent_key = None
    puppet = None

    def issue(code: str, path: str, message: str, blocking: bool = False) -> None:
        """Attach one parser finding to the current character candidate."""
        issues.append(ImportIssue(code, f"candidates.{candidate_index}.{path}", message, blocking))

    def unknown(line: str) -> None:
        """Retain a source line that could not be assigned to a dossier field."""
        payload["unrecognized_blocks"].append(line)

    for original_line in text.splitlines():
        line = original_line.strip()
        cleaned = _clean(line)
        if not cleaned or re.fullmatch(r"[─━═_\-\s]+", line):
            continue
        puppet_heading = PUPPET_HEADING.fullmatch(cleaned)
        if puppet_heading and not line.startswith(("•", "- ", "* ")):
            name = (puppet_heading[1] or puppet_heading[2]).strip()
            state, previous, parent_key, puppet = "inventory", None, None, None
            if not name or len(name) > 256 or "\x00" in name:
                unknown(line)
                issue("invalid_puppet_name", "puppets", "Укажите название марионетки длиной до 256 знаков.", True)
                continue
            puppet = {"name": name, "module_keys": []}
            payload.setdefault("puppets", []).append(puppet)
            continue
        normalized = re.sub(r"^#{1,6}\s+", "", _normalized(cleaned)).strip("*_: ")
        stats_heading = re.fullmatch(r"(таланты|навыки|контроль чакры)\s*\(.+\)", normalized)
        if stats_heading:
            normalized = stats_heading[1]
        heading = HEADINGS.get(normalized)
        if heading:
            state, previous = heading, None
            puppet = None
            continue
        if _profile_line(cleaned, payload):
            if re.match(r"^(?:пост|посты) о происхождении\s*:", cleaned, re.I):
                state = "origin_post_urls"
            elif state in {"questionnaire_url", "origin_post_urls"}:
                state = "profile"
            previous = None
            continue
        if state in {"questionnaire_url", "origin_post_urls"} and re.match(r"https?://", cleaned, re.I):
            if state == "origin_post_urls":
                payload["profile"].setdefault("origin_post_urls", []).append(cleaned)
            else:
                payload["profile"]["questionnaire_url"] = cleaned
                state = "profile"
            continue
        if state in ("profile", "abilities") and _abilities_line(cleaned, payload):
            continue
        wallet = re.match(r"кошел[её]к\s*:\s*(\d[\d\s]*)\s*(?:р[её]|$)", cleaned, re.I)
        if wallet:
            payload["wallet_ryo"] = int(re.sub(r"\s", "", wallet.group(1)))
            continue
        if state == "inventory":
            location_match = re.match(r"^(с собой|надето|в хранилище|на складе)\b", cleaned, re.I)
            if location_match and not line.startswith("•"):
                location = {
                    "с собой": "carried",
                    "надето": "equipped",
                    "в хранилище": "storage",
                    "на складе": "storage",
                }[location_match.group(1).casefold()]
                parent_key, previous = None, None
                puppet = None
                continue
            container_match = re.match(
                r"^(?:в\s+)?(.+?)\s*\((?:[^)]*/\s*([\d.,]+)|\d+\s+слот\w*)\)\s*:$", cleaned, re.I
            )
            if container_match and not line.startswith("•"):
                puppet = None
                target_tokens = _name_tokens(container_match.group(1))
                matches = [item for item in payload["inventory"] if _name_tokens(item["name"]) == target_tokens]
                if len(matches) > 1:
                    equipment_seals = [item for item in matches if _has_equipment_seal(item)]
                    if len(equipment_seals) == 1:
                        matches = equipment_seals
                parent_key, previous = None, None
                if len(matches) == 1:
                    container = matches[0]
                    parent_key = container["key"]
                    _container_structure(container, cleaned, container_match.group(2))
                else:
                    unknown(line)
                    issue(
                        "ambiguous_container",
                        "inventory",
                        f"Не удалось однозначно выбрать контейнер: {cleaned}",
                        True,
                    )
                continue
            if line.startswith(("•", "- ", "* ")):
                parent = next((item for item in payload["inventory"] if item["key"] == parent_key), None)
                filling = re.fullmatch(
                    rf"техника\s*«([^»]+)»\s*(?:[×xх]\s*({NUMBER})(?:\s*\([^)]*\))?)?", cleaned, re.I
                )
                if filling:
                    if parent is None or (filling.group(2) and Decimal(_number(filling.group(2))) != 1):
                        unknown(line)
                        issue(
                            "invalid_filling",
                            "inventory",
                            "Укажите один носитель и одну запечатанную технику.",
                            True,
                        )
                    elif parent.get("sealed_technique") is not None:
                        unknown(line)
                        issue("duplicate_filling", "inventory", "В носителе указано несколько техник.", True)
                    else:
                        parent["sealed_technique"] = {"technique": _technique_reference(filling.group(1))}
                        parent["description"] = "\n".join(filter(None, (parent["description"], line)))
                    previous = parent
                    continue
                item = parse_inventory_item(
                    cleaned, len(payload["inventory"]), location or ("carried" if puppet else None), parent_key
                )
                if puppet is not None:
                    if item["quantity"] is None:
                        item["quantity"] = "1"
                    puppet["module_keys"].append(item["key"])
                if sum(mod["modification_type"] == "seal" for mod in item["modifications"]) > 1:
                    issue(
                        "ambiguous_item_seals",
                        f"inventory.{len(payload['inventory'])}.sealed_technique",
                        "В предмете указано несколько печатей; выберите одну и уточните назначение остальных.",
                        True,
                    )
                if parent:
                    item["placement_kind"] = (
                        "mounted"
                        if parent.get("mount_host")
                        else (
                            "sealed"
                            if parent.get("sealing_profile") or _paper_storage_name(parent["name"])
                            else "stored"
                        )
                    )
                payload["inventory"].append(item)
                previous = item
                continue
            if previous is not None and _item_detail(cleaned, previous):
                continue
        if state in ("statistics", "stats", "profile"):
            if _statistics_line(cleaned, payload):
                state = "statistics"
                continue
        if state == "stats":
            stat = _parse_stat(cleaned, allow_named=True)
            if stat:
                payload["stats"].append(stat)
                continue
        if state in ("combat", "social", "learning_combat", "learning_social"):
            if line.startswith(("•", "- ", "* ")):
                previous = _parse_technique(cleaned, state)
                payload["techniques"].append(previous)
                continue
            if previous is not None and not _looks_like_unknown_heading(cleaned):
                previous["description"] = "\n".join(filter(None, (previous["description"], cleaned)))
                _technique_metadata(cleaned, previous)
                continue
        if state in ("features", "injuries"):
            if line.startswith(("•", "- ", "* ")):
                name, description = _split_description(cleaned)
                previous = {
                    "name": name.strip('«»"'),
                    "description": description,
                    "feature_type": "injury" if state == "injuries" else "other",
                    "is_active": True,
                }
                payload["features"].append(previous)
                continue
            if previous is not None and _is_feature_continuation(cleaned):
                previous["description"] = "\n".join(filter(None, (previous["description"], cleaned)))
                continue
        if state in ("biography", "notes") and not _looks_like_unknown_heading(cleaned):
            payload["profile"][state] = "\n".join(filter(None, (payload["profile"].get(state), cleaned)))
            continue
        unknown(line)
        previous = None
    explicit_mass = False
    for index, item in enumerate(payload["inventory"]):
        unit_weight, valid_mass = _source_unit_weight(item)
        if valid_mass is not None:
            explicit_mass = True
            item["unit_weight"] = unit_weight
            if not valid_mass:
                issue(
                    "unrepresentable_unit_weight",
                    f"inventory.{index}.unit_weight",
                    "Вес единицы нельзя сохранить без округления; уточните значение.",
                    True,
                )
    structured = (
        explicit_mass
        or bool(payload.get("puppets"))
        or any(
            any(field in item for field in ("mount_host", "sealing_profile", "sealed_technique"))
            for item in payload["inventory"]
        )
    )
    if structured:
        payload["schema_version"] = 2
        for index, feature in enumerate(payload["features"]):
            feature["key"] = f"feature-{index + 1}"
        for item in payload["inventory"]:
            item.setdefault("catalog_name", _catalog_item_name(item))
    else:
        for item in payload["inventory"]:
            item.pop("placement_kind", None)
    for index, technique in enumerate(payload["techniques"]):
        if technique["kind"] != "combat":
            continue
        description = technique.get("description") or ""
        speed = explicit_attack_speed(description)
        if technique.get("technique_type") == "attack" and speed is not None:
            technique["attack_speed"] = speed
        elif re.search(r"(?<!\w)скорость(?:\s+(?:техники|атаки))?\s*:", description, re.I):
            issue(
                "unresolved_technique_speed",
                f"techniques.{index}.attack_speed",
                "Скорость сохранена в описании. Проверьте тип техники и укажите скорость атаки отдельно.",
            )
    snapshot = DossierSnapshot.from_dict(payload)
    if snapshot.unrecognized_blocks:
        issue("unrecognized_text", "unrecognized_blocks", "Часть исходного текста требует проверки.")
    issues.extend(validate_snapshot(snapshot, for_approval=True))
    return snapshot, tuple(issues)


def _container_structure(container: dict, heading: str, capacity: str | None) -> None:
    """Keep installation slots and the two storage channels distinct."""
    slots = re.search(r"\((\d+)\s+слот\w*\)", heading, re.I)
    if slots and "протез" in _normalized(container["name"]):
        container["mount_host"] = {
            "slot_capacity": int(slots.group(1)),
            "part_kind": "limb",
            "material_code": None,
        }
    elif container.get("sealing_profile") is not None:
        if capacity:
            container["sealing_profile"].update(capacity=_number(capacity), capacity_mode="bounded")
    else:
        container["is_container"] = True
        if capacity:
            container["capacity"] = _number(capacity)


def _paper_storage_name(name: str) -> bool:
    """Recognize explicit paper storage carriers rather than every named scroll."""
    return re.match(r"^(?:средний|большой)\s+свиток(?:\s|$)", name, re.I) is not None


def _source_unit_weight(item: dict) -> tuple[str | None, bool | None]:
    """Divide an explicit group mass exactly; absence and unrepresentability differ."""
    source = item["description"].splitlines()[0]
    match = re.search(
        rf"[×xх]\s*({NUMBER})\s*\(({NUMBER})\){ITEM_LENGTH_NOTE}\s*(?:\(\d+\s+слот\w*\))?\s*$",
        source,
        re.I,
    )
    if match is None:
        return None, None
    quantity, total = (Decimal(_number(match.group(index))) for index in (1, 2))
    if quantity <= 0:
        return None, False
    ratio = Fraction(total) / Fraction(quantity)
    if (ratio * 1000).denominator != 1 or abs(ratio) >= 1_000_000_000:
        return None, False
    return format(Decimal(ratio.numerator) / Decimal(ratio.denominator), "f"), True


def _looks_like_unknown_heading(line: str) -> bool:
    """Detect standalone headings that should be preserved instead of parsed as entries."""
    letters = [char for char in line if char.isalpha()]
    return len(letters) >= 5 and all(char.isupper() for char in letters)


def _is_feature_continuation(line: str) -> bool:
    """Retain descriptive clauses and metadata while exposing unfamiliar short headings."""
    if _looks_like_unknown_heading(line):
        return False
    if line.startswith(("– ", "— ")):
        return True
    label, separator, _ = line.partition(":")
    if not separator:
        return True
    return _normalized(label) in ("не работает", "откат") or any(mark in label for mark in (",", ";"))


def _profile_line(line: str, payload: dict) -> bool:
    """Consume recognized identity and biography fields from the current line."""
    text_fields = {
        "имя": "name",
        "фио": "name",
        "имя персонажа": "name",
        "принадлежность": "village",
        "деревня": "village",
        "ранг": "rank",
        "клан": "clan",
        "биография": "biography",
        "анкета": "questionnaire_url",
        "ссылка на анкету": "questionnaire_url",
        "пост о происхождении": "origin_post_urls",
        "посты о происхождении": "origin_post_urls",
        "заметки": "notes",
    }
    # An explicit absence carries no team data; named teams stay in the review fragments.
    if re.fullmatch(r"команда\s*:\s*(?:[—–-]|нет|отсутствует)?", line, re.I):
        return True
    match = re.match(r"^([^:]+):\s*(.+)$", line)
    if match and match.group(1).casefold() in text_fields:
        field = text_fields[match.group(1).casefold()]
        value = match.group(2).strip()
        if field == "village":
            value = VILLAGES.get(value.casefold(), value)
        elif field == "rank":
            value = RANKS.get(value.casefold(), value)
        if field == "origin_post_urls":
            payload["profile"].setdefault(field, []).append(value)
        else:
            payload["profile"][field] = value
        return True
    matched = False
    for label, field in (("рост", "height_cm"), ("вес", "weight_kg"), ("возраст", "age")):
        match = re.search(rf"(?:^|\s){label}\s*:\s*({NUMBER})", line, re.I)
        if match:
            payload["profile"][field] = int(match.group(1)) if field == "age" else _number(match.group(1))
            matched = True
    return matched


def _abilities_line(line: str, payload: dict) -> bool:
    """Read class, element and inherited ability declarations from the source."""
    match = re.match(r"^(стихи[яи]|класс(?:ы)?|улучшенн(?:ый|ые) геном(?:ы)?|ккг|додзюцу)\s*:\s*(.*)$", line, re.I)
    if not match:
        return False
    values = [
        entry.strip()
        for entry in re.split(r"[,;](?![^()]*\))", match.group(2))
        if _normalized(entry.strip()) not in ("", "—", "–", "-", "нет", "отсутствует")
    ]
    label = match.group(1).casefold()
    if label.startswith("класс"):
        payload["classes"].extend(values)
    elif label.startswith("стих"):
        payload["elements"].extend(values)
    else:
        payload["genomes"].extend(_genome_entry(value) for value in values)
    return True


def _genome_entry(value: str) -> dict:
    """Retain a stated stage as text without interpreting its progression or effects."""
    if _normalized(value) == "мангеке шаринган":
        return {"name": "Шаринган", "stage": value}
    match = re.fullmatch(r"(.+?)\s*\[([^]]+)\]", value)
    if not match:
        match = re.fullmatch(r"(.+?)\s*\(([^)]*(?:стади|ранг|томо[эе]|мангек)[^)]*)\)", value, re.I)
    if not match:
        match = re.fullmatch(r"(.+?)\s*(?::|—|–)\s*(.+)", value)
    if not match:
        match = re.fullmatch(r"(.+?)\s+(\d+\s+(?:томо[эе]|ранг\w*))", value, re.I)
    return (
        {"name": match.group(1).strip(), "stage": match.group(2).strip()} if match else {"name": value, "stage": None}
    )


def _parse_stat(line: str, *, allow_named: bool = False) -> dict | None:
    """Extract the base stat and any explicit permanent or temporary modifiers."""
    match = re.match(rf"^([^:]+):\s*({NUMBER})(.*)$", line)
    if not match:
        return None
    name = control_reference_name(match.group(1))
    code = STAT_CODES.get(_normalized(name)) or (name if allow_named else None)
    if not code:
        return None
    tail = match.group(3)
    bonus = re.search(rf"\(\s*({NUMBER})\s*\)", tail)
    temporary = re.search(rf"(?:временно|временн\w*|temporary)\s*:\s*({NUMBER})", tail, re.I)
    return {
        "code": code,
        "base": _number(match.group(2)),
        "bonus": _number(bonus.group(1)) if bonus else None,
        "temporary": _number(temporary.group(1)) if temporary else None,
    }


def _statistics_line(line: str, payload: dict) -> bool:
    """Recognize battle and mission counters in the statistics section."""
    reputation = re.match(rf"репутация\s*:\s*({NUMBER})", line, re.I)
    if reputation:
        payload["reputations"].append(
            {"village": payload["profile"].get("village"), "value": _number(reputation.group(1))}
        )
        return True
    if re.match(r"статистика бо[её]в\s*:", line, re.I):
        counters = {}
        for field, stem in (("wins", "побед"), ("losses", "поражен"), ("draws", "ничь")):
            match = re.search(rf"(\d+)\s*{stem}", line, re.I)
            counters[field] = int(match.group(1)) if match else None
        payload["battle_statistics"] = counters
        return True
    mission = re.match(r"([DСCВBАAS])\s*:\s*выполнено\s*(\d+)\s*\|\s*провалено\s*(\d+)", line, re.I)
    if mission:
        payload["mission_statistics"].append(
            {
                "rank": mission.group(1).upper().translate(RANK_TRANSLATION),
                "successes": int(mission.group(2)),
                "failures": int(mission.group(3)),
            }
        )
        return True
    return False


def _split_description(line: str) -> tuple[str, str | None]:
    """Separate a source entry's name from its optional description."""
    pieces = re.split(r"\s+[—–]\s+", line, maxsplit=1)
    return pieces[0].strip(), pieces[1].strip() if len(pieces) > 1 else None


def _parse_technique(line: str, state: str) -> dict:
    """Extract a technique reference and preserve authored metadata and progress."""
    heading, description = _split_description(line)
    if description is None:
        parts = re.split(r"(?<=\])\s*[—–-]\s*|\.\s*[-—–]\s*", line, maxsplit=1)
        if len(parts) == 2:
            heading, description = (part.strip() for part in parts)
    rank_match = TECHNIQUE_RANK.search(heading)
    rank = None
    if rank_match:
        if len(rank_match[1]) == 1:
            rank = rank_match[1].upper().translate(RANK_TRANSLATION)
        else:
            description = "\n".join(filter(None, (f"Ранг в исходнике: {rank_match[1]}.", description)))
    name = TECHNIQUE_RANK.sub("", heading).strip()
    if description:
        name = name.removesuffix(".").rstrip()
    technique = {
        "kind": "social" if "social" in state else "combat",
        "name": name,
        "rank": rank,
        "description": description,
        "status": "learning" if state.startswith("learning") else "known",
    }
    _technique_metadata(description or "", technique)
    return technique


def _technique_metadata(text: str, technique: dict) -> None:
    """Recognize a continuation line that describes technique mechanics or progress."""
    if technique["kind"] == "combat":
        for label, field, normalize in (
            ("тип", "technique_type", normalize_type),
            ("подтип", "technique_subtype", normalize_subtype),
        ):
            match = re.search(rf"(?<!\w){label}(?:\s+техники)?\s*:\s*([^;\n.]+)", text, re.I)
            if match:
                technique[field] = normalize(match.group(1))
        upkeep = re.search(r"(?<!\w)(?:дополнительное\s+)?поддержание\s*:\s*(да|нет|true|false)\b", text, re.I)
        if upkeep:
            technique["maintenance_enabled"] = upkeep.group(1).casefold() in {"да", "true"}
        control_kind = re.search(r"(?:вид\s+контроля|контроль)\s+чакры\s*:\s*([^;\n.]+)", text, re.I)
        if control_kind and any(letter.isalpha() for letter in control_kind.group(1)):
            technique["chakra_control_name"] = control_kind.group(1).strip()
    if technique["kind"] == "social":
        for label, category in (
            ("атакующая", "attack"),
            ("защитная", "defense"),
            ("тактическая", "tactical"),
            ("гибкая", "flexible"),
        ):
            if label in text.casefold():
                technique["category"] = category
                break
    progress = re.search(r"(?:прогресс|изучение)\s*:\s*(\d+)\s*пост", text, re.I)
    if progress:
        technique["training_posts"] = int(progress.group(1))
    _technique_costs(text, technique)
    control = re.search(rf"контроль чакры\s*:\s*({NUMBER})", text, re.I)
    if control:
        technique["chakra_control_required"] = _number(control.group(1))


def _technique_costs(text: str, technique: dict) -> None:
    """Record explicit numeric upkeep separately from legacy rank-derived snapshot values."""
    for label, field in (("активация", "activation_chakra_cost"), ("поддержание", "maintenance_chakra_cost")):
        match = re.search(rf"{label}\s*[:—–-]\s*({NUMBER})", text, re.I)
        if match:
            technique[field] = _number(match.group(1))
            if field == "maintenance_chakra_cost" and technique["kind"] == "combat":
                technique["maintenance_cost_override"] = technique[field]


def parse_inventory_item(line: str, index: int, location: str | None, parent_key: str | None) -> dict:
    # A wear marker describes this instance, never a new shared catalog definition.
    """Read an inventory row with its source name, quantity, location and modifications."""
    item_line, worn = re.subn(r"\s*\(\s*надето\s*\)", "", line, flags=re.I)
    slot_pattern = r"\s*\(\d+\s+слот(?:а|ов)?\)\s*$"
    item_text, trailing_slots = re.subn(slot_pattern, "", item_line, flags=re.I)
    match = re.search(rf"\s*[×xх]\s*({NUMBER})(?:\s*\(({NUMBER})\))?{ITEM_LENGTH_NOTE}\s*$", item_text)
    name = item_text[: match.start()].strip() if match else item_text
    name, named_slots = re.subn(slot_pattern, "", name, flags=re.I)
    quantity = _number(match.group(1)) if match else "1" if trailing_slots or named_slots else None
    # Parentheses are a total carried weight in this source format; do not turn them into unit weight.
    mods = _item_modifications(name)
    item = {
        "key": f"item-{index + 1}",
        "name": name,
        "quantity": quantity,
        "parent_key": parent_key,
        "location": None if parent_key is not None else "equipped" if worn else location,
        "is_container": (True if any(token in name.casefold() for token in ("рюкзак", "свиток", "подсумок")) else None),
        "description": line,
        "modifications": mods,
    }
    if sum(mod["modification_type"] == "seal" for mod in mods) > 1:
        # Preserve every source clause without choosing which seal occupies the item.
        item["sealed_technique"] = {}
        return item
    for modification in mods:
        if modification["modification_type"] != "seal":
            continue
        reference = _technique_reference(modification["name"])
        if _has_equipment_seal({"modifications": [modification]}):
            item["sealing_profile"] = _sealing_proposal(equipment_operation=reference)
        else:
            item["sealed_technique"] = {"technique": reference}
            if not item["is_container"]:
                item["sealing_profile"] = _sealing_proposal(payload=reference)
    return item


def _item_modifications(name: str) -> list[dict]:
    """Preserve descriptive additions alongside typed fillings and capabilities."""
    mods = []
    for technique_match in re.finditer(r"(?:(запечатанной|ремесленной)\s+)?техник(?:ой|а)\s*«([^»]+)»", name, re.I):
        kind = {"запечатанной": "seal", "ремесленной": "craft"}.get(
            (technique_match.group(1) or "").casefold(), "craft"
        )
        mods.append(
            {
                "name": technique_match.group(2),
                "modification_type": kind,
                "description": technique_match.group(0),
                "properties": modification_properties(kind, {}),
            }
        )
    if "ядом" in name.casefold():
        mods.append({"name": "Яд", "modification_type": "poison", "description": name, "properties": {}})
    return mods


def _catalog_item_name(item: dict) -> str:
    """Separate explicit personal additions from the referenced base equipment."""
    return re.split(
        r"\s+(?:с|со)\s+(?=(?:запечатанн|ремесленн|техник|взрывн|"
        r"(?:(?:обычным|смертельным|парализующим)\s+)?ядом\b|ВП(?:\s|$)))",
        item["name"],
        maxsplit=1,
        flags=re.I,
    )[0]


def _technique_reference(label: str) -> dict:
    """Describe a referenced technique without adding a learned technique entry."""
    technique = _parse_technique(label, "combat")
    return {
        name: technique.get(name) for name in ("name", "rank", "technique_type", "technique_subtype", "description")
    }


def _sealing_proposal(*, equipment_operation: dict | None = None, payload: dict | None = None) -> dict:
    """Propose only observed use; missing provenance and carrier rules still need review."""
    return {
        "allowed_character": "self",
        "capacity_mode": "bounded",
        "compartment_count": 1,
        "allows_items": equipment_operation is not None,
        "allows_artifacts": False,
        "allows_characters": False,
        "allows_remains": False,
        "allows_techniques": payload is not None,
        "supports_stasis": False,
        "max_technique_rank": payload["rank"] if payload else None,
        "sealing_technique": equipment_operation,
    }


def _item_detail(line: str, item: dict) -> bool:
    """Attach a continuation line to the preceding inventory item's structured details."""
    if not re.match(r"^(?:автор|владелец|КО\s*:|ОП\s*:|состояние|прочность)", line, re.I):
        return False
    item["description"] += "\n" + line
    for mod in item["modifications"]:
        mod["properties"].setdefault("source_notes", []).append(line)
    author = re.match(r"автор(?: запечатывания)?\s*:\s*(.+)", line, re.I)
    if author:
        if item.get("sealed_technique") is not None:
            item["sealed_technique"]["sealed_by"] = author.group(1).strip()
        for mod in item["modifications"]:
            if "запечатывания" not in line.casefold() or mod["modification_type"] == "seal":
                mod["author"] = author.group(1).strip()
    return True
