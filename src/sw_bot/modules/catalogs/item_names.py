"""Match item names with different word order while preserving modifiers."""

import re

import sqlalchemy as sa

from sw_bot.database.models import ItemTemplate
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.name_search import rank_names

SQL_CASE_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯІЇЄҐ"
SQL_CASE_LOWER = SQL_CASE_UPPER.lower().replace("ё", "е")


def name_tokens(name: str) -> tuple[str, ...]:
    """Ignore punctuation and order, retaining every word including qualifiers."""
    return tuple(sorted(re.findall(r"[^\W_]+", name_key(name))))


def postgres_name(column):
    """Normalize Russian names even when PostgreSQL uses the C locale."""
    source = sa.func.normalize(column, sa.literal_column("NFKC"))
    folded = sa.func.translate(sa.func.lower(source), SQL_CASE_UPPER, SQL_CASE_LOWER)
    folded = sa.func.replace(sa.func.replace(folded, "ё", "е"), "ß", "ss")
    return sa.func.btrim(sa.func.regexp_replace(folded, r"\s+", " ", "g"))


async def named_candidates(connection, statement, identifier, reference, *, limit, ranked=False):
    """Find the same words in any order, preferring full matches to longer variants."""
    wanted = name_tokens(reference)
    if not wanted:
        return []
    column = statement.selected_columns.name
    if ranked:
        rows = (await connection.execute(statement.order_by(column, identifier).limit(10_000))).mappings()
        return [dict(row) for row in rank_names(rows, reference)[:limit]]
    if connection.dialect.name == "postgresql":
        normalized = postgres_name(column)
        words = sa.func.regexp_replace(normalized, r"[[:punct:]«»„“”–—]", " ", "g")
        # Prefer canonical-size names so a base entry is found ahead of modified variants.
        word_count = sa.func.cardinality(sa.func.regexp_split_to_array(sa.func.btrim(words), r"\s+"))
        rows = (
            (
                await connection.execute(
                    statement.where(*(normalized.contains(token, autoescape=True) for token in dict.fromkeys(wanted)))
                    .order_by(
                        sa.desc(normalized == name_key(reference)),
                        sa.desc(word_count == len(wanted)),
                        column,
                        identifier,
                    )
                    .limit(limit)
                )
            )
            .mappings()
            .all()
        )
    else:
        rows = []
        for offset in range(0, 10_000, 96):
            page = (
                (await connection.execute(statement.order_by(column, identifier).offset(offset).limit(96)))
                .mappings()
                .all()
            )
            rows.extend(row for row in page if all(token in name_key(row["name"]) for token in wanted))
            if len(page) < 96:
                break
    return sorted(
        (dict(row) for row in rows),
        key=lambda row: (name_key(row["name"]) != name_key(reference), name_tokens(row["name"]) != wanted),
    )[:limit]


async def item_name_candidates(connection, reference, *conditions, limit=50):
    """Return a bounded candidate set, ordered by exact name before alternatives."""
    return await named_candidates(
        connection,
        sa.select(ItemTemplate).where(ItemTemplate.is_active.is_(True), *conditions),
        ItemTemplate.item_template_id,
        reference,
        limit=limit,
        ranked=True,
    )
