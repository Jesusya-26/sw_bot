"""Recover complete social rules from checksum-bound source annotations."""

import hashlib
from pathlib import Path

from sw_bot.integrations.telegraph import load_article
from sw_bot.modules.catalogs.import_contract import digest, name_key, read_json
from sw_bot.modules.catalogs.preparation import build_preview

ARTICLE_PATH = "Socialnye-tehniki-08-25"


def load_social_source_bundle(repository_root: Path | None = None) -> dict:
    """Rebuild full descriptions and retain source codes used by immutable origins."""
    root = repository_root or Path(__file__).resolve().parents[4]
    directory = root / "data" / "catalogs"
    manifest = read_json(directory / "sources" / "manifest.json")
    sources = [source for source in manifest["sources"] if source["article_path"] == ARTICLE_PATH]
    if len(sources) != 1:
        raise ValueError("Expected exactly one pinned social-techniques source.")
    source = sources[0]
    article = load_article(directory / "sources" / source["raw_file"])
    if article.article_path != ARTICLE_PATH or any(
        getattr(article, key) != source[key] for key in ("raw_sha256", "content_sha256")
    ):
        raise ValueError("Pinned social-techniques source checksum mismatch.")
    annotations = read_json(directory / "annotations" / "social-techniques.json")
    bundle = build_preview([article], [annotations])
    bundle["sources"][0]["annotation_sha256"] = digest(annotations)
    if bundle["sources"][0]["source_unit_count"] != bundle["sources"][0]["annotated_unit_count"]:
        raise ValueError("Every social-techniques source unit must be accounted for.")
    return bundle


def _source_node(content: list, path: str):
    """Locate an annotated source node by its immutable child path."""
    indexes = [int(index) for index in path.split(".")]
    node = content[indexes[0]]
    for index in indexes[1:]:
        node = node["children"][index]
    return node


def _styled_node(node) -> tuple[str, dict[str, list[tuple[int, int]]]]:
    """Flatten source text while retaining only supported, explicit node styles."""
    styles = {"bold_spans": [], "blockquote_spans": []}
    if isinstance(node, str):
        return node, styles
    if node.get("tag") == "br":
        return "\n", styles
    separator = "\n" if node.get("tag") in {"ol", "ul"} else ""
    chunks, offset = [], 0
    for index, child in enumerate(node.get("children", [])):
        if index:
            chunks.append(separator)
            offset += len(separator)
        text, child_styles = _styled_node(child)
        for kind, ranges in child_styles.items():
            styles[kind].extend((start + offset, end + offset) for start, end in ranges)
        chunks.append(text)
        offset += len(text)
    text = "".join(chunks)
    kind = {"strong": "bold_spans", "b": "bold_spans", "blockquote": "blockquote_spans"}.get(node.get("tag"))
    if kind and text:
        styles[kind].append((0, len(text)))
    return text, styles


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Keep overlapping source styles as one native Telegram entity."""
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        elif start < end:
            merged.append((start, end))
    return merged


def _fragment_styles(content: list, fragment: dict) -> tuple[str, dict[str, list[tuple[int, int]]]]:
    """Trim source-only boundary whitespace and project every style onto its text."""
    raw, runs = _styled_node(_source_node(content, fragment["node_path"]))
    text = raw.strip()
    removed = len(raw) - len(raw.lstrip())
    if text != fragment["raw_text"]:
        raise ValueError("Styled source text does not match the pinned source fragment.")
    styles = {"bold_spans": [], "blockquote_spans": []}
    for kind, ranges in runs.items():
        for start, end in ranges:
            start, end = max(0, start - removed), min(len(text), end - removed)
            if start < end:
                styles[kind].append((start, end))
    return text, styles


def _description_styles(content: list, entry: dict) -> dict:
    """Match every styled run against the full prepared description before export."""
    styles = {"bold_spans": [], "blockquote_spans": []}
    fragments = [entry["source"], *entry["source"]["additional_fragments"]]
    chunks, offset = [], 0
    for index, fragment in enumerate(fragments):
        if index:
            chunks.append("\n\n")
            offset += 2
        text, runs = _fragment_styles(content, fragment)
        for kind, ranges in runs.items():
            styles[kind].extend((start + offset, end + offset) for start, end in ranges)
        chunks.append(text)
        offset += len(text)
    description = "".join(chunks)
    if description != entry["fields"]["description"]:
        raise ValueError("Styled description does not match the complete prepared rules.")
    return {
        "description_sha256": hashlib.sha256(description.encode("utf-8")).hexdigest(),
        **{kind: _merge_ranges(ranges) for kind, ranges in styles.items()},
    }


def build_social_source_styles(repository_root: Path | None = None) -> dict:
    """Compile source-only style ranges without shipping duplicate article text."""
    root = repository_root or Path(__file__).resolve().parents[4]
    bundle = load_social_source_bundle(root)
    content = read_json(root / "data" / "catalogs" / "sources" / f"{ARTICLE_PATH}.json")["result"]["content"]
    entries = {}
    for entry in bundle["entries"]:
        style = _description_styles(content, entry)
        for name in (entry["name"], *entry["aliases"]):
            key = name_key(name)
            if key in entries:
                raise ValueError("Duplicate social-technique style identity.")
            entries[key] = style
    return {"content_sha256": bundle["sources"][0]["content_sha256"], "entries": entries}
