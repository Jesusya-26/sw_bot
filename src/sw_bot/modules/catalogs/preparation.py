"""Build an evidence-preserving catalog preview without database access or implicit merges."""

import copy
import hashlib
import math
import unicodedata
from collections import Counter, defaultdict

from sw_bot.integrations.telegraph import ArticleSnapshot
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.preparation_contract import (
    COMPONENT_FIELDS,
    CONTAINER_FIELDS,
    ITEM_FIELDS,
    SOCIAL_FIELDS,
    field_value_is_valid,
)
from sw_bot.modules.catalogs.preparation_units import normalize_item_units


def _name_key(name: str) -> str:
    """Normalize an authored item name for exact source annotation matching."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().replace("ё", "е").split())


def _issue(code: str, message: str, *, blocking: bool = False) -> dict:
    """Build a preparation issue with its code, message and review severity."""
    return {"code": code, "message": message, "severity": "blocking" if blocking else "review"}


def _candidate(article: ArticleSnapshot, unit, annotation: dict) -> dict:
    """Retain source facts separately from normalized fields and unresolved metadata."""
    kind = annotation.get(
        "kind", "social_technique" if article.article_path.startswith("Socialnye-") else "item_template"
    )
    name = annotation.get("name") or unit.raw_text.splitlines()[0][:128]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A candidate needs a nonempty name.")
    identity = "\n".join((article.article_path, *unit.section, kind, _name_key(name)))
    code = "sw_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    fields = copy.deepcopy(annotation.get("fields", {}))
    fields["description"] = unit.raw_text
    issues = [dict(issue, severity=issue.get("severity", "review")) for issue in annotation.get("issues", [])]
    if not annotation:
        issues.append(_issue("unannotated_source", copy_text("catalogs.preparation._candidate.text_01"), blocking=True))
    _validate_fields(kind, annotation, fields, issues)
    attributes = copy.deepcopy(annotation.get("attributes", {}))
    if kind == "item_template":
        normalize_item_units(fields, attributes, issues)
    extra = []
    for node_path in annotation.get("additional_node_paths", []):
        if node_path not in article.blocks:
            raise ValueError(f"Unknown source node: {article.article_path}/{node_path}")
        extra.append({"node_path": node_path, "raw_text": article.blocks[node_path]})
    if extra:
        fields["description"] += "\n\n" + "\n\n".join(fragment["raw_text"] for fragment in extra)
    expected = {
        "item_template": ("weight", "price_ryo", "is_stackable"),
        "social_technique": ("category", "is_basic"),
    }.get(kind, ())
    return {
        "code": code,
        "kind": kind,
        "name": name,
        "fields": fields,
        "container_profile": copy.deepcopy(annotation.get("container_profile")),
        "puppet_component_profile": copy.deepcopy(annotation.get("puppet_component_profile")),
        "references": copy.deepcopy(annotation.get("references", {})),
        "aliases": list(annotation.get("aliases", [])),
        "attributes": attributes,
        "unknown_fields": [field for field in expected if fields.get(field) is None],
        "issues": issues,
        "source": {
            "url": article.url,
            "article_path": article.article_path,
            "content_sha256": article.content_sha256,
            "node_path": unit.node_path,
            "section": list(unit.section),
            "raw_text": unit.raw_text,
            "raw_text_sha256": hashlib.sha256(unit.raw_text.encode("utf-8")).hexdigest(),
            "additional_fragments": extra,
        },
    }


def _compare(candidate: dict, existing: list[dict] | None) -> dict:
    """Use stable identity for equality; name-only matches always require a decision."""
    if existing is None:
        return {"status": "not_compared", "matches": []}
    same_kind = [entry for entry in existing if entry["kind"] == candidate["kind"]]
    exact = [entry for entry in same_kind if entry.get("code") == candidate["code"]]
    names = {_name_key(name) for name in (candidate["name"], *candidate["aliases"])}
    matches = exact or [
        entry for entry in same_kind if names & {_name_key(name) for name in (entry["name"], *entry.get("aliases", []))}
    ]
    if not matches:
        return {"status": "new", "matches": []}
    compared = (
        "name",
        "fields",
        "container_profile",
        "puppet_component_profile",
        "references",
        "attributes",
        "aliases",
    )
    equal = len(exact) == 1 and all(exact[0].get(key) == candidate.get(key) for key in compared)
    status = ("unchanged" if equal else "conflict") if exact else "name_match"
    return {
        "status": status,
        "matches": [
            {
                "code": entry.get("code"),
                "name": entry["name"],
                "id": entry.get("id"),
                "differences": {
                    key: {"existing": entry.get(key), "proposed": candidate.get(key)}
                    for key in compared
                    if entry.get(key) != candidate.get(key)
                },
            }
            for entry in matches
        ],
    }


def build_preview(
    articles: list[ArticleSnapshot], annotations: list[dict], *, existing: list[dict] | None = None
) -> dict:
    """Prepare every source list entry, retaining gaps instead of silently dropping them."""
    by_article = {annotation["article_path"]: annotation for annotation in annotations}
    if len(by_article) != len(annotations) or len({article.article_path for article in articles}) != len(articles):
        raise ValueError("Duplicate article identity.")
    if set(by_article) - {article.article_path for article in articles}:
        raise ValueError("Annotations refer to an absent article.")
    entries, sources, notes = [], [], []
    for article in articles:
        prepared, source, source_notes = _prepare_article(article, by_article.get(article.article_path))
        entries.extend(prepared)
        sources.append(source)
        notes.extend(source_notes)
    if len({entry["code"] for entry in entries}) != len(entries):
        raise ValueError("Duplicate catalog candidate identity; give distinct variants explicit names.")
    by_name = Counter((entry["kind"], _name_key(entry["name"])) for entry in entries)
    for entry in entries:
        entry["comparison"] = _compare(entry, existing)
        if by_name[entry["kind"], _name_key(entry["name"])] > 1:
            entry["issues"].append(
                _issue("candidate_name_collision", copy_text("catalogs.preparation.build_preview.text_01"))
            )
        if entry["comparison"]["status"] in {"conflict", "name_match"}:
            entry["issues"].append(
                _issue(
                    "existing_definition_requires_review",
                    copy_text("catalogs.preparation.build_preview.text_02"),
                    blocking=True,
                )
            )
    return {
        "schema_version": 1,
        "review_state": "draft",
        "baseline_compared": existing is not None,
        "sources": sources,
        "entries": entries,
        "notes": notes,
        "summary": {
            "entry_count": len(entries),
            "kinds": dict(Counter(entry["kind"] for entry in entries)),
            "comparisons": dict(Counter(entry["comparison"]["status"] for entry in entries)),
            "entries_with_issues": sum(bool(entry["issues"]) for entry in entries),
        },
    }


def render_report(preview: dict) -> str:
    """Render the decisions a human needs while keeping complete evidence in JSON."""

    def cell(value):
        """Escape a value for use in the preparation report's Markdown table."""
        return str(value).replace("|", "\\|").replace("\n", " ")

    summary = preview["summary"]
    kind_names = {"item_template": "предметы", "social_technique": "социальные техники", "catalog_service": "услуги"}
    field_names = {
        "weight": "вес",
        "price_ryo": "цена",
        "is_stackable": "складывание в стопку",
    }
    lines = [
        "# Предварительный каталог Shinobi Way",
        "",
        "Статус: черновик для проверки. Запись в БД не выполнялась.",
        "",
        f"Записей: **{summary['entry_count']}**. Состав: "
        + ", ".join(f"{kind_names.get(kind, kind)} — {count}" for kind, count in summary["kinds"].items())
        + ".",
        "",
    ]
    lines.append(
        "Сравнение выполнено с переданным JSON-набором. "
        "Его происхождение из рабочей БД этой командой не проверяется."
        if preview["baseline_compared"]
        else "**Существующая БД не сравнивалась.** "
        "Нельзя считать эти записи новыми или отсутствующими в рабочем каталоге."
    )
    lines += ["", "## Источники", "", "| Источник | Пункты / разобрано | SHA-256 содержимого |", "| --- | --- | --- |"]
    for source in preview["sources"]:
        lines.append(
            f"| [{cell(source['title'])}]({source['url']}) | "
            f"{source['source_unit_count']} / {source['annotated_unit_count']} | `{source['content_sha256']}` |"
        )
    lines += [
        "",
        "Полные тексты, фрагменты и связи вариантов сохранены в соседнем JSON. Формулы из статей не исполняются.",
        "",
        "## Записи",
        "",
        "Цена и вес предметов указаны за одну штуку или метр. Исходные условия продажи сохранены в JSON.",
        "",
        "| Название | Раздел | Цена, рё | Вес | Единица учёта | Неизвестные поля |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in preview["entries"]:
        fields, source = entry["fields"], entry["source"]
        price_gap = "—" if entry["kind"] == "social_technique" else "?"
        weight_gap = "?" if entry["kind"] == "item_template" else "—"
        lines.append(
            "| "
            + " | ".join(
                map(
                    cell,
                    (
                        entry["name"],
                        " / ".join(source["section"]),
                        fields.get("price_ryo") if fields.get("price_ryo") is not None else price_gap,
                        fields.get("weight") if fields.get("weight") is not None else weight_gap,
                        {"piece": "шт.", "metre": "м"}.get(entry["attributes"].get("inventory_unit"), "—"),
                        ", ".join(field_names.get(field, field) for field in entry["unknown_fields"]) or "—",
                    ),
                )
            )
            + " |"
        )
    lines += ["", "## Неоднозначности и ручные проверки", ""]
    for entry in preview["entries"]:
        if entry["issues"]:
            lines.append(
                f"- **{cell(entry['name'])}**: "
                + "; ".join(dict.fromkeys(issue["message"] for issue in entry["issues"]))
            )
    lines += [
        "",
        "Если количество в предложении не указано, принято 1. Число применений и объём изготовления за пост "
        "не изменяют количество продаваемых предметов. Вес с основанием proposed требует проверки человеком.",
        "Неизвестная цена не означает бесплатную вещь. "
        "Совпадение имени не разрешает перезапись существующего определения.",
        "",
    ]
    return "\n".join(lines)


def _validate_fields(kind: str, annotation: dict, fields: dict, issues: list[dict]) -> None:
    """Append unsupported-field issues while preserving their original values."""
    allowed = SOCIAL_FIELDS if kind == "social_technique" else ITEM_FIELDS
    if kind not in {"item_template", "social_technique"}:
        existing_issue = next((issue for issue in issues if issue["code"] == "unsupported_catalog_kind"), None)
        if existing_issue:
            existing_issue["severity"] = "blocking"
        else:
            issues.append(
                _issue(
                    "unsupported_catalog_kind",
                    copy_text("catalogs.preparation._validate_fields.text_01"),
                    blocking=True,
                )
            )
    groups = (
        ("fields", fields, allowed),
        ("container_profile", (annotation.get("container_profile") or {}), CONTAINER_FIELDS),
        ("puppet_component_profile", (annotation.get("puppet_component_profile") or {}), COMPONENT_FIELDS),
    )
    for group, values, permitted in groups:
        for field, value in values.items():
            if field not in permitted:
                issues.append(
                    _issue(
                        "unsupported_field",
                        copy_text("catalogs.preparation._validate_fields.text_02", group=group, field=field),
                        blocking=True,
                    )
                )
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"Nonfinite catalog value: {group}.{field}")
            if field in permitted and not field_value_is_valid(kind, field, value):
                issues.append(
                    _issue(
                        "invalid_field_value",
                        copy_text("catalogs.preparation._validate_fields.text_03", group=group, field=field),
                        blocking=True,
                    )
                )


def _prepare_article(article: ArticleSnapshot, spec: dict | None) -> tuple[list[dict], dict, list[dict]]:
    """Validate one annotation set and account for each source unit or note."""
    entries, notes = [], []
    if spec is not None and (spec.get("schema_version") != 1 or spec.get("content_sha256") != article.content_sha256):
        raise ValueError(f"Annotation schema or content checksum mismatch: {article.article_path}")
    spec = spec or {"entries": [], "notes": []}
    units = {unit.node_path: unit for unit in article.units}
    grouped = defaultdict(list)
    for annotation in spec["entries"]:
        node_path = annotation["node_path"]
        if node_path not in units:
            raise ValueError(f"Unknown catalog source node: {article.article_path}/{node_path}")
        grouped[node_path].append(annotation)
    noted_paths = set()
    for note in spec.get("notes", []):
        node_path = note["node_path"]
        if node_path not in article.blocks:
            raise ValueError(f"Unknown note source node: {node_path}")
        noted_paths.add(node_path)
        notes.append({**note, "article_path": article.article_path, "raw_text": article.blocks[node_path]})
    for unit in article.units:
        if unit.node_path in noted_paths and unit.node_path not in grouped:
            continue
        for annotation in grouped.get(unit.node_path, [{}]):
            entries.append(_candidate(article, unit, annotation))
    source = {
        "article_path": article.article_path,
        "url": article.url,
        "title": article.title,
        "raw_sha256": article.raw_sha256,
        "content_sha256": article.content_sha256,
        "full_text": article.full_text,
        "source_unit_count": len(article.units),
        "annotated_unit_count": len(set(grouped) | (noted_paths & set(units))),
    }
    return entries, source, notes
