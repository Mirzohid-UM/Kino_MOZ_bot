"""Keyin ko'raman ro'yxati: har bir film bir marta, sifatidan qat'i nazar."""

from __future__ import annotations

import time

from db.core import get_pool
from db.recommend import CARD_COLS, FILMS_SQL

MAX_SAVED = 200


class ListFull(Exception):
    pass


async def save_for_later(user_id: int, film_key: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Bir vaqtdagi bosishlar chegaradan oshib ketmasin.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('watch_later'), $1)",
                               int(user_id) % 2**31)
            others = await conn.fetchval(
                "SELECT COUNT(*) FROM watch_later WHERE user_id = $1 AND film_key <> $2",
                int(user_id), film_key)
            if others >= MAX_SAVED:
                raise ListFull(f"Ro‘yxatda {MAX_SAVED} ta kino bor. Avval birortasini oling.")
            await conn.execute(
                """
                INSERT INTO watch_later (user_id, film_key, created_at) VALUES ($1, $2, $3)
                ON CONFLICT DO NOTHING
                """, int(user_id), film_key, int(time.time()))


async def remove_from_later(user_id: int, film_key: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM watch_later WHERE user_id = $1 AND film_key = $2",
                           int(user_id), film_key)


async def is_saved(user_id: int, film_key: str) -> bool:
    pool = get_pool()
    async with pool.acquire() as conn:
        return bool(await conn.fetchval(
            "SELECT 1 FROM watch_later WHERE user_id = $1 AND film_key = $2",
            int(user_id), film_key))


async def saved_movies(user_id: int) -> list[dict]:
    """Oxirgi saqlangani birinchi. Bazadan o'chgan filmlar chiqmaydi."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT {CARD_COLS}
            FROM watch_later w JOIN {FILMS_SQL} f USING (film_key)
            WHERE w.user_id = $1
            ORDER BY w.created_at DESC, f.id DESC
            """, int(user_id))
    return [dict(r) for r in rows]
