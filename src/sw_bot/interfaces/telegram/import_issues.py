"""Compact, contextual import diagnostics for plain-text Telegram previews."""

from collections.abc import Mapping, Sequence

from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.contracts import ImportIssue
from sw_bot.modules.dossiers.editing import LABELS

_FIELD_LABELS = {**LABELS, "source_feature_key": copy_text("import_issues.text_01")}
_OBJECT_FORMS = {
    "inventory": (
        copy_text("import_issues.text_02"),
        copy_text("import_issues.text_03"),
        copy_text("import_issues.text_04"),
    ),
    "techniques": (
        copy_text("import_issues.text_05"),
        copy_text("import_issues.text_06"),
        copy_text("import_issues.text_07"),
    ),
    "features": (
        copy_text("import_issues.text_08"),
        copy_text("import_issues.text_09"),
        copy_text("import_issues.text_10"),
    ),
}


def _attribute(issue, name, default=None):
    """Read an issue field from its mapping or DTO representation."""
    return issue.get(name, default) if isinstance(issue, Mapping) else getattr(issue, name, default)


def _unique_issues(issues: Sequence):
    """Deduplicate issue messages while keeping their source order."""
    seen = set()
    for issue in issues:
        normalized = ImportIssue(
            str(_attribute(issue, "code", "")),
            str(_attribute(issue, "path", "")),
            str(_attribute(issue, "message", copy_text("import_issues._unique_issues.text_01"))),
            bool(_attribute(issue, "blocking", False)),
        )
        if normalized not in seen:
            seen.add(normalized)
            yield normalized


def _subject(snapshot: Mapping, parts: list[str]) -> tuple[str, int] | None:
    """Resolve the dossier entry affected by the given import issue path."""
    if len(parts) >= 2 and parts[0] in _OBJECT_FORMS and parts[1].isdecimal():
        section, index = parts[0], int(parts[1])
        rows = snapshot.get(section, ())
        if isinstance(rows, (list, tuple)) and index < len(rows) and isinstance(rows[index], Mapping):
            return section, index
    return None


def _field_label(parts: list[str]) -> str | None:
    """Name the operation separately from its payload and the carrier profile."""
    label = _FIELD_LABELS.get(parts[-1]) if parts else None
    if label and "sealing_technique" in parts and parts[-1] != "sealing_technique":
        return copy_text("import_issues._field_label.text_01", label=label)
    if label and "sealed_technique" in parts and "technique" in parts:
        return copy_text("import_issues._field_label.text_02", label=label)
    return label


def _short_name(value) -> str:
    """Limit an issue label to the space available in the Telegram interface."""
    name = " ".join(str(value).split())
    return name if len(name) <= 60 else name[:59].rstrip() + "…"


def _objects(snapshot: Mapping, subjects: list[tuple[str, int]]) -> str:
    """Bound only the name list; retain the exact number of affected objects."""
    section = subjects[0][0]
    names = []
    for _, index in subjects[:2]:
        row = snapshot[section][index]
        names.append(
            _short_name(row.get("custom_name") or row.get("name") or copy_text("import_issues._objects.text_01"))
        )
    count = len(subjects)
    if count > 2:
        names.append(copy_text("import_issues._objects.text_02", value=count - 2))
    if count == 1:
        return names[0]
    forms = _OBJECT_FORMS[section]
    form = (
        forms[2]
        if 11 <= count % 100 <= 14
        else forms[0] if count % 10 == 1 else forms[1] if 2 <= count % 10 <= 4 else forms[2]
    )
    return f"{count} {form}: {', '.join(names)}"


def render_import_issues(snapshot: Mapping, issues: Sequence) -> list[str]:
    """Group repeated fields without dropping any distinct validation failure."""
    groups = {}
    inventory_details = False
    for issue in _unique_issues(issues):
        parts = issue.path.split(".")
        key = issue.blocking, issue.code, tuple("*" if part.isdecimal() else part for part in parts), issue.message
        label = _field_label(parts) if issue.code == "required_field" else None
        group = groups.setdefault(key, [label or issue.message, []])
        subject = _subject(snapshot, parts)
        if subject is not None:
            if subject not in group[1]:
                group[1].append(subject)
            inventory_details |= subject[0] == "inventory" and any(
                part in ("sealing_profile", "sealed_technique", "mount_host") for part in parts
            )
    lines = []
    for (blocking, *_), (message, subjects) in sorted(groups.items(), key=lambda entry: not entry[0][0]):
        context = f" — {_objects(snapshot, subjects)}" if subjects else ""
        lines.append(f"{'Нужно исправить' if blocking else 'Проверьте'}: {message}{context}")
    if inventory_details:
        lines.append(copy_text("import_issues.render_import_issues.text_01"))
    return lines
