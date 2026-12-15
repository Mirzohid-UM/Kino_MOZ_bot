# db/movies.

# db/movies.py
from __future__ import annotations

import time
from typing import List

from db.core import get_pool
from db.utils import normalize


def _escape_like(value: str) -> str:
    """SQL LIKE ichidagi maxsus belgilarni escape qiladi."""
    return (
        value
        .replace("!", "!!")
        .replace("%", "!%")
        .replace("_", "!_")
    )


def _safe_limit(value: int, maximum: int) -> int:
    """LIMIT qiymatini xavfsiz chegarada saqlaydi."""
    return max(1, min(int(value), maximum))


async def add_movie(
    *,
    title: str,
    message_id: int,
    channel_id: int,
) -> None:
    raw = (title or "").strip()[:150]
    norm = normalize(raw)

    if not raw or not norm:
        return

    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO movies (
                channel_id, message_id, title,
                title_raw, title_norm, created_at
            )
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (channel_id, message_id) DO UPDATE SET
                title = EXCLUDED.title,
                title_raw = EXCLUDED.title_raw,
                title_norm = EXCLUDED.title_norm
            """,
            int(channel_id),
            int(message_id),
            raw,
            raw,
            norm,
            now,
        )


async def add_alias(
    *,
    alias: str,
    message_id: int,
    channel_id: int,
) -> None:
    raw = (alias or "").strip()[:150]

    if not raw:
        return

    norm = normalize(raw)

    if not norm:
        return

    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO movie_aliases (
                channel_id, message_id,
                alias_raw, alias_norm, created_at
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (
                channel_id, message_id, alias_norm
            ) DO NOTHING
            """,
            int(channel_id),
            int(message_id),
            raw,
            norm,
            now,
        )


async def add_movie_with_aliases(
    *,
    title: str,
    aliases: List[str],
    message_id: int,
    channel_id: int,
    replace_aliases: bool = False,
    kind: str = "film",
    season: int | None = None,
    episode: int | None = None,
    series_key: str | None = None,
    quality: int | None = None,
    file_size: int | None = None,
    file_unique_id: str | None = None,
    duration: int | None = None,
) -> None:
    """Kinoni saqlaydi. replace_aliases=True bo'lsa (post tahrirlanganda)
    shu postning eski aliaslari o'chirilib, yangilari yoziladi.

    kind/season/episode/series_key parser aniqlagan qiymatlar
    (kind_source='auto'). Admin qo'lda belgilagan (kind_source='manual')
    qator tahrirlansa, turi o'zgarmaydi. Shu kanalda shu series_key bilan
    admin "serial" deb tasdiqlagan guruh bo'lsa, yangi qism ham serial bo'ladi.
    """
    if kind not in ("film", "series", "junk"):
        kind = "film"
    series_key = (series_key or "").strip() or None
    raw_title = (title or "").strip()[:150]

    if not raw_title:
        return

    norm_title = normalize(raw_title)

    if not norm_title:
        return

    from db.film_groups import move_film_data, resolve_key
    from service.quality import parse_quality, variant_key

    vkey = variant_key(raw_title)
    if vkey and kind == "film" and episode and str(episode) not in vkey.split():
        # Parser "N-qism" ni nomdan oladi: har bir qism - alohida film.
        vkey = f"{vkey} {int(episode)} qism"
    quality = quality or parse_quality(raw_title)

    now = int(time.time())

    # Aliaslarni tozalash va takrorlarini olib tashlash.
    seen = set()
    cleaned = []

    for alias in aliases or []:
        alias_raw = (alias or "").strip()[:150]

        if not alias_raw:
            continue

        alias_norm = normalize(alias_raw)

        if not alias_norm or alias_norm in seen:
            continue

        seen.add(alias_norm)
        cleaned.append((alias_raw, alias_norm))

    pool = get_pool()

    async with pool.acquire() as conn:
        async with conn.transaction():

            if kind == "film" and series_key:
                inherited = await conn.fetchval(
                    """
                    SELECT kind
                    FROM movies
                    WHERE channel_id = $1
                      AND series_key = $2
                      AND kind_source = 'manual'
                      AND message_id <> $3
                    ORDER BY message_id DESC
                    LIMIT 1
                    """,
                    int(channel_id),
                    series_key,
                    int(message_id),
                )
                if inherited == "series":
                    kind = "series"

            vkey = await resolve_key(conn, vkey)
            old_key = await conn.fetchval(
                "SELECT variant_key FROM movies WHERE channel_id = $1 AND message_id = $2",
                int(channel_id), int(message_id))

            new_key = await conn.fetchval(
                """
                INSERT INTO movies (
                    channel_id, message_id, title,
                    title_raw, title_norm, created_at,
                    kind, kind_source, season, episode, series_key,
                    quality, variant_key, file_size, file_unique_id, duration
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, 'auto', $8, $9, $10,
                        $11, $12, $13, $14, $15)
                ON CONFLICT (channel_id, message_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    file_size = COALESCE(EXCLUDED.file_size, movies.file_size),
                    file_unique_id = COALESCE(EXCLUDED.file_unique_id,
                                              movies.file_unique_id),
                    duration = COALESCE(EXCLUDED.duration, movies.duration),
                    quality = COALESCE(EXCLUDED.quality, movies.quality),
                    -- dedupe skripti ajratgan "<kalit>#2" nom o'zgarmasa saqlanadi
                    variant_key = CASE
                        WHEN split_part(movies.variant_key, '#', 1) = EXCLUDED.variant_key
                        THEN movies.variant_key
                        ELSE EXCLUDED.variant_key
                    END,
                    title_raw = EXCLUDED.title_raw,
                    title_norm = EXCLUDED.title_norm,
                    series_key = EXCLUDED.series_key,
                    kind = CASE WHEN movies.kind_source = 'manual'
                                THEN movies.kind ELSE EXCLUDED.kind END,
                    season = CASE WHEN movies.kind_source = 'manual'
                                  THEN movies.season ELSE EXCLUDED.season END,
                    episode = CASE WHEN movies.kind_source = 'manual'
                                   THEN movies.episode ELSE EXCLUDED.episode END
                RETURNING variant_key
                """,
                int(channel_id),
                int(message_id),
                raw_title,
                raw_title,
                norm_title,
                now,
                kind,
                season,
                episode,
                series_key,
                quality,
                vkey,
                file_size,
                file_unique_id,
                duration,
            )

            # Post nomi tahrirlansa, baho va fikrlar yangi nom bilan qoladi.
            await move_film_data(conn, old_key, new_key)

            if replace_aliases:
                await conn.execute(
                    """
                    DELETE FROM movie_aliases
                    WHERE channel_id = $1
                      AND message_id = $2
                    """,
                    int(channel_id),
                    int(message_id),
                )

            if cleaned:
                alias_raws = [item[0] for item in cleaned]
                alias_norms = [item[1] for item in cleaned]

                await conn.execute(
                    """
                    INSERT INTO movie_aliases (
                        channel_id, message_id,
                        alias_raw, alias_norm, created_at
                    )
                    SELECT $1, $2, r, n, $3
                    FROM UNNEST(
                        $4::text[],
                        $5::text[]
                    ) AS t(r, n)
                    ON CONFLICT (
                        channel_id, message_id, alias_norm
                    ) DO NOTHING
                    """,
                    int(channel_id),
                    int(message_id),
                    now,
                    alias_raws,
                    alias_norms,
                )


async def delete_movie_by_message_id(
    *,
    message_id: int,
    channel_id: int,
) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        async with conn.transaction():

            await conn.execute(
                """
                DELETE FROM movie_aliases
                WHERE message_id = $1
                  AND channel_id = $2
                """,
                int(message_id),
                int(channel_id),
            )

            await conn.execute(
                """
                DELETE FROM movies
                WHERE message_id = $1
                  AND channel_id = $2
                """,
                int(message_id),
                int(channel_id),
            )


async def get_movies_limit(limit: int = 300):
    limit = _safe_limit(limit, 1000)
    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                COALESCE(title_raw, title) AS title,
                message_id,
                channel_id,
                kind,
                season,
                episode
            FROM movies
            WHERE kind <> 'junk'
            ORDER BY created_at DESC
            LIMIT $1
            """,
            limit,
        )

    return [dict(row) for row in rows]


async def get_movies_like(query: str, limit: int = 20):
    """
    Kino nomini uch bosqichda qidiradi:

    1. Aniq so'z yoki ibora.
    2. So'zlarning boshlanishi.
    3. So'zlarning substring mosligi.

    Qidiruv title va alias maydonlarida bajariladi.
    Natijalar moslik bo'yicha tartiblanadi: avval qisqaroq (aniqroq)
    nomlar, keyin yangiroq qo'shilganlar.

    Har bir shartga `COALESCE(...) LIKE '%token%'` qo'shilgan:
    pg_trgm GIN indeksi shu ifoda bo'yicha ishlaydi.
    """

    q = normalize(str(query or "")).strip()

    if not q:
        return []

    tokens = [
        token
        for token in q.split()
        if len(token) >= 2
    ]

    if not tokens:
        return []

    limit = _safe_limit(limit, 100)

    pool = get_pool()

    async with pool.acquire() as conn:

        # 1. ANIQ SO'Z / IBORA BO'YICHA QIDIRUV
        escaped_query = _escape_like(q)

        rows = await conn.fetch(
            _ranked_sql(
                title_where="""
                    COALESCE(m.title_norm, '') LIKE ('%' || $1 || '%') ESCAPE '!'
                    AND (' ' || COALESCE(m.title_norm, '') || ' ')
                        LIKE ('% ' || $1 || ' %') ESCAPE '!'
                """,
                alias_where="""
                    COALESCE(a.alias_norm, '') LIKE ('%' || $1 || '%') ESCAPE '!'
                    AND (' ' || COALESCE(a.alias_norm, '') || ' ')
                        LIKE ('% ' || $1 || ' %') ESCAPE '!'
                """,
                limit_param=2,
            ),
            escaped_query,
            limit,
        )

        if rows:
            return [dict(row) for row in rows]

        # 2. SO'Z BOSHI BO'YICHA QIDIRUV
        params: list = []
        clauses_title = []
        clauses_alias = []

        for token in tokens:
            esc = _escape_like(token)
            params.append(f"%{esc}%")
            sub_i = len(params)
            params.append(f"% {esc}%")
            word_i = len(params)

            clauses_title.append(
                f"""(
                    COALESCE(m.title_norm, '') LIKE ${sub_i} ESCAPE '!'
                    AND (' ' || COALESCE(m.title_norm, '') || ' ')
                        LIKE ${word_i} ESCAPE '!'
                )"""
            )
            clauses_alias.append(
                f"""(
                    COALESCE(a.alias_norm, '') LIKE ${sub_i} ESCAPE '!'
                    AND (' ' || COALESCE(a.alias_norm, '') || ' ')
                        LIKE ${word_i} ESCAPE '!'
                )"""
            )

        params.append(limit)

        rows = await conn.fetch(
            _ranked_sql(
                title_where=" AND ".join(clauses_title),
                alias_where=" AND ".join(clauses_alias),
                limit_param=len(params),
            ),
            *params,
        )

        if rows:
            return [dict(row) for row in rows]

        # 3. SUBSTRING BO'YICHA QIDIRUV
        params = []
        clauses_title = []
        clauses_alias = []

        for token in tokens:
            params.append(f"%{_escape_like(token)}%")
            i = len(params)
            clauses_title.append(
                f"COALESCE(m.title_norm, '') LIKE ${i} ESCAPE '!'"
            )
            clauses_alias.append(
                f"COALESCE(a.alias_norm, '') LIKE ${i} ESCAPE '!'"
            )

        params.append(limit)

        rows = await conn.fetch(
            _ranked_sql(
                title_where=" AND ".join(clauses_title),
                alias_where=" AND ".join(clauses_alias),
                limit_param=len(params),
            ),
            *params,
        )

        return [dict(row) for row in rows]


def _ranked_sql(*, title_where: str, alias_where: str, limit_param: int) -> str:
    """
    Nom va alias bo'yicha topilganlarni birlashtiradi, har bir kinoni
    bir marta qoldiradi (eng mos varianti bilan) va moslik bo'yicha
    tartiblab LIMIT qo'llaydi.

    Avval DISTINCT ON natijasi channel_id/message_id bo'yicha tartiblanib
    LIMIT qilinardi, shuning uchun eng mos kinolar kesilib qolishi mumkin edi.
    """
    return f"""
        WITH cand AS (
            SELECT
                m.channel_id,
                m.message_id,
                COALESCE(m.title_raw, m.title) AS title,
                length(COALESCE(m.title_norm, '')) AS match_len,
                COALESCE(m.title_norm, '') AS match_norm,
                m.created_at,
                m.kind,
                m.season,
                m.episode
            FROM movies AS m
            WHERE ({title_where})
              AND m.kind <> 'junk'

            UNION ALL

            SELECT
                m.channel_id,
                m.message_id,
                COALESCE(m.title_raw, m.title) AS title,
                length(COALESCE(a.alias_norm, '')) AS match_len,
                COALESCE(a.alias_norm, '') AS match_norm,
                m.created_at,
                m.kind,
                m.season,
                m.episode
            FROM movies AS m
            JOIN movie_aliases AS a
                ON a.channel_id = m.channel_id
               AND a.message_id = m.message_id
            WHERE ({alias_where})
              AND m.kind <> 'junk'
        ),
        best AS (
            SELECT DISTINCT ON (channel_id, message_id)
                title,
                message_id,
                channel_id,
                match_len,
                match_norm,
                created_at,
                kind,
                season,
                episode
            FROM cand
            ORDER BY channel_id, message_id, match_len, created_at DESC
        )
        SELECT title, message_id, channel_id, match_norm, kind, season, episode
        FROM best
        ORDER BY match_len, created_at DESC, message_id DESC
        LIMIT ${limit_param}
    """


FUZZY_WORD_SIMILARITY = 0.3


async def get_movies_fuzzy_candidates(query: str, limit: int = 300):
    """
    Imlo xatoli qidiruv uchun nomzodlar: BUTUN bazadan (nom va aliaslar)
    pg_trgm word_similarity bo'yicha eng o'xshashlarini oladi.

    Avval faqat oxirgi 1000 ta kino ichida fuzzy qidirilardi, eski kinolar
    xato yozilsa topilmasdi. `%>` operatori trigram GIN indekslardan
    foydalanadi (`%>` = `<%` teskarisi). Yakuniy tartib va 70% chegara RapidFuzz'da qoladi.

    pg_trgm bo'lmasa xato ko'taradi; chaqiruvchi eski usulga qaytadi.
    """
    q = normalize(str(query or "")).strip()
    if not q:
        return []

    limit = _safe_limit(limit, 500)
    pool = get_pool()

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('pg_trgm.word_similarity_threshold', $1, true)",
                str(FUZZY_WORD_SIMILARITY),
            )
            rows = await conn.fetch(
                """
                WITH cand AS (
                    SELECT
                        m.channel_id,
                        m.message_id,
                        COALESCE(m.title_raw, m.title) AS title,
                        COALESCE(m.title_norm, '') AS fuzzy_norm,
                        word_similarity($1, COALESCE(m.title_norm, '')) AS sim,
                        m.kind, m.season, m.episode
                    FROM movies AS m
                    WHERE COALESCE(m.title_norm, '') %> $1
                      AND m.kind <> 'junk'

                    UNION ALL

                    SELECT
                        m.channel_id,
                        m.message_id,
                        COALESCE(m.title_raw, m.title) AS title,
                        COALESCE(a.alias_norm, '') AS fuzzy_norm,
                        word_similarity($1, COALESCE(a.alias_norm, '')) AS sim,
                        m.kind, m.season, m.episode
                    FROM movie_aliases AS a
                    JOIN movies AS m
                        ON m.channel_id = a.channel_id
                       AND m.message_id = a.message_id
                    WHERE COALESCE(a.alias_norm, '') %> $1
                      AND m.kind <> 'junk'
                ),
                best AS (
                    SELECT DISTINCT ON (channel_id, message_id)
                        title, message_id, channel_id, fuzzy_norm, sim,
                        kind, season, episode
                    FROM cand
                    ORDER BY channel_id, message_id, sim DESC
                )
                SELECT title, message_id, channel_id, fuzzy_norm,
                       kind, season, episode
                FROM best
                ORDER BY sim DESC, message_id DESC
                LIMIT $2
                """,
                q,
                limit,
            )

    return [dict(row) for row in rows]
