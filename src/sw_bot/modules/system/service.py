"""/system routers services is defined here."""

from sqlalchemy import select, text

from sw_bot.database.manager import PostgresConnectionManager


async def ping_db(connection_manager: PostgresConnectionManager, readonly: bool) -> bool:
    """Report whether the configured database connection is reachable."""
    conn_future = connection_manager.get_connection() if not readonly else connection_manager.get_ro_connection()

    query = select(text("1"))
    async with conn_future as conn:
        res = (await conn.execute(query)).scalar_one()
        return res == 1
