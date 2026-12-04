"""Canonical reference paths shared by import validation and catalog dialogs."""


def import_references(snapshot):
    """Yield catalog paths, kinds, names and known facts from an import snapshot."""
    profile = snapshot["profile"]
    for field, kind in (("village", "village"), ("rank", "rank"), ("clan", "clan")):
        if profile[field] is not None:
            yield f"profile.{field}", kind, profile[field], {}
    for section, kind in (("classes", "class"), ("elements", "element")):
        for index, name in enumerate(snapshot[section]):
            yield f"{section}.{index}", kind, name, {}
    for index, genome in enumerate(snapshot.get("genomes", [])):
        yield f"genomes.{index}.name", "element", genome["name"], {"kind": "kekkei_genkai"}
    for index, stat in enumerate(snapshot["stats"]):
        yield f"stats.{index}.code", "stat", stat["code"], {}
    for index, reputation in enumerate(snapshot["reputations"]):
        yield f"reputations.{index}.village", "village", reputation["village"], {}
    for index, technique in enumerate(snapshot["techniques"]):
        if technique["kind"] not in {"combat", "social"}:
            continue
        fields = (
            (
                "rank",
                "technique_type",
                "technique_subtype",
                "activation_chakra_cost",
                "maintenance_chakra_cost",
                "maintenance_cost_override",
                "maintenance_enabled",
                "attack_speed",
                "chakra_control_required",
                "chakra_control_stat_id",
                "chakra_control_name",
                "description",
            )
            if technique["kind"] == "combat"
            else ("category", "description")
        )
        yield f"techniques.{index}.name", technique["kind"], technique["name"], {
            key: (None if key == "maintenance_enabled" and not technique.get(key) else technique.get(key))
            for key in fields
        }
    for index, item in enumerate(snapshot["inventory"]):
        yield f"inventory.{index}.name", "item", item.get("catalog_name") or item["name"], _item_metadata(
            item, snapshot.get("schema_version", 1)
        )
        yield from _instance_references(item, index, profile["name"])
        for modification_index, modification in enumerate(item["modifications"]):
            if modification["author"]:
                yield f"inventory.{index}.modifications.{modification_index}.author", "author", modification[
                    "author"
                ], {"self_name": profile["name"]}


def _item_metadata(item, version):
    """Propose intrinsic template facts while excluding personal storage and mounting."""
    fields = (
        "category",
        "weight",
        "price_ryo",
        "pack_size",
        "is_stackable",
        "is_container",
        "capacity",
        "description",
    )
    if version == 2:
        fields = tuple(key for key in fields if key not in ("is_container", "capacity", "description"))
        if item["is_container"] is True:
            fields += ("is_container",)
            if item["capacity"] is not None:
                fields += ("capacity",)
    return {key: item[key] for key in fields}


def _instance_references(item, index, self_name):
    """Resolve typed provenance separately from the shared item definition."""
    for section, names in (
        ("sealing_profile", ("sealing_technique",)),
        ("sealed_technique", ("technique", "sealing_technique")),
    ):
        value = item.get(section)
        if value is None:
            continue
        for name in names:
            technique = value[name]
            if technique is not None and technique["name"]:
                yield f"inventory.{index}.{section}.{name}", "combat", technique["name"], {
                    key: technique.get(key) for key in ("rank", "technique_type", "technique_subtype", "description")
                }
        if section == "sealed_technique" and value["sealed_by"]:
            yield f"inventory.{index}.sealed_technique.sealed_by", "author", value["sealed_by"], {
                "self_name": self_name,
                "requires_self": item.get("sealing_profile") is not None or value.get("source_feature_key") is not None,
            }
