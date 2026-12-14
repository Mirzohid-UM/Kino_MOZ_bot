# db/catalog.py

from db.core import get_pool


def _safe_limit(limit: int) -> int:
    return max(1, min(int(limit), 50))


async def get_catalog_movies(
    limit: int = 24,
    offset: int = 0,
) -> list[dict]:
    """Mini App uchun kinolar katalogini qaytaradi (faqat filmlar)."""

    limit = _safe_limit(limit)
    offset = max(0, min(int(offset), 100000))

    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM movies m
            LEFT JOIN movie_metadata md
                ON md.movie_id = m.id
                AND md.review_status = 'approved'
            WHERE m.kind = 'film'
              -- bitta kinoning boshqa sifatdagi postlari bitta kartochka
              -- (sifat kino oynasida tanlanadi)
              -- (guruhda kamida ikki xil sifat bo'lsa, eng yangi post qoladi)
              AND NOT EXISTS (
                  SELECT 1 FROM movies m2
                  WHERE m2.variant_key = m.variant_key
                    AND m2.kind = 'film'
                    AND m2.id > m.id
                    AND EXISTS (
                        SELECT 1 FROM movies m3
                        WHERE m3.variant_key = m.variant_key
                          AND m3.kind = 'film'
                          AND m3.quality IS DISTINCT FROM m2.quality
                    )
              )
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT $1 OFFSET $2
            """,
            limit,
            offset,
        )

    return [dict(row) for row in rows]


async def search_catalog_movies(
    query: str,
    limit: int = 24,
) -> list[dict]:
    """Bot bilan bir xil qidiruv orqali Mini App kinolarini topadi.

    Avval faqat get_movies_like ishlatilardi: imlo xatosi bo'lsa
    ("avatr") bot topardi, Mini App esa "Kino topilmadi" derdi.

    Mini App faqat filmlarni ko'rsatadi: seriallar va junk chiqarib
    tashlanadi. Shuning uchun nomzodlar ko'proq olinib, keyin kesiladi.
    """
    from service.search import find_top_movies

    limit = _safe_limit(limit)
    matches = await find_top_movies(query, limit=min(limit * 3, 90))
    matches = [m for m in matches if m.get("kind", "film") == "film"]
    from db.feedback import collapse_variants
    matches = (await collapse_variants(matches))[:limit]

    if not matches:
        return []

    channel_ids = [int(item["channel_id"]) for item in matches]
    message_ids = [int(item["message_id"]) for item in matches]

    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM UNNEST(
                $1::BIGINT[],
                $2::BIGINT[]
            ) WITH ORDINALITY AS requested(
                channel_id,
                message_id,
                position
            )
            JOIN movies m
                ON m.channel_id = requested.channel_id
                AND m.message_id = requested.message_id
                AND m.kind = 'film'
            LEFT JOIN movie_metadata md
                ON md.movie_id = m.id
                AND md.review_status = 'approved'
            ORDER BY requested.position
            """,
            channel_ids,
            message_ids,
        )

    return [dict(row) for row in rows]


async def get_catalog_movie(movie_id: int) -> dict | None:
    """Bitta kino tafsilotlarini qaytaradi."""

    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.trailer_url,
                md.description,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM movies m
            LEFT JOIN movie_metadata md
                ON md.movie_id = m.id
                AND md.review_status = 'approved'
            WHERE m.id = $1
              AND m.kind <> 'junk'
            """,
            int(movie_id),
        )

    return dict(row) if row else None


async def get_movie_source(movie_id: int) -> dict | None:
    """Kinoni Telegram orqali yuborish uchun manba ma'lumotlari."""

    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT channel_id, message_id
            FROM movies
            WHERE id = $1
              AND kind <> 'junk'
            """,
            int(movie_id),
        )

    return dict(row) if row else None


async def get_movie_variants(movie_id: int) -> list[dict]:
    """Kino oynasi uchun sifat variantlari: [{id, quality, label}]."""
    from db.feedback import has_choice, variants_for_post
    from service.quality import quality_label

    src = await get_movie_source(movie_id)
    if not src:
        return []
    variants = await variants_for_post(int(src["channel_id"]), int(src["message_id"]))
    if not has_choice(variants):
        return []
    variants.sort(key=lambda v: -(v["quality"] or 0))
    return [
        {"id": int(v["id"]), "quality": v["quality"], "label": quality_label(v["quality"])}
        for v in variants
    ]
