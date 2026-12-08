
# db/broadcast.py
from __future__ import annotations

import time

from .core import get_pool


async def list_all_users() -> list[int]:
    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT user_id
            FROM users
            WHERE is_banned = 0
              AND is_bot_blocked = 0
            ORDER BY user_id
            """
        )

    return [int(row["user_id"]) for row in rows]


async def list_unsubscribed_users() -> list[int]:
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT u.user_id
            FROM users AS u
            WHERE u.is_banned = 0
              AND u.is_bot_blocked = 0
              AND NOT EXISTS (
                  SELECT 1
                  FROM user_access AS ua
                  WHERE ua.user_id = u.user_id
                    AND ua.expires_at > $1
              )
            ORDER BY u.user_id
            """,
            now,
        )

    return [int(row["user_id"]) for row in rows]


async def set_user_blocked(user_id: int) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE users
            SET is_bot_blocked = 1
            WHERE user_id = $1
            """,
            int(user_id),
        )
