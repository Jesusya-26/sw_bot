"""Fetch bounded, sortable pages of shared catalog entries."""

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.catalogs.admin_contract import catalog_model, field_specs
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.item_names import postgres_name
from sw_bot.modules.catalogs.name_search import rank_names
from sw_bot.modules.catalogs.technique_order import rank_order_clause

FILTER_FIELDS = {
    "item": {"classification": "catalog_kind", "category": "category"},
    "combat": {"rank": "rank", "classification": "technique_type"},
    "social": {"classification": "category"},
    "clan": {"classification": "affiliation_kind"},
    "element": {"classification": "kind"},
}
FALLBACK_BATCH = 96


def _ordering(model, key, kind, sort):
    """Apply the requested order and finish with a stable identifier tie-breaker."""
    ascending_name = (model.name, key)
    if sort == "default":
        return (rank_order_clause(model.rank), *ascending_name) if kind == "combat" else ascending_name
    if sort == "name-asc":
        return ascending_name
    if sort == "name-desc":
        return (model.name.desc(), key)
    if sort == "classification":
        column = getattr(model, FILTER_FIELDS[kind]["classification"])
        return (sa.case((column.is_(None), 1), else_=0), column, *ascending_name)
    if kind == "combat" and sort in {"rank-asc", "rank-desc"}:
        rank = rank_order_clause(model.rank)
        order = rank if sort == "rank-asc" else rank.desc()
        return (sa.case((model.rank.is_(None), 1), else_=0), order, *ascending_name)
    raise ApplicationValidationError("Такой порядок сортировки недоступен в этом справочнике.")


def _filtered(statement, model, kind, filters, activity):
    """Validate filter values against the same field choices used by the editor."""
    if activity not in {"active", "inactive", "all"} or activity != "active" and not hasattr(model, "is_active"):
        raise ApplicationValidationError("Такой фильтр активности недоступен в этом справочнике.")
    if activity != "all" and hasattr(model, "is_active"):
        statement = statement.where(model.is_active.is_(activity == "active"))
    if not filters:
        return statement
    specs = {spec["path"]: spec for spec in field_specs(kind)}
    for field, value in filters.items():
        column = FILTER_FIELDS[kind].get(field)
        if column is None:
            raise ApplicationValidationError("Такой фильтр недоступен в этом справочнике.")
        spec = specs[f"fields.{column}"]
        attribute = getattr(model, column)
        if value == "unset" and spec["nullable"]:
            statement = statement.where(attribute.is_(None))
        elif any(choice["value"] == value for choice in spec["choices"]):
            statement = statement.where(attribute == value)
        else:
            raise ApplicationValidationError(f"Недопустимое значение фильтра «{spec['label']}».")
    return statement


async def matching_rows(connection, statement, query, offset, limit, *, ranked=False):
    """Page in SQL; keep the SQLite fallback bounded and Unicode-correct."""
    if query and ranked:
        rows = (await connection.execute(statement.limit(10_000))).mappings()
        return rank_names(rows, query)[offset : offset + limit]
    if not query or connection.dialect.name == "postgresql":
        if query:
            statement = statement.where(postgres_name(statement.selected_columns.name).contains(query, autoescape=True))
        return (await connection.execute(statement.offset(offset).limit(limit))).mappings().all()
    matches = []
    start = 0
    while len(matches) < limit:
        page = (await connection.execute(statement.offset(start).limit(FALLBACK_BATCH))).mappings().all()
        for row in page:
            if query in name_key(row["name"]):
                if offset:
                    offset -= 1
                else:
                    matches.append(row)
                    if len(matches) == limit:
                        return matches
        if len(page) < FALLBACK_BATCH:
            break
        start += FALLBACK_BATCH
    return matches


# Page bounds, ordering and filters are explicit both here and at the HTTP boundary.
# pylint: disable-next=too-many-arguments,too-many-locals
async def list_entries(connection, kind, *, query, offset, limit, sort, filters, activity):
    """Read the requested page without projecting full catalog definitions."""
    model = catalog_model(kind)
    key = next(iter(model.__table__.primary_key.columns))
    metadata = list(FILTER_FIELDS[kind].values())
    if hasattr(model, "is_active"):
        metadata.append("is_active")
    statement = sa.select(key.label("entry_id"), model.name, *(getattr(model, field) for field in metadata)).where(
        catalog_entry_available(kind, key)
    )
    statement = _filtered(statement, model, kind, filters, activity).order_by(*_ordering(model, key, kind, sort))
    size = min(20, max(1, limit))
    rows = await matching_rows(
        connection, statement, name_key(query), max(0, offset), size + 1, ranked=kind in {"item", "combat", "social"}
    )
    return {
        "entries": [
            {"entry_id": row["entry_id"], "name": row["name"], "attributes": {field: row[field] for field in metadata}}
            for row in rows[:size]
        ],
        "has_more": len(rows) > size,
    }
