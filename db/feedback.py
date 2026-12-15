# db/feedback.py
"""Sifat variantlari, baholar (1-10) va fikrlar.

Baho faqat foydalanuvchining o'zi orqali yoziladi (set_rating); adminlar uchun
bahoni o'zgartiradigan funksiya yo'q va reklama ko'rsatkichlari bu yerga qo'shilmaydi.

film_key: bitta kinoning barcha postlari (har xil sifat, qayta joylash)
uchun umumiy kalit = movies.variant_key; bo'lmasa "id:<movie_id>".
Baho va fikrlar shu kalitga bog'lanadi.
"""

from __future__ import annotations

import time

from db.catalog import META_SQL
from db.core import get_pool

COMMENT_MAX_LEN = 500
PENDING_LIMIT = 3          # bitta foydalanuvchining tasdiq kutayotgan fikrlari
DAILY_LIMIT = 10           # sutkada yozish mumkin bo'lgan fikrlar
EDIT_COOLDOWN_SEC = 300    # tahrirlar orasidagi vaqt (har biri adminga boradi)
REPLY_MAX_LEN = 500

_FILM_KEY = "COALESCE(m.variant_key, 'id:' || m.id)"


# ---------------------------------------------------------------- variants

def _variant_id(r) -> str:
    """Bir xil faylni bir marta sanash: Telegram file_unique_id, bo'lmasa
    (sifat, hajm). Ikkalasi ham noma'lum postlar bitta deb olinadi."""
    if r["file_unique_id"]:
        return "f:" + r["file_unique_id"]
    return f"q:{r['quality'] or 0}:{r['file_size'] or 0}"


def dedupe_variants(rows) -> list[dict]:
    """Eng yangisidan boshlab har bir faylni bir marta; katta sifat birinchi."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r["created_at"] or 0, r["id"]), reverse=True):
        k = _variant_id(r)
        if k not in seen:
            seen.add(k)
            out.append(dict(r))
    out.sort(key=lambda r: (r["quality"] or 0, r["file_size"] or 0), reverse=True)
    return out[:8]


_VARIANT_COLS = """m.id, m.channel_id, m.message_id, m.quality, m.file_size,
                   m.file_unique_id, m.created_at,
                   COALESCE(m.title_raw, m.title) AS title"""


async def variants_for_post(channel_id: int, message_id: int) -> list[dict]:
    """Shu postning variantlari (o'zi ham ichida): katta sifat/hajm birinchi.

    Faqat film: seriallar va junk'da variant tanlanmaydi.
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            WITH me AS (
                SELECT m.kind, {_FILM_KEY} AS fk
                FROM movies m
                WHERE m.channel_id = $1 AND m.message_id = $2
            )
            SELECT {_VARIANT_COLS}
            FROM movies m, me
            WHERE me.kind = 'film' AND m.kind = 'film'
              AND {_FILM_KEY} = me.fk
            """,
            int(channel_id), int(message_id),
        )
    return dedupe_variants(rows)


def has_choice(variants: list[dict]) -> bool:
    """Tanlash tugmalari kerakmi: kamida ikki xil fayl va sifat/hajm ma'lum."""
    return len(variants) >= 2 and any(
        v.get("quality") or v.get("file_size") for v in variants
    )


def short_labels(variants: list[dict]) -> list[str]:
    """Ro'yxat uchun qisqa yorliqlar: sifat, bo'lmasa hajm."""
    from service.quality import quality_label, size_label

    return [
        quality_label(v["quality"]) if v.get("quality") else (size_label(v.get("file_size")) or "?")
        for v in variants
    ]


async def collapse_variants(items: list[dict]) -> list[dict]:
    """Qidiruv natijasida bitta kinoning variantlarini bitta qatorga yig'adi.

    Tanlash tugmalari chiqadigan guruhlar va yili ham bir xil takrorlar
    yig'iladi; qolganlari avvalgidek. Tartib saqlanadi, birinchi uchragan qoladi. Har bir qatorga
    movie_id, film_key va (bo'lsa) qualities (yorliqlar) qo'shiladi.
    """
    if not items:
        return items
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT m.id, m.channel_id, m.message_id, m.kind, m.episode, {_FILM_KEY} AS fk,
                   md.release_year AS year
            FROM UNNEST($1::BIGINT[], $2::BIGINT[]) AS r(channel_id, message_id)
            JOIN movies m
              ON m.channel_id = r.channel_id AND m.message_id = r.message_id
            LEFT JOIN {META_SQL} md ON md.movie_id = m.id
            """,
            [int(i["channel_id"]) for i in items],
            [int(i["message_id"]) for i in items],
        )
        info = {(r["channel_id"], r["message_id"]): dict(r) for r in rows}
        keys = sorted({r["fk"] for r in rows if r["kind"] == "film"})
        groups: dict[str, list] = {}
        if keys:
            for r in await conn.fetch(
                f"""
                SELECT {_FILM_KEY} AS fk, {_VARIANT_COLS}
                FROM movies m
                WHERE m.kind = 'film' AND {_FILM_KEY} = ANY($1::text[])
                """,
                keys,
            ):
                groups.setdefault(r["fk"], []).append(r)

    out, seen = [], set()
    years: dict[tuple, set[int]] = {}
    for it in items:
        r = info.get((int(it["channel_id"]), int(it["message_id"])))
        if r is None:
            out.append(it)
            continue
        it = {**it, "movie_id": r["id"], "film_key": r["fk"]}
        variants = dedupe_variants(groups.get(r["fk"], [])) if r["kind"] == "film" else []
        if has_choice(variants):
            if r["fk"] in seen:
                continue
            seen.add(r["fk"])
            it["qualities"] = short_labels(variants)
        elif r["kind"] == "film" and r["year"]:
            known = years.setdefault((r["fk"], r["episode"]), set())
            if any(abs(y - r["year"]) <= 1 for y in known):
                continue
            known.add(r["year"])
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


_COMMENT_COLS = ("id, film_key, movie_id, user_id, user_name, text, status, created_at, "
                 "updated_at, edits")


async def save_comment(user_id: int, user_name: str | None, movie_id: int,
                       text: str) -> dict:
    """Izoh yozadi yoki tahrirlaydi: bitta kinoga bitta izoh.

    Yangi matn ham, tahrir ham 'pending' bo'ladi (admin tasdiqlashi kerak).
    Natijadagi "changed" False bo'lsa, matn o'zgarmagan.
    """
    body = clean_comment(text)
    fk = await film_key_of(movie_id)
    if fk is None:
        raise CommentRejected("Kino topilmadi.")
    now = int(time.time())
    name = (user_name or "")[:64] or None
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Bir foydalanuvchining bir vaqtdagi so'rovlari ketma-ket bo'lsin.
            await conn.execute("SELECT pg_advisory_xact_lock(612007, $1::int)",
                               int(user_id) % 2_000_000_000)
            old = await conn.fetchrow(
                f"SELECT {_COMMENT_COLS} FROM movie_comments "
                "WHERE user_id = $1 AND film_key = $2 AND deleted_at IS NULL",
                int(user_id), fk)
            if old and old["text"] == body and old["status"] != "rejected":
                return {**dict(old), "changed": False}
            if old and old["updated_at"] and now - old["updated_at"] < EDIT_COOLDOWN_SEC:
                raise CommentRejected("Izohni 5 daqiqada bir marta tahrirlash mumkin.")

            pending, today = await conn.fetchrow(
                """
                SELECT COUNT(*) FILTER (WHERE status = 'pending' AND deleted_at IS NULL
                                              AND film_key <> $3),
                       COUNT(*) FILTER (WHERE created_at > $2)
                FROM movie_comments WHERE user_id = $1
                """,
                int(user_id), now - 86400, fk)
            if pending >= PENDING_LIMIT:
                raise CommentRejected(
                    "Avvalgi fikrlaringiz hali tekshirilmoqda. Birozdan keyin yozing.")
            if not old and today >= DAILY_LIMIT:
                raise CommentRejected("Bugun uchun fikrlar soni tugadi.")
            if old:
                row = await conn.fetchrow(
                    f"""
                    UPDATE movie_comments
                    SET text = $2, user_name = $3, status = 'pending', updated_at = $4,
                        edits = edits + 1, pinned_at = NULL,
                        reviewed_by = NULL, reviewed_at = NULL
                    WHERE id = $1 RETURNING {_COMMENT_COLS}
                    """, old["id"], body, name, now)
            else:
                row = await conn.fetchrow(
                    f"""
                    INSERT INTO movie_comments (film_key, movie_id, user_id,
                                                user_name, text, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6) RETURNING {_COMMENT_COLS}
                    """, fk, int(movie_id), int(user_id), name, body, now)
    return {**dict(row), "changed": True}


async def my_comment(user_id: int, film_key: str) -> dict | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT {_COMMENT_COLS} FROM movie_comments "
            "WHERE user_id = $1 AND film_key = $2 AND deleted_at IS NULL",
            int(user_id), film_key)
    return dict(row) if row else None


async def review_comment(comment_id: int, approve: bool, admin_id: int,
                         edits: int = 0) -> dict | None:
    """Kutilayotgan fikrni tasdiqlaydi yoki rad etadi.

    Allaqachon ko'rib chiqilgan yoki admin ko'rgan matndan keyin tahrirlangan
    bo'lsa (edits boshqa) None.
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        # Kim va qaysi tahrirni tasdiqlagani audit_log da ham qoladi: keyingi
        # tahrir reviewed_by ni tozalaydi.
        row = await conn.fetchrow(
            """
            WITH done AS (
            UPDATE movie_comments c
            SET status = $2, reviewed_by = $3, reviewed_at = $4
            WHERE c.id = $1 AND c.status = 'pending' AND c.edits = $5
              AND c.deleted_at IS NULL
            RETURNING c.id, c.film_key, c.user_id, c.movie_id, c.text, c.status,
                      (SELECT COALESCE(m.title_raw, m.title)
                       FROM movies m WHERE m.id = c.movie_id) AS title
            ), log AS (
                INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
                SELECT $3, CASE WHEN $2 = 'approved' THEN 'comment_approve'
                                ELSE 'comment_reject' END,
                       id, jsonb_build_object('edits', $5::int), $4 FROM done
            )
            SELECT * FROM done
            """,
            int(comment_id), "approved" if approve else "rejected",
            int(admin_id), int(time.time()), int(edits),
        )
    return dict(row) if row else None


async def pending_comments(limit: int = 10) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT c.id, c.user_id, c.user_name, c.text, c.created_at, c.edits,
                   COALESCE(m.title_raw, m.title) AS title
            FROM movie_comments c
            LEFT JOIN movies m ON m.id = c.movie_id
            WHERE c.status = 'pending' AND c.deleted_at IS NULL
            ORDER BY c.created_at
            LIMIT $1
            """,
            int(limit),
        )
    return [dict(r) for r in rows]


async def approved_comments(film_key: str, limit: int = 20) -> list[dict]:
    """E'lon qilingan izohlar: qadalganlari birinchi, keyin yangilari."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, user_id, user_name, text, created_at, edits,
                   pinned_at IS NOT NULL AS pinned, admin_reply, admin_reply_at
            FROM movie_comments
            WHERE film_key = $1 AND status = 'approved' AND deleted_at IS NULL
            ORDER BY pinned_at DESC NULLS LAST, created_at DESC, id DESC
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
            "WHERE film_key = $1 AND status = 'approved' AND deleted_at IS NULL",
            film_key,
        ))


async def comment_film_key(comment_id: int) -> str | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT film_key FROM movie_comments WHERE id = $1", int(comment_id))


# ---------------------------------------- botdagi "Izohlar (N)" tugmasi

PROMPT_MAX_AGE_SEC = 30 * 86400


async def save_prompt(user_id: int, film_key: str, movie_id: int, message_id: int) -> None:
    """Foydalanuvchining shu film bo'yicha oxirgi baho xabari."""
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO rating_prompts (user_id, film_key, movie_id, message_id, sent_at)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id, film_key) DO UPDATE SET
                movie_id = EXCLUDED.movie_id, message_id = EXCLUDED.message_id,
                sent_at = EXCLUDED.sent_at
            """, int(user_id), film_key, int(movie_id), int(message_id), int(time.time()))


async def prompts_for_film(film_key: str, limit: int = 300) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, movie_id, message_id FROM rating_prompts"
            " WHERE film_key = $1 AND sent_at > $2 ORDER BY sent_at DESC LIMIT $3",
            film_key, int(time.time()) - PROMPT_MAX_AGE_SEC, int(limit))
    return [dict(r) for r in rows]


async def forget_prompt(user_id: int, message_id: int) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM rating_prompts WHERE user_id = $1 AND message_id = $2",
                           int(user_id), int(message_id))


# ------------------------------------------------------- comments: admin

async def _admin_update(comment_id: int, admin_id: int, action: str, sets: str, *args) -> bool:
    """Admin amali va audit yozuvi. Faqat movie_comments o'zgaradi, baholar emas."""
    now = int(time.time())
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            done = await conn.fetchval(
                f"UPDATE movie_comments SET {sets} "
                "WHERE id = $1 AND deleted_at IS NULL RETURNING id",
                int(comment_id), *args)
            if done:
                await conn.execute(
                    "INSERT INTO audit_log (actor_id, action, target_id, created_at)"
                    " VALUES ($1, $2, $3, $4)", int(admin_id), action, int(comment_id), now)
    return bool(done)


async def delete_comment(comment_id: int, admin_id: int) -> bool:
    return await _admin_update(comment_id, admin_id, "comment_delete",
                               "deleted_at = $2, deleted_by = $3",
                               int(time.time()), int(admin_id))


async def pin_comment(comment_id: int, admin_id: int, pinned: bool) -> bool:
    return await _admin_update(comment_id, admin_id,
                               "comment_pin" if pinned else "comment_unpin",
                               "pinned_at = $2", int(time.time()) if pinned else None)


async def reply_comment(comment_id: int, admin_id: int, text: str | None) -> bool:
    """Admin javobi; bo'sh matn javobni olib tashlaydi."""
    body = " ".join((text or "").split())[:REPLY_MAX_LEN] or None
    return await _admin_update(
        comment_id, admin_id, "comment_reply",
        "admin_reply = $2, admin_reply_at = $3, admin_reply_by = $4",
        body, int(time.time()) if body else None, int(admin_id) if body else None)
