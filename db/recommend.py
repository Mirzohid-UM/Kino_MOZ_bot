"""Ko'rish tarixi va "Sizga yoqishi mumkin" tavsiyalari.

Janr vazni: ko'rilgan kino +1, baho esa (baho - 5.5) / 2 qo'shadi, ya'ni 10 ball
+2.25, 1 ball -2.25. Tavsiya bali - kino janrlari vaznining yig'indisi
(janrlar soni ildiziga bo'linadi, aks holda ko'p janrli kinolar doim yutardi).
"""

from __future__ import annotations

import time

from db.catalog import META_SQL
from db.core import get_pool

FILM_KEY = "COALESCE(m.variant_key, 'id:' || m.id)"

# Har bir film bitta qator: ma'lumoti to'liqroq, keyin yangiroq post.
FILMS_SQL = f"""(
    SELECT DISTINCT ON ({FILM_KEY})
        {FILM_KEY} AS film_key, m.id, COALESCE(m.title_raw, m.title) AS title,
        md.poster_url, md.release_year, md.genres, md.duration_minutes, m.created_at
    FROM movies m
    LEFT JOIN {META_SQL} md ON md.movie_id = m.id
    WHERE m.kind = 'film'
    ORDER BY {FILM_KEY}, (COALESCE(cardinality(md.genres), 0) > 0) DESC,
             (md.poster_url IS NOT NULL) DESC, m.id DESC
)"""

CARD_COLS = "f.id, f.title, f.poster_url, f.release_year, f.genres, f.duration_minutes"


async def record_watch(user_id: int, movie_id: int) -> None:
    """Kino foydalanuvchiga yuborildi (faqat filmlar yoziladi)."""
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            f"""
            INSERT INTO watch_events (user_id, film_key, first_at, last_at)
            SELECT $1, {FILM_KEY}, $3, $3 FROM movies m
            WHERE m.id = $2 AND m.kind = 'film'
            ON CONFLICT (user_id, film_key) DO UPDATE
            SET last_at = EXCLUDED.last_at, times = watch_events.times + 1
            """,
            int(user_id), int(movie_id), int(time.time()),
        )


async def recommendations(user_id: int, limit: int = 12) -> list[dict]:
    """Ko'rilmagan va baholanmagan kinolar; tarix bo'lmasa bo'sh ro'yxat."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            WITH films AS MATERIALIZED (SELECT * FROM {FILMS_SQL} x),
            seen AS (
                SELECT film_key, SUM(w) AS w FROM (
                    SELECT film_key, 1.0::float8 AS w FROM watch_events WHERE user_id = $1
                    UNION ALL
                    SELECT film_key, (score - 5.5)::float8 / 2 FROM movie_ratings
                    WHERE user_id = $1
                ) s GROUP BY film_key
            ),
            taste AS (
                SELECT g, SUM(s.w) AS w
                FROM seen s JOIN films f USING (film_key), unnest(f.genres) AS g
                GROUP BY g
            ),
            scored AS (
                SELECT f.film_key, SUM(t.w) / sqrt(cardinality(f.genres)) AS score
                FROM films f, unnest(f.genres) AS fg JOIN taste t ON t.g = fg
                WHERE f.film_key NOT IN (SELECT film_key FROM seen)
                GROUP BY f.film_key, f.genres
            )
            SELECT {CARD_COLS}
            FROM scored s JOIN films f USING (film_key)
            LEFT JOIN (SELECT film_key, AVG(score) AS avg FROM movie_ratings
                       GROUP BY film_key) r USING (film_key)
            WHERE s.score > 0
            ORDER BY s.score DESC, r.avg DESC NULLS LAST, f.created_at DESC, f.id DESC
            LIMIT $2
            """,
            int(user_id), max(1, min(int(limit), 30)),
        )
    return [dict(r) for r in rows]
