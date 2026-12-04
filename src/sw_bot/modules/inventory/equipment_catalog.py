"""Load only missing catalog ancestors needed to resolve equipment rules."""

import sqlalchemy as sa

from sw_bot.database import models as db


async def equipment_definitions(connection, templates):
    """Keep caller-provided reviewed definitions and fetch their missing bases in batches."""
    definitions = {row["item_template_id"]: row for row in templates}
    pending = {
        row["base_template_id"] for row in templates if row.get("base_template_id") is not None
    } - definitions.keys()
    while pending:
        rows = (
            (
                await connection.execute(
                    sa.select(db.ItemTemplate.__table__).where(db.ItemTemplate.item_template_id.in_(pending))
                )
            )
            .mappings()
            .all()
        )
        definitions.update({row["item_template_id"]: row for row in rows})
        pending = {
            row["base_template_id"] for row in rows if row.get("base_template_id") is not None
        } - definitions.keys()
    return definitions
