"""Russian labels for structured values, retaining unknown source text verbatim."""

from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS

VALUE_LABELS = {
    "weapon": copy_text("display_values.text_01"),
    "ammo": copy_text("display_values.text_02"),
    "armor": copy_text("display_values.text_03"),
    "clothing": copy_text("display_values.text_04"),
    "medicine": copy_text("display_values.text_05"),
    "tool": copy_text("display_values.text_06"),
    "container": copy_text("display_values.text_07"),
    "scroll": copy_text("display_values.text_08"),
    "fuinjutsu": copy_text("display_values.text_09"),
    "materials": "Материалы",
    "explosive_tag": copy_text("display_values.text_10"),
    "physical": copy_text("display_values.text_11"),
    "sealing": copy_text("display_values.text_12"),
    "weight": copy_text("display_values.text_13"),
    "projectile": copy_text("display_values.text_14"),
    "simple_chakra": copy_text("display_values.text_15"),
    "yin": copy_text("display_values.text_16"),
    "yang": copy_text("display_values.text_17"),
    "basic_element": copy_text("display_values.text_18"),
    "kekkei_genkai": copy_text("display_values.text_19"),
    "talent": copy_text("display_values.text_20"),
    "skill": copy_text("display_values.text_21"),
    "chakra_control": copy_text("display_values.text_22"),
    "base": copy_text("display_values.text_23"),
    "bonus": copy_text("display_values.text_24"),
    "temporary": copy_text("display_values.text_25"),
    "body": copy_text("display_values.text_26"),
    "head": copy_text("display_values.text_27"),
    "limb": copy_text("display_values.text_28"),
    "mobility": copy_text("display_values.text_29"),
    "mobility_upgrade": copy_text("display_values.text_30"),
    "mechanism": copy_text("display_values.text_31"),
    "chakra_core": copy_text("display_values.text_32"),
    "extra_limb": copy_text("display_values.text_33"),
    "any": copy_text("display_values.text_34"),
    "small": copy_text("display_values.text_35"),
    "regular": copy_text("display_values.text_36"),
    "huge": copy_text("display_values.text_37"),
    "clan": copy_text("display_values.text_38"),
    "family": copy_text("display_values.text_39"),
    "cult": copy_text("display_values.text_40"),
    "community": copy_text("display_values.text_41"),
    "leader": copy_text("display_values.text_42"),
    "member": copy_text("display_values.text_43"),
    "captain": copy_text("display_values.text_44"),
    "sensei": copy_text("display_values.text_45"),
    "student": copy_text("display_values.text_46"),
    "inactive": copy_text("display_values.text_47"),
    "planned": copy_text("display_values.text_48"),
    "in_progress": copy_text("display_values.text_49"),
    "completed": copy_text("display_values.text_50"),
    "failed": copy_text("display_values.text_51"),
    "under_construction": copy_text("display_values.text_52"),
    "closed": copy_text("display_values.text_53"),
    "success": copy_text("display_values.text_54"),
    "failure": copy_text("display_values.text_55"),
    "mixed": copy_text("display_values.text_56"),
    "unknown": copy_text("display_values.text_57"),
    "win": copy_text("display_values.text_58"),
    "loss": copy_text("display_values.text_59"),
    "draw": copy_text("display_values.text_60"),
    "disbanded": copy_text("display_values.text_61"),
}
MATERIAL_LABELS = {
    "wood": copy_text("display_values.text_62"),
    "wooden": copy_text("display_values.text_62"),
    "steel": copy_text("display_values.text_64"),
    "iron": copy_text("display_values.text_65"),
    "metal": copy_text("display_values.text_66"),
    "chakra_metal": copy_text("display_values.text_67"),
}
FIELD_VALUE_LABELS = {
    "material_code": MATERIAL_LABELS,
    "sealing_size_class": {
        "small": copy_text("display_values.text_35"),
        "regular": copy_text("display_values.text_36"),
        "large": copy_text("display_values.text_73"),
        "huge": copy_text("display_values.text_37"),
    },
    "carrier_size_class": {
        "small": copy_text("display_values.text_35"),
        "medium": copy_text("display_values.text_36"),
        "large": copy_text("display_values.text_73"),
        "huge": copy_text("display_values.text_37"),
    },
    "affiliation_kind": {"none": copy_text("display_values.text_75")},
    "attack_speed": ATTACK_SPEED_LABELS,
    "placement_kind": {
        "stored": copy_text("display_values.text_76"),
        "mounted": copy_text("display_values.text_77"),
        "sealed": copy_text("display_values.text_78"),
    },
}


def value_label(value, field: str | None = None):
    """Translate known codes in the context of their field, leaving prose untouched."""
    if not isinstance(value, str):
        return value
    labels = FIELD_VALUE_LABELS.get((field or "").rsplit(".", 1)[-1], {})
    return labels.get(value, VALUE_LABELS.get(value, value))
