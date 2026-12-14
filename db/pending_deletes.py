# db/pending_deletes.py
"""
Kechiktirilgan o'chirishlar bazada saqlanadi, shuning uchun bot
qayta ishga tushsa ham kinolar belgilangan vaqtda o'chiriladi.
"""
from __future__ import annotations

import time

from db.core import get_pool

# Bir yozuvni ishlov berishga "band qilish" muddati (sekund).
# Shu vaqt ichida o'chirilmasa, yozuv yana navbatga qaytadi.
CLAIM_LEASE_SEC = 300


async def schedule_delete(chat_id: int, message_id: int, due_at: int) -> None:
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO pending_deletes (
                chat_id, message_id, due_at, attempts, created_at
            )
            VALUES ($1, $2, $3, 0, $4)
            ON CONFLICT (chat_id, message_id) DO UPDATE SET
                due_at = LEAST(pending_deletes.due_at, EXCLUDED.due_at)
            """,
            int(chat_id),
            int(message_id),
            int(due_at),
            now,
        )


async def claim_due_deletes(limit: int = 50) -> list[dict]:
    """
    Vaqti kelgan yozuvlarni band qiladi va qaytaradi.
    Bir nechta jarayon bir vaqtda ishlasa ham bitta yozuvni
    faqat bittasi oladi (SKIP LOCKED).
    """
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            UPDATE pending_deletes AS p
            SET due_at = $1 + $2,
                attempts = p.attempts + 1
            WHERE p.id IN (
                SELECT id
                FROM pending_deletes
                WHERE due_at <= $1
                ORDER BY due_at
                LIMIT $3
                FOR UPDATE SKIP LOCKED
            )
            RETURNING p.id, p.chat_id, p.message_id,
                      p.attempts, p.created_at
            """,
            now,
            CLAIM_LEASE_SEC,
            int(limit),
        )

    return [dict(row) for row in rows]


async def remove_pending_delete(row_id: int) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM pending_deletes WHERE id = $1",
            int(row_id),
        )


async def retry_pending_delete(row_id: int, delay_sec: int) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE pending_deletes SET due_at = $2 WHERE id = $1",
            int(row_id),
            int(time.time()) + max(1, int(delay_sec)),
        )
