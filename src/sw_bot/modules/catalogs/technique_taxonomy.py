"""Source-backed combat technique classification shared by catalog and dossier inputs."""

from sw_bot.messages import text as copy_text

TYPE_LABELS = {
    "attack": copy_text("presentation.text_30"),
    "defense": copy_text("presentation.text_31"),
    "support": copy_text("presentation.text_32"),
    "special": copy_text("technique_taxonomy.TYPE_LABELS.text_04"),
}
SUBTYPE_LABELS = {
    "cloning": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_01"),
    "mode": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_02"),
    "concealment": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_03"),
    "maneuver": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_04"),
    "summon": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_05"),
    "genjutsu": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_06"),
    "terrain": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_07"),
    "puppetry": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_08"),
    "sensory": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_09"),
    "medical": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_10"),
    "craft": copy_text("presentation.text_46"),
    "sealing": copy_text("display_values.text_12"),
}
SUBTYPE_TYPES = {
    "cloning": "support",
    "mode": "support",
    "concealment": "support",
    "maneuver": "support",
    "summon": "support",
    "genjutsu": "support",
    "terrain": "support",
    "puppetry": "special",
    "sensory": "special",
    "medical": "special",
    "craft": "special",
    "sealing": "special",
}
SOURCE_URLS = (
    "https://telegra.ph/Klassifikaciya-tehnik-Vspomogatelnye-tehniki-08-28",
    "https://telegra.ph/Klassifikaciya-tehnik-Specialnye-vspomogatelnye-tehniki-10-08",
)


def _key(value: str) -> str:
    """Normalize an authored technique category for classification lookup."""
    return " ".join(value.casefold().replace("ё", "е").split())


def normalize_type(value):
    """Accept canonical values and exact Russian labels without guessing missing data."""
    if not isinstance(value, str):
        return value
    aliases = {_key(label): code for code, label in TYPE_LABELS.items()}
    aliases.update({"особая": "special", "специальная": "special", "обычная вспомогательная": "support"})
    key = _key(value)
    return aliases.get(key, key)


def normalize_subtype(value):
    """Normalize source headings and their common singular forms."""
    if not isinstance(value, str):
        return value
    aliases = {_key(label): code for code, label in SUBTYPE_LABELS.items()}
    aliases.update(
        {
            "режим": "mode",
            "прием": "maneuver",
            "марионетки": "puppetry",
            "кукловодство": "puppetry",
            "медицинская": "medical",
            "сенсорная": "sensory",
        }
    )
    key = _key(value)
    return aliases.get(key, key)


def validate_classification(technique_type, technique_subtype) -> None:
    """Allow legacy parent-only entries while rejecting unknown or incompatible subtypes."""
    if technique_type is not None and (not isinstance(technique_type, str) or technique_type not in TYPE_LABELS):
        raise ValueError(copy_text("catalogs.technique_taxonomy.validate_classification.text_01"))
    if technique_subtype is None:
        return
    if not isinstance(technique_subtype, str) or technique_subtype not in SUBTYPE_TYPES:
        raise ValueError(copy_text("catalogs.technique_taxonomy.validate_classification.text_02"))
    if technique_type is None or technique_subtype != "craft" and SUBTYPE_TYPES[technique_subtype] != technique_type:
        raise ValueError(copy_text("catalogs.technique_taxonomy.validate_classification.text_03"))
