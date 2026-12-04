"""Validate the final projected inventory graph before previews and writes."""

from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.inventory.equipment import equipment_database_error, equipment_issues
from sw_bot.modules.inventory.equipment_catalog import equipment_definitions

RANKS = ("E", "D", "C", "B", "A", "S")


def invalid(message):
    """Raise a public validation error for an invalid projected inventory."""
    raise ApplicationValidationError(message)


def effective_profile(item, kind, fixed):
    """Use a catalog capability or the explicit personal sealing grant."""
    profile = item.get("container_profile")
    if profile and profile["storage_kind"] == kind:
        return {**profile, "capacity": item.get("capacity")}
    if kind == "sealing" and item.get("sealing_profile"):
        return {
            "storage_kind": "sealing",
            "capacity_unit": "weight",
            "projectiles_are_unbounded": False,
            **item["sealing_profile"],
        }
    if kind == "physical" and item.get("is_container") and not profile:
        return {
            "storage_kind": "physical",
            "capacity": item.get("capacity"),
            "capacity_unit": "weight",
            "capacity_mode": "unbounded" if item["inventory_item_id"] in fixed else "bounded",
            "compartment_count": 1,
            "allows_items": True,
            "allows_artifacts": False,
            "allows_remains": False,
            "allows_characters": False,
            "allows_techniques": False,
            "projectiles_are_unbounded": False,
            "max_occupants": None,
        }
    return None


def _decimal(value, message):
    """Read a required finite, nonnegative measurement used in load validation."""
    if value is None:
        invalid(message)
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        invalid(message)
    return value


def validate_graph(state):
    """Validate cumulative operations, including moves that free a later write-off."""
    items = {key: item for key, item in state["items"].items() if item.get("retired_at") is None}
    issues = equipment_issues(items.values(), state.get("equipment_definitions", state.get("templates", {})))
    if issues:
        invalid(issues[0][1])
    relations = state["relationships"]
    fixed = {row["inventory_item_id"] for name in ("puppets", "remains") for row in relations[name]}
    remains = {row["inventory_item_id"] for row in relations["remains"]}
    concrete = fixed | {row["inventory_item_id"] for row in relations["chakra_cores"]}
    children = defaultdict(list)
    for item in items.values():
        if item.get("parent_item_id") is not None:
            children[item["parent_item_id"]].append(item)
    passengers = defaultdict(list)
    for placement in relations["contained_characters"]:
        passengers[placement["container_item_id"]].append(placement)
    graph = {"children": children, "passengers": passengers, "fixed": fixed, "remains": remains}
    _validate_retirements(state, items, children, passengers)
    for item in items.values():
        quantity = _decimal(item["quantity"], "Количество предмета должно быть конечным положительным числом.")
        if quantity == 0:
            invalid("Количество предмета должно быть положительным.")
        singleton = any(
            item.get(name) for name in ("modifications", "sealing_profile", "mount_host", "sealed_technique")
        )
        singleton = (
            singleton
            or item["inventory_item_id"] in concrete
            or children[item["inventory_item_id"]]
            or passengers[item["inventory_item_id"]]
        )
        if singleton and quantity != 1:
            invalid("Модифицированный предмет, отдельный носитель или занятый контейнер должен иметь количество 1.")
        _validate_placement(item, items, fixed)
        _validate_depth(item, items)
        _validate_filling(item, children[item["inventory_item_id"]], passengers[item["inventory_item_id"]], fixed)
        for kind in ("physical", "sealing"):
            profile = effective_profile(item, kind, fixed)
            if profile is not None:
                _validate_capacity(item, profile, graph)
    _validate_receipts(items, relations)
    _validate_cycles(items, relations)


def _validate_retirements(state, active, children, passengers):
    """Prevent retiring a host or item while its active relationships still depend on it."""
    relations = state["relationships"]
    for item in state["items"].values():
        key = item["inventory_item_id"]
        if key in active:
            continue
        occupied = children[key] or passengers[key] or item.get("sealed_technique")
        occupied = occupied or any(
            key in (row["host_item_id"], row["component_item_id"]) for row in relations["mount_installations"]
        )
        occupied = occupied or any(
            key in (row["puppet_item_id"], row["component_item_id"]) for row in relations["puppet_installations"]
        )
        occupied = occupied or any(
            row["inventory_item_id"] == key
            for name in ("puppets", "chakra_cores", "remains")
            for row in relations[name]
        )
        if occupied:
            invalid("Нельзя списать занятый носитель: сначала явно извлеките содержимое и снимите установки.")


def _validate_placement(item, items, fixed):
    """Check the item's location or its compatibility with an existing parent."""
    parent_id, location = item.get("parent_item_id"), item.get("location")
    if parent_id is None:
        if (
            location not in {"carried", "equipped", "storage"}
            or item["placement_kind"] != "stored"
            or item.get("compartment_index") is not None
        ):
            invalid("Предмет вне контейнера должен иметь обычное место хранения.")
    else:
        parent = items.get(parent_id)
        if parent is None or parent["character_id"] != item["character_id"] or location is not None:
            invalid("Выберите действующий контейнер этого персонажа и уберите корневое место хранения.")
        if item["placement_kind"] != "mounted":
            profile = effective_profile(parent, "sealing" if item["placement_kind"] == "sealed" else "physical", fixed)
            if profile is None:
                invalid("Выбранный родитель не поддерживает этот способ размещения.")
    if item.get("equipment_slot") is not None and (parent_id is not None or location != "equipped"):
        invalid("Место экипировки допустимо только для надетого предмета вне контейнера.")
    if item.get("is_deployed") and (parent_id is not None or location != "carried"):
        invalid("Развёрнутый предмет должен находиться вне контейнера в переносимом снаряжении.")
    if item["placement_kind"] == "mounted" and item.get("compartment_index") is not None:
        invalid("Установленные компоненты используют точки установки вместо отсеков.")


def _validate_depth(item, items):
    """Reject a sealed item or technique nested through more than one sealed placement."""
    seen = set()
    current = item
    depth = int(bool(item.get("sealed_technique")))
    while current:
        key = current["inventory_item_id"]
        if key in seen:
            invalid("Размещение предметов образует цикл.")
        seen.add(key)
        depth += int(current["placement_kind"] == "sealed")
        if depth > 1:
            invalid("Глубина запечатывания не может превышать один уровень.")
        current = items.get(current.get("parent_item_id"))


def _validate_filling(item, children, passengers, fixed):
    """Validate a single-use filling's carrier, operation rank, and exclusive use of sealed space."""
    filling = item.get("sealed_technique")
    if not filling:
        return
    profile = effective_profile(item, "sealing", fixed)
    rank = filling["technique"].get("rank")
    maximum = profile.get("max_technique_rank") if profile else None
    prepared = filling.get("is_artisan_prepared") is True
    if prepared and (
        item.get("sealing_profile")
        or filling.get("source_feature_id")
        or Decimal(str(item["quantity"])) != 1
        or filling.get("sealed_by_ninjutsu") is None
        or rank not in RANKS
        or not (filling.get("sealed_by_character_id") or filling.get("sealed_by_label"))
        or not filling.get("sealing_technique")
    ):
        invalid(
            "Для готовой печати нужны создатель, его Ниндзюцу и техника запечатывания; личный профиль не используется."
        )
    if not prepared and (
        not profile
        or not profile.get("allows_techniques")
        or rank not in RANKS
        or maximum not in RANKS
        or RANKS.index(rank) > RANKS.index(maximum)
    ):
        invalid("Подготовленная техника не соответствует разрешениям или рангу носителя.")
    if any(child["placement_kind"] == "sealed" for child in children) or any(
        row["placement_kind"] == "sealed" for row in passengers
    ):
        invalid("Носитель подготовленной техники не может одновременно содержать запечатанный груз.")
    specialization = profile.get("technique_specialization") if profile and not prepared else None
    if specialization in {"attack", "defense"} and specialization != filling["technique"].get("technique_type"):
        invalid("Подготовленная техника не соответствует специализации носителя.")
    operation = filling.get("sealing_technique")
    if operation:
        if filling.get("sealing_technique_id") == filling.get("technique_id"):
            invalid("Полезная нагрузка не может быть собственной техникой запечатывания.")
        if operation.get("rank") not in RANKS or RANKS.index(operation["rank"]) < RANKS.index(rank):
            invalid("Ранг техники запечатывания не может быть ниже ранга полезной нагрузки.")


def _validate_receipts(items, relations):
    """Ensure active sealing and installation history matches the final parent relationships."""
    for name, parent_field, child_field in (
        ("sealed_items", "container_item_id", "item_id"),
        ("mount_installations", "host_item_id", "component_item_id"),
        ("puppet_installations", "puppet_item_id", "component_item_id"),
    ):
        for relation in relations[name]:
            child = items.get(relation[child_field])
            parent = items.get(relation[parent_field])
            expected_kind = "sealed" if name == "sealed_items" else "mounted"
            if (
                not child
                or not parent
                or child["parent_item_id"] != parent["inventory_item_id"]
                or child["placement_kind"] != expected_kind
            ):
                invalid("Размещение предмета не соответствует действующей истории установки или запечатывания.")


def _validate_cycles(items, relations):
    """Reject cycles across item placement, character inventory and containment links."""
    edges = {}
    for item in items.values():
        parent = item.get("parent_item_id")
        if parent is not None:
            edges[("item", item["inventory_item_id"])] = ("item", parent)
        elif item.get("location") in {"carried", "equipped"} and not item.get("is_deployed"):
            edges[("item", item["inventory_item_id"])] = ("character", item["character_id"])
    for placement in relations["contained_characters"]:
        edges[("character", placement["character_id"])] = ("item", placement["container_item_id"])
    for start in edges:
        visited = set()
        current = start
        while current in edges:
            if current in visited:
                invalid("Размещение снаряжения и персонажей образует физический цикл.")
            visited.add(current)
            current = edges[current]


def _item_load(item, sealing, graph):
    """Calculate validation weight for an item and its unsealed contents."""
    if item.get("is_puppet") or sealing and item["inventory_item_id"] in graph["fixed"]:
        return Decimal(100)
    load = _decimal(
        item.get("weight"), "Вес вложенного предмета неизвестен; подтвердите его в общем справочнике."
    ) * Decimal(item["quantity"])
    for child in graph["children"][item["inventory_item_id"]]:
        if child["placement_kind"] != "sealed":
            load += _item_load(child, sealing, graph)
    load += 100 * sum(row["placement_kind"] != "sealed" for row in graph["passengers"][item["inventory_item_id"]])
    return load


def _validate_capacity(item, profile, graph):
    """Validate weight, compartments and occupants using the effective storage profile."""
    placement = "sealed" if profile["storage_kind"] == "sealing" else "stored"
    cargo = [row for row in graph["children"][item["inventory_item_id"]] if row["placement_kind"] == placement]
    people = [row for row in graph["passengers"][item["inventory_item_id"]] if row["placement_kind"] == placement]
    count = profile.get("compartment_count", 1)
    totals = defaultdict(lambda: {"used": Decimal(0), "occupants": 0, "required": False})
    for row in cargo + people:
        compartment = row.get("compartment_index")
        if compartment is None and count > 1 or compartment is not None and not 1 <= compartment <= count:
            invalid("Для вложенного предмета укажите существующий отсек контейнера.")
    for child in cargo:
        compartment = child.get("compartment_index") or 1
        _validate_cargo(child, profile, graph["remains"])
        if child["inventory_item_id"] in graph["fixed"]:
            totals[compartment]["occupants"] += 1
        load = _cargo_load(child, profile, graph)
        if load is not None:
            totals[compartment]["required"] = True
            totals[compartment]["used"] += load
    for person in people:
        if not profile.get("allows_characters") or profile.get("capacity_unit", "weight") != "weight":
            invalid("Контейнер не допускает размещение персонажа.")
        compartment = person.get("compartment_index") or 1
        totals[compartment]["required"] = True
        totals[compartment]["used"] += 100
        totals[compartment]["occupants"] += 1
    for bucket in totals.values():
        if profile.get("max_occupants") is not None and bucket["occupants"] > profile["max_occupants"]:
            invalid("Превышено число мест для персонажей, останков или марионеток.")
        if profile.get("capacity_mode", "bounded") == "bounded" and bucket["required"]:
            capacity = _decimal(
                profile.get("capacity"), "Вместимость контейнера неизвестна; подтвердите её в справочнике."
            )
            if bucket["used"] > capacity:
                invalid("Превышена вместимость контейнера или его отсека.")


def _validate_cargo(child, profile, remains):
    """Check that a container permits the kind and placement of the proposed contents."""
    is_remains = child["inventory_item_id"] in remains
    if is_remains and not profile.get("allows_remains"):
        invalid("Контейнер не допускает останки.")
    sealing = profile["storage_kind"] == "sealing"
    artifact = sealing and child.get("is_artifact") is True
    if (
        artifact
        and not profile.get("allows_artifacts")
        or not is_remains
        and not artifact
        and not profile.get("allows_items", True)
    ):
        invalid("Контейнер не допускает этот вид груза.")
    if sealing and (child.get("container_profile") or {}).get("paper_grade") is not None:
        invalid("Нельзя запечатать носитель печати в другой носитель.")


def _cargo_load(child, profile, graph):
    """Convert cargo to the capacity unit enforced by its target profile."""
    factor = child.get("projectiles_per_unit")
    if profile.get("capacity_unit") == "projectile":
        factor = _decimal(factor, "Для боеприпасов не задан расход вместимости на один предмет в справочнике.")
        if factor == 0:
            invalid("Расход вместимости боеприпаса должен быть положительным.")
        return Decimal(child["quantity"]) * factor
    if profile.get("projectiles_are_unbounded") and factor is not None:
        _decimal(factor, "Расход вместимости боеприпаса некорректен.")
        return None
    if profile.get("capacity_mode", "bounded") == "bounded":
        return _item_load(child, profile["storage_kind"] == "sealing", graph)
    return None


async def validate_inventory_projection(context, changes=()):
    """Run only after all effect kinds have completed their ordered projections."""
    features = {
        change["effect"]["feature_id"]: change["after"]
        for change in changes
        if change["effect"]["kind"] == "feature" and change["effect"]["action"] != "add"
    }
    for key, state in context.projected.items():
        if isinstance(key, tuple) and key[0] == "inventory":
            state["equipment_definitions"] = await equipment_definitions(
                context.connection, list(state["templates"].values())
            )
            validate_graph(state)
            _validate_projected_features(state, features)


def _validate_projected_features(state, features):
    """Check that each personal sealing profile still has its granting feature."""
    for item in state["items"].values():
        if item.get("retired_at") is not None:
            continue
        for grant in (item.get("sealing_profile"), item.get("sealed_technique")):
            feature = features.get((grant or {}).get("source_feature_id"))
            if feature is not None and (not feature["is_active"] or feature["feature_type"] != "unique_talent"):
                invalid("Нельзя снять или заменить талант, разрешающий действующий профиль запечатывания.")


def raise_inventory_integrity_error(exc):
    """Translate PostgreSQL inventory guards without exposing internal SQL."""
    sqlstate = getattr(exc.orig, "sqlstate", None)
    if sqlstate not in {"P0001", "23514", "23503", "23505"}:
        raise exc
    message = equipment_database_error(exc.orig)
    if message:
        raise ApplicationValidationError(message) from exc
    raise ApplicationValidationError(
        copy_text("inventory.changes_validation.raise_inventory_integrity_error.text_01")
    ) from exc


async def validate_persisted_inventory(context):
    """Force structural guards before approval leaves the caller's transaction."""
    if context.connection.dialect.name != "postgresql" or not any(
        isinstance(key, tuple) and key[0] == "inventory" for key in context.projected
    ):
        return
    try:
        await context.connection.execute(sa.text("SELECT inventory.validate_structure()"))
        await context.connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
    except DBAPIError as exc:
        raise_inventory_integrity_error(exc)
