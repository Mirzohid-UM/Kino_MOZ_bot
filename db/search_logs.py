
# db/search_logs.py
from __future__ import annotations

import time

from db.core import get_pool


async def log_search(*, user_id: int, query: str, found: int) -> None:
    query = str(query).strip()[:500]
    found = max(0, int(found))

    if not query:
        return

    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO search_logs (user_id, query, found, created_at)
            VALUES ($1, $2, $3, $4)
            """,
            int(user_id), query, found, now
        )
