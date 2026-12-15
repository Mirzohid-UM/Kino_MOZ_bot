"""Yangi kino xabarlari: kuzatiladigan janrlar, navbat va kimga yuborish."""

from __future__ import annotations

import time

from db.catalog import META_SQL
from db.core import get_pool
from db.recommend import FILM_KEY

SETTLE_SEC = 120            # janr va dublikat aniqlanishi uchun kutish
NEW_FILM_SEC = 24 * 3600    # bundan eski film "yangi" emas
ALERT_TTL_SEC = 3 * 86400   # bundan eski xabar yuborilmaydi
USER_GAP_SEC = 3 * 3600     # bitta foydalanuvchiga eng ko'pi 3 soatda bir xabar


async def get_alert_settings(user_id: int) -> dict:
    pool = get_pool()
    async with pool.acquire() as conn:
        enabled = await conn.fetchval(
            "SELECT enabled FROM alert_prefs WHERE user_id = $1", int(user_id))
        genres = await conn.fetch(
            "SELECT genre FROM genre_follows WHERE user_id = $1 ORDER BY genre", int(user_id))
    return {"enabled": enabled is not False, "genres": [r["genre"] for r in genres]}


async def _set_enabled(conn, user_id: int, enabled: bool) -> None:
    # Qayta yoqilganda o'chiq paytdagi kinolar yuborilmaydi (cursor oxiriga suriladi).
    await conn.execute(
        """
        INSERT INTO alert_prefs (user_id, enabled, cursor)
        VALUES ($1, $2, (SELECT COALESCE(MAX(id), 0) FROM film_alerts))
        ON CONFLICT (user_id) DO UPDATE SET
            enabled = EXCLUDED.enabled,
            cursor = CASE WHEN EXCLUDED.enabled AND NOT alert_prefs.enabled
                          THEN EXCLUDED.cursor ELSE alert_prefs.cursor END
        """, int(user_id), bool(enabled))


async def set_alerts_enabled(user_id: int, enabled: bool) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await _set_enabled(conn, user_id, enabled)


async def save_alert_settings(user_id: int, enabled: bool, genres: list[str]) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await _set_enabled(conn, user_id, enabled)
            await conn.execute(
                "DELETE FROM genre_follows WHERE user_id = $1 AND genre <> ALL($2::text[])",
                int(user_id), genres)
            # Oldin tanlangan janrning vaqti o'zgarmaydi.
            await conn.execute(
                """
                INSERT INTO genre_follows (user_id, genre, created_at)
                SELECT $1, g, $3 FROM unnest($2::text[]) AS g
                ON CONFLICT DO NOTHING
                """, int(user_id), genres, int(time.time()))


async def enqueue_new_films(now: int | None = None) -> int:
    """Janri ma'lum yangi filmlarni navbatga qo'yadi (har bir film bir marta).

    Eski filmning yangi sifati "yangi" emas: filmning birinchi posti hisobga olinadi.
    """
    now = now or int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            WITH fresh AS (
                SELECT {FILM_KEY} AS film_key, MAX(m.id) AS movie_id,
                       array_agg(m.id) AS ids, MIN(m.created_at) AS first_at
                FROM movies m
                WHERE m.kind = 'film'
                GROUP BY 1
                HAVING MIN(m.created_at) BETWEEN $1::bigint - {NEW_FILM_SEC}
                                             AND $1::bigint - {SETTLE_SEC}
            )
            INSERT INTO film_alerts (film_key, movie_id, genres, created_at)
            SELECT f.film_key, f.movie_id, g.genres, $1
            FROM fresh f
            CROSS JOIN LATERAL (
                SELECT array_agg(DISTINCT x) AS genres
                FROM {META_SQL} md, unnest(md.genres) AS x
                WHERE md.movie_id = ANY(f.ids)
            ) g
            WHERE g.genres IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM film_alerts a WHERE a.movie_id = ANY(f.ids))
            ORDER BY f.first_at
            ON CONFLICT (film_key) DO NOTHING
            RETURNING id
            """, now)
    return len(rows)


# Foydalanuvchiga mos, hali yuborilmagan xabarlar.
_MATCH = f"""
    film_alerts a JOIN movies m ON m.id = a.movie_id AND m.kind = 'film'
    WHERE a.id > p.cursor AND a.created_at > $1::bigint - {ALERT_TTL_SEC}
      AND EXISTS (SELECT 1 FROM genre_follows g
                  WHERE g.user_id = p.user_id AND g.genre = ANY(a.genres)
                    AND g.created_at <= a.created_at)
"""


async def due_users(now: int | None = None) -> list[int]:
    """Yoqilgan, ban qilinmagan, botni bloklamagan va obunasi faol foydalanuvchilar."""
    now = now or int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT p.user_id
            FROM alert_prefs p
            JOIN users u ON u.user_id = p.user_id
            JOIN user_access ua ON ua.user_id = p.user_id
            WHERE p.enabled AND u.is_banned = 0 AND u.is_bot_blocked = 0
              AND ua.expires_at > $1::bigint
              AND p.last_alert_at <= $1::bigint - {USER_GAP_SEC}
              AND EXISTS (SELECT 1 FROM {_MATCH})
            ORDER BY p.last_alert_at, p.user_id
            """, now)
    return [int(r["user_id"]) for r in rows]


async def claim_alerts(user_id: int, now: int | None = None) -> list[dict]:
    """Xabarlarni oladi va shu zahoti "yuborildi" deb belgilaydi.

    Belgilash yuborishdan oldin: bot qayta ishga tushsa ham takror ketmaydi.
    """
    now = now or int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            ok = await conn.fetchval(
                f"""
                SELECT 1 FROM alert_prefs
                WHERE user_id = $1 AND enabled AND last_alert_at <= $2::bigint - {USER_GAP_SEC}
                FOR UPDATE
                """, int(user_id), now)
            if not ok:
                return []
            rows = await conn.fetch(
                f"""
                SELECT a.id AS alert_id, m.id, COALESCE(m.title_raw, m.title) AS title,
                       a.genres
                FROM alert_prefs p, LATERAL (SELECT a.*, m.title_raw, m.title FROM {_MATCH}) a
                JOIN movies m ON m.id = a.movie_id
                WHERE p.user_id = $2
                ORDER BY a.id DESC
                """, now, int(user_id))
            if rows:
                await conn.execute(
                    "UPDATE alert_prefs SET cursor = $2, last_alert_at = $3 WHERE user_id = $1",
                    int(user_id), rows[0]["alert_id"], now)
    return [dict(r) for r in rows]
