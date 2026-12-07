"""Typed, grouped field contracts shared by catalog editors and batch imports."""

import json
import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_stages import validate_stages
from sw_bot.modules.catalogs.equipment_stats import validate_equipped_stat_modifiers
from sw_bot.modules.catalogs.preparation_contract import ENUMS, POSITIVE
from sw_bot.modules.catalogs.technique_order import RANKS
from sw_bot.modules.catalogs.technique_rules import ACTIVATION_COSTS, ATTACK_SPEED_LABELS, normalize_combat_values
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS, validate_classification
from sw_bot.modules.inventory.equipment import GROUP_LABELS
from sw_bot.shared.text import uppercase_initial

MODELS = {
    "combat": db.CombatTechnique,
    "social": db.SocialTechnique,
    "item": db.ItemTemplate,
    "clan": db.Clan,
    "element": db.Element,
}
PROFILES = {"container_profile": db.ContainerProfile, "puppet_component_profile": db.PuppetComponentProfile}
EDITOR_HIDDEN = {
    "item": {
        "is_stackable",
        "base_template_id",
        "modifier_template_id",
        "modifier_kind",
        "slot_cost",
        "capacity_unit",
        "capacity_mode",
        "projectiles_per_unit",
        "projectiles_are_unbounded",
        "max_occupants",
        "supports_stasis",
        "agility_bonus",
        "melee_actions_bonus",
        "melee_actions",
        "immobilizes_when_deployed",
    },
    "combat": {"activation_cost_override", "maintenance_enabled", "access_reviewed"},
    "social": {"access_reviewed"},
    "element": {"is_active"},
}
PUPPET_MATERIALS = {
    "straw": "Солома",
    "wood": "Дерево",
    "reinforced_wood": "Укреплённое дерево",
    "light_steel": "Лёгкая сталь",
    "strong_steel": "Прочная сталь",
    "steel": "Сталь",
}
PUPPET_MOBILITY = {20: "Низкая", 40: "Средняя", 60: "Высокая"}
FIELD_HELP = {
    "activation_chakra_cost": "Заполняется по рангу. Очистите поле, чтобы вернуть расчёт по рангу.",
    "maintenance_chakra_cost": "Оставьте пустым для расчёта по правилам техники.",
    "capacity": "Предел веса содержимого в одном отсеке.",
    "compartment_count": "Сколько независимых отделений у контейнера. У каждого свой предел веса.",
    "paper_grade": "Размер бумажного носителя для запечатывания.",
    "units_per_installation": "Сколько экземпляров детали расходуется на одну установку.",
    "agility": "Уровень подвижности определяет ловкость и число действий ближнего боя.",
}
LABELS = {
    "catalog_kind": copy_text("item_proposal.catalog_kind"),
    "owner_user_id": copy_text("item_proposal.owner_label"),
    "additional_user_ids": "Другие владельцы уникального предмета",
    "is_wearable": copy_text("equipment.catalog.is_wearable"),
    "equipment_group": copy_text("equipment.catalog.group"),
    "name": copy_text("presentation.render_request.text_07"),
    "code": copy_text("admin_contract.LABELS.text_02"),
    "description": copy_text("village_management_fields.text_10"),
    "rank": copy_text("dossier_view._overview.text_03"),
    "technique_type": copy_text("form_common.text_23"),
    "technique_subtype": copy_text("admin_contract.LABELS.text_06"),
    "activation_chakra_cost": copy_text("admin_contract.LABELS.text_07"),
    "activation_cost_override": copy_text("admin_contract.LABELS.text_08"),
    "clan_id": copy_text("admin_contract.LABELS.text_09"),
    "owner_character_id": copy_text("admin_contract.LABELS.text_10"),
    "required_element_id": copy_text("admin_contract.LABELS.text_11"),
    "access_reviewed": copy_text("admin_contract.LABELS.text_12"),
    "maintenance_chakra_cost": copy_text("admin_contract.LABELS.text_13"),
    "maintenance_enabled": copy_text("admin_contract.LABELS.text_14"),
    "attack_speed": copy_text("presentation._modification_properties.text_02"),
    "bonuses": copy_text("admin_contract.LABELS.text_16"),
    "hidden_mechanics": "Скрытые механики",
    "has_chakra_control": copy_text("admin_contract.LABELS.text_17"),
    "base_template_id": copy_text("admin_contract.LABELS.text_18"),
    "modifier_template_id": copy_text("admin_contract.LABELS.text_19"),
    "modifier_kind": copy_text("admin_contract.LABELS.text_20"),
    "is_chakra_conductive": copy_text("admin_contract.LABELS.text_21"),
    "chakra_control_required": copy_text("admin_contract.LABELS.text_22"),
    "chakra_control_stat_id": copy_text("admin_contract.LABELS.text_23"),
    "author_character_id": copy_text("admin_contract.LABELS.text_24"),
    "category": copy_text("admin_contract.LABELS.text_25"),
    "is_basic": copy_text("form_common.text_13"),
    "weight": copy_text("admin_contract.LABELS.text_27"),
    "price_ryo": copy_text("presentation._inventory.append.text_06"),
    "pack_size": copy_text("admin_contract.LABELS.text_29"),
    "is_stackable": copy_text("admin_contract.LABELS.text_30"),
    "is_container": copy_text("display_values.text_07"),
    "capacity": copy_text("admin_contract.LABELS.text_32"),
    "sealing_size_class": copy_text("admin_contract.LABELS.text_33"),
    "is_artifact": copy_text("admin_contract.LABELS.text_34"),
    "projectiles_per_unit": copy_text("admin_contract.LABELS.text_35"),
    "weapon_class": copy_text("presentation._modification_properties.text_06"),
    "is_active": copy_text("admin_contract.LABELS.text_37"),
    "storage_kind": copy_text("admin_contract.LABELS.text_38"),
    "capacity_unit": copy_text("admin_contract.LABELS.text_39"),
    "capacity_mode": copy_text("admin_contract.LABELS.text_40"),
    "projectiles_are_unbounded": copy_text("admin_contract.LABELS.text_41"),
    "compartment_count": copy_text("admin_contract.LABELS.text_42"),
    "paper_grade": "Размер носителя печати",
    "allows_items": copy_text("admin_contract.LABELS.text_44"),
    "allows_artifacts": copy_text("admin_contract.LABELS.text_45"),
    "allows_characters": copy_text("admin_contract.LABELS.text_46"),
    "allows_remains": copy_text("admin_contract.LABELS.text_47"),
    "allows_techniques": copy_text("admin_contract.LABELS.text_48"),
    "supports_stasis": copy_text("admin_contract.LABELS.text_49"),
    "is_prepared": copy_text("admin_contract.LABELS.text_50"),
    "max_technique_rank": copy_text("admin_contract.LABELS.text_51"),
    "technique_specialization": copy_text("admin_contract.LABELS.text_52"),
    "can_cut": copy_text("admin_contract.LABELS.text_53"),
    "max_occupants": copy_text("admin_contract.LABELS.text_54"),
    "rule_code": copy_text("admin_contract.LABELS.text_55"),
    "component_kind": copy_text("admin_contract.LABELS.text_56"),
    "slot_cost": copy_text("presentation._modification_properties.text_09"),
    "units_per_installation": copy_text("admin_contract.LABELS.text_58"),
    "mount_scope": copy_text("presentation._modification_properties.text_01"),
    "material_code": copy_text("admin_contract.LABELS.text_60"),
    "armor_points": copy_text("presentation._modification_properties.text_07"),
    "equipped_stat_modifiers": copy_text("admin_contract.LABELS.text_62"),
    "agility": copy_text("display_values.text_29"),
    "melee_actions": copy_text("admin_contract.LABELS.text_64"),
    "agility_bonus": copy_text("admin_contract.LABELS.text_65"),
    "melee_actions_bonus": copy_text("admin_contract.LABELS.text_66"),
    "max_per_puppet": copy_text("admin_contract.LABELS.text_67"),
    "requires_component_template_id": copy_text("admin_contract.LABELS.text_68"),
    "requires_matching_body_material": copy_text("admin_contract.LABELS.text_69"),
    "projectile_speed": copy_text("admin_contract.LABELS.text_70"),
    "immobilizes_when_deployed": copy_text("admin_contract.LABELS.text_71"),
    "village_id": copy_text("admin_contract.LABELS.text_72"),
    "kind": copy_text("review_catalogs._choice_reference_match.text_13"),
    "affiliation_kind": copy_text("admin_contract.LABELS.text_74"),
    "role_capacity": "Лимит персонажей в роли",
    "abilities": copy_text("admin_contract.LABELS.text_75"),
    "related_elements": copy_text("admin_contract.LABELS.text_76"),
    "source_url": copy_text("admin_contract.LABELS.text_77"),
    "source_sha256": copy_text("admin_contract.LABELS.text_78"),
    "is_dojutsu": copy_text("admin_contract.LABELS.text_79"),
    "stages": copy_text("admin_contract.LABELS.text_80"),
}
CHOICE_LABELS = {
    "unique": copy_text("item_proposal.unique"),
    "special_order": copy_text("item_proposal.special_order"),
    "standard": copy_text("item_proposal.standard"),
    "attack": copy_text("admin_contract.CHOICE_LABELS.text_01"),
    "defense": copy_text("admin_contract.CHOICE_LABELS.text_02"),
    "support": copy_text("admin_contract.CHOICE_LABELS.text_03"),
    "special": copy_text("admin_contract.CHOICE_LABELS.text_04"),
    "weapon": copy_text("display_values.text_01"),
    "ammo": copy_text("display_values.text_02"),
    "armor": copy_text("display_values.text_03"),
    "clothing": copy_text("display_values.text_04"),
    "medicine": copy_text("display_values.text_05"),
    "tool": copy_text("display_values.text_06"),
    "container": copy_text("admin_contract.CHOICE_LABELS.text_11"),
    "scroll": copy_text("admin_contract.CHOICE_LABELS.text_12"),
    "fuinjutsu": copy_text("display_values.text_09"),
    "materials": "Материалы",
    "other": copy_text("presentation.text_42"),
    "tactical": copy_text("admin_contract.CHOICE_LABELS.text_15"),
    "flexible": copy_text("admin_contract.CHOICE_LABELS.text_16"),
    "physical": copy_text("display_values.text_11"),
    "sealing": copy_text("display_values.text_12"),
    "weight": copy_text("display_values.text_13"),
    "projectile": copy_text("display_values.text_14"),
    "bounded": copy_text("presentation.text_69"),
    "unbounded": copy_text("presentation.text_70"),
    "sheet": copy_text("admin_contract.CHOICE_LABELS.text_23"),
    "medium": copy_text("presentation.text_66"),
    "large": copy_text("display_values.text_37"),
    "small": copy_text("display_values.text_35"),
    "regular": copy_text("display_values.text_36"),
    "huge": copy_text("display_values.text_37"),
    "medical": copy_text("admin_contract.CHOICE_LABELS.text_28"),
    "sensory": copy_text("admin_contract.CHOICE_LABELS.text_29"),
    "body": copy_text("display_values.text_26"),
    "mobility": copy_text("display_values.text_29"),
    "mobility_upgrade": copy_text("display_values.text_30"),
    "mechanism": copy_text("display_values.text_31"),
    "chakra_core": copy_text("display_values.text_32"),
    "extra_limb": copy_text("display_values.text_33"),
    "any": copy_text("display_values.text_34"),
    "limb": copy_text("display_values.text_28"),
    "clan": copy_text("display_values.text_38"),
    "family": copy_text("display_values.text_39"),
    "cult": copy_text("display_values.text_40"),
    "community": copy_text("display_values.text_41"),
    "none": copy_text("display_values.text_75"),
    "role": copy_text("display_values.affiliation_role"),
    "simple_chakra": copy_text("admin_contract.CHOICE_LABELS.text_43"),
    "yin": copy_text("display_values.text_16"),
    "yang": copy_text("display_values.text_17"),
    "basic_element": copy_text("display_values.text_18"),
    "kekkei_genkai": copy_text("display_values.text_19"),
}


def catalog_model(kind):
    """Restrict direct administration to explicitly supported shared catalogs."""
    if kind not in MODELS:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract.catalog_model.text_01"))
    return MODELS[kind]


def uses_legacy_capacity(profile):
    """Identify stored profiles whose capacity is expressed in legacy rules."""
    return bool(profile) and (
        profile["capacity_unit"] != "weight"
        or profile["capacity_mode"] != "bounded"
        or profile["projectiles_are_unbounded"]
    )


def normalize_editor_storage(values, before):
    """Use a finite weight limit for new or reconfigured catalog containers."""
    fields = values.get("fields") or {}
    if before is not None and "container_profile" not in values and not {"is_container", "capacity"} & fields.keys():
        return values
    old_fields = (before or {}).get("fields", {})
    old_profile = (before or {}).get("container_profile")
    profile = values.get("container_profile", old_profile)
    effective = {**(old_profile or {}), **profile} if profile is not None else {}
    if not fields.get("is_container", old_fields.get("is_container")):
        return values
    if uses_legacy_capacity(old_profile) and "capacity" not in fields:
        raise ApplicationValidationError("Укажи новый предел веса содержимого для этого контейнера.")
    capacity = fields.get("capacity", old_fields.get("capacity"))
    if capacity is None and effective.get("allows_items", True):
        raise ApplicationValidationError("Укажи вместимость контейнера в единицах веса.")
    if profile is not None:
        storage = {
            **(values.get("container_profile") or {}),
            "capacity_unit": "weight",
            "capacity_mode": "bounded",
            "projectiles_are_unbounded": False,
        }
        if effective.get("storage_kind") == "physical":
            storage["paper_grade"] = None
        values = {
            **values,
            "container_profile": storage,
        }
    return values


REFERENCE_FIELDS = {
    "owner_user_id": "item_owner",
    "additional_user_ids": "item_owner",
    "author_character_id": "author",
    "owner_character_id": "author",
    "clan_id": "clan",
    "required_element_id": "element",
    "requires_component_template_id": "item",
    "village_id": "village",
    "base_template_id": "item",
    "modifier_template_id": "item",
    "chakra_control_stat_id": "chakra_control",
}
EDITOR_CHOICES = {
    "attack_speed": ATTACK_SPEED_LABELS,
    "catalog_kind": ("standard", "special_order", "unique"),
    "modifier_kind": ("poison", "explosive_tag"),
    "affiliation_kind": ("clan", "family", "cult", "community", "none", "role"),
    "technique_subtype": SUBTYPE_LABELS,
}
CHOICE_LABELS_BY_FIELD = {
    "sealing_size_class": {
        "small": copy_text("display_values.text_35"),
        "regular": copy_text("display_values.text_36"),
        "large": copy_text("display_values.text_73"),
        "huge": copy_text("display_values.text_37"),
    },
    "equipment_group": GROUP_LABELS,
    "attack_speed": ATTACK_SPEED_LABELS,
    "modifier_kind": {"poison": "Яд", "explosive_tag": "Взрывная печать"},
    "technique_subtype": SUBTYPE_LABELS,
    "material_code": PUPPET_MATERIALS,
    "agility": PUPPET_MOBILITY,
}
FIELD_GROUPS = {
    "weight": "Вес и стоимость",
    "price_ryo": "Вес и стоимость",
    "pack_size": "Вес и стоимость",
    "projectiles_per_unit": "Вес и стоимость",
    "abilities": "Способности и источник",
    "related_elements": "Способности и источник",
    "source_url": "Способности и источник",
    "source_sha256": "Способности и источник",
    "description": "Описание и бонусы",
    "bonuses": "Описание и бонусы",
    "hidden_mechanics": "Описание и бонусы",
    "equipped_stat_modifiers": "Описание и бонусы",
}


def field_specs(kind, *, include_internal=False):
    """Describe editable columns and keep equipment fields beside their category."""
    result = [
        _field_spec(kind, prefix, column, include_internal)
        for prefix, model in _catalog_groups(kind)
        for column in model.__table__.columns
        if _is_editable_column(kind, column, include_internal)
    ]
    if kind == "item":
        for name in ("armor_points", "weapon_class"):
            position = next(index for index, spec in enumerate(result) if spec["path"] == f"fields.{name}")
            spec = result.pop(position)
            category = next(index for index, field in enumerate(result) if field["path"] == "fields.category")
            result.insert(category + 1, spec)
    return result


def _catalog_groups(kind):
    """Pair each editable record group with its ORM model."""
    groups = [("fields", catalog_model(kind))]
    if kind == "item":
        groups.extend(PROFILES.items())
    return groups


def _is_editable_column(kind, column, include_internal):
    """Keep persistence fields private and hide legacy editor controls."""
    if column.primary_key or column.name in {"created_at", "updated_at"}:
        return False
    if include_internal:
        return True
    name = column.name
    hidden_source = kind in {"clan", "element"} and name in {
        "abilities",
        "related_elements",
        "source_url",
        "source_sha256",
    }
    return (
        name not in {"maintenance_cost_override", "chakra_control_required"}
        and name not in EDITOR_HIDDEN.get(kind, ())
        and not hidden_source
    )


def _field_spec(kind, prefix, column, include_internal):
    """Combine column metadata with the configured controls and labels."""
    name = column.name
    choices = _editor_choices(prefix, column, include_internal)
    reference_kind = REFERENCE_FIELDS.get(name)
    return {
        "path": f"{prefix}.{name}",
        "label": LABELS.get(name, name),
        "group": _field_group(kind, prefix, name),
        "type": _editor_value_type(column, choices, reference_kind, include_internal),
        "nullable": column.nullable,
        "reference_kind": reference_kind,
        "choices": [{"value": value, "label": _choice_label(name, value)} for value in choices],
        "readonly": include_internal and kind == "combat" and name == "activation_chakra_cost",
        **({"help": FIELD_HELP[name]} if name in FIELD_HELP else {}),
        **({"rank_defaults": ACTIVATION_COSTS} if name == "activation_chakra_cost" else {}),
    }


def _editor_choices(prefix, column, include_internal):
    """Return canonical option values in the order expected by the editor."""
    name = column.name
    choices = EDITOR_CHOICES.get(name) or getattr(column.type, "enums", None) or ENUMS.get(name)
    if not include_internal and prefix == "puppet_component_profile":
        choices = {"material_code": PUPPET_MATERIALS, "agility": PUPPET_MOBILITY}.get(name, choices)
    if name in {"rank", "max_technique_rank"}:
        return [rank for rank in RANKS if rank in (choices or ())]
    return sorted(choices or ())


# pylint: disable-next=too-many-return-statements
def _editor_value_type(column, choices, reference_kind, include_internal):
    """Resolve special controls before falling back to the SQL column type."""
    if column.name == "additional_user_ids":
        return "owner_users"
    if reference_kind:
        return "reference"
    if column.name == "equipped_stat_modifiers":
        return "equipment_stats"
    if column.name == "stages" and not include_internal:
        return "stage_text"
    if choices and column.name != "agility":
        return "enum"
    for sql_type, value_type in (
        (sa.Boolean, "boolean"),
        (sa.Integer, "integer"),
        (sa.Numeric, "decimal"),
        (sa.JSON, "json"),
    ):
        if isinstance(column.type, sql_type):
            return value_type
    return "text"


def _field_group(kind, prefix, name):
    """Return the editor section that owns a column."""
    if kind == "combat":
        if name in {"clan_id", "required_element_id", "access_reviewed", "owner_character_id"}:
            return "Доступ к изучению"
        if name == "activation_cost_override":
            return "Стоимость активации"
    profiles = {
        "container_profile": "Хранение и запечатывание",
        "puppet_component_profile": "Марионетки и механизмы",
    }
    return profiles.get(prefix, FIELD_GROUPS.get(name, "Основные параметры"))


def _choice_label(field, value):
    """Render a catalog choice using the option's configured display label."""
    labels = CHOICE_LABELS_BY_FIELD.get(field, CHOICE_LABELS)
    if field in {"material_code", "agility"} or labels is CHOICE_LABELS:
        return labels.get(value, value)
    return labels[value]


def _default(column):
    """Return the initial value for an omitted field of a new definition."""
    if column.server_default is None:
        return None
    value = str(column.server_default.arg).replace("::jsonb", "").strip("'")
    return {"true": True, "false": False, "1": 1, "[]": []}.get(value, value)


def normalize_definition(kind, values, *, before=None):
    """Validate complete aggregates while retaining unspecified fields on an update."""
    if not isinstance(values, dict) or set(values) - {"fields", *PROFILES}:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract.normalize_definition.text_01"))
    if kind != "item" and set(values) - {"fields"}:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract.normalize_definition.text_02"))
    groups = _catalog_groups(kind)
    result = deepcopy(before or {})
    for prefix, model in groups:
        supplied = values.get(prefix, ...)
        if prefix != "fields" and supplied is None:
            result[prefix] = None
            continue
        if prefix != "fields" and supplied is ... and not result.get(prefix):
            result[prefix] = None
            continue
        supplied = {} if supplied is ... else supplied
        if not isinstance(supplied, dict):
            raise ApplicationValidationError(
                copy_text("catalogs.admin_contract.normalize_definition.text_03", prefix=prefix)
            )
        columns = {
            col.name: col
            for col in model.__table__.columns
            if not col.primary_key and col.name not in {"created_at", "updated_at"}
        }
        if set(supplied) - columns.keys():
            raise ApplicationValidationError(
                copy_text(
                    "catalogs.admin_contract.normalize_definition.text_04",
                    prefix=prefix,
                    value=", ".join(sorted(set(supplied) - columns.keys())),
                )
            )
        current = {**(result.get(prefix) or {}), **supplied}
        if kind == "combat" and prefix == "fields":
            current = _combat_fields(current, supplied, columns)
        if prefix == "puppet_component_profile":
            _puppet_defaults(current, supplied, is_new=not result.get(prefix))
        if prefix == "fields" and "code" in columns and not current.get("code"):
            current["code"] = f"admin_{uuid4().hex[:24]}"
        normalized = {}
        for name, column in columns.items():
            value = current.get(name, _default(column))
            normalized[name] = _typed_value(column, value, f"{prefix}.{name}")
        if kind in {"combat", "social"} and prefix == "fields" and normalized.get("description"):
            normalized["description"] = uppercase_initial(normalized["description"])
        result[prefix] = normalized
    _cross_validate(kind, result)
    return result


def _puppet_defaults(current, supplied, *, is_new):
    """Derive mobility slot costs and seed new upgrades with neutral defaults."""
    component_kind = current.get("component_kind")
    if component_kind == "mobility" and "agility" in supplied and "melee_actions" not in supplied:
        actions = {str(value): value // 20 for value in PUPPET_MOBILITY}.get(str(supplied["agility"]))
        current["melee_actions"] = actions
        if "slot_cost" not in supplied and actions is not None:
            current["slot_cost"] = actions
    current.setdefault("slot_cost", 1)
    if component_kind == "mobility_upgrade" and is_new:
        current.setdefault("agility_bonus", 20)
        current.setdefault("melee_actions_bonus", 1)


def _combat_fields(current, supplied, columns):
    """Validate supplied costs before deriving activation and recording manual upkeep."""
    for cost in ("activation_chakra_cost", "maintenance_chakra_cost"):
        if supplied.get(cost) is not None:
            _typed_value(columns[cost], supplied[cost], f"fields.{cost}")
    if "maintenance_chakra_cost" in supplied and "maintenance_cost_override" not in supplied:
        current["maintenance_cost_override"] = supplied["maintenance_chakra_cost"]
    if "activation_chakra_cost" in supplied and "activation_cost_override" not in supplied:
        current["activation_cost_override"] = supplied["activation_chakra_cost"]
    try:
        return normalize_combat_values(current)
    except ValueError as exc:
        raise ApplicationValidationError(str(exc)) from exc


def _typed_value(column, value, path):
    """Reject lossy numeric conversion and malformed primitive input before SQL."""
    if value is None:
        if not column.nullable:
            raise ApplicationValidationError(
                copy_text(
                    "catalogs.admin_contract._typed_value.text_01",
                    path=path,
                    value=LABELS.get(column.name, column.name).lower(),
                )
            )
        return None
    if column.name == "equipped_stat_modifiers":
        try:
            return validate_equipped_stat_modifiers(value)
        except ValueError as exc:
            raise ApplicationValidationError(f"{LABELS[column.name]}: {exc}") from exc
    if isinstance(column.type, sa.Boolean):
        if not isinstance(value, bool):
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._typed_value.text_02", path=path))
        return value
    for sql_type, parse in ((sa.Numeric, _decimal_value), (sa.Integer, _integer_value), (sa.JSON, _json_value)):
        if isinstance(column.type, sql_type):
            return parse(column, value, path)
    return _text_value(column, value, path)


def _decimal_value(column, value, path):
    """Accept only exact, finite values representable by the persisted numeric type."""
    try:
        number = Decimal(str(value))
        scale = Decimal(1).scaleb(-column.type.scale)
        valid = not isinstance(value, bool) and number.is_finite() and number >= 0
        valid = (
            valid
            and number < Decimal(10) ** (column.type.precision - column.type.scale)
            and number == number.quantize(scale)
        )
    except (InvalidOperation, ValueError, TypeError):
        valid = False
    if not valid or (column.name in POSITIVE and number <= 0):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._decimal_value.text_01", path=path))
    return format(number.normalize(), "f")


def _integer_value(column, value, path):
    """Honor PostgreSQL integer widths as well as domain positivity requirements."""
    maximum = (
        2**63 - 1
        if isinstance(column.type, sa.BigInteger)
        else 2**15 - 1 if isinstance(column.type, sa.SmallInteger) else 2**31 - 1
    )
    try:
        number = Decimal(str(value))
        valid = (
            not isinstance(value, bool)
            and number.is_finite()
            and number == number.to_integral_value()
            and 0 <= number <= maximum
        )
    except (InvalidOperation, ValueError, TypeError):
        valid = False
    if not valid or (column.name in POSITIVE and number <= 0) or (column.foreign_keys and number <= 0):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._integer_value.text_01", path=path))
    return int(number)


def _json_value(column, value, path):
    """Preserve structured source metadata without accepting lossy or invalid JSON."""
    if not isinstance(value, list) or len(value) > 500:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._json_value.text_01", path=path))
    if column.name == "additional_user_ids" and (
        any(
            not isinstance(item, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", item) or int(item) >= 2**63
            for item in value
        )
        or len(set(value)) != len(value)
    ):
        raise ApplicationValidationError("Выберите владельцев из списка без повторений.")
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
        if json.loads(encoded) != value:
            raise ValueError("JSON round trip changes the supplied value.")
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._json_value.text_02", path=path)) from exc
    if column.name == "abilities" and any(
        not isinstance(item, dict)
        or not isinstance(item.get("name"), str)
        or not isinstance(item.get("description"), str)
        for item in value
    ):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._json_value.text_03", path=path))
    return deepcopy(value)


def _text_value(column, value, path):
    """Validate names, enum values and provenance strings without changing prose."""
    if not isinstance(value, str) or (column.type.length and len(value) > column.type.length):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._text_value.text_01", path=path))
    if column.name == "hidden_mechanics":
        return value.strip() or None
    if column.name not in {"description", "bonuses"}:
        value = value.strip()
    if not value and not column.nullable:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._text_value.text_02", path=path))
    if getattr(column.type, "enums", None) and value not in column.type.enums:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._text_value.text_03", path=path))
    if column.name in ENUMS and value not in ENUMS[column.name]:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._text_value.text_04", path=path))
    if column.name == "source_sha256" and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._text_value.text_05", path=path))
    return value


def _cross_validate(kind, values):
    """Check rules that depend on multiple fields of a single catalog definition."""
    fields = values["fields"]
    if kind == "element":
        if fields["hidden_mechanics"] and fields["kind"] != "kekkei_genkai" and not fields["is_dojutsu"]:
            raise ApplicationValidationError("Скрытые механики доступны только для ККГ и додзюцу.")
        if fields["is_dojutsu"] or fields["code"] == "sakon_ukon":
            fields["has_chakra_control"] = False
        try:
            validate_stages(fields["stages"])
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
        if fields["is_dojutsu"] and fields["kind"] != "kekkei_genkai":
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._cross_validate.text_01"))
    if kind == "combat":
        try:
            validate_classification(fields.get("technique_type"), fields.get("technique_subtype"))
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
    if kind != "item":
        return
    _validate_item(values)


# pylint: disable-next=too-many-branches
def _validate_item(values):
    """Keep storage capabilities consistent with the template and one another."""
    fields = values["fields"]
    if fields["catalog_kind"] not in {"standard", "special_order", "unique"}:
        raise ApplicationValidationError(copy_text("item_proposal.kind_required"))
    if (fields["catalog_kind"] == "unique") != (fields["owner_user_id"] is not None):
        raise ApplicationValidationError(copy_text("item_proposal.owner_required"))
    if fields["catalog_kind"] != "unique" and fields["additional_user_ids"]:
        raise ApplicationValidationError("Дополнительные владельцы доступны только уникальному предмету.")
    if fields["owner_user_id"] is not None and str(fields["owner_user_id"]) in fields["additional_user_ids"]:
        raise ApplicationValidationError("Основной владелец уже выбран.")
    if (fields["modifier_template_id"] is None) != (fields["modifier_kind"] is None):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_01"))
    if fields["modifier_template_id"] is not None and fields["base_template_id"] is None:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_02"))
    container = values.get("container_profile")
    if not fields["is_container"] and (fields["capacity"] is not None or container is not None):
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_03"))
    if fields["capacity"] is not None and Decimal(fields["capacity"]) <= 0:
        raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_04"))
    if container:
        if (container["storage_kind"] == "sealing") != (container["paper_grade"] is not None):
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_05"))
        if container["is_prepared"] and container["storage_kind"] != "sealing":
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_06"))
        if (container["max_technique_rank"] or container["technique_specialization"]) and not container[
            "allows_techniques"
        ]:
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_07"))
        if container["supports_stasis"] and not container["allows_characters"]:
            raise ApplicationValidationError(copy_text("catalogs.admin_contract._validate_item.text_08"))
