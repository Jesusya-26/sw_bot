"""Edit stage definitions as plain lines while retaining their stable identities."""

from copy import deepcopy

from sw_bot.messages import text as copy_text

from .element_stages import validate_stages


def format_stage_text(stages):
    """Show each code, name and description without exposing internal source metadata."""
    return "\n".join(
        f"{stage['code']} | {stage['name']} | {' '.join(stage.get('description', '').split())}"
        for stage in stages or []
    )


def parse_stage_text(text, previous=()):
    """Keep conditions and aliases when a known stage's readable fields change."""
    known = {stage["code"]: stage for stage in previous or []}
    result = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split("|", 2)]
        if len(parts) != 3:
            raise ValueError(copy_text("catalogs.stage_text.parse_stage_text.text_01"))
        code, name, description = parts
        result.append({**deepcopy(known.get(code, {})), "code": code, "name": name, "description": description})
    validate_stages(result)
    return result
