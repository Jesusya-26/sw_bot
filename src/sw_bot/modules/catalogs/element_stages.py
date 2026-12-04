"""Validate explicit hereditary ability stages without selecting a character's stage."""

import json
import re

from sw_bot.messages import text as copy_text


def validate_stages(stages) -> None:
    """Require stable unique codes, readable names, and JSON-safe source metadata."""
    if not isinstance(stages, list) or len(stages) > 500:
        raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_01"))
    try:
        encoded = json.dumps(stages, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if json.loads(encoded) != stages:
            raise ValueError("JSON round trip changes stage metadata.")
    except (TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_02")) from exc
    seen = set()
    for stage in stages:
        if not isinstance(stage, dict):
            raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_03"))
        code = stage.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) or code in seen:
            raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_04"))
        seen.add(code)
        name = stage.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_05"))
        if not isinstance(stage.get("description"), str):
            raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_06"))
        for field in ("conditions", "aliases"):
            if field in stage and (
                not isinstance(stage[field], list)
                or any(not isinstance(value, str) or not value.strip() for value in stage[field])
            ):
                raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_07", field=field))
        if "source" in stage and not isinstance(stage["source"], dict):
            raise ValueError(copy_text("catalogs.element_stages.validate_stages.text_08"))
