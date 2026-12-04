"""Readable summaries and paginated explanations of moderation blockers."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence

from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.editing import LABELS, STAT_LABELS

CHECKS_PER_PAGE = 6
_PATH = re.compile(r"^([a-z_]+(?:\.[a-z_0-9]+)*):\s*(.*)$", re.S)


def issue_parts(issue: str) -> tuple[str, str]:
    """Separate a validation path from its explanation for focused review actions."""
    match = _PATH.match(issue)
    return (match.group(1), match.group(2)) if match else ("", issue)


def _category(issue: str) -> str:
    """Group one review issue under the corresponding user-facing category."""
    path, message = issue_parts(issue)
    if "справочн" in message.casefold() or "подтвердите соответствие" in message.casefold():
        return copy_text("review_checks._category.text_01")
    if ".sealing_profile" in path or ".sealed_technique" in path:
        return copy_text("review_checks._category.text_02")
    if "слот экипировки" in message.casefold() or path.endswith("equipment_slot"):
        return copy_text("review_checks._category.text_03")
    return copy_text("review_checks._category.text_04")


def summarize_checks(issues: Sequence[str]) -> str:
    """Count actionable categories without copying every blocker into the overview."""
    counts = Counter(_category(issue) for issue in issues)
    lines = [copy_text("review_checks.summarize_checks.text_01", value=len(issues))]
    lines.extend(f"• {name}: {count}" for name, count in counts.items())
    lines.append(copy_text("review_checks.summarize_checks.text_02"))
    return "\n".join(lines)


def _subject(snapshot: Mapping, path: str) -> str:
    """Resolve a review issue's dossier entry and field labels."""
    parts = path.split(".")
    if parts[0] == "profile":
        return copy_text("review_checks._subject.text_01") + LABELS.get(
            parts[-1], copy_text("review_checks._subject.text_02")
        )
    rows = snapshot.get(parts[0], ())
    if len(parts) < 2 or not parts[1].isdigit() or not isinstance(rows, (list, tuple)) or int(parts[1]) >= len(rows):
        return copy_text("review_checks._subject.text_03")
    row = rows[int(parts[1])]
    if isinstance(row, Mapping):
        name = (
            row.get("name")
            or STAT_LABELS.get(row.get("code"))
            or row.get("village")
            or copy_text("review_checks._subject.text_04")
        )
    else:
        name = str(row)
    field = LABELS.get(parts[-1]) if len(parts) > 2 else None
    return f"{name} · {field}" if field else str(name)


def _message(message: str) -> str:
    """Replace internal field names with labels in validation text."""
    return re.sub(
        r"параметр ([a-z_]+)",
        lambda match: f"параметр «{LABELS.get(match.group(1), match.group(1))}»",
        message,
    )


def render_checks_page(snapshot: Mapping, issues: Sequence[str], *, request_id: int, page: int) -> str:
    """Show every blocker through stable, bounded pages without exposing JSON paths."""
    if page < 0 or (page and page * CHECKS_PER_PAGE >= len(issues)):
        raise ValueError(copy_text("review_checks.render_checks_page.text_01"))
    start = page * CHECKS_PER_PAGE
    selected = issues[start : start + CHECKS_PER_PAGE]
    lines = (
        [
            copy_text(
                "review_checks.render_checks_page.text_02",
                value=start + 1,
                value_2=start + len(selected),
                value_3=len(issues),
            )
        ]
        if selected
        else [copy_text("review_checks.render_checks_page.text_03")]
    )
    for index, issue in enumerate(selected, start + 1):
        path, message = issue_parts(issue)
        lines.extend(["", f"{index}. {_subject(snapshot, path)}", _message(message)])
    return card(
        copy_text("review_checks.render_checks_page.text_04", request_id=request_id),
        "\n".join(lines),
        icon=copy_text("icons.card"),
    )
