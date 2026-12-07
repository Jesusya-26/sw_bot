"""Resolve catalog editor references through the actor's catalog access."""

from sw_bot.application.errors import ApplicationValidationError

from .element_controls import control_stat_label


async def reference_labels(catalogs, telegram_id, specs, *records):
    """Resolve only the current values without expanding the editor's choice list."""
    labels = {}
    for spec in specs:
        kind = spec.get("reference_kind")
        if not kind:
            continue
        path = spec["path"]
        group, field = path.split(".", 1)
        choices = {str(choice["value"]): choice["label"] for choice in spec["choices"]}
        selected = set()
        for record in records:
            if record is None:
                continue
            value = (record.get(group) or {}).get(field)
            selected.update(value if isinstance(value, list) else [value])
        for key in map(str, selected - {None, ""}):
            if key in choices:
                label = choices[key]
            elif key.isascii() and key.isdecimal():
                try:
                    entry = await catalogs.get_entry(telegram_id=telegram_id, kind=kind, entry_id=int(key))
                except ApplicationValidationError:
                    continue
                label = (control_stat_label(entry) if kind == "chakra_control" else None) or entry["name"]
            else:
                continue
            labels.setdefault(path, {})[key] = label
    return labels
