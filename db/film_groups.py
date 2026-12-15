"""Film kaliti (variant_key): birlashtirish, ajratish va unga bog'liq ma'lumotlar.

Baho, fikr va foydalanuvchi ro'yxatlari film kalitiga bog'langan. Kalit
o'zgarsa (nom tahriri, dublikat birlashuvi), ular ham birga ko'chiriladi.
"""

from __future__ import annotations

import time

from db.core import get_pool
from service.film_merge import DURATION_GAP_SEC, clean_title, plan_merges

# (jadval, qaysi yozuv yangiroq) - har biri (user_id, film_key) bo'yicha yagona.
_USER_FILM_TABLES = (("movie_ratings", "updated_at"), ("watch_events", "last_at"),
                     ("watch_later", "created_at"), ("rating_prompts", "sent_at"))

GROUP_ROWS_SQL = """
SELECT m.id, m.channel_id, m.message_id, m.variant_key, m.duration,
       COALESCE(m.title_raw, m.title) AS title,
       CASE WHEN md.review_status = 'approved' THEN md.release_year
            ELSE md.caption_year END AS year,
       CASE WHEN md.review_status = 'approved' AND md.metadata_source LIKE 'tmdb:%'
            THEN md.metadata_source END AS tmdb
FROM movies m
LEFT JOIN movie_metadata md ON md.movie_id = m.id
WHERE m.kind = 'film' AND m.variant_key IS NOT NULL
"""


async def resolve_key(conn, key: str | None) -> str | None:
    """Oldin birlashtirilgan nom bo'lsa, asosiy film kaliti."""
    if not key:
        return key
    return await conn.fetchval(
        "SELECT to_key FROM film_key_aliases WHERE from_key = $1", key) or key


async def move_film_data(conn, old: str | None, new: str | None) -> None:
    """Baho va fikrlarni yangi kalitga ko'chiradi, agar eski kalitda post qolmagan bo'lsa.

    Foydalanuvchi ikkala nomni ham baholagan bo'lsa, oxirgi bahosi qoladi.
    """
    if not old or not new or old == new:
        return
    if await conn.fetchval("SELECT 1 FROM movies WHERE variant_key = $1 LIMIT 1", old):
        return
    for table, newer in _USER_FILM_TABLES:
        await conn.execute(
            f"""
            DELETE FROM {table} a USING {table} b
            WHERE a.user_id = b.user_id
              AND ((a.film_key = $1 AND b.film_key = $2 AND a.{newer} <= b.{newer})
                OR (a.film_key = $2 AND b.film_key = $1 AND a.{newer} < b.{newer}))
            """, old, new)
        await conn.execute(f"UPDATE {table} SET film_key = $2 WHERE film_key = $1", old, new)
    # Ikkala nomga ham izoh yozgan bo'lsa, yangisi qoladi (o'chmaydi, belgilanadi).
    await conn.execute(
        """
        UPDATE movie_comments c SET deleted_at = $3, deleted_by = 0
        WHERE c.deleted_at IS NULL AND c.film_key IN ($1, $2) AND EXISTS (
            SELECT 1 FROM movie_comments n
            WHERE n.user_id = c.user_id AND n.film_key IN ($1, $2)
              AND n.deleted_at IS NULL AND n.id > c.id)
        """, old, new, int(time.time()))
    await conn.execute("UPDATE movie_comments SET film_key = $2 WHERE film_key = $1", old, new)


async def merge_keys(conn, from_key: str, to_key: str, reason: str) -> list[int]:
    """from_key filmini to_key ga qo'shadi. Keyingi postlar ham shu filmga tushadi."""
    now = int(time.time())
    ids = [r["id"] for r in await conn.fetch(
        "UPDATE movies SET variant_key = $2 WHERE variant_key = $1 RETURNING id",
        from_key, to_key)]
    await move_film_data(conn, from_key, to_key)
    await conn.execute("DELETE FROM film_key_aliases WHERE from_key = $1", to_key)
    await conn.execute(
        "UPDATE film_key_aliases SET to_key = $2 WHERE to_key = $1", from_key, to_key)
    await conn.execute(
        """
        INSERT INTO film_key_aliases (from_key, to_key, reason, created_at)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (from_key) DO UPDATE SET to_key = EXCLUDED.to_key,
                                             reason = EXCLUDED.reason
        """, from_key, to_key, reason, now)
    return ids


async def rename_post(conn, row: dict, title: str) -> None:
    """Nomni almashtiradi; eski nom alias bo'lib qoladi (qidiruvda topiladi)."""
    from db.utils import normalize

    norm = normalize(title)
    if not norm or title == row["title"]:
        return
    await conn.execute(
        """
        INSERT INTO movie_aliases (channel_id, message_id, alias_raw, alias_norm, created_at)
        SELECT $1, $2, r, n, $5 FROM UNNEST($3::text[], $4::text[]) AS t(r, n)
        WHERE n <> ''
        ON CONFLICT (channel_id, message_id, alias_norm) DO NOTHING
        """,
        row["channel_id"], row["message_id"], [row["title"], title],
        [normalize(row["title"]), norm], int(time.time()))
    await conn.execute(
        "UPDATE movies SET title = $2, title_raw = $2, title_norm = $3 WHERE id = $1",
        row["id"], title, norm)


async def apply_merges(conn, rows: list[dict], merges: list[dict]) -> None:
    """Reja bo'yicha birlashtiradi va ortiqcha raqamni nomdan olib tashlaydi."""
    for m in merges:
        if m["strip_number"]:
            for r in rows:
                if r["variant_key"] == m["from_key"]:
                    title = clean_title(r["title"]).split(maxsplit=1)
                    if len(title) == 2 and title[0].isdigit():
                        await rename_post(conn, r, title[1])
        await merge_keys(conn, m["from_key"], m["to_key"], m["reason"])


async def merge_same_tmdb(movie_id: int) -> list[dict]:
    """Shu kinoning TMDB id si bazadagi boshqa nomli filmda bo'lsa, birlashtiradi."""
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = [dict(r) for r in await conn.fetch(
                GROUP_ROWS_SQL + """
                AND m.variant_key IN (
                    SELECT m2.variant_key FROM movies m2
                    JOIN movie_metadata a ON a.movie_id = m2.id
                    JOIN movie_metadata b ON b.metadata_source = a.metadata_source
                    WHERE b.movie_id = $1 AND b.metadata_source LIKE 'tmdb:%'
                      AND a.review_status = 'approved' AND b.review_status = 'approved')
                ORDER BY m.message_id
                """, int(movie_id))]
            merges, _ = plan_merges(rows)
            await apply_merges(conn, rows, merges)
    return merges


async def separate_other_film(movie_id: int, year: int | None) -> str | None:
    """Nomi bir xil, lekin yili (yoki uzunligi) boshqa film bo'lsa, alohida kalit beradi.

    Yil ma'lum bo'lsa yil hal qiladi; bo'lmasa video uzunligi (10+ daqiqa farq).
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            me = await conn.fetchrow(
                "SELECT variant_key, duration FROM movies WHERE id = $1 AND kind = 'film'",
                int(movie_id))
            if not me or not me["variant_key"]:
                return None
            base = me["variant_key"].split("#")[0]
            others = [dict(r) for r in await conn.fetch(
                GROUP_ROWS_SQL + " AND split_part(m.variant_key, '#', 1) = $1 AND m.id <> $2"
                " ORDER BY m.variant_key, m.id", base, int(movie_id))]
            keys = {o["variant_key"] for o in others}
            dated = [o for o in others if o["year"]]
            timed = [o for o in others if o["duration"]]
            key = me["variant_key"]
            if year and dated:
                same = [o for o in dated if abs(o["year"] - year) <= 1]
                key = same[0]["variant_key"] if same else f"{base}#y{year}"
            elif me["duration"] and timed:
                near = [o for o in timed
                        if abs(o["duration"] - me["duration"]) <= DURATION_GAP_SEC]
                if near:
                    key = near[0]["variant_key"]
                else:
                    n = 2
                    while f"{base}#{n}" in keys:
                        n += 1
                    key = f"{base}#{n}"
            if key != me["variant_key"]:
                await conn.execute("UPDATE movies SET variant_key = $2 WHERE id = $1",
                                   int(movie_id), key)
            return key
