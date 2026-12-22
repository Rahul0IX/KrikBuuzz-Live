"""Async Postgres access: one pool, small helpers, and a transaction context manager."""
from contextlib import asynccontextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import settings

pool: AsyncConnectionPool | None = None

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
MIGRATION_LOCK_ID = 727_274  # advisory lock so two instances do not migrate at once


async def open_pool() -> None:
    global pool
    pool = AsyncConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=20,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    await pool.open(wait=True)


async def close_pool() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None


async def migrate() -> None:
    """Apply the idempotent schema."""
    sql = SCHEMA_FILE.read_text()
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_ID,))
        try:
            await conn.execute(sql)
            await conn.commit()
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_ID,))
            await conn.commit()


async def fetch_one(sql: str, params=None):
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        return await cur.fetchone()


async def fetch_all(sql: str, params=None):
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        return await cur.fetchall()


async def execute(sql: str, params=None) -> None:
    async with pool.connection() as conn:
        await conn.execute(sql, params)


@asynccontextmanager
async def transaction():
    """Yield a connection inside a transaction; commits on success, rolls back on error."""
    async with pool.connection() as conn:
        async with conn.transaction():
            yield conn
