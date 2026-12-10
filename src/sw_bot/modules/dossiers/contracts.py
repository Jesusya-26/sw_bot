"""Transport-independent, loss-aware snapshot of a proposed dossier."""

from copy import deepcopy
from dataclasses import dataclass, field
from dataclasses import fields as dataclass_fields
from decimal import Decimal, InvalidOperation
from typing import Any

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_rules import (
    ATTACK_SPEED_LABELS,
    normalize_attack_speed,
    normalize_combat_values,
)
from sw_bot.modules.catalogs.technique_taxonomy import (
    SUBTYPE_LABELS,
    TYPE_LABELS,
    normalize_subtype,
    normalize_type,
    validate_classification,
)
from sw_bot.modules.characters.profile_links import normalize_origin_post_urls, normalize_questionnaire_url

from .inventory_contract import inventory_issues


@dataclass(frozen=True)
class ImportIssue:
    """A path-specific dossier finding with a stable code and approval severity."""

    code: str
    path: str
    message: str
    blocking: bool = False


PROFILE_FIELDS = (
    "name",
    "age",
    "height_cm",
    "weight_kg",
    "village",
    "rank",
    "clan",
    "biography",
    "questionnaire_url",
    "origin_post_urls",
    "notes",
)
STAT_FIELDS = ("code", "base", "bonus", "temporary")
FEATURE_FIELDS = ("name", "feature_type", "description", "is_active")
FEATURE_V2_FIELDS = ("key",) + FEATURE_FIELDS
REPUTATION_FIELDS = ("village", "value")
GENOME_FIELDS = ("name", "stage")
TECHNIQUE_FIELDS = (
    "kind",
    "name",
    "rank",
    "technique_type",
    "technique_subtype",
    "category",
    "activation_chakra_cost",
    "maintenance_chakra_cost",
    "maintenance_cost_override",
    "maintenance_enabled",
    "attack_speed",
    "chakra_control_required",
    "chakra_control_stat_id",
    "chakra_control_name",
    "description",
    "status",
    "training_posts",
)
ITEM_FIELDS = (
    "key",
    "name",
    "parent_key",
    "quantity",
    "category",
    "weight",
    "price_ryo",
    "pack_size",
    "is_stackable",
    "is_container",
    "capacity",
    "location",
    "equipment_slot",
    "condition",
    "durability",
    "description",
    "modifications",
)
MODIFICATION_FIELDS = ("name", "modification_type", "description", "author", "properties")
TECHNIQUE_REFERENCE_FIELDS = ("name", "rank", "technique_type", "technique_subtype", "description")
MOUNT_HOST_FIELDS = ("slot_capacity", "part_kind", "material_code")
SEALING_PROFILE_FIELDS = (
    "source_feature_key",
    "allowed_character",
    "carrier_size_class",
    "equivalent_paper_grade",
    "capacity",
    "capacity_mode",
    "compartment_count",
    "allows_items",
    "allows_artifacts",
    "allows_characters",
    "allows_remains",
    "allows_techniques",
    "supports_stasis",
    "max_technique_rank",
    "technique_specialization",
    "max_occupants",
    "sealing_technique",
)
SEALED_TECHNIQUE_FIELDS = ("technique", "sealing_technique", "sealed_by", "source_feature_key", "is_artisan_prepared")
ITEM_V2_FIELDS = ITEM_FIELDS + (
    "unit_weight",
    "catalog_name",
    "placement_kind",
    "compartment_index",
    "mount_host",
    "sealing_profile",
    "sealed_technique",
)
NESTED_FIELDS = {
    "mount_host": MOUNT_HOST_FIELDS,
    "sealing_profile": SEALING_PROFILE_FIELDS,
    "sealed_technique": SEALED_TECHNIQUE_FIELDS,
    "technique": TECHNIQUE_REFERENCE_FIELDS,
    "sealing_technique": TECHNIQUE_REFERENCE_FIELDS,
}
MISSION_FIELDS = ("rank", "successes", "failures")
DECIMAL_FIELDS = frozenset(
    {
        "height_cm",
        "weight_kg",
        "base",
        "bonus",
        "temporary",
        "value",
        "activation_chakra_cost",
        "maintenance_chakra_cost",
        "maintenance_cost_override",
        "chakra_control_required",
        "quantity",
        "weight",
        "unit_weight",
        "pack_size",
        "capacity",
        "durability",
    }
)
INTEGER_FIELDS = frozenset(
    {
        "age",
        "training_posts",
        "chakra_control_stat_id",
        "price_ryo",
        "wins",
        "losses",
        "draws",
        "successes",
        "failures",
        "slot_capacity",
        "compartment_count",
        "compartment_index",
        "max_occupants",
    }
)
BOOLEAN_FIELDS = frozenset(
    {
        "is_active",
        "is_stackable",
        "is_container",
        "is_artisan_prepared",
        "allows_items",
        "allows_artifacts",
        "allows_characters",
        "allows_remains",
        "allows_techniques",
        "supports_stasis",
        "maintenance_enabled",
    }
)
ENUMS = {
    "feature_type": {"unique_talent", "injury", "seal", "curse", "blessing", "title", "other"},
    "kind": {"combat", "social"},
    "technique_type": set(TYPE_LABELS),
    "technique_subtype": set(SUBTYPE_LABELS),
    "attack_speed": set(ATTACK_SPEED_LABELS),
    "category": {"attack", "defense", "tactical", "flexible"},
    "status": {"learning", "known", "sealed"},
    "location": {"carried", "equipped", "storage"},
    "condition": {"new", "good", "worn", "damaged", "broken"},
    "modification_type": {"technique", "poison", "seal", "enchantment", "craft", "damage", "custom", "other"},
    "placement_kind": {"stored", "mounted", "sealed"},
    "part_kind": {"body", "head", "limb"},
    "allowed_character": {"self"},
    "carrier_size_class": {"small", "medium", "large", "huge"},
    "equivalent_paper_grade": {"sheet", "medium", "large"},
    "capacity_mode": {"bounded", "unbounded"},
    "technique_specialization": {"attack", "defense", "medical", "sensory"},
}
ITEM_CATEGORIES = {
    "weapon",
    "ammo",
    "armor",
    "clothing",
    "medicine",
    "tool",
    "container",
    "scroll",
    "fuinjutsu",
    "other",
}


def _decimal(value: Any, path: str) -> str:
    """Canonicalize a finite decimal without rounding the submitted value."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{path}: expected a decimal number")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{path}: invalid decimal number") from exc
    if not number.is_finite() or abs(number) >= Decimal("1000000000") or number.as_tuple().exponent < -30:
        raise ValueError(f"{path}: number is outside the supported range")
    return format(number, "f")


def _object(value: Any, fields: tuple[str, ...], path: str, *, item: bool = False) -> dict[str, Any]:
    # Typed collection objects share one whitelist and normalization boundary.
    # pylint: disable=too-many-branches,too-many-statements
    """Normalize a versioned snapshot object using its explicit field whitelist."""
    if not isinstance(value, dict) or set(value) - set(fields):
        raise ValueError(f"{path}: unknown fields or invalid object")
    result = {}
    for name in fields:
        entry = value.get(name)
        current_path = f"{path}.{name}"
        if fields == PROFILE_FIELDS and name in {"questionnaire_url", "origin_post_urls"}:
            try:
                result[name] = (
                    normalize_questionnaire_url(entry)
                    if name == "questionnaire_url"
                    else normalize_origin_post_urls(entry)
                )
            except ApplicationValidationError as exc:
                raise ValueError(f"{current_path}: {exc.public_message}") from exc
            continue
        if name == "modifications":
            result[name] = [
                _object(row, MODIFICATION_FIELDS, current_path)
                for row in _array(entry if entry is not None else [], current_path)
            ]
            continue
        if name == "properties":
            if entry is not None and not isinstance(entry, dict):
                raise ValueError(f"{current_path}: expected an object")
            _json_value(entry, current_path)
            result[name] = deepcopy(entry or {})
            continue
        if entry is None:
            result[name] = None
            continue
        if name in NESTED_FIELDS:
            result[name] = _object(entry, NESTED_FIELDS[name], current_path)
            continue
        if name in DECIMAL_FIELDS:
            entry = _decimal(entry, current_path)
        elif name in INTEGER_FIELDS:
            if not isinstance(entry, int) or isinstance(entry, bool):
                raise ValueError(f"{current_path}: expected an integer")
        elif name in BOOLEAN_FIELDS:
            if not isinstance(entry, bool):
                raise ValueError(f"{current_path}: expected a boolean")
        elif not isinstance(entry, str) or len(entry) > 1_000_000:
            raise ValueError(f"{current_path}: expected text")
        else:
            entry = entry.strip()
            if name == "technique_type":
                entry = normalize_type(entry)
            elif name == "technique_subtype":
                entry = normalize_subtype(entry, result.get("technique_type"))
            elif name == "attack_speed":
                entry = normalize_attack_speed(entry)
            if name in ENUMS:
                choices = ITEM_CATEGORIES if item and name == "category" else ENUMS[name]
                if entry not in choices:
                    raise ValueError(f"{current_path}: unknown value")
        result[name] = entry
    for name in (
        ("rank",)
        if fields in (TECHNIQUE_FIELDS, TECHNIQUE_REFERENCE_FIELDS)
        else ("max_technique_rank",) if fields == SEALING_PROFILE_FIELDS else ()
    ):
        if result[name] not in (None, "E", "D", "C", "B", "A", "S"):
            raise ValueError(f"{path}.{name}: unknown technique rank")
    if fields in (TECHNIQUE_FIELDS, TECHNIQUE_REFERENCE_FIELDS):
        validate_classification(result["technique_type"], result["technique_subtype"])
        if result.get("kind") == "social" and result["technique_subtype"] is not None:
            raise ValueError(f"{path}.technique_subtype: combat classification is unavailable for social techniques")
    if fields == TECHNIQUE_FIELDS:
        return _normalize_technique(result, value, path)
    return result


def _normalize_technique(technique: dict[str, Any], source: dict[str, Any], path: str) -> dict[str, Any]:
    """Normalize combat costs while rejecting combat-only data on social techniques."""
    if technique.get("kind") == "combat":
        if "maintenance_cost_override" not in source:
            technique["maintenance_cost_override"] = _legacy_upkeep_override(technique)
        normalized = normalize_combat_values(technique)
        for name in ("activation_chakra_cost", "maintenance_chakra_cost", "maintenance_cost_override"):
            cost = normalized[name]
            normalized[name] = str(cost) if cost is not None else None
        return normalized
    if technique["attack_speed"] is not None or technique["maintenance_enabled"] is True:
        raise ValueError(f"{path}: combat mechanics are unavailable for social techniques")
    technique["maintenance_enabled"] = None
    return technique


def _legacy_upkeep_override(technique: dict[str, Any]) -> str | None:
    """Keep old derived costs automatic when an earlier snapshot lacks override state."""
    source = technique["maintenance_chakra_cost"]
    derived = normalize_combat_values({**technique, "maintenance_cost_override": None})["maintenance_chakra_cost"]
    return source if source is not None and (derived is None or Decimal(source) != Decimal(str(derived))) else None


def _json_value(value: Any, path: str, depth: int = 0) -> None:
    """Check nested metadata for JSON-compatible values before copying it."""
    if depth > 8:
        raise ValueError(f"{path}: nested properties are too deep")
    if value is None or type(value) in (str, int, bool):
        return
    if isinstance(value, float):
        _decimal(value, path)
        return
    if isinstance(value, list):
        for child in _array(value, path):
            _json_value(child, path, depth + 1)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for child in value.values():
            _json_value(child, path, depth + 1)
        return
    raise ValueError(f"{path}: properties must contain JSON values")


def _array(value: Any, path: str) -> list | tuple:
    """Require a bounded collection before validating its individual entries."""
    if not isinstance(value, (list, tuple)) or len(value) > 10_000:
        raise ValueError(f"{path}: expected a bounded array")
    return value


@dataclass(frozen=True)
class DossierSnapshot:
    # pylint: disable=too-many-instance-attributes
    """Versioned, transport-independent import data with the original unknown fragments retained."""
    schema_version: int = 1
    profile: dict[str, Any] = field(default_factory=dict)
    stats: tuple[dict[str, Any], ...] = ()
    classes: tuple[str, ...] = ()
    elements: tuple[str, ...] = ()
    genomes: tuple[dict[str, Any], ...] = ()
    features: tuple[dict[str, Any], ...] = ()
    reputations: tuple[dict[str, Any], ...] = ()
    techniques: tuple[dict[str, Any], ...] = ()
    inventory: tuple[dict[str, Any], ...] = ()
    puppets: tuple[dict[str, Any], ...] = ()
    wallet_ryo: int | None = None
    battle_statistics: dict[str, int | None] | None = None
    mission_statistics: tuple[dict[str, Any], ...] = ()
    unrecognized_blocks: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "DossierSnapshot":
        """Validate and normalize submitted data without mutating the caller's input."""
        if not isinstance(value, dict) or set(value) - {entry.name for entry in dataclass_fields(cls)}:
            raise ValueError("snapshot: unknown fields or invalid object")
        version = value.get("schema_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version not in (1, 2):
            raise ValueError("snapshot: unsupported schema version")
        payload = {
            "schema_version": version,
            "profile": _object(value.get("profile", {}), PROFILE_FIELDS, "profile"),
        }
        for name, fields in (
            ("stats", STAT_FIELDS),
            ("genomes", GENOME_FIELDS),
            ("features", FEATURE_V2_FIELDS if version == 2 else FEATURE_FIELDS),
            ("reputations", REPUTATION_FIELDS),
            ("techniques", TECHNIQUE_FIELDS),
            ("inventory", ITEM_V2_FIELDS if version == 2 else ITEM_FIELDS),
            ("mission_statistics", MISSION_FIELDS),
        ):
            payload[name] = tuple(
                _object(row, fields, f"{name}.{index}", item=name == "inventory")
                for index, row in enumerate(_array(value.get(name, []), name))
            )
        for name in ("classes", "elements", "unrecognized_blocks"):
            entries = _array(value.get(name, []), name)
            if any(not isinstance(entry, str) or not entry.strip() for entry in entries):
                raise ValueError(f"{name}: expected nonempty text entries")
            payload[name] = tuple(entry.strip() for entry in entries)
        puppets = []
        for index, row in enumerate(_array(value.get("puppets", []), "puppets")):
            path = f"puppets.{index}"
            if version != 2 or not isinstance(row, dict) or set(row) != {"name", "module_keys"}:
                raise ValueError(f"{path}: invalid puppet")
            name = row["name"]
            keys = _array(row["module_keys"], path + ".module_keys")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 256 or "\x00" in name:
                raise ValueError(f"{path}: invalid name")
            if any(not isinstance(key, str) or not key for key in keys):
                raise ValueError(f"{path}: invalid module key")
            puppets.append({"name": name.strip(), "module_keys": list(keys)})
        payload["puppets"] = tuple(puppets)
        wallet = value.get("wallet_ryo")
        if wallet is not None and (
            not isinstance(wallet, int) or isinstance(wallet, bool) or wallet < 0 or wallet > 9_223_372_036_854_775_807
        ):
            raise ValueError("wallet_ryo: expected a nonnegative integer")
        payload["wallet_ryo"] = wallet
        battle = value.get("battle_statistics")
        payload["battle_statistics"] = (
            None if battle is None else _object(battle, ("wins", "losses", "draws"), "battle_statistics")
        )
        return cls(**payload)

    def as_v2(self) -> "DossierSnapshot":
        """Promote an editable draft while preserving every legacy placement meaning."""
        if self.schema_version == 2:
            return self
        payload = self.to_dict()
        payload["schema_version"] = 2
        for index, feature in enumerate(payload["features"]):
            feature["key"] = f"feature-{index + 1}"
        for item in payload["inventory"]:
            item["catalog_name"] = item["name"]
            item["placement_kind"] = "stored" if item["parent_key"] else None
        return self.from_dict(payload)

    def to_dict(self) -> dict[str, Any]:
        """Return detached JSON-ready data for saving or editing a draft."""
        result = {"schema_version": self.schema_version}
        for entry in dataclass_fields(self):
            name = entry.name
            if name == "schema_version":
                continue
            value = getattr(self, name)
            if name == "puppets" and not value:
                continue
            result[name] = deepcopy(list(value) if isinstance(value, tuple) else value)
        return result


def validate_snapshot(snapshot: DossierSnapshot, for_approval: bool = False) -> tuple[ImportIssue, ...]:
    """Validate semantic constraints without guessing missing source values."""
    # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    issues = list(_representation_issues(snapshot))

    def add(code: str, path: str, message: str, blocking: bool = True) -> None:
        """Append one semantic issue using a path within the validated snapshot."""
        issues.append(ImportIssue(code, path, message, blocking))

    if snapshot.puppets:
        roots = {item["key"] for item in snapshot.inventory if not item["parent_key"]}
        assigned = set()
        for index, puppet in enumerate(snapshot.puppets):
            for key in puppet["module_keys"]:
                if key not in roots or key in assigned:
                    add(
                        "invalid_puppet_module",
                        f"puppets.{index}",
                        "Модуль должен быть отдельной позицией одной марионетки.",
                    )
                assigned.add(key)

    if for_approval:
        for name in ("name", "village", "rank"):
            if not snapshot.profile.get(name):
                add("required_field", f"profile.{name}", "Необходимо заполнить поле перед одобрением.")
    for name in ("age", "height_cm", "weight_kg"):
        value = snapshot.profile.get(name)
        if value is not None:
            number = Decimal(str(value))
            if number < 0 or (name != "age" and number == 0):
                message = (
                    "Возраст не может быть отрицательным." if name == "age" else "Значение должно быть положительным."
                )
                add("invalid_number", f"profile.{name}", message)
    codes = set()
    for index, stat in enumerate(snapshot.stats):
        if not stat["code"] or stat["code"] in codes:
            add("invalid_stat", f"stats.{index}.code", "Характеристика отсутствует или повторяется.")
        codes.add(stat["code"])
        if stat["base"] is not None and Decimal(stat["base"]) < 0:
            add("invalid_number", f"stats.{index}.base", "Базовое значение не может быть отрицательным.")
    for section in ("features", "techniques", "genomes"):
        for index, row in enumerate(getattr(snapshot, section)):
            if not row["name"]:
                add("required_field", f"{section}.{index}.name", "Необходимо название.")
    for section, key_fields, code in (
        ("techniques", ("kind", "name"), "duplicate_technique"),
        ("mission_statistics", ("rank",), "duplicate_mission_rank"),
        ("reputations", ("village",), "duplicate_reputation"),
        ("genomes", ("name",), "duplicate_genome"),
    ):
        seen = set()
        for index, row in enumerate(getattr(snapshot, section)):
            key = tuple(str(row[name]).casefold() for name in key_fields)
            if key in seen:
                add(code, f"{section}.{index}", "Запись повторяется; объедините или исправьте значения.")
            seen.add(key)
    for index, technique in enumerate(snapshot.techniques):
        if technique["kind"] not in ("combat", "social"):
            add("required_field", f"techniques.{index}.kind", "Укажите вид техники.")
        if for_approval and technique["status"] is None:
            add("required_field", f"techniques.{index}.status", "Укажите состояние изучения техники.")
        for name in (
            "training_posts",
            "activation_chakra_cost",
            "maintenance_chakra_cost",
            "chakra_control_required",
        ):
            value = technique[name]
            if value is not None and Decimal(str(value)) < 0:
                add("invalid_number", f"techniques.{index}.{name}", "Значение не может быть отрицательным.")
    items = {}
    for index, item in enumerate(snapshot.inventory):
        key = item["key"]
        if not key or key in items:
            add(
                "duplicate_item_key",
                f"inventory.{index}.key",
                "Идентификатор предмета отсутствует или повторяется.",
            )
        items[key] = item
        if not item["name"]:
            add("required_field", f"inventory.{index}.name", "Необходимо название предмета.")
        if item["quantity"] is not None and Decimal(item["quantity"]) <= 0:
            add("invalid_quantity", f"inventory.{index}.quantity", "Количество должно быть положительным.")
        if for_approval and item["quantity"] is None:
            add("required_field", f"inventory.{index}.quantity", "Укажите количество предметов.")
        if for_approval and item["location"] is None and not item["parent_key"]:
            add("required_field", f"inventory.{index}.location", "Укажите расположение предмета.")
        if item["equipment_slot"] is not None and (item["parent_key"] or item["location"] != "equipped"):
            add(
                "invalid_equipment_slot",
                f"inventory.{index}.equipment_slot",
                "Описание места ношения допустимо только для надетого предмета без родителя.",
            )
        for name in ("weight", "price_ryo", "capacity", "durability", "pack_size"):
            if item[name] is not None:
                number = Decimal(str(item[name]))
                if name in ("capacity", "pack_size") and number <= 0:
                    add("invalid_number", f"inventory.{index}.{name}", "Значение должно быть положительным.")
                elif number < 0:
                    add("invalid_number", f"inventory.{index}.{name}", "Значение не может быть отрицательным.")
                elif name == "durability" and number > 100:
                    add("invalid_number", f"inventory.{index}.{name}", "Прочность должна быть от 0 до 100.")
    for index, item in enumerate(snapshot.inventory):
        parent = item["parent_key"]
        if parent and parent not in items:
            add("unknown_parent", f"inventory.{index}.parent_key", "Контейнер не найден.")
        elif parent and snapshot.schema_version == 1 and items[parent]["is_container"] is not True:
            add(
                "invalid_parent",
                f"inventory.{index}.parent_key",
                "Родительский предмет не является контейнером.",
            )
        visited = {item["key"]}
        while parent and parent in items:
            if parent in visited:
                add("inventory_cycle", f"inventory.{index}.parent_key", "Вложенность предметов образует цикл.")
                break
            visited.add(parent)
            parent = items[parent]["parent_key"]
    for index, row in enumerate(snapshot.mission_statistics):
        if row["rank"] not in ("D", "C", "B", "A", "S"):
            add("invalid_rank", f"mission_statistics.{index}.rank", "Неизвестный ранг миссии.")
        for name in ("successes", "failures"):
            if row[name] is not None and row[name] < 0:
                add(
                    "invalid_number",
                    f"mission_statistics.{index}.{name}",
                    "Счётчик не может быть отрицательным.",
                )
    if snapshot.battle_statistics:
        for name, value in snapshot.battle_statistics.items():
            if value is not None and value < 0:
                add("invalid_number", f"battle_statistics.{name}", "Счётчик не может быть отрицательным.")
    if snapshot.schema_version == 2:
        issues.extend(
            ImportIssue(code, path, message, True)
            for code, path, message in inventory_issues(snapshot.inventory, snapshot.features, for_approval)
        )
    return tuple(issues)


def _representation_issues(snapshot: DossierSnapshot) -> tuple[ImportIssue, ...]:
    """Prevent PostgreSQL NUMERIC rounding and integer overflow before a decision."""
    decimal_fields = [
        ("profile.height_cm", snapshot.profile.get("height_cm"), 6, 2),
        ("profile.weight_kg", snapshot.profile.get("weight_kg"), 7, 3),
    ]
    integer_fields = [("profile.age", snapshot.profile.get("age"), 2**31 - 1)]
    for section, rows, names in (
        ("stats", snapshot.stats, ("base", "bonus", "temporary")),
        ("reputations", snapshot.reputations, ("value",)),
        ("techniques", snapshot.techniques, ("activation_chakra_cost", "maintenance_chakra_cost")),
        ("inventory", snapshot.inventory, ("quantity", "weight", "pack_size", "capacity")),
    ):
        for index, row in enumerate(rows):
            decimal_fields.extend((f"{section}.{index}.{name}", row[name], 12, 3) for name in names)
    for index, row in enumerate(snapshot.techniques):
        decimal_fields.append((f"techniques.{index}.chakra_control_required", row["chakra_control_required"], 4, 1))
        integer_fields.append((f"techniques.{index}.training_posts", row["training_posts"], 2**31 - 1))
    for index, row in enumerate(snapshot.inventory):
        decimal_fields.append((f"inventory.{index}.durability", row["durability"], 5, 2))
        if snapshot.schema_version == 2:
            decimal_fields.append((f"inventory.{index}.unit_weight", row["unit_weight"], 12, 3))
        integer_fields.append((f"inventory.{index}.price_ryo", row["price_ryo"], 2**63 - 1))
    integer_fields.extend(
        (f"battle_statistics.{name}", value, 2**31 - 1) for name, value in (snapshot.battle_statistics or {}).items()
    )
    for index, row in enumerate(snapshot.mission_statistics):
        integer_fields.extend(
            (f"mission_statistics.{index}.{name}", row[name], 2**31 - 1) for name in ("successes", "failures")
        )
    issues = []
    for path, value, precision, scale in decimal_fields:
        if value is None:
            continue
        if not _is_representable(value, precision, scale):
            issues.append(
                ImportIssue(
                    "unrepresentable_number",
                    path,
                    copy_text("dossiers.contracts._representation_issues.text_01", scale=scale),
                    True,
                )
            )
    for path, value, maximum in integer_fields:
        if value is not None and abs(value) > maximum:
            issues.append(
                ImportIssue(
                    "unrepresentable_number", path, copy_text("dossiers.contracts._representation_issues.text_02"), True
                )
            )
    return tuple(issues)


def _is_representable(value: str, precision: int, scale: int) -> bool:
    """Check whether a decimal fits the precision and scale of its target column."""
    number = Decimal(value)
    digits = number.as_tuple()
    excess = max(0, -digits.exponent - scale)
    return abs(number) < Decimal(10) ** (precision - scale) and not (excess and any(digits.digits[-excess:]))
