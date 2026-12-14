
# db/users.py
from __future__ import annotations

import time

from db.core import get_pool


async def upsert_user(
    user_id: int,
    username: str | None,
    full_name: str | None,
) -> None:
    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO users (
                user_id, username, full_name, joined_at, last_seen
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id) DO UPDATE SET
                username = COALESCE(EXCLUDED.username, users.username),
                full_name = COALESCE(EXCLUDED.full_name, users.full_name),
                last_seen = EXCLUDED.last_seen,
                is_bot_blocked = 0
            """,
            int(user_id), username, full_name, now, now
        )


async def upsert_user_profile(
    user_id: int,
    username: str | None,
    full_name: str | None,
) -> None:
    """Mini App uchun: profilni yangilaydi, lekin is_bot_blocked ga TEGMAYDI.

    Mini App'ni ochish botning shaxsiy chati ochiq ekanini bildirmaydi,
    shuning uchun "bloklagan" belgisini bu yerda 0 qilmaymiz.
    """
    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO users (
                user_id, username, full_name, joined_at, last_seen
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id) DO UPDATE SET
                username = COALESCE(EXCLUDED.username, users.username),
                full_name = COALESCE(EXCLUDED.full_name, users.full_name),
                last_seen = EXCLUDED.last_seen
            """,
            int(user_id), username, full_name, now, now
        )


async def ensure_user_exists(user_id: int) -> None:
    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO users (
                user_id, username, full_name, joined_at, last_seen
            )
            VALUES ($1, NULL, NULL, $2, $3)
            ON CONFLICT (user_id) DO NOTHING
            """,
            int(user_id), now, now
        )


async def count_users() -> int:
    pool = get_pool()

    async with pool.acquire() as conn:
        v = await conn.fetchval("SELECT COUNT(*) FROM users")

    return int(v or 0)
async def get_user_profile(user_id: int) -> dict | None:
    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT username, full_name
            FROM users
            WHERE user_id = $1
            """,
            int(user_id)
        )

    return dict(row) if row else None