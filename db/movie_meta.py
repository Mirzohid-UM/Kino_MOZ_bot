"""Yangi kino uchun poster / ma'lumot: TMDB, boshqa sifatdan nusxa, admin qo'lda."""

from __future__ import annotations

import time

from db.core import get_pool

_COPY_COLS = ("poster_url", "poster_file_id", "trailer_url", "description",
              "release_year", "genres", "duration_minutes", "metadata_source")


async def film_for_meta(channel_id: int, message_id: int) -> dict | None:
    """Post bo'yicha kino: id, nom, aliaslar va metadata bormi."""
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT m.id, m.kind, m.variant_key, m.title_norm,
                   COALESCE(m.title_raw, m.title) AS title_raw,
                   COALESCE(array_agg(a.alias_raw ORDER BY a.id)
                            FILTER (WHERE a.alias_raw IS NOT NULL), '{}') AS aliases,
                   EXISTS (SELECT 1 FROM movie_metadata md
                           WHERE md.movie_id = m.id) AS has_meta
            FROM movies m
            LEFT JOIN movie_aliases a
                   ON a.channel_id = m.channel_id AND a.message_id = m.message_id
            WHERE m.channel_id = $1 AND m.message_id = $2
            GROUP BY m.id
            """,
            int(channel_id), int(message_id),
        )
    if not row:
        return None
    d = dict(row)
    d["aliases"] = list(d["aliases"] or [])
    return d


async def group_ids(movie_id: int) -> list[int]:
    """Shu kinoning barcha sifatdagi postlari (o'zi birinchi)."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT m2.id FROM movies m
            JOIN movies m2
              ON m2.id = m.id
              OR (m.variant_key IS NOT NULL AND m2.variant_key = m.variant_key
                  AND m2.kind = 'film')
            WHERE m.id = $1
            ORDER BY (m2.id = m.id) DESC, m2.id DESC
            """,
            int(movie_id),
        )
    return [int(r["id"]) for r in rows]


async def copy_from_sibling(movie_id: int) -> bool:
    """Boshqa sifatdagi postda tasdiqlangan ma'lumot bo'lsa, shundan nusxa oladi."""
    ids = await group_ids(movie_id)
    others = [i for i in ids if i != int(movie_id)]
    if not others:
        return False
    cols = ", ".join(_COPY_COLS)
    pool = get_pool()
    async with pool.acquire() as conn:
        status = await conn.execute(
            f"""
            INSERT INTO movie_metadata (movie_id, {cols}, review_status,
                                        created_at, updated_at)
            SELECT $1, {cols}, 'approved', $3, $3
            FROM movie_metadata
            WHERE movie_id = ANY($2::bigint[]) AND review_status = 'approved'
            ORDER BY movie_id DESC
            LIMIT 1
            ON CONFLICT (movie_id) DO NOTHING
            """,
            int(movie_id), others, int(time.time()),
        )
    return status.endswith(" 1")


async def write_tmdb_row(row: dict) -> None:
    from scripts.fetch_tmdb_posters import write_rows

    pool = get_pool()
    async with pool.acquire() as conn:
        await write_rows(conn, [row])


async def set_manual_poster(movie_id: int, file_id: str, actor_id: int) -> list[int]:
    """Admin yuborgan rasm: kino va uning boshqa sifatlariga poster bo'ladi."""
    ids = await group_ids(movie_id)
    now = int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            for mid in ids:
                await conn.execute(
                    """
                    INSERT INTO movie_metadata (
                        movie_id, poster_url, poster_file_id, metadata_source,
                        review_status, reviewed_by, reviewed_at, created_at, updated_at
                    )
                    VALUES ($1, $2, $3, 'manual', 'approved', $4, $5, $5, $5)
                    ON CONFLICT (movie_id) DO UPDATE SET
                        poster_url = EXCLUDED.poster_url,
                        poster_file_id = EXCLUDED.poster_file_id,
                        metadata_source = 'manual',
                        review_status = 'approved',
                        reviewed_by = EXCLUDED.reviewed_by,
                        reviewed_at = EXCLUDED.reviewed_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    mid, f"/api/posters/{mid}?v={now}", file_id, int(actor_id), now,
                )
    return ids


async def review_meta(movie_id: int, status: str, actor_id: int) -> bool:
    """TMDB taklifini admin tasdiqlaydi (approved) yoki rad etadi (rejected)."""
    if status not in ("approved", "rejected"):
        raise ValueError(status)
    pool = get_pool()
    async with pool.acquire() as conn:
        res = await conn.execute(
            """
            UPDATE movie_metadata
            SET review_status = $2, reviewed_by = $3, reviewed_at = $4, updated_at = $4
            WHERE movie_id = $1
            """,
            int(movie_id), status, int(actor_id), int(time.time()),
        )
    return res.endswith(" 1")


async def poster_file_id(movie_id: int) -> str | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT poster_file_id FROM movie_metadata "
            "WHERE movie_id = $1 AND review_status = 'approved'",
            int(movie_id),
        )
