"""Prepare the reviewed Konoha source without executing source instructions."""

import hashlib
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

from .import_contract import MAX_ENTRIES, MAX_SOURCE_BYTES, BundleValidationError, read_source_json, validate_bundle

_SOURCE_URL = "https://t.me/c/3100007449/"
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
_MAX_EXPANDED_BYTES = 128 * 1024 * 1024
_PARENTS = {68: 67, 69: 67, 70: 67, 90: 86, 98: 21}

# Message IDs are stable provenance keys. Continuations remain part of their
# parent description, while the three Tree parts are independently counted.
_BUILDINGS = (
    (30, "Главные ворота Конохи – КПП", "defensive", ()),
    (68, "Древо Воли Огня – Корни", "defensive", ()),
    (70, "Древо Воли Огня – Крона", "defensive", ()),
    (86, "Птичья Башня", "defensive", ()),
    (90, "Воронья вышка", "defensive", ()),
    (88, "Метро", "defensive", ()),
    (108, "Канализация Мауси", "defensive", ()),
    (87, "Аварийная Ремонтная служба", "defensive", ()),
    (89, "Защитный барьер", "defensive", ()),
    (103, "Башня Касуми", "defensive", ()),
    (106, "Крепость Тэцумон", "defensive", ()),
    (107, "Склады снабжения", "defensive", ()),
    (10, "Военная полиция", "operational", (12,)),
    (13, "Разведывательный отдел", "operational", (15,)),
    (17, "Госпиталь", "operational", ()),
    (93, "Исследовательский институт им. Сиро Иссии", "operational", ()),
    (94, "АНБУ", "operational", (96,)),
    (24, "Шахта Каменное сердце", "mine", ()),
    (29, "Старая рудная шахта", "mine", ()),
    (32, "Шахта Спящий Дух", "mine", ()),
    (46, "Ферма Серебряные колосья", "farm", ()),
    (55, "Ферма Золотые ульи", "farm", ()),
    (56, "Ферма Белые склоны", "farm", ()),
    (57, "Ферма Мягкие облака", "farm", ()),
    (58, "Ферма Зелёный настой", "farm", ()),
    (59, "Ферма Алые сады", "farm", ()),
    (71, "Ферма Тёплые луга", "farm", ()),
    (72, "Шахта Хаганэ", "mine", ()),
    (81, "Кристальная шахта Суйсэй", "mine", ()),
    (101, "Шахта Чёрный пласт", "mine", ()),
    (102, "Нефтяная зона", "industrial", ()),
    (110, "Сыроварня", "industrial", ()),
    (21, "Гончарная мастерская", "entertainment", ()),
    (23, "Казино", "entertainment", ()),
    (26, "Чайная КотоКафе", "entertainment", ()),
    (38, "Парк Сенджу", "entertainment", ()),
    (34, "Горячие источники", "entertainment", ()),
    (42, "Цветочный сад", "entertainment", ()),
    (60, "Сквер Ушинатта", "entertainment", ()),
    (62, "Центр искусства каллиграфии", "entertainment", ()),
    (63, "Павильон звучащей сакуры", "entertainment", ()),
    (64, "Дом масок и историй", "entertainment", ()),
    (65, "Двор Лапки леса", "entertainment", ()),
    (66, "Водопад Сидзуку-но-таки", "entertainment", ()),
    (69, "Древо Воли огня – Ствол", "entertainment", ()),
    (91, "Лечебный дом клана Сенджу", "entertainment", ()),
    (92, "Школа Тайдзюцу", "entertainment", ()),
    (98, "Ремесленная артель", "entertainment", ()),
    (100, "Змеиная гильдия", "entertainment", ()),
    (114, "Змеиная аптека", "entertainment", ()),
    (115, "Змеиная лавка", "entertainment", ()),
    (73, "Экзаменационный комплекс", "special", (74, 76, 79)),
    (99, "Агентство имущественной безопасности АИБ", "special", ()),
    (111, "Усадьба трёх печатей", "special", (112, 113)),
    (67, "Древо Воли Огня", "complex", ()),
)


def _read_source(path):
    """Read a bounded Telegram export from JSON or a ZIP containing one validated JSON entry."""
    if path.suffix.lower() != ".zip":
        if path.stat().st_size > MAX_SOURCE_BYTES:
            raise BundleValidationError("Source JSON exceeds 10 MiB")
        with path.open("rb") as source:
            return source.read(MAX_SOURCE_BYTES + 1), path.name
    if path.stat().st_size > _MAX_ARCHIVE_BYTES:
        raise BundleValidationError("Source ZIP exceeds 64 MiB")
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_ENTRIES:
                raise BundleValidationError("Too many ZIP entries")
            seen = set()
            expanded = 0
            candidates = []
            for entry in members:
                name = entry.filename
                parts = PurePosixPath(name).parts
                if (
                    not name
                    or "\\" in name
                    or ":" in name
                    or name.startswith("/")
                    or ".." in parts
                    or any(ord(char) < 32 for char in name)
                    or name.casefold() in seen
                ):
                    raise BundleValidationError("Unsafe or duplicate ZIP path")
                seen.add(name.casefold())
                if stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                    raise BundleValidationError("ZIP links and encrypted entries are unsupported")
                if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise BundleValidationError("Unsupported ZIP compression")
                expanded += entry.file_size
                if expanded > _MAX_EXPANDED_BYTES or entry.file_size > _MAX_EXPANDED_BYTES:
                    raise BundleValidationError("ZIP expanded size limit exceeded")
                if entry.file_size > max(entry.compress_size, 1) * 1000:
                    raise BundleValidationError("Suspicious ZIP compression ratio")
                if not entry.is_dir() and name.lower().endswith(".json"):
                    candidates.append(entry)
            if len(candidates) != 1:
                raise BundleValidationError("ZIP must contain exactly one source JSON")
            entry = candidates[0]
            if entry.file_size > MAX_SOURCE_BYTES:
                raise BundleValidationError("Source JSON exceeds 10 MiB")
            with archive.open(entry) as source:
                raw = source.read(MAX_SOURCE_BYTES + 1)
            return raw, PurePosixPath(entry.filename).name
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise BundleValidationError("Cannot read source ZIP") from exc


def _parts(message):
    """Normalize and validate Telegram's plain-string and text-entity message formats."""
    value = message.get("text", "")
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list):
        raise BundleValidationError("Invalid Telegram message text")
    for part in value:
        if not isinstance(part, str) and (not isinstance(part, dict) or not isinstance(part.get("text"), str)):
            raise BundleValidationError("Invalid Telegram text entity")
    return value


def _plain(message):
    """Extract readable text from a validated Telegram export message."""
    return "".join(part if isinstance(part, str) else part["text"] for part in _parts(message))


def _links(message):
    """Extract linked labels and destinations from the message's text entities."""
    return [
        (part["text"], part["href"])
        for part in _parts(message)
        if isinstance(part, dict) and isinstance(part.get("href"), str)
    ]


def _body(message):
    """Render a document body with unique source links in their original order."""
    text = _plain(message)
    links = list(dict.fromkeys(url for _, url in _links(message)))
    if links:
        text += "\n\nСсылки:\n" + "\n".join(links)
    return text


def _document(key, title, kind, body, source_url, private=False):
    """Build a typed source document row for the village import bundle."""
    return {
        "import_key": key,
        "title": title,
        "kind": kind,
        "body": body,
        "source_url": source_url,
        "is_private": private,
    }


def _teams_and_organizations(message):
    """Split the reviewed export message into team records and organization documents."""
    text = _plain(message)
    roster, separator, organizations = text.partition("_____")
    if not separator:
        raise BundleValidationError("Source team/organization separator is missing")
    matches = list(re.finditer(r"Команда №(\d+):\n((?:—[^\n]+\n?)+)", roster))
    if [match[1] for match in matches] != ["1", "3", "7"]:
        raise BundleValidationError("Expected exactly the three reviewed source teams")
    teams = []
    for match in matches:
        teams.append(
            {
                "import_key": f"konoha:team:{match[1]}",
                "name": f"Команда №{match[1]}",
                "description": match[0].rstrip(),
                "source_url": _SOURCE_URL + "6",
                "members": [line.removeprefix("—").strip() for line in match[2].splitlines()],
            }
        )
    documents = []
    titles = (
        "Военная Полиция",
        "Отдел пыток и допросов (шпионы)",
        "Отдел анализа (контршпионы)",
        "Госпиталь",
        "Институт",
        "АНБУ",
    )
    sections = re.split(r"\n\s*\n", organizations.strip())
    if len(sections) != 7:
        raise BundleValidationError("Expected six reviewed organization rosters and enrollment note")
    for index, (title, body) in enumerate(zip(titles, sections[:6]), 1):
        if title.casefold() not in body.casefold():
            raise BundleValidationError("Unexpected organization source section")
        documents.append(_document(f"konoha:organization:{index}", title, "organization", body, _SOURCE_URL + "6"))
    documents.append(
        _document("konoha:organization:enrollment", "Вступление в организации", "note", sections[6], _SOURCE_URL + "6")
    )
    return teams, documents


def prepare_konoha(path: Path) -> dict:
    """Read a JSON/ZIP and produce the explicitly reviewed Konoha import bundle."""
    path = Path(path)
    raw, filename = _read_source(path)
    source_json, parsed = read_source_json(raw)
    messages = {}
    for message in parsed["messages"]:
        if not isinstance(message, dict):
            raise BundleValidationError("Source messages need unique integer IDs")
        identifier = message.get("id")
        if not isinstance(identifier, int) or isinstance(identifier, bool) or identifier in messages:
            raise BundleValidationError("Source messages need unique integer IDs")
        messages[message["id"]] = message
    required = {2, 6, 47} | {item[0] for item in _BUILDINGS} | {i for item in _BUILDINGS for i in item[3]}
    if missing := required - messages.keys():
        raise BundleValidationError(f"Reviewed source messages are missing: {sorted(missing)}")
    summary_links = dict(_links(messages[2]))
    for title in ("Уголовный кодекс Страны Огня", "Кланы"):
        if title not in summary_links:
            raise BundleValidationError(f"Source document link is missing: {title}")
    buildings = []
    for message_id, name, building_type, continuations in _BUILDINGS:
        description = "\n\n".join(_body(messages[i]) for i in (message_id, *continuations))
        buildings.append(
            {
                "import_key": f"konoha:building:{message_id}",
                "name": name,
                "building_type_code": building_type,
                "description": description,
                "source_url": _SOURCE_URL + str(message_id),
                "parent_key": f"konoha:building:{_PARENTS[message_id]}" if message_id in _PARENTS else None,
                "is_complex": building_type == "complex",
            }
        )
    teams, documents = _teams_and_organizations(messages[6])
    documents.extend(
        [
            _document(
                "konoha:source:summary",
                "Исходная сводка Конохи",
                "note",
                _body(messages[2]),
                _SOURCE_URL + "2",
                private=True,
            ),
            _document(
                "konoha:document:law",
                "Уголовный кодекс Страны Огня",
                "document",
                None,
                summary_links["Уголовный кодекс Страны Огня"],
            ),
            _document("konoha:document:clans", "Кланы", "document", None, summary_links["Кланы"]),
            _document(
                "konoha:document:karamora",
                "Договор с организацией «Карамора»",
                "document",
                _body(messages[47]),
                next((url for _, url in _links(messages[47])), _SOURCE_URL + "47"),
            ),
        ]
    )
    if "КОНОХАГАКУРЕ" in summary_links:
        documents.append(
            _document("konoha:document:profile", "Конохагакуре", "document", None, summary_links["КОНОХАГАКУРЕ"])
        )
    warnings = [
        "В сводке указаны четыре команды; описаны только №1, №3 и №7. Четвёртая команда не создана.",
        "В команде №3 указана Ая Хьюга, среди владельцев усадьбы — Мио Сенджу; связь не установлена.",
        "Договор с Караморой доступен только по внешней ссылке; его содержание не получено.",
        "Упомянутый PDF о закупках отсутствует в экспорте.",
        "Опросы и сопроводительные сообщения сохранены в исходнике; действующие правила из них не созданы.",
        "Ссылки сводки исправлены по тексту источника: Парк Сенджу — 38, Лапки леса — 65.",
        "Змеиная лавка включена как действующий объект: 54 именных сооружения; комплекс Древа не входит в счётчик.",
        "В описании Змеиной лавки выплата пополняющему медику ссылается на доход аптеки; формулировка сохранена.",
        "Численность 21 из исходной сводки историческая; текущая численность рассчитывается по активным персонажам БД.",
        "Членства, NPC и владельцы сохранены текстом; аккаунты и права собственности автоматически не создаются.",
    ]
    return validate_bundle(
        {
            "schema_version": 1,
            "source_json": source_json,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "source_file_name": filename,
            "profile": {
                "code": "konoha",
                "leader_name": "Фугаку Учиха",
                "base_farms": 7,
                "base_mines": 5,
                "budget_ryo": 73525,
            },
            "awareness": [{"target_code": "iwa", "value": 9}, {"target_code": "shiga", "value": 0}],
            "mission_statistics": [
                {"rank": rank, "success_count": success, "failure_count": failure}
                for rank, success, failure in [("D", 29, 0), ("C", 98, 0), ("B", 2, 1), ("A", 5, 1), ("S", 1, 0)]
            ],
            "buildings": buildings,
            "teams": teams,
            "documents": documents,
            "warnings": warnings,
        }
    )
