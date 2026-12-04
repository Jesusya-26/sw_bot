"""Semantic validation for typed inventory proposals, independent of database IDs."""

from decimal import Decimal

RANKS = ("E", "D", "C", "B", "A", "S")
PROFILE_REQUIRED = (
    "source_feature_key",
    "allowed_character",
    "carrier_size_class",
    "equivalent_paper_grade",
    "capacity_mode",
    "compartment_count",
    "allows_items",
    "allows_artifacts",
    "allows_characters",
    "allows_remains",
    "allows_techniques",
    "supports_stasis",
)


def inventory_issues(inventory, features, for_approval):
    """Yield actionable errors without granting capabilities from names or free text."""
    items = {item["key"]: item for item in inventory}
    parents = {item["parent_key"] for item in inventory}
    sealed_parents = {item["parent_key"] for item in inventory if item.get("placement_kind") == "sealed"}
    feature_keys = set()
    features_by_key = {feature.get("key"): feature for feature in features}
    for index, feature in enumerate(features):
        key = feature.get("key")
        if not key or key in feature_keys:
            yield "invalid_feature_key", f"features.{index}.key", "Ключ особенности отсутствует или повторяется."
        feature_keys.add(key)
    for index, item in enumerate(inventory):
        path = f"inventory.{index}"
        if item.get("unit_weight") is not None and Decimal(item["unit_weight"]) < 0:
            yield "invalid_number", f"{path}.unit_weight", "Вес экземпляра не может быть отрицательным."
        yield from _placement_issues(item, items, path, for_approval)
        host = item.get("mount_host")
        profile = item.get("sealing_profile")
        filling = item.get("sealed_technique")
        if host or item["key"] in parents:
            if item["quantity"] is not None and Decimal(item["quantity"]) != 1:
                yield (
                    "concrete_item_required",
                    f"{path}.quantity",
                    "Носитель, контейнер или точка установки должны быть отдельным предметом.",
                )
        elif (profile or filling) and item["quantity"] is not None:
            if Decimal(item["quantity"]) % 1:
                yield "invalid_quantity", f"{path}.quantity", "Количество отдельных носителей должно быть целым."
        if host:
            yield from _host_issues(host, path, for_approval)
        if profile:
            yield from _profile_issues(profile, path, feature_keys, for_approval)
        if filling:
            yield from _filling_issues(filling, profile, path, features_by_key, for_approval)
            if any(mod["modification_type"] == "craft" for mod in item["modifications"]):
                yield (
                    "craft_sealed_technique_conflict",
                    f"{path}.sealed_technique",
                    "Предмет содержит постоянную ремесленную технику и одноразовую запечатанную технику. "
                    "Выберите один вариант: удалите запечатанную технику или ремесленную модификацию.",
                )
            if item["key"] in sealed_parents:
                yield (
                    "exclusive_filling",
                    f"{path}.sealed_technique",
                    "Нельзя одновременно запечатать снаряжение и технику в один носитель.",
                )


def _placement_issues(item, items, path, for_approval):
    """Check parent compatibility, compartment selection and sealing depth."""
    parent = items.get(item["parent_key"])
    placement = item.get("placement_kind")
    if parent:
        if placement is None and for_approval:
            yield "required_field", f"{path}.placement_kind", "Укажите способ размещения предмета."
        if placement == "mounted":
            valid = parent.get("mount_host") is not None
        elif placement == "sealed":
            valid = parent.get("sealing_profile") is not None or parent["is_container"] is True
        else:
            valid = parent["is_container"] is True
        if not valid:
            yield "invalid_parent", f"{path}.parent_key", "Родитель не поддерживает выбранный способ размещения."
    elif not item["parent_key"] and placement is not None:
        yield "invalid_placement", f"{path}.placement_kind", "Способ вложенного размещения требует родителя."
    if item.get("compartment_index") is not None and (not 0 < item["compartment_index"] <= 2**31 - 1 or not parent):
        yield (
            "invalid_compartment",
            f"{path}.compartment_index",
            "Укажите положительный отсек существующего контейнера.",
        )
    sealed_depth = int(placement == "sealed") + int(item.get("sealed_technique") is not None)
    seen = {item["key"]}
    while parent and parent["key"] not in seen:
        seen.add(parent["key"])
        sealed_depth += int(parent.get("placement_kind") == "sealed")
        parent = items.get(parent["parent_key"])
    if sealed_depth > 1:
        yield "sealing_depth", f"{path}.parent_key", "Глубина запечатывания не может превышать один уровень."


def _host_issues(host, path, for_approval):
    """Check that an installation host describes a supported part and slot count."""
    path = f"{path}.mount_host"
    for field in ("slot_capacity", "part_kind"):
        if host[field] is None and for_approval:
            yield "required_field", f"{path}.{field}", "Заполните параметры точки установки."
    if host["slot_capacity"] is not None and not 0 < host["slot_capacity"] <= 2**31 - 1:
        yield "invalid_number", f"{path}.slot_capacity", "Количество слотов должно быть положительным."


def _profile_issues(profile, path, feature_keys, for_approval):
    """Check personal sealing permissions, talent provenance and the equipment sealing operation."""
    path = f"{path}.sealing_profile"
    if for_approval:
        for field in PROFILE_REQUIRED:
            if profile[field] is None:
                yield "required_field", f"{path}.{field}", "Параметр личного запечатывания требует подтверждения."
    feature = profile["source_feature_key"]
    if feature is not None and feature not in feature_keys:
        yield "unknown_feature", f"{path}.source_feature_key", "Исходная особенность не найдена."
    yield from _capacity_issues(profile, path, for_approval)
    if profile["supports_stasis"] and profile["allows_characters"] is not True:
        yield "invalid_permission", f"{path}.supports_stasis", "Стазис требует разрешения на живых персонажей."
    if (profile["max_technique_rank"] or profile["technique_specialization"]) and profile[
        "allows_techniques"
    ] is not True:
        yield (
            "invalid_permission",
            f"{path}.allows_techniques",
            "Предел ранга и специализация требуют разрешения на техники.",
        )
    if profile["allows_techniques"] is True and profile["max_technique_rank"] is None and for_approval:
        yield "required_field", f"{path}.max_technique_rank", "Укажите предел ранга запечатываемой техники."
    operation = profile["sealing_technique"]
    if (
        operation is None
        and for_approval
        and any(
            profile[field] is True
            for field in ("allows_items", "allows_artifacts", "allows_characters", "allows_remains")
        )
    ):
        yield (
            "required_field",
            f"{path}.sealing_technique",
            "Укажите технику запечатывания снаряжения: личный талант не заменяет эту технику.",
        )
    if operation is not None:
        yield from _reference_issues(operation, f"{path}.sealing_technique", for_approval)


def _capacity_issues(profile, path, for_approval):
    """Check capacity and occupant limits without filling in unknown source values."""
    capacity, mode = profile["capacity"], profile["capacity_mode"]
    if capacity is not None and (Decimal(capacity) <= 0 or not _fits_decimal(capacity)):
        yield (
            "invalid_number",
            f"{path}.capacity",
            "Вместимость должна быть положительным числом с точностью до трёх знаков.",
        )
    equipment_targets = any(
        profile[field] for field in ("allows_items", "allows_artifacts", "allows_characters", "allows_remains")
    )
    if mode == "bounded" and capacity is None and equipment_targets and for_approval:
        yield "required_field", f"{path}.capacity", "Укажите ограниченную вместимость."
    if mode == "unbounded" and capacity is not None:
        yield "invalid_capacity", f"{path}.capacity", "Неограниченный профиль не содержит числовой вместимости."
    for field in ("compartment_count", "max_occupants"):
        if profile[field] is not None and not 0 < profile[field] <= 2**31 - 1:
            yield "invalid_number", f"{path}.{field}", "Укажите положительное целое число."


def _filling_issues(filling, profile, path, features, for_approval):
    """Check payload references and the applicable personal or artisan sealing rules."""
    path = f"{path}.sealed_technique"
    technique = filling["technique"]
    if technique is None:
        if for_approval:
            yield "required_field", f"{path}.technique", "Укажите запечатанную технику."
        return
    yield from _reference_issues(technique, f"{path}.technique", for_approval)
    feature_key = filling["source_feature_key"]
    prepared = filling.get("is_artisan_prepared") is True
    if prepared:
        if profile is not None or feature_key is not None:
            yield (
                "sealing_conflict",
                f"{path}.is_artisan_prepared",
                "Выберите один способ: готовая печать ремесленника или личное запечатывание.",
            )
        if not filling["sealed_by"] and for_approval:
            yield (
                "required_field",
                f"{path}.sealed_by",
                "Укажите создателя готовой печати и его Ниндзюцу на момент создания: Моеру (Нин=3).",
            )
    if feature_key is not None:
        feature = features.get(feature_key)
        if feature is None:
            yield "unknown_feature", f"{path}.source_feature_key", "Талант, разрешающий запечатывание, не найден."
        elif feature["feature_type"] != "unique_talent" or feature["is_active"] is False:
            yield (
                "invalid_sealing_feature",
                f"{path}.source_feature_key",
                "Основанием запечатывания должен быть действующий уникальный талант.",
            )
        if profile is None:
            yield "required_field", path.rsplit(".", 1)[0] + ".sealing_profile", "Подтвердите личный профиль носителя."
        elif profile["source_feature_key"] != feature_key:
            yield (
                "sealing_feature_mismatch",
                f"{path}.source_feature_key",
                "Талант запечатанной техники должен совпадать с основанием личного профиля носителя.",
            )
        if not filling["sealed_by"] and for_approval:
            yield "required_field", f"{path}.sealed_by", "Укажите владельца таланта, запечатавшего технику."
    operation = filling["sealing_technique"]
    if operation:
        yield from _reference_issues(operation, f"{path}.sealing_technique", for_approval)
    if profile or prepared:
        if operation is None and for_approval:
            yield (
                "required_field",
                f"{path}.sealing_technique",
                "Укажите технику, которой запечатана полезная нагрузка.",
            )
        elif operation and operation["rank"] is None and for_approval:
            yield (
                "required_field",
                f"{path}.sealing_technique.rank",
                "Укажите ранг техники, которой запечатана полезная нагрузка.",
            )
        elif operation and operation["rank"] and technique["rank"]:
            if RANKS.index(operation["rank"]) < RANKS.index(technique["rank"]):
                yield (
                    "sealing_operation_rank",
                    f"{path}.sealing_technique.rank",
                    "Ранг техники запечатывания должен быть не ниже ранга полезной нагрузки.",
                )
    if profile:
        if profile["allows_techniques"] is False:
            yield "invalid_permission", f"{path}.technique", "Этот личный профиль не допускает техники."
        rank, maximum = technique["rank"], profile["max_technique_rank"]
        if rank and maximum and RANKS.index(rank) > RANKS.index(maximum):
            yield "sealed_technique_rank", f"{path}.technique.rank", "Ранг полезной нагрузки превышает предел носителя."


def _reference_issues(reference, path, for_approval):
    """Require the name of a technique reference before approval."""
    if for_approval and not reference["name"]:
        yield "required_field", f"{path}.name", "Укажите название техники."


def _fits_decimal(value):
    """Check whether the amount fits the inventory column's precision and scale."""
    number = Decimal(value)
    return abs(number) < Decimal("1000000000") and number == number.quantize(Decimal("0.001"))
