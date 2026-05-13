import asyncio
import os
import asyncpg

_pool: asyncpg.Pool | None = None


def _dsn() -> str:
    return (
        f"postgresql://{os.getenv('POSTGRES_USER', 'postgres')}"
        f":{os.getenv('POSTGRES_PASSWORD', 'postgres')}"
        f"@{os.getenv('POSTGRES_HOST', 'localhost')}"
        f":{os.getenv('POSTGRES_PORT', '5432')}"
        f"/{os.getenv('POSTGRES_DB', 'helloworld')}"
    )


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(_dsn(), min_size=5, max_size=20)
    return _pool


async def get_connection() -> asyncpg.Connection:
    return await asyncpg.connect(_dsn())


async def wait_and_init_db() -> None:
    """Retry connecting to Postgres and create schema + seed data."""
    for attempt in range(30):
        try:
            conn = await asyncpg.connect(_dsn())
            break
        except Exception:
            if attempt == 29:
                raise
            await asyncio.sleep(1)

    async with conn.transaction():
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS greetings (
                id         SERIAL PRIMARY KEY,
                message    TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )
        count = await conn.fetchval("SELECT COUNT(*) FROM greetings")
        if count == 0:
            await conn.execute(
                "INSERT INTO greetings (message) VALUES ($1)",
                "Hello World from PostgreSQL!",
            )

    await conn.close()
