# db/feedback.py
"""Sifat variantlari, baholar (1-10) va fikrlar.

film_key: bitta kinoning barcha postlari (har xil sifat, qayta joylash)
uchun umumiy kalit = movies.variant_key; bo'lmasa "id:<movie_id>".
Baho va fikrlar shu kalitga bog'lanadi.
"""

from __future__ import annotations

import time

from db.core import get_pool

COMMENT_MAX_LEN = 500
PENDING_LIMIT = 3          # bitta foydalanuvchining tasdiq kutayotgan fikrlari
DAILY_LIMIT = 10           # sutkada yozish mumkin bo'lgan fikrlar

_FILM_KEY = "COALESCE(m.variant_key, 'id:' || m.id)"


# ---------------------------------------------------------------- variants

async def variants_for_post(channel_id: int, message_id: int) -> list[dict]:
    """Shu postning sifat variantlari (o'zi ham ichida), sifat bo'yicha.

    Faqat film: seriallar va junk'da variant tanlanmaydi. Bir xil sifatdagi
    bir nechta post bo'lsa, eng yangisi olinadi.
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            WITH me AS (
                SELECT m.id, m.kind, {_FILM_KEY} AS fk
                FROM movies m
                WHERE m.channel_id = $1 AND m.message_id = $2
            )
            SELECT DISTINCT ON (COALESCE(m.quality, 0))
                   m.id, m.channel_id, m.message_id, m.quality,
                   COALESCE(m.title_raw, m.title) AS title
            FROM movies m, me
            WHERE me.kind = 'film' AND m.kind = 'film'
              AND {_FILM_KEY} = me.fk
            ORDER BY COALESCE(m.quality, 0), m.created_at DESC, m.id DESC
            """,
            int(channel_id), int(message_id),
        )
    return [dict(r) for r in rows]


def has_choice(variants: list[dict]) -> bool:
    """Sifat tugmalari kerakmi: kamida ikki xil sifat va biri aniq."""
    return len(variants) >= 2 and any(v.get("quality") for v in variants)


async def collapse_variants(items: list[dict]) -> list[dict]:
    """Qidiruv natijasida bitta kinoning sifat variantlarini bitta qatorga yig'adi.

    Faqat sifati har xil postlar yig'iladi (tanlanganda tugmalar chiqadi);
    qolganlari avvalgidek. Tartib saqlanadi, birinchi uchragan qoladi.
    Har bir qatorga movie_id, film_key va (bo'lsa) qualities qo'shiladi.
    """
    if not items:
        return items
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT m.id, m.channel_id, m.message_id, m.quality, m.kind,
                   {_FILM_KEY} AS fk
            FROM UNNEST($1::BIGINT[], $2::BIGINT[]) AS r(channel_id, message_id)
            JOIN movies m
              ON m.channel_id = r.channel_id AND m.message_id = r.message_id
            """,
            [int(i["channel_id"]) for i in items],
            [int(i["message_id"]) for i in items],
        )
        info = {(r["channel_id"], r["message_id"]): dict(r) for r in rows}
        keys = sorted({r["fk"] for r in rows if r["kind"] == "film"})
        quals = {}
        if keys:
            for r in await conn.fetch(
                f"""
                SELECT {_FILM_KEY} AS fk,
                       array_agg(DISTINCT COALESCE(m.quality, 0)) AS qs
                FROM movies m
                WHERE m.kind = 'film' AND {_FILM_KEY} = ANY($1::text[])
                GROUP BY 1
                """,
                keys,
            ):
                quals[r["fk"]] = sorted(q for q in r["qs"])

    out, seen = [], set()
    for it in items:
        r = info.get((int(it["channel_id"]), int(it["message_id"])))
        if r is None:
            out.append(it)
            continue
        it = {**it, "movie_id": r["id"], "film_key": r["fk"]}
        qs = quals.get(r["fk"], [])
        if r["kind"] == "film" and len(qs) >= 2 and any(qs):
            if r["fk"] in seen:
                continue
            seen.add(r["fk"])
            it["qualities"] = [q or None for q in qs]
        out.append(it)
    return out


# ----------------------------------------------------------------- ratings

async def film_key_of(movie_id: int) -> str | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            f"SELECT {_FILM_KEY} FROM movies m WHERE m.id = $1 AND m.kind = 'film'",
            int(movie_id),
        )


async def set_rating(user_id: int, movie_id: int, score: int) -> dict | None:
    """Baho (1-10) qo'yadi yoki yangilaydi. Natija: o'rtacha va soni."""
    score = int(score)
    if not 1 <= score <= 10:
        raise ValueError("baho 1 dan 10 gacha")
    fk = await film_key_of(movie_id)
    if fk is None:
        return None
    now = int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO movie_ratings (user_id, film_key, movie_id, score,
                                       created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $5)
            ON CONFLICT (user_id, film_key) DO UPDATE SET
                score = EXCLUDED.score,
                movie_id = EXCLUDED.movie_id,
                updated_at = EXCLUDED.updated_at
            """,
            int(user_id), fk, int(movie_id), score, now,
        )
    summary = (await rating_summary([fk])).get(fk, {"avg": None, "count": 0})
    return {**summary, "mine": score, "film_key": fk}


async def rating_summary(film_keys: list[str]) -> dict[str, dict]:
    """film_key -> {"avg": 7.4, "count": 12}."""
    keys = [k for k in set(film_keys) if k]
    if not keys:
        return {}
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT film_key, AVG(score)::float AS avg, COUNT(*) AS n
            FROM movie_ratings
            WHERE film_key = ANY($1::text[])
            GROUP BY film_key
            """,
            keys,
        )
    return {r["film_key"]: {"avg": round(r["avg"], 1), "count": int(r["n"])} for r in rows}


async def ratings_for_movies(movie_ids: list[int]) -> dict[int, dict]:
    """movie_id -> {"avg", "count"} (Mini App katalogi uchun)."""
    ids = sorted({int(i) for i in movie_ids})
    if not ids:
        return {}
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT m.id, AVG(r.score)::float AS avg, COUNT(r.score) AS n
            FROM movies m
            JOIN movie_ratings r ON r.film_key = {_FILM_KEY}
            WHERE m.id = ANY($1::BIGINT[])
            GROUP BY m.id
            """,
            ids,
        )
    return {r["id"]: {"avg": round(r["avg"], 1), "count": int(r["n"])} for r in rows}


async def my_rating(user_id: int, film_key: str) -> int | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT score FROM movie_ratings WHERE user_id = $1 AND film_key = $2",
            int(user_id), film_key,
        )


# ---------------------------------------------------------------- comments

class CommentRejected(Exception):
    """Fikr qabul qilinmadi; matni foydalanuvchiga ko'rsatiladi."""


def clean_comment(text: str | None) -> str:
    t = " ".join((text or "").split())
    if len(t) < 2:
        raise CommentRejected("Fikr juda qisqa.")
    if len(t) > COMMENT_MAX_LEN:
        raise CommentRejected(f"Fikr {COMMENT_MAX_LEN} belgidan oshmasin.")
    return t


async def add_comment(user_id: int, user_name: str | None, movie_id: int,
                      text: str) -> dict:
    """Fikrni 'pending' holatida saqlaydi (admin tasdiqlashi kerak)."""
    body = clean_comment(text)
    fk = await film_key_of(movie_id)
    if fk is None:
        raise CommentRejected("Kino topilmadi.")
    now = int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Bir foydalanuvchining bir vaqtdagi so'rovlari ketma-ket bo'lsin.
            await conn.execute("SELECT pg_advisory_xact_lock(612007, $1::int)",
                               int(user_id) % 2_000_000_000)
            pending, today = await conn.fetchrow(
                """
                SELECT COUNT(*) FILTER (WHERE status = 'pending'),
                       COUNT(*) FILTER (WHERE created_at > $2)
                FROM movie_comments WHERE user_id = $1
                """,
                int(user_id), now - 86400,
            )
            if pending >= PENDING_LIMIT:
                raise CommentRejected(
                    "Avvalgi fikrlaringiz hali tekshirilmoqda. Birozdan keyin yozing."
                )
            if today >= DAILY_LIMIT:
                raise CommentRejected("Bugun uchun fikrlar soni tugadi.")
            row = await conn.fetchrow(
                """
                INSERT INTO movie_comments (film_key, movie_id, user_id,
                                            user_name, text, created_at)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING id, film_key, movie_id, user_id, user_name, text,
                          status, created_at
                """,
                fk, int(movie_id), int(user_id), (user_name or "")[:64] or None,
                body, now,
            )
    return dict(row)


async def review_comment(comment_id: int, approve: bool, admin_id: int) -> dict | None:
    """Kutilayotgan fikrni tasdiqlaydi yoki rad etadi.

    Allaqachon ko'rib chiqilgan bo'lsa None (ikki admin bir vaqtda bossa).
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE movie_comments c
            SET status = $2, reviewed_by = $3, reviewed_at = $4
            WHERE c.id = $1 AND c.status = 'pending'
            RETURNING c.id, c.user_id, c.movie_id, c.text, c.status,
                      (SELECT COALESCE(m.title_raw, m.title)
                       FROM movies m WHERE m.id = c.movie_id) AS title
            """,
            int(comment_id), "approved" if approve else "rejected",
            int(admin_id), int(time.time()),
        )
    return dict(row) if row else None


async def pending_comments(limit: int = 10) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT c.id, c.user_id, c.user_name, c.text, c.created_at,
                   COALESCE(m.title_raw, m.title) AS title
            FROM movie_comments c
            LEFT JOIN movies m ON m.id = c.movie_id
            WHERE c.status = 'pending'
            ORDER BY c.created_at
            LIMIT $1
            """,
            int(limit),
        )
    return [dict(r) for r in rows]


async def approved_comments(film_key: str, limit: int = 20) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, user_name, text, created_at
            FROM movie_comments
            WHERE film_key = $1 AND status = 'approved'
            ORDER BY created_at DESC, id DESC
            LIMIT $2
            """,
            film_key, int(limit),
        )
    return [dict(r) for r in rows]


async def comment_count(film_key: str) -> int:
    pool = get_pool()
    async with pool.acquire() as conn:
        return int(await conn.fetchval(
            "SELECT COUNT(*) FROM movie_comments "
            "WHERE film_key = $1 AND status = 'approved'",
            film_key,
        ))
