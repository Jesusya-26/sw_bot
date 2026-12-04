"""Use the printable dossier as a scoped and versioned text editor."""

from difflib import SequenceMatcher

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.documents.dossier import render_document
from sw_bot.interfaces.documents.target_dossier import _lines, _sections, inventory_bindings, normalize_export
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category
from sw_bot.modules.workflow.target_dossier import digest

MAX_RAW_CHARS = 250_000
MAX_RAW_LINES = 5_000


def _title(sections):
    """Build the plain-text export heading from the normalized character name."""
    return "Досье " + normalize_name(sections["profile"]["name"])


def raw_dossier_text(sections, scope):
    """Render the standard text without private identifiers or editor metadata."""
    categories = DOSSIER_CATEGORIES if scope == "all" else (scope,)
    rendered = [render_dossier_category(category, sections) for category in categories]
    return render_document(_title(sections), rendered, "txt").decode("utf-8")


def raw_dossier_revision(text, sections, scope):
    """Include actual item bindings even when two snapshots have identical visible text."""
    return digest([text, inventory_bindings(sections) if scope in {"all", "equipment"} else {}])


def _display_changes(previous, desired):
    """Keep the browser comparison readable without exposing effect payloads."""
    changes = []
    for category, before in previous.items():
        after = desired[category]
        heading = DOSSIER_CATEGORIES[category]
        if category != "features":
            before, after = _lines("\n".join(before)), _lines("\n".join(after))
        for action, old_start, old_end, new_start, new_end in SequenceMatcher(a=before, b=after).get_opcodes():
            if action == "equal":
                continue
            old_lines, new_lines = before[old_start:old_end], after[new_start:new_end]
            if not any(line.strip() for line in (*old_lines, *new_lines)):
                old_lines = before[max(0, old_start - 1) : old_end + 1]
                new_lines = after[max(0, new_start - 1) : new_end + 1]
            changes.append(
                {
                    "section": heading,
                    "label": heading,
                    "before": "\n".join(old_lines) or None,
                    "after": "\n".join(new_lines) or None,
                }
            )
    return changes


def review_raw_dossier(text, sections, scope, revision):
    """Keep original headings intact and validate every edit against the same snapshot."""
    original = raw_dossier_text(sections, scope)
    if raw_dossier_revision(original, sections, scope) != revision:
        raise ConflictError("Досье изменилось. Загрузи свежий текст и сверь правки.")
    source = text.strip().splitlines()
    if not source or source[0].strip() != _title(sections):
        raise ApplicationValidationError(
            "Сохрани первую строку с именем персонажа. Имя можно изменить в разделе профиля."
        )
    if len(text.splitlines()) > MAX_RAW_LINES:
        raise ApplicationValidationError("В тексте больше 5000 строк. Открой отдельный раздел.")
    headings = {str(render_dossier_category(key, sections)).partition("\n")[0]: key for key in DOSSIER_CATEGORIES}
    previous = _sections(original.strip().splitlines()[1:], headings)
    desired = _sections(source[1:], headings)
    if desired.keys() != previous.keys():
        raise ApplicationValidationError("Сохрани заголовки всех открытых разделов.")
    canonical, owners = normalize_export(text, sections)
    return canonical, _display_changes(previous, desired), owners
