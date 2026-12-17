"""Yangi kino uchun poster / ma'lumot: TMDB, boshqa sifatdan nusxa, admin qo'lda."""

from __future__ import annotations

import json
import time

from db.core import get_pool

_COPY_COLS = ("poster_url", "poster_file_id", "trailer_url", "description",
              "release_year", "genres", "duration_minutes", "metadata_source",
              "original_language")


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
                   -- 'caption': faqat post matnidagi yil / janr, poster hali yo'q
                   EXISTS (SELECT 1 FROM movie_metadata md
                           WHERE md.movie_id = m.id
                             AND md.metadata_source IS DISTINCT FROM 'caption'
                          ) AS has_meta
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


async def save_caption_meta(movie_id: int, year: int | None, genres: list[str]) -> None:
    """Post matnidagi yil / janrlar: TMDB topilmasa ham katalogda ko'rinadi.

    Boshqa manbadagi (tmdb, manual) ma'lumotning ustidan yozmaydi.
    """
    if not (year or genres):
        return
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO movie_metadata (
                movie_id, release_year, genres, caption_year, caption_genres,
                metadata_source, review_status, created_at, updated_at
            )
            VALUES ($1, $2, $3::text[], $2, $3::text[], 'caption', 'approved', $4, $4)
            ON CONFLICT (movie_id) DO UPDATE SET
                release_year = EXCLUDED.release_year,
                genres = EXCLUDED.genres,
                caption_year = EXCLUDED.caption_year,
                caption_genres = EXCLUDED.caption_genres,
                updated_at = EXCLUDED.updated_at
            WHERE movie_metadata.metadata_source = 'caption'
            """,
            int(movie_id), year, list(genres), int(time.time()),
        )


async def copy_from_sibling(movie_id: int, year: int | None = None) -> bool:
    """Boshqa sifatdagi postda tasdiqlangan ma'lumot bo'lsa, shundan nusxa oladi.

    year (post matnidan) boshqa bo'lsa, bu shu nomli boshqa film: nusxa olinmaydi.
    """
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
              AND metadata_source IS DISTINCT FROM 'caption'
              AND ($4::int IS NULL OR release_year IS NULL
                   OR abs(release_year - $4::int) <= 1)
            ORDER BY movie_id DESC
            LIMIT 1
            ON CONFLICT (movie_id) DO NOTHING
            """,
            int(movie_id), others, int(time.time()), year,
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
                        -- tasdiqlanmagan / rad etilgan TMDB taklifi boshqa film
                        -- bo'lishi mumkin: uning ma'lumoti katalogga chiqmasin
                        release_year = CASE WHEN movie_metadata.review_status = 'approved'
                            THEN movie_metadata.release_year
                            ELSE movie_metadata.caption_year END,
                        genres = CASE WHEN movie_metadata.review_status = 'approved'
                            THEN movie_metadata.genres
                            ELSE COALESCE(movie_metadata.caption_genres, '{}') END,
                        description = CASE WHEN movie_metadata.review_status = 'approved'
                            THEN movie_metadata.description END,
                        duration_minutes = CASE WHEN movie_metadata.review_status = 'approved'
                            THEN movie_metadata.duration_minutes END,
                        metadata_source = 'manual',
                        review_status = 'approved',
                        reviewed_by = EXCLUDED.reviewed_by,
                        reviewed_at = EXCLUDED.reviewed_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    mid, f"/api/posters/{mid}?v={now}", file_id, int(actor_id), now,
                )
    return ids


async def review_meta(movie_id: int, status: str, actor_id: int, *,
                      only_pending: bool = False) -> bool:
    """TMDB taklifini admin tasdiqlaydi (approved) yoki rad etadi (rejected).

    only_pending: faqat hali ko'rilmagan taklif o'zgaradi (eski tugma yoki
    ikkinchi admin boshqasining qarorini almashtirib yubormasin).
    """
    if status not in ("approved", "rejected"):
        raise ValueError(status)
    pool = get_pool()
    async with pool.acquire() as conn:
        res = await conn.execute(
            """
            UPDATE movie_metadata
            SET review_status = $2, reviewed_by = $3, reviewed_at = $4, updated_at = $4
            WHERE movie_id = $1 AND (NOT $5 OR review_status = 'pending')
            """,
            int(movie_id), status, int(actor_id), int(time.time()), bool(only_pending),
        )
    return res.endswith(" 1")


_PENDING_WHERE = """
    FROM movie_metadata md
    JOIN movies m ON m.id = md.movie_id
    WHERE md.review_status = 'pending' AND m.kind = 'film'
"""


async def next_pending_meta(after_id: int = 0) -> tuple[dict | None, int]:
    """/pending uchun: movie_id > after_id bo'lgan keyingi taklif va jami soni."""
    pool = get_pool()
    async with pool.acquire() as conn:
        total = await conn.fetchval("SELECT count(*) " + _PENDING_WHERE)
        row = await conn.fetchrow(
            """
            SELECT md.movie_id, md.poster_url, md.poster_file_id, md.description,
                   md.release_year, md.genres, md.metadata_source, md.caption_year,
                   m.message_id, COALESCE(m.title_raw, m.title) AS title
            """ + _PENDING_WHERE + """
              AND md.movie_id > $1
            ORDER BY md.movie_id
            LIMIT 1
            """,
            int(after_id),
        )
    return (dict(row) if row else None), int(total or 0)


async def poster_file_id(movie_id: int) -> str | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT poster_file_id FROM movie_metadata "
            "WHERE movie_id = $1 AND review_status = 'approved'",
            int(movie_id),
        )


_UNSET = object()


async def update_movie_info(
    movie_id: int,
    *,
    actor_id: int,
    title=_UNSET,
    description=_UNSET,
    release_year=_UNSET,
    genres=_UNSET,
) -> list[int]:
    """Admin tahriri: kinoning barcha sifatdagi postlariga yoziladi.

    - title: bot bazasidagi nom (qidiruv uchun eski nom alias bo'lib qoladi);
      kanaldagi post matni o'zgarmaydi.
    - description / release_year / genres: movie_metadata, manba 'manual'
      (TMDB skripti endi ustidan yozmaydi). Berilmagan maydon o'zgarmaydi.
    """
    from db.film_groups import move_film_data, resolve_key
    from db.utils import normalize
    from service.quality import variant_key

    ids = await group_ids(movie_id)
    if not ids:
        return []
    now = int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            if title is not _UNSET:
                raw = (title or "").strip()[:150]
                norm = normalize(raw)
                if not norm:
                    raise ValueError("Nom bo'sh bo'lmasin.")
                # Eski nom qidiruvda topilishi uchun alias bo'lib qoladi.
                await conn.execute(
                    """
                    INSERT INTO movie_aliases (channel_id, message_id, alias_raw,
                                               alias_norm, created_at)
                    SELECT m.channel_id, m.message_id, v.raw, v.norm, $3
                    FROM movies m,
                         LATERAL (VALUES (COALESCE(m.title_raw, m.title), m.title_norm),
                                         ($2::text, $4::text)) AS v(raw, norm)
                    WHERE m.id = ANY($1::bigint[]) AND v.norm IS NOT NULL AND v.norm <> ''
                      AND NOT EXISTS (
                          SELECT 1 FROM movie_aliases a
                          WHERE a.channel_id = m.channel_id
                            AND a.message_id = m.message_id
                            AND a.alias_norm = v.norm)
                    """,
                    ids, raw, now, norm,
                )
                old_key = await conn.fetchval(
                    "SELECT variant_key FROM movies WHERE id = $1", int(movie_id))
                new_key = await resolve_key(conn, variant_key(raw))
                if old_key and old_key.split("#")[0] == new_key:
                    new_key = old_key      # alohida film ("kalit#2") alohida qoladi
                await conn.execute(
                    """
                    UPDATE movies
                    SET title = $2, title_raw = $2, title_norm = $3,
                        variant_key = $4
                    WHERE id = ANY($1::bigint[])
                    """,
                    ids, raw, norm, new_key,
                )
                await move_film_data(conn, old_key, new_key)

            fields = {}
            if description is not _UNSET:
                fields["description"] = (description or "").strip()[:2000] or None
            if release_year is not _UNSET:
                fields["release_year"] = int(release_year) if release_year else None
            if genres is not _UNSET:
                clean = []
                for g in genres or []:
                    g = str(g).strip()[:40]
                    if g and g not in clean:
                        clean.append(g)
                fields["genres"] = clean[:6]

            if fields:
                cols = list(fields)
                sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
                for mid in ids:
                    await conn.execute(
                        f"""
                        INSERT INTO movie_metadata (
                            movie_id, {", ".join(cols)}, metadata_source,
                            review_status, reviewed_by, reviewed_at,
                            created_at, updated_at
                        )
                        VALUES ($1, {", ".join(f"${i + 2}" for i in range(len(cols)))},
                                'manual', 'approved', ${len(cols) + 2},
                                ${len(cols) + 3}, ${len(cols) + 3}, ${len(cols) + 3})
                        ON CONFLICT (movie_id) DO UPDATE SET
                            {sets},
                            metadata_source = 'manual',
                            review_status = 'approved',
                            reviewed_by = EXCLUDED.reviewed_by,
                            reviewed_at = EXCLUDED.reviewed_at,
                            updated_at = EXCLUDED.updated_at
                        """,
                        mid, *fields.values(), int(actor_id), now,
                    )

            await conn.execute(
                """
                INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
                VALUES ($1, 'movie_edit', $2, $3::jsonb, $4)
                """,
                int(actor_id), int(movie_id),
                json.dumps({
                    "ids": ids,
                    "title": None if title is _UNSET else title,
                    **{k: v for k, v in fields.items()},
                }, ensure_ascii=False),
                now,
            )
    return ids
