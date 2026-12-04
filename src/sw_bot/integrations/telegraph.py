"""Read saved Telegraph API responses as evidence, without fetching or executing content."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SourceUnit:
    """One list entry and the heading context needed to interpret it."""

    node_path: str
    section: tuple[str, ...]
    raw_text: str


@dataclass(frozen=True)
class ArticleSnapshot:  # pylint: disable=too-many-instance-attributes
    """A complete source snapshot with stable content and byte-level checksums."""

    article_path: str
    url: str
    title: str
    raw_sha256: str
    content_sha256: str
    full_text: str
    blocks: dict[str, str]
    units: tuple[SourceUnit, ...]


def node_text(node) -> str:
    """Flatten Telegraph nodes while retaining explicit lines and original inline spacing."""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(node_text(child) for child in node)
    if not isinstance(node, dict):
        raise ValueError("Invalid Telegraph content node.")
    if node.get("tag") == "br":
        return "\n"
    children = node.get("children", [])
    if node.get("tag") in {"ul", "ol"}:
        return "\n".join(node_text(child) for child in children)
    return node_text(children)


def load_article(path: Path) -> ArticleSnapshot:
    """Validate a local API response and distinguish list entries from navigation."""
    raw = path.read_bytes()
    if len(raw) > 10 * 1024 * 1024:
        raise ValueError("Telegraph snapshot exceeds 10 MiB.")
    payload = json.loads(raw)
    if payload.get("ok") is not True or not isinstance(payload.get("result"), dict):
        raise ValueError("Expected a successful Telegraph API response.")
    page = payload["result"]
    article_path = page.get("path", "")
    if not re.fullmatch(r"[A-Za-z0-9-]+", article_path):
        raise ValueError("Invalid Telegraph article path.")
    if page.get("url") != f"https://telegra.ph/{article_path}":
        raise ValueError("Telegraph URL does not match the article path.")
    content = page.get("content")
    if not isinstance(content, list) or not isinstance(page.get("title"), str):
        raise ValueError("Expected an article title and content array.")
    blocks, units = _extract_content(content)
    canonical = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    full_text = "\n\n".join(blocks[str(index)] for index in range(len(content)))
    return ArticleSnapshot(
        article_path=article_path,
        url=page["url"],
        title=page["title"],
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        content_sha256=hashlib.sha256(canonical).hexdigest(),
        full_text=full_text,
        blocks=blocks,
        units=tuple(units),
    )


def _extract_content(content: list) -> tuple[dict[str, str], tuple[SourceUnit, ...]]:
    """Keep headings and list positions separate from the complete article text."""
    blocks, units = {}, []
    heading, subheading, mechanism_group = "", "", ""
    for index, node in enumerate(content):
        if not isinstance(node, dict):
            raise ValueError("Expected top-level Telegraph elements.")
        tag = node.get("tag")
        text = node_text(node).strip()
        blocks[str(index)] = text
        if tag == "h3":
            heading, subheading, mechanism_group = text, "", ""
        elif tag == "h4":
            subheading, mechanism_group = text, ""
        elif tag == "p" and re.match(r"^(Простые|Сложные|Особые)\s*\(", text):
            mechanism_group = text
        if tag not in {"ul", "ol"}:
            continue
        for child_index, child in enumerate(node.get("children", [])):
            child_path = f"{index}.{child_index}"
            child_text = node_text(child).strip()
            blocks[child_path] = child_text
            if heading:
                context = tuple(value for value in (heading, subheading, mechanism_group) if value)
                units.append(SourceUnit(child_path, context, child_text))
    return blocks, tuple(units)
