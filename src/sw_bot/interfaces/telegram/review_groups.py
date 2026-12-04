"""Stable groups of equivalent blockers for explicit, revision-bound corrections."""

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import LABELS, editable_fields

from .review_checks import issue_parts
from .review_editor import is_catalog_issue


@dataclass(frozen=True)
class IssueGroup:
    """Keep exact issue positions while grouping only the same validation rule."""

    title: str
    indices: tuple[int, ...]
    paths: tuple[str, ...]
    fingerprint: str
    batchable: bool
    catalog: bool = False
    correction_mode: str = "field"


def issue_groups(snapshot: Mapping, issues: Sequence[str]) -> tuple[IssueGroup, ...]:
    """Group repeated field rules without merging unrelated nested technique fields."""
    buckets = {}
    for index, issue in enumerate(issues):
        path, message = issue_parts(issue)
        catalog = is_catalog_issue(issue)
        key = ("catalog", "") if catalog else (re.sub(r"\.\d+(?=\.|$)", ".#", path), message)
        buckets.setdefault(key, []).append(index)
    editable = set()
    if "profile" in snapshot:
        editable = {field.path for field in editable_fields(DossierSnapshot.from_dict(dict(snapshot)))}
    return tuple(_make_group(snapshot, issues, indices, editable) for indices in buckets.values())


def _make_group(snapshot, issues, indices, editable):
    """Keep the rule identity separate from the concrete correction field."""
    paths = tuple(dict.fromkeys(issue_parts(issues[index])[0] for index in indices))
    catalog = is_catalog_issue(issues[indices[0]])
    leaf = paths[0].split(".")[-1]
    title = (
        copy_text("review_groups._make_group.text_01")
        if catalog
        else LABELS.get(leaf, copy_text("review_groups._make_group.text_02"))
    )
    mode = "field"
    if not catalog and all(path.endswith(".sealed_technique.sealing_technique") for path in paths):
        if all(snapshot["inventory"][int(path.split(".")[1])].get("sealed_technique") for path in paths):
            mode, title = "sealing_operation", copy_text("review_groups._make_group.text_03")
    digest = hashlib.sha256("\n".join(issues[index] for index in indices).encode()).hexdigest()[:8]
    return IssueGroup(
        title,
        tuple(indices),
        paths,
        digest,
        len(paths) > 1 and (set(paths) <= editable or mode == "sealing_operation"),
        catalog,
        mode,
    )


def path_subject(snapshot: Mapping, path: str) -> str:
    """Name the concrete record whose field is changed, without exposing JSON paths."""
    parts = path.split(".")
    rows = snapshot.get(parts[0], ())
    if len(parts) > 1 and parts[1].isdigit() and isinstance(rows, (list, tuple)):
        row = rows[int(parts[1])]
        if isinstance(row, Mapping):
            title = row.get("name") or row.get("code") or row.get("village") or str(int(parts[1]) + 1)
            if "modifications" in parts:
                offset = parts.index("modifications")
                if len(parts) > offset + 1 and parts[offset + 1].isdigit():
                    modification = row["modifications"][int(parts[offset + 1])]
                    title += " · " + (modification.get("name") or copy_text("review_groups.path_subject.text_01"))
            return str(title)
        return str(row)
    return copy_text("presentation.text_01") if parts[0] == "profile" else copy_text("review_checks._subject.text_03")


def field_value(snapshot: Mapping, path: str):
    """Read a path already checked against the dossier editing whitelist."""
    value = snapshot
    for part in path.split("."):
        value = value[int(part)] if isinstance(value, (list, tuple)) else value[part]
    return value
