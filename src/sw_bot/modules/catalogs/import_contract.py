"""Bind explicit import decisions to reproducible, evidence-preserving catalog bundles."""

import hashlib
import json
import unicodedata
from pathlib import Path

from sw_bot.integrations.telegraph import load_article
from sw_bot.modules.catalogs.preparation import build_preview


def read_json(path: Path) -> dict:
    """Read bounded JSON without nonfinite numbers or duplicate object keys."""
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Catalog JSON exceeds 32 MiB.")

    def pairs(items):
        """Build a JSON object while rejecting duplicate keys in the source document."""
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        """Reject nonfinite JSON numbers before they can enter catalog validation."""
        raise ValueError(f"Nonfinite JSON constant: {value}")

    result = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object.")
    return result


def digest(value) -> str:
    """Fingerprint JSON values using a stable encoding, without trusting supplied hashes."""
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def bundle_digest(bundle: dict) -> str:
    """Include source revisions and full candidate definitions in the review identity."""
    return digest(
        {**{key: bundle[key] for key in ("schema_version", "sources", "entries")}, "notes": bundle.get("notes", [])}
    )


def name_key(name: str) -> str:
    """Normalize catalog names consistently with the offline preparation stage."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().replace("ё", "е").split())


def load_bundle(sources: Path, annotations: Path) -> dict:
    """Rebuild validated candidates from pinned sources instead of trusting an edited preview."""
    source_paths = [path for path in sorted(sources.glob("*.json")) if path.name != "manifest.json"]
    annotation_paths = sorted(annotations.glob("*.json"))
    if not source_paths or not annotation_paths:
        raise ValueError("Source snapshots and annotations are required.")
    specs = [read_json(path) for path in annotation_paths]
    bundle = build_preview([load_article(path) for path in source_paths], specs)
    annotations_by_article = {spec["article_path"]: spec for spec in specs}
    for source, path in zip(bundle["sources"], source_paths):
        source["raw_response"] = read_json(path)
        source["annotations"] = annotations_by_article[source["article_path"]]
        source["annotation_sha256"] = digest(source["annotations"])
    return bundle


def is_blocked(entry: dict) -> bool:
    """Keep unsupported services, structural errors, and unconfirmed weights out of imports."""
    return (
        entry["kind"] not in {"item_template", "social_technique"}
        or any(issue.get("severity") == "blocking" for issue in entry.get("issues", []))
        or entry.get("attributes", {}).get("weight_rule", {}).get("basis") == "proposed"
    )


def validate_decisions(bundle: dict, decisions: dict) -> None:
    """Require a complete reviewed manifest and explicit reuse targets; never overwrite records."""
    if decisions.get("schema_version") != 1 or decisions.get("bundle_sha256") != bundle_digest(bundle):
        raise ValueError("Reviewed bundle checksum does not match the current sources and annotations.")
    if decisions.get("reviewed") is not True:
        raise ValueError("Mark the decision manifest reviewed only after checking its proposed actions.")
    choices = decisions.get("entries")
    if not isinstance(choices, dict) or set(choices) != {entry["code"] for entry in bundle["entries"]}:
        raise ValueError("Decisions must cover every candidate exactly once.")
    for entry in bundle["entries"]:
        choice = choices[entry["code"]]
        if not isinstance(choice, dict) or set(choice) - {
            "action",
            "target_id",
            "target_sha256",
            "allow_name_collision",
            "comment",
        }:
            raise ValueError(f"Invalid decision for {entry['name']}.")
        action = choice.get("action")
        if action not in {"create", "reuse", "skip"}:
            raise ValueError(f"Unknown import action for {entry['name']}.")
        target = choice.get("target_id")
        if action == "reuse" and (not isinstance(target, int) or isinstance(target, bool) or target <= 0):
            raise ValueError(f"Select an existing target for {entry['name']}.")
        fingerprint = choice.get("target_sha256")
        if action == "reuse" and (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or any(c not in "0123456789abcdef" for c in fingerprint)
        ):
            raise ValueError(f"Bind the reviewed target snapshot for {entry['name']}.")
        if action != "reuse" and target is not None:
            raise ValueError(f"Only reuse may select a target for {entry['name']}.")
        if "allow_name_collision" in choice and not isinstance(choice["allow_name_collision"], bool):
            raise ValueError("allow_name_collision must be a boolean.")
        if action != "skip" and is_blocked(entry):
            raise ValueError(f"Unresolved or unsupported candidate: {entry['name']}.")
