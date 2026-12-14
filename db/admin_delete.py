"""Admin uchun kino postini topish va o'chirish (bot bazasidan)."""

from __future__ import annotations

import json
import time

from db.core import get_pool
from db.utils import normalize

_COLS = """
    m.id, m.channel_id, m.message_id, m.kind, m.quality, m.file_size,
    m.duration, m.variant_key, COALESCE(m.title_raw, m.title) AS title
"""


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def find_movies(query: str, limit: int = 15) -> list[dict]:
    """Nom yoki alias bo'yicha qidiradi (barcha so'zlar qatnashishi kerak)."""
    q = normalize(str(query or "")).strip()
    tokens = [t for t in q.split() if len(t) >= 2][:6]
    if not tokens:
        return []
    patterns = ["%" + _escape_like(t) + "%" for t in tokens]
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT {_COLS}
            FROM movies m
            WHERE (
                SELECT bool_and(COALESCE(m.title_norm, '') LIKE p)
                FROM unnest($1::text[]) AS p
            ) OR EXISTS (
                SELECT 1 FROM movie_aliases a
                WHERE a.channel_id = m.channel_id AND a.message_id = m.message_id
                  AND (SELECT bool_and(a.alias_norm LIKE p) FROM unnest($1::text[]) AS p)
            )
            ORDER BY length(COALESCE(m.title_norm, '')), m.message_id DESC
            LIMIT $2
            """,
            patterns, int(limit),
        )
    return [dict(r) for r in rows]


async def find_by_message_id(message_id: int, channel_ids: list[int]) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT {_COLS} FROM movies m "
            "WHERE m.message_id = $1 AND m.channel_id = ANY($2::bigint[])",
            int(message_id), [int(c) for c in channel_ids],
        )
    return [dict(r) for r in rows]


async def get_movie(movie_id: int) -> dict | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(f"SELECT {_COLS} FROM movies m WHERE m.id = $1",
                                  int(movie_id))
    return dict(row) if row else None


async def delete_movie(movie: dict, *, actor_id: int, from_channel: bool) -> None:
    """Kino yozuvi, aliaslari (metadata CASCADE) o'chadi; audit_log ga yoziladi."""
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "DELETE FROM movie_aliases WHERE channel_id = $1 AND message_id = $2",
                int(movie["channel_id"]), int(movie["message_id"]))
            await conn.execute("DELETE FROM movies WHERE id = $1", int(movie["id"]))
            await conn.execute(
                """
                INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
                VALUES ($1, 'movie_delete', $2, $3::jsonb, $4)
                """,
                int(actor_id), int(movie["id"]),
                json.dumps({
                    "channel_id": movie["channel_id"],
                    "message_id": movie["message_id"],
                    "title": movie["title"],
                    "from_channel": from_channel,
                }, ensure_ascii=False),
                int(time.time()),
            )
