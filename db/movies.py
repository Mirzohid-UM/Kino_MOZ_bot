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
) -> None:
    raw_title = (title or "").strip()[:150]

    if not raw_title:
        return

    norm_title = normalize(raw_title)

    if not norm_title:
        return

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
                raw_title,
                raw_title,
                norm_title,
                now,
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
                channel_id
            FROM movies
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
            """
            WITH cand AS (
                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    1 AS rank
                FROM movies AS m
                WHERE (
                    ' ' || COALESCE(m.title_norm, '') || ' '
                ) LIKE (
                    '% ' || $1 || ' %'
                ) ESCAPE '!'

                UNION ALL

                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    1 AS rank
                FROM movies AS m
                JOIN movie_aliases AS a
                    ON a.channel_id = m.channel_id
                   AND a.message_id = m.message_id
                WHERE (
                    ' ' || COALESCE(a.alias_norm, '') || ' '
                ) LIKE (
                    '% ' || $1 || ' %'
                ) ESCAPE '!'
            )
            SELECT DISTINCT ON (channel_id, message_id)
                title,
                message_id,
                channel_id
            FROM cand
            ORDER BY channel_id, message_id, rank
            LIMIT $2
            """,
            escaped_query,
            limit,
        )

        if rows:
            return [dict(row) for row in rows]

        # 2. SO'Z BOSHI BO'YICHA QIDIRUV

        clauses_title = []
        clauses_alias = []
        params = []

        for index, token in enumerate(tokens, start=1):
            clauses_title.append(
                f"""
                (
                    ' ' || COALESCE(m.title_norm, '') || ' '
                ) LIKE ${index} ESCAPE '!'
                """
            )

            clauses_alias.append(
                f"""
                (
                    ' ' || COALESCE(a.alias_norm, '') || ' '
                ) LIKE ${index} ESCAPE '!'
                """
            )

            params.append(
                f"% {_escape_like(token)}%"
            )

        limit_param = len(params) + 1
        params.append(limit)

        rows = await conn.fetch(
            f"""
            WITH cand AS (
                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    2 AS rank,
                    m.created_at
                FROM movies AS m
                WHERE {" AND ".join(clauses_title)}

                UNION ALL

                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    2 AS rank,
                    m.created_at
                FROM movies AS m
                JOIN movie_aliases AS a
                    ON a.channel_id = m.channel_id
                   AND a.message_id = m.message_id
                WHERE {" AND ".join(clauses_alias)}
            )
            SELECT DISTINCT ON (channel_id, message_id)
                title,
                message_id,
                channel_id
            FROM cand
            ORDER BY
                channel_id,
                message_id,
                rank,
                created_at DESC
            LIMIT ${limit_param}
            """,
            *params,
        )

        if rows:
            return [dict(row) for row in rows]

        # 3. SUBSTRING BO'YICHA QIDIRUV

        clauses_title = []
        clauses_alias = []
        params = []

        for index, token in enumerate(tokens, start=1):
            clauses_title.append(
                f"""
                COALESCE(m.title_norm, '')
                LIKE ${index} ESCAPE '!'
                """
            )

            clauses_alias.append(
                f"""
                COALESCE(a.alias_norm, '')
                LIKE ${index} ESCAPE '!'
                """
            )

            params.append(
                f"%{_escape_like(token)}%"
            )

        limit_param = len(params) + 1
        params.append(limit)

        rows = await conn.fetch(
            f"""
            WITH cand AS (
                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    3 AS rank,
                    m.created_at
                FROM movies AS m
                WHERE {" AND ".join(clauses_title)}

                UNION ALL

                SELECT
                    m.channel_id,
                    m.message_id,
                    COALESCE(m.title_raw, m.title) AS title,
                    3 AS rank,
                    m.created_at
                FROM movies AS m
                JOIN movie_aliases AS a
                    ON a.channel_id = m.channel_id
                   AND a.message_id = m.message_id
                WHERE {" AND ".join(clauses_alias)}
            )
            SELECT DISTINCT ON (channel_id, message_id)
                title,
                message_id,
                channel_id
            FROM cand
            ORDER BY
                channel_id,
                message_id,
                rank,
                created_at DESC
            LIMIT ${limit_param}
            """,
            *params,
        )

        return [dict(row) for row in rows]
