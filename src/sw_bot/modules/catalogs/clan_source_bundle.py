"""Build a descriptive clan catalog from pinned Telegraph source annotations."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from sw_bot.modules.catalogs.lineage_text import join_lineage_rules, normalize_lineage_text


def plain_source_text(node: Any) -> str:
    """Read block structure as prose without altering the pinned raw extraction."""
    if isinstance(node, str):
        return node
    tag = node.get("tag")
    if tag == "br":
        return "\n"
    children = node.get("children", [])
    if tag in {"ul", "ol"}:
        return "\n\n".join(normalize_lineage_text(plain_source_text(child)) for child in children)
    text = "".join(plain_source_text(child) for child in children)
    return text + "\n\n" if tag in {"p", "li", "blockquote"} else text


def _plain_paths(content: list[dict[str, Any]], paths: list[Any]) -> str:
    """Follow selected nested source paths to collect text for a lineage description."""
    return join_lineage_rules(plain_source_text(_node_at(content, str(path))) for path in paths)


def _plain_bonuses(spec: dict[str, Any], content: list[dict[str, Any]], features: list[dict[str, Any]]) -> str:
    """Build a plain-text bonus description from the curated source selection."""
    paths = []
    for feature in features:
        source = feature["source"]
        paths.extend(source.get("node_paths", [source["node_path"]]))
    paths.extend(spec.get("condition_paths", []))
    return _plain_paths(content, paths)


def source_text(node: Any) -> str:
    """Preserve inline text and separate list items without joining their words."""
    if isinstance(node, str):
        return node
    if node.get("tag") == "br":
        return "\n"
    separator = "\n" if node.get("tag") in {"ul", "ol"} else ""
    return separator.join(source_text(child) for child in node.get("children", []))


def content_digest(content: list[dict[str, Any]]) -> str:
    """Hash source content independently of API view counters and key ordering."""
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _node_at(content: list[dict[str, Any]], node_path: str) -> Any:
    """Follow a source path while preserving the source's own positional indexing."""
    indexes = [int(part) for part in node_path.split(".")]
    node = content[indexes[0]]
    for index in indexes[1:]:
        node = node["children"][index]
    return node


def _provenance(article: dict[str, Any], section: str, node_path: str, raw_text: str) -> dict[str, Any]:
    """Record the source article, section and exact text used by a curated field."""
    return {
        "url": article["url"],
        "article_path": article["article_path"],
        "section": section,
        "node_path": node_path,
        "raw_text": raw_text,
        "raw_sha256": article["raw_sha256"],
        "content_sha256": article["content_sha256"],
        "text_sha256": hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
    }


def _conditions(spec: dict[str, Any], content: list[dict[str, Any]]) -> list[str]:
    """Return the authored conditions that apply to a lineage feature."""
    return [source_text(_node_at(content, str(path))) for path in spec.get("condition_paths", [])]


def _condition_sources(
    spec: dict[str, Any], content: list[dict[str, Any]], article: dict[str, Any], section: str
) -> list[dict[str, Any]]:
    """Retain provenance for each extracted condition."""
    return [
        _provenance(article, section, str(path), source_text(_node_at(content, str(path))))
        for path in spec.get("condition_paths", [])
    ]


def _features(
    spec: dict[str, Any], content: list[dict[str, Any]], article: dict[str, Any], section: str
) -> list[dict[str, Any]]:
    # pylint: disable=too-many-locals
    """Convert curated source selections to descriptive abilities with conditions and provenance."""
    features = []
    for reference in spec.get("feature_paths", []):
        settings = reference if isinstance(reference, dict) else {}
        paths = [str(path) for path in settings.get("paths", [])]
        path = paths[0] if paths else str(settings.get("path", reference))
        node = _node_at(content, path)
        nodes = (
            [(f"{path}.{index}", child) for index, child in enumerate(node.get("children", []))]
            if isinstance(node, dict)
            and node.get("tag") in {"ul", "ol"}
            and not paths
            and settings.get("split_items", True)
            else [(path, node)]
        )
        for feature_path, feature_node in nodes:
            text = (
                "\n\n".join(source_text(_node_at(content, node_path)) for node_path in paths)
                if paths
                else source_text(feature_node)
            )
            if not text.strip():
                continue
            default_name = text.split(":", 1)[0].split("\n", 1)[0]
            name = settings.get("name") or (default_name if len(default_name) <= 80 else section)
            provenance = _provenance(article, section, feature_path, text)
            if paths:
                provenance["node_paths"] = paths
            features.append(
                {
                    "name": name,
                    "description": text,
                    "conditions": _conditions(spec, content),
                    "condition_sources": _condition_sources(spec, content, article, section),
                    "acquisition": settings.get("acquisition", "conditional"),
                    "effect_policy": "descriptive_only",
                    "source": provenance,
                }
            )
    return features


def build_clan_bundle(catalog_root: Path) -> dict[str, Any]:
    """Verify pinned snapshots and deterministically expand reviewed annotations."""
    # pylint: disable=too-many-locals
    source_root = catalog_root / "sources" / "lineages"
    manifest = json.loads((source_root / "clans-manifest.json").read_text(encoding="utf-8"))
    annotations = json.loads((catalog_root / "annotations" / "lineages" / "clans.json").read_text(encoding="utf-8"))
    articles = {}
    for source in manifest["sources"]:
        raw = (source_root / source["raw_file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["raw_sha256"]:
            raise ValueError(f"Raw source digest mismatch: {source['article_path']}")
        document = json.loads(raw)
        if not document.get("ok"):
            raise ValueError(f"Invalid source response: {source['article_path']}")
        content = document["result"]["content"]
        if content_digest(content) != source["content_sha256"]:
            raise ValueError(f"Content digest mismatch: {source['article_path']}")
        if hashlib.sha256((source_root / source["text_file"]).read_bytes()).hexdigest() != source["text_sha256"]:
            raise ValueError(f"Text source digest mismatch: {source['article_path']}")
        articles[source["article_path"]] = (source, content)

    entries = []
    standalone_features = []
    covered_sections = []
    for spec in annotations["sections"]:
        article, content = articles[spec["article_path"]]
        heading = source_text(content[spec["start"]])
        if heading != spec["heading"]:
            raise ValueError(f"Section heading mismatch: {spec['article_path']}:{spec['start']}")
        raw_text = "\n\n".join(source_text(node) for node in content[spec["start"] : spec["end"]])
        covered_sections.append(
            {"article_path": spec["article_path"], "node_path": str(spec["start"]), "heading": heading}
        )
        for record in spec["records"]:
            merged = {**spec, **record}
            provenance = _provenance(article, heading, str(spec["start"]), raw_text)
            provenance["node_end_exclusive"] = spec["end"]
            entry = {
                "kind": record["kind"],
                "code": record["code"],
                "name": record["name"],
                "description": (
                    normalize_lineage_text(merged["description_text"])
                    if "description_text" in merged
                    else _plain_paths(content, merged["description_paths"])
                ),
                "source": provenance,
                "conditions": _conditions(merged, content),
                "condition_sources": _condition_sources(merged, content, article, heading),
                "features": _features(merged, content, article, heading),
                "issues": record.get("issues", []),
            }
            entry["bonuses"] = _plain_bonuses(merged, content, entry["features"])
            for field in (
                "affiliation_kind",
                "element_kind",
                "base_code",
                "variant",
                "forms",
                "aliases",
                "village_name",
                "related_elements",
                "related_affiliations",
                "role_limit",
                "is_dojutsu",
            ):
                if field in record:
                    entry[field] = record[field]
            if record["kind"] == "element":
                entry.setdefault("is_dojutsu", False)
                entry["has_chakra_control"] = record.get(
                    "has_chakra_control", not entry["is_dojutsu"] and record["code"] != "sakon_ukon"
                )
                entry["stages"] = []
                for stage in record.get("stages", []):
                    stage_text = source_text(_node_at(content, stage["node_path"]))
                    entry["stages"].append(
                        {
                            "code": stage["code"],
                            "name": stage["name"],
                            "description": stage.get("description")
                            or normalize_lineage_text(plain_source_text(_node_at(content, stage["node_path"]))),
                            "conditions": _conditions({**merged, **stage}, content),
                            "source": _provenance(article, heading, stage["node_path"], stage_text),
                            "aliases": stage.get("aliases", []),
                        }
                    )
            (standalone_features if record["kind"] == "standalone_feature" else entries).append(entry)

    identities = [(entry["kind"], entry["code"]) for entry in entries + standalone_features]
    if len(identities) != len(set(identities)):
        raise ValueError("Duplicate catalog entry identity")
    counts = dict(sorted(Counter(entry["kind"] for entry in entries + standalone_features).items()))
    counts.update(
        sources=len(articles),
        source_sections=len(covered_sections),
        features=sum(len(entry["features"]) for entry in entries + standalone_features),
        ambiguous=len(annotations.get("ambiguous", [])),
    )
    bundle = {
        "schema_version": 1,
        "effect_policy": "descriptive_only",
        "sources": manifest["sources"],
        "counts": counts,
        "covered_sections": covered_sections,
        "entries": entries,
        "standalone_features": standalone_features,
        "ambiguous": annotations.get("ambiguous", []),
    }
    bundle["bundle_sha256"] = hashlib.sha256(
        json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return bundle


def main() -> None:
    """Regenerate the reviewed JSON bundle using only local pinned sources."""
    catalog_root = Path(__file__).resolve().parents[4] / "data" / "catalogs"
    bundle = build_clan_bundle(catalog_root)
    (catalog_root / "clans.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps({"counts": bundle["counts"], "bundle_sha256": bundle["bundle_sha256"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
