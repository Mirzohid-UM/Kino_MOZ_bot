"""Takror kino / qism yozuvlari: o'qish va bot bazasidan o'chirish.

Kanaldagi postlarga tegilmaydi.
"""

from __future__ import annotations

import json
import time

from db.core import get_pool
from db.film_groups import move_film_data

# rank: poster / tasdiqlangan ma'lumoti bor post qoladi, keyin eng yangisi.
_FILM_ROWS_SQL = """
SELECT m.id, m.channel_id, m.message_id, m.quality, m.file_size, m.file_unique_id,
       m.duration, m.created_at, m.variant_key, m.season, m.episode,
       COALESCE(m.title_raw, m.title) AS title,
       COALESCE(md.release_year, md.caption_year) AS year,
       CASE WHEN md.poster_file_id IS NOT NULL
              OR (md.review_status = 'approved'
                  AND md.metadata_source IS DISTINCT FROM 'caption') THEN 2
            WHEN md.movie_id IS NOT NULL THEN 1 ELSE 0 END AS meta
FROM movies m
LEFT JOIN movie_metadata md ON md.movie_id = m.id
WHERE m.kind = 'film' AND m.variant_key IS NOT NULL
"""

_EPISODE_ROWS_SQL = """
SELECT e.id, e.channel_id, e.message_id, e.quality, e.file_size, e.file_unique_id,
       e.duration, e.created_at, e.series_id, se.number AS season, e.episode, e.source,
       s.name AS title
FROM episodes e
JOIN seasons se ON se.id = e.season_id
JOIN series s ON s.id = e.series_id
"""


def _film(r) -> dict:
    d = dict(r)
    # "1-qism" va "2-qism" nomdan kesilgan bo'lishi mumkin: alohida guruh.
    d["group"] = (d["variant_key"], d["season"], d["episode"])
    d["rank"] = (d["meta"], d["created_at"] or 0, d["id"])
    return d


def _episode(r) -> dict:
    d = dict(r)
    d["group"] = (d["series_id"], d["season"], d["episode"])
    d["year"] = None
    d["rank"] = (d["source"] == "channel", d["created_at"] or 0, d["id"])
    return d


async def film_rows() -> list[dict]:
    async with get_pool().acquire() as conn:
        return [_film(r) for r in await conn.fetch(_FILM_ROWS_SQL + " ORDER BY m.id")]


async def episode_rows() -> list[dict]:
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            _EPISODE_ROWS_SQL + " ORDER BY s.name, se.number, e.episode, e.id")
    return [_episode(r) for r in rows]


async def save_film_file(movie_id: int, *, quality, file_size, file_unique_id, duration) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE movies SET quality = COALESCE(quality, $2),
                   file_size = COALESCE($3, file_size),
                   file_unique_id = COALESCE($4, file_unique_id),
                   duration = COALESCE($5, duration)
            WHERE id = $1
            """,
            int(movie_id), quality, file_size, file_unique_id, duration)


def _unchanged(current: dict | None, planned: dict) -> bool:
    return current is not None and all(
        current[k] == planned[k] for k in ("group", "quality", "file_unique_id"))


async def _audit(conn, actor_id: int, action: str, keep: dict, drops: list[dict]) -> None:
    await conn.execute(
        """
        INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
        VALUES ($1, $2, $3, $4::jsonb, $5)
        """,
        int(actor_id), action, int(keep["id"]),
        json.dumps({"kept": [keep["channel_id"], keep["message_id"]],
                    "deleted": [[d["channel_id"], d["message_id"], d["title"]]
                                for d in drops]}, ensure_ascii=False),
        int(time.time()))


async def delete_film_duplicates(item: dict, *, actor_id: int) -> int:
    """Rejadagi takrorlarni o'chiradi. Reja tuzilgandan beri o'zgargan bo'lsa 0.

    O'chgan postning nomlari qolgan postga muqobil nom bo'lib o'tadi.
    """
    planned = [item["keep"], *item["drops"]]
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            current = {r["id"]: _film(r) for r in await conn.fetch(
                _FILM_ROWS_SQL + " AND m.id = ANY($1::bigint[]) FOR UPDATE OF m",
                [p["id"] for p in planned])}
            keep = current.get(item["keep"]["id"])
            if not _unchanged(keep, item["keep"]):
                return 0
            drops = [current[d["id"]] for d in item["drops"]
                     if _unchanged(current.get(d["id"]), d)]
            now = int(time.time())
            for d in drops:
                await conn.execute(
                    """
                    INSERT INTO movie_aliases (channel_id, message_id, alias_raw,
                                               alias_norm, created_at)
                    SELECT $1, $2, x.r, x.n, $5 FROM (
                        SELECT alias_raw AS r, alias_norm AS n FROM movie_aliases
                        WHERE channel_id = $3 AND message_id = $4
                        UNION
                        SELECT COALESCE(title_raw, title), title_norm FROM movies
                        WHERE channel_id = $3 AND message_id = $4
                    ) x
                    WHERE COALESCE(x.n, '') <> ''
                    ON CONFLICT (channel_id, message_id, alias_norm) DO NOTHING
                    """,
                    keep["channel_id"], keep["message_id"],
                    d["channel_id"], d["message_id"], now)
                for table in ("movie_ratings", "movie_comments", "rating_prompts",
                              "film_alerts"):
                    await conn.execute(
                        f"UPDATE {table} SET movie_id = $2 WHERE movie_id = $1",
                        d["id"], keep["id"])
                await conn.execute(
                    "DELETE FROM movie_aliases WHERE channel_id = $1 AND message_id = $2",
                    d["channel_id"], d["message_id"])
                await conn.execute("DELETE FROM movies WHERE id = $1", d["id"])
                await move_film_data(conn, d["variant_key"], keep["variant_key"])
            if drops:
                await _audit(conn, actor_id, "movie_dedup", keep, drops)
    return len(drops)


async def delete_episode_duplicates(item: dict, *, actor_id: int) -> int:
    """Qism takrorlari: serial, fasl va qism o'zgarmagan bo'lsagina o'chadi."""
    planned = [item["keep"], *item["drops"]]
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            current = {r["id"]: _episode(r) for r in await conn.fetch(
                _EPISODE_ROWS_SQL + " WHERE e.id = ANY($1::bigint[]) FOR UPDATE OF e",
                [p["id"] for p in planned])}
            keep = current.get(item["keep"]["id"])
            if not _unchanged(keep, item["keep"]):
                return 0
            drops = [current[d["id"]] for d in item["drops"]
                     if _unchanged(current.get(d["id"]), d)]
            if drops:
                await conn.execute("DELETE FROM episodes WHERE id = ANY($1::bigint[])",
                                   [d["id"] for d in drops])
                await _audit(conn, actor_id, "episode_dedup", keep, drops)
    return len(drops)
