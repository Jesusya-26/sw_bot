"""Canonical section order shared by dossier views and change forms."""

STAT_GROUPS = ("talent", "skill", "chakra_control")


def stat_group(stat):
    """Use the catalog category, with a fallback for older stat projections."""
    if stat.get("kind") in STAT_GROUPS:
        return stat["kind"]
    code = stat.get("code") or ""
    if code.endswith("_control"):
        return "chakra_control"
    if code in {"ninjutsu", "taijutsu", "genjutsu", "kenjutsu", "endurance"}:
        return "skill"
    return "talent"
