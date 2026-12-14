import asyncio

from config import DATABASE_URL
from db.core import init_pool, get_pool
from db.migrations import migrate_access_tables


async def main():
    await init_pool(dsn=DATABASE_URL, min_size=1, max_size=2)

    pool = get_pool()

    try:
        async with pool.acquire() as conn:
            await migrate_access_tables(conn)

        print("✅ Access migratsiyasi muvaffaqiyatli bajarildi.")

    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
