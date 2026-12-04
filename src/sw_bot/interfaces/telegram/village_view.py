"""Literal Russian presentation for village cards and their public sections."""

from sw_bot.interfaces.telegram.style import StyledText, card
from sw_bot.messages import text as copy_text

SECTION_NAMES = {
    "shinobi": copy_text("village_view.text_01"),
    "teams": copy_text("village_view.text_02"),
    "organizations": copy_text("village_view.text_03"),
    "buildings": copy_text("village_view.text_04"),
    "missions": copy_text("style.text_25"),
    "documents": copy_text("village_view.text_06"),
    "treasury": copy_text("village_view.text_07"),
    "awareness": copy_text("village_view.text_08"),
    "map": copy_text("village_view.text_09"),
}
BUILDING_TYPES = {
    "defensive": copy_text("village_view.text_10"),
    "operational": copy_text("village_view.text_11"),
    "industrial": copy_text("village_view.text_12"),
    "entertainment": copy_text("village_view.text_13"),
    "special": copy_text("village_view.text_14"),
    "farm": copy_text("village_view.text_15"),
    "mine": copy_text("village_view.text_16"),
    "other": copy_text("village_view.text_17"),
}


def amount(value):
    """Group ryo without turning unknown balances into zero."""
    return copy_text("village_view.amount.text_01") if value is None else f"{value:,}".replace(",", " ")


def _overview_body(lines):
    """Emphasize summary labels, keeping values and village prose literal."""
    spans, offset = [], 0
    for line in lines:
        if ":" in line:
            spans.append((offset, offset + line.index(":") + 1))
        offset += len(line) + 1
    body = "\n".join(lines)
    return StyledText(body, bold_spans=spans, literal_spans=[(0, len(body))])


def render_village_card(village, *, administrative=False):
    """Render an explicit public allowlist, independent of administrative fields."""
    data = village.data
    title = data.get("full_name") or village.name
    if not administrative:
        return card(
            title,
            _overview_body(
                [copy_text("village_view.render_village_card.text_01", value=data.get("active_characters", 0))]
            ),
            icon=copy_text("icons.village"),
        )
    active, capacity = data.get("active_characters", 0), data.get("shinobi_capacity")
    lines = [
        copy_text(
            "village_view.render_village_card.text_02",
            value=data.get("leader_name") or copy_text("village_view.render_entry_body.text_01"),
        ),
        copy_text(
            "village_view.render_village_card.text_03",
            active=active,
            value=capacity if capacity is not None else copy_text("village.overview.no_limit"),
        ),
        copy_text("village_view.render_village_card.text_07", value=data.get("team_count", 0)),
    ]
    if data.get("budget_enabled", True):
        balance = data.get("budget_ryo")
        lines.extend(
            (
                "",
                (
                    copy_text("village.overview.budget", value=amount(balance))
                    if balance is not None
                    else copy_text("village.overview.budget_unknown")
                ),
            )
        )
    else:
        lines.extend(("", copy_text("village_view.render_village_card.text_08")))
    lines.append("")
    if data.get("buildings_enabled", True):
        counts = data.get("building_counts", {})
        lines.append(copy_text("village_view.render_village_card.text_04", value=sum(counts.values())))
        if data.get("farm_count") is not None:
            lines.append(copy_text("village.overview.farms", value=data["farm_count"]))
        if data.get("mine_count") is not None:
            lines.append(copy_text("village.overview.mines", value=data["mine_count"]))
    else:
        lines.append(copy_text("village_view.render_village_card.text_06"))
    if data.get("code") != "suna" and data.get("awareness"):
        lines.extend(("", copy_text("village.overview.awareness")))
        lines.extend(f"{row['target_name']}: {row['value']}/10" for row in data["awareness"])
    body = _overview_body(lines)
    if data.get("description"):
        body += "\n\n" + data["description"]
    return card(title, body, icon=copy_text("icons.village"))


def village_buttons(village, *, administrative=False):
    """Expose only sections supported by the village and the current actor."""
    village_id, data = village.village_id, village.data
    layout = (
        (
            ("shinobi",),
            ("teams", "organizations"),
            ("buildings", "map"),
            ("treasury", "documents"),
            ("missions", "awareness"),
        )
        if administrative
        else (("shinobi",), ("buildings",), ("documents",), ("map",))
    )
    available = set(SECTION_NAMES)
    if not data.get("buildings_enabled", True):
        available.discard("buildings")
    if not data.get("budget_enabled", True):
        available.discard("treasury")
    if data.get("code") == "suna":
        available.discard("awareness")
    rows = [
        [
            (
                (
                    copy_text("village_view.village_buttons.text_01")
                    if key == "buildings" and not administrative
                    else SECTION_NAMES[key]
                ),
                f"sw:vsection:{village_id}:{key}:0",
            )
            for key in row
            if key in available
        ]
        for row in layout
    ]
    rows = [row for row in rows if row]
    if administrative:
        rows.append(
            [
                (copy_text("village_view.village_buttons.text_05"), f"sw:vmanage:{village_id}"),
                (copy_text("vexport.button"), f"sw:vexport:{village_id}"),
            ]
        )
        rows.append([(copy_text("village_view.village_buttons.text_06"), "sw:admin")])
    return rows


def render_entry_body(section, entry):
    """Render native descriptions and the separately projected registered roster."""
    if section == "buildings":
        category = BUILDING_TYPES.get(
            entry.get("building_type_code"),
            entry.get("building_type_name") or copy_text("village_view.render_entry_body.text_01"),
        )
        return copy_text(
            "village_view.render_entry_body.text_02", category=category, value=entry.get("effect") or "не указан"
        )
    body = entry.get("body") or copy_text("village_view.render_entry_body.text_03")
    if section in {"teams", "organizations"}:
        members = entry.get("members", [])
        lines = [
            (
                copy_text("village_view.render_entry_body.text_04")
                if section == "buildings"
                else copy_text("village_view.render_entry_body.text_05")
            )
        ]
        lines.extend(
            f"• {member['name']}" + (f" · {member['role']}" if member.get("role") else "") for member in members
        )
        if not members:
            lines.append(
                copy_text("village_view.render_entry_body.text_06")
                if section == "buildings"
                else copy_text("village_view.render_entry_body.text_07")
            )
        body += "\n\n" + "\n".join(lines)
    return body


def render_missions(rows):
    """Show historical totals without inventing individual completed missions."""
    by_rank = {row["mission_rank"]: row for row in rows}
    if not by_rank:
        return copy_text("village_view.render_missions.text_01")
    lines = [copy_text("village_view.render_missions.text_02")]
    for rank in ("E", "D", "C", "B", "A", "S"):
        if rank in by_rank:
            row = by_rank[rank]
            lines.append(f"• {rank}: {row['success_count']} / {row['failure_count']}")
    return "\n".join(lines)


def render_section_item(section, item):
    """Convert one bounded row without exposing codes or internal identifiers."""
    name = item.get("name") or item.get("target_name") or copy_text("import_issues._objects.text_01")
    name = name[:80] + "…" if len(name) > 80 else name
    if section == "shinobi":
        return f"• {name}" + (f" · {item['rank_name']}" if item.get("rank_name") else "")
    if section == "awareness":
        return f"• {name}: {item['value']}/10"
    if section == "map":
        return copy_text(
            "village_view.render_section_item.text_02", name=name, map_x=item["map_x"], map_y=item["map_y"]
        )
    if section == "treasury":
        created = item.get("created_at")
        date = created.strftime("%d.%m.%Y") if hasattr(created, "strftime") else ""
        change = item.get("amount", item.get("amount_ryo", 0))
        reason = (
            copy_text("village_view.render_section_item.text_03")
            if item.get("category") == "opening_balance"
            else (item.get("description") or item.get("name") or copy_text("village_view.render_section_item.text_04"))[
                :120
            ]
        )
        balance = amount(item.get("balance_after", item.get("balance_after_ryo")))
        return copy_text(
            "village_view.render_section_item.text_05", date=date, value=amount(change), reason=reason, balance=balance
        )
    category = BUILDING_TYPES.get(item.get("building_type_code"))
    return f"• {name}" + (f" · {category}" if category else "")
