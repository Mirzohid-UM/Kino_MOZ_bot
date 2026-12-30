"""Seriallar, fasllar va qismlar (Serial MOZ botdan ko'chirilgan, bepul bo'lim)."""

from __future__ import annotations

import logging
import time
from typing import Optional

from rapidfuzz import fuzz

from db.core import get_pool
from db.feedback import dedupe_variants
from db.utils import normalize
from service.episodes import EpisodeInfo, clean_series_name
from service.quality import variant_label

logger = logging.getLogger(__name__)

FUZZY_WORD_SIMILARITY = 0.3
FUZZY_SCORE_CUTOFF = 70


# ------------------------------------------------------------------
# Yozish
# ------------------------------------------------------------------
async def upsert_episode(
    info: EpisodeInfo,
    *,
    channel_id: int,
    message_id: int,
    source: str = "channel",
    conn=None,
    quality: int | None = None,
    file_size: int | None = None,
    file_unique_id: str | None = None,
    duration: int | None = None,
) -> int:
    """Postni qism sifatida saqlaydi (yangi yoki tahrirlangan). Qism id sini qaytaradi.

    Post tahrirlanib boshqa serial/faslga o'tsa, bo'sh qolgan eski fasl
    va serial o'chiriladi (qismlar emas: ular kanal postlari).
    """
    file = (quality, file_size, file_unique_id, duration)
    if conn is None:
        async with get_pool().acquire() as c:
            async with c.transaction():
                episode_id = await _upsert(c, info, channel_id, message_id, source)
                await _set_file(c, episode_id, *file)
                return episode_id
    episode_id = await _upsert(conn, info, channel_id, message_id, source)
    await _set_file(conn, episode_id, *file)
    return episode_id


async def _set_file(conn, episode_id: int, quality, file_size, file_unique_id,
                    duration=None) -> None:
    """Fayl ma'lumoti: berilmagan qiymat eskisini o'chirmaydi."""
    if quality is None and file_size is None and file_unique_id is None and duration is None:
        return
    await conn.execute(
        """
        UPDATE episodes SET quality = COALESCE($2, quality),
               file_size = COALESCE($3, file_size),
               file_unique_id = COALESCE($4, file_unique_id),
               duration = COALESCE($5, duration)
        WHERE id = $1
        """,
        int(episode_id), quality, file_size, file_unique_id, duration)


async def episodes_without_file_info() -> list[dict]:
    """Sifati ham, hajmi ham noma'lum qismlar (eski postlar)."""
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, channel_id, message_id FROM episodes "
            "WHERE quality IS NULL AND file_size IS NULL ORDER BY series_id, id")
    return [dict(r) for r in rows]


async def set_episode_file(episode_id: int, *, quality, file_size, file_unique_id,
                           duration=None) -> None:
    async with get_pool().acquire() as conn:
        await _set_file(conn, episode_id, quality, file_size, file_unique_id, duration)


async def delete_series(series_id: int) -> Optional[dict]:
    """Serialni bot bazasidan o'chiradi (fasl, qism, muqobil nomlar bilan).
    Kanaldagi postlarga tegilmaydi. Qaytaradi: {name, episodes} yoki None."""
    series_id = int(series_id)
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT name FROM series WHERE id = $1 FOR UPDATE", series_id)
            if not row:
                return None
            posts = await conn.fetchval(
                "SELECT COUNT(*) FROM episodes WHERE series_id = $1", series_id)
            await conn.execute("DELETE FROM series WHERE id = $1", series_id)
    return {"name": row["name"], "episodes": int(posts)}


async def _upsert(conn, info: EpisodeInfo, channel_id, message_id, source) -> int:
    now = int(time.time())
    old = await conn.fetchrow(
        "SELECT series_id, season_id FROM episodes "
        "WHERE channel_id = $1 AND message_id = $2",
        int(channel_id), int(message_id),
    )

    series_id = await _find_series(conn, info)
    if series_id is not None:
        await conn.execute("UPDATE series SET updated_at = $2 WHERE id = $1", series_id, now)
    else:
        series_id = await conn.fetchval(
        """
        INSERT INTO series (name, name_norm, created_at, updated_at)
        VALUES ($1, $2, $3, $3)
        ON CONFLICT (name_norm) DO UPDATE SET updated_at = EXCLUDED.updated_at
        RETURNING id
        """,
        info.name[:200], info.name_norm[:200], now,
        )

    for alias in info.aliases:
        alias_norm = normalize(alias)
        if alias_norm and alias_norm != info.name_norm:
            await conn.execute(
                """
                INSERT INTO series_aliases (series_id, alias, alias_norm)
                VALUES ($1, $2, $3)
                ON CONFLICT (series_id, alias_norm) DO NOTHING
                """,
                series_id, alias[:200], alias_norm[:200],
            )

    season_id = await conn.fetchval(
        """
        INSERT INTO seasons (series_id, number)
        VALUES ($1, $2)
        ON CONFLICT (series_id, number) DO UPDATE SET number = EXCLUDED.number
        RETURNING id
        """,
        series_id, int(info.season),
    )

    episode_id = await conn.fetchval(
        """
        INSERT INTO episodes (series_id, season_id, episode, title_raw,
                              channel_id, message_id, source,
                              created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $8)
        ON CONFLICT (channel_id, message_id) DO UPDATE SET
            series_id = EXCLUDED.series_id,
            season_id = EXCLUDED.season_id,
            episode = EXCLUDED.episode,
            title_raw = EXCLUDED.title_raw,
            updated_at = EXCLUDED.updated_at
        RETURNING id
        """,
        series_id, season_id, info.episode, info.title_raw[:300],
        int(channel_id), int(message_id), source, now,
    )

    if old and (old["series_id"], old["season_id"]) != (series_id, season_id):
        await _drop_empty(conn, old["series_id"])

    return int(episode_id)


async def _find_series(conn, info: EpisodeInfo):
    """Mavjud serial: nomi bir xil, yoki nomi boshqa serialning muqobil nomi
    ("Wednesday" -> "Venzday | Wednesday"), yoki muqobil nomi boshqa serialning nomi."""
    alias_norms = [k for k in (normalize(a) for a in info.aliases) if k]
    return await conn.fetchval(
        """
        SELECT id FROM (
            SELECT id, 0 AS rank FROM series WHERE name_norm = $1
            UNION ALL
            SELECT series_id, 1 FROM series_aliases WHERE alias_norm = $1
            UNION ALL
            SELECT id, 2 FROM series WHERE name_norm = ANY($2::text[])
        ) found
        ORDER BY rank, id
        LIMIT 1
        """,
        info.name_norm[:200], alias_norms,
    )


async def _drop_empty(conn, series_id: int) -> None:
    await conn.execute(
        """
        DELETE FROM seasons s
        WHERE s.series_id = $1
          AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.season_id = s.id)
        """,
        series_id,
    )
    await conn.execute(
        """
        DELETE FROM series s
        WHERE s.id = $1
          AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.series_id = s.id)
        """,
        series_id,
    )


async def delete_episode_by_post(*, channel_id: int, message_id: int) -> bool:
    """Kanaldan o'chirilgan post: qismni (va bo'sh qolgan fasl/serialni) o'chiradi."""
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            series_id = await conn.fetchval(
                "DELETE FROM episodes WHERE channel_id = $1 AND message_id = $2 "
                "RETURNING series_id",
                int(channel_id), int(message_id),
            )
            if series_id is None:
                return False
            await _drop_empty(conn, series_id)
    return True


async def merge_series(conn, src_id: int, dst_id: int) -> int:
    """src serialning qismlari va muqobil nomlari dst ga o'tadi, src o'chiriladi.

    Qaytaradi: ko'chirilgan qismlar soni. src nomi dst ga muqobil nom bo'ladi.
    """
    src_id, dst_id = int(src_id), int(dst_id)
    if src_id == dst_id:
        return 0
    async with conn.transaction():
        src = await conn.fetchrow("SELECT name, name_norm FROM series WHERE id = $1", src_id)
        dst = await conn.fetchrow("SELECT name_norm FROM series WHERE id = $1", dst_id)
        if not src or not dst:
            return 0
        moved = await conn.fetchval(
            "SELECT COUNT(*) FROM episodes WHERE series_id = $1", src_id)
        for se in await conn.fetch(
                "SELECT id, number FROM seasons WHERE series_id = $1", src_id):
            target = await conn.fetchval(
                """
                INSERT INTO seasons (series_id, number) VALUES ($1, $2)
                ON CONFLICT (series_id, number) DO UPDATE SET number = EXCLUDED.number
                RETURNING id
                """,
                dst_id, se["number"],
            )
            await conn.execute(
                "UPDATE episodes SET series_id = $1, season_id = $2 WHERE season_id = $3",
                dst_id, target, se["id"])
        aliases = [(r["alias"], r["alias_norm"], r["hidden"]) for r in await conn.fetch(
            "SELECT alias, alias_norm, hidden FROM series_aliases WHERE series_id = $1",
            src_id)]
        aliases.append((src["name"], src["name_norm"], False))
        for alias, norm, hidden in aliases:
            if norm != dst["name_norm"]:
                await conn.execute(
                    """
                    INSERT INTO series_aliases (series_id, alias, alias_norm, hidden)
                    VALUES ($1, $2, $3, $4) ON CONFLICT (series_id, alias_norm) DO NOTHING
                    """,
                    dst_id, alias, norm, hidden)
        await conn.execute("DELETE FROM series WHERE id = $1", src_id)
    return int(moved or 0)


async def clean_series_names() -> list[tuple[str, str]]:
    """Nomiga reklama so'zlari qo'shilib qolgan seriallar: toza nomli serial
    bo'lsa unga birlashtiriladi, bo'lmasa nomi tozalanadi. Eski nom yashirin
    muqobil nom bo'lib qoladi. Qaytaradi: [(eski nom, yangi nom)]."""
    changed: list[tuple[str, str]] = []
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("SELECT id, name, name_norm FROM series ORDER BY id")
        for r in rows:
            name = clean_series_name(r["name"])
            norm = normalize(name)
            if not norm or norm == r["name_norm"]:
                continue
            async with conn.transaction():
                if not await conn.fetchval("SELECT 1 FROM series WHERE id = $1", r["id"]):
                    continue
                target = await conn.fetchrow(
                    """
                    SELECT s.id, s.name FROM series s WHERE s.name_norm = $2 AND s.id <> $1
                    UNION ALL
                    SELECT s.id, s.name FROM series_aliases a
                    JOIN series s ON s.id = a.series_id
                    WHERE a.alias_norm = $2 AND a.series_id <> $1
                    LIMIT 1
                    """,
                    r["id"], norm)
                if target:
                    await merge_series(conn, r["id"], target["id"])
                    name = target["name"]
                    sid = target["id"]
                else:
                    sid = r["id"]
                    await conn.execute(
                        "DELETE FROM series_aliases WHERE series_id = $1 AND alias_norm = $2",
                        sid, norm)
                    await conn.execute(
                        "UPDATE series SET name = $2, name_norm = $3, updated_at = $4 "
                        "WHERE id = $1",
                        sid, name, norm, int(time.time()))
                await conn.execute(
                    """
                    INSERT INTO series_aliases (series_id, alias, alias_norm, hidden)
                    VALUES ($1, $2, $3, TRUE)
                    ON CONFLICT (series_id, alias_norm) DO UPDATE SET hidden = TRUE
                    """,
                    sid, r["name"], r["name_norm"])
            changed.append((r["name"], name))
    return changed


# ------------------------------------------------------------------
# Admin tahriri
# ------------------------------------------------------------------
class SeriesNameTaken(ValueError):
    """Yangi nom boshqa serialning nomi yoki muqobil nomi."""


_UNSET = object()


async def update_series_info(
    series_id: int,
    *,
    title=_UNSET,
    description=_UNSET,
    release_year=_UNSET,
    genres=_UNSET,
) -> bool:
    """Admin tahriri: nom, tavsif, yil, janr. Berilmagan maydon o'zgarmaydi.

    - title: eski nom yashirin muqobil nom bo'lib qoladi, shuning uchun eski
      nom bilan kelgan yangi qismlar ham shu serialga tushadi;
    - tavsif / yil / janr o'zgarsa meta_status = 'manual' (TMDB ustidan yozmaydi).
    """
    series_id = int(series_id)
    now = int(time.time())
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            old = await conn.fetchrow(
                "SELECT name, name_norm FROM series WHERE id = $1 FOR UPDATE",
                series_id)
            if not old:
                return False

            if title is not _UNSET:
                name = (title or "").strip()[:150]
                norm = normalize(name)
                if not norm:
                    raise ValueError("Nom bo'sh bo'lmasin.")
                if norm != old["name_norm"]:
                    other = await conn.fetchval(
                        """
                        SELECT name FROM series WHERE name_norm = $2 AND id <> $1
                        UNION ALL
                        SELECT s.name FROM series_aliases a
                        JOIN series s ON s.id = a.series_id
                        WHERE a.alias_norm = $2 AND a.series_id <> $1
                        LIMIT 1
                        """,
                        series_id, norm)
                    if other:
                        raise SeriesNameTaken(f"Bu nom boshqa serialda bor: {other}")
                    await conn.execute(
                        "DELETE FROM series_aliases "
                        "WHERE series_id = $1 AND alias_norm = $2",
                        series_id, norm)
                    await conn.execute(
                        """
                        INSERT INTO series_aliases (series_id, alias, alias_norm, hidden)
                        VALUES ($1, $2, $3, TRUE)
                        ON CONFLICT (series_id, alias_norm) DO UPDATE SET hidden = TRUE
                        """,
                        series_id, old["name"], old["name_norm"])
                await conn.execute(
                    "UPDATE series SET name = $2, name_norm = $3, updated_at = $4 "
                    "WHERE id = $1",
                    series_id, name, norm, now)

            fields = {}
            if description is not _UNSET:
                fields["overview"] = (description or "").strip()[:2000] or None
            if release_year is not _UNSET:
                fields["first_year"] = int(release_year) if release_year else None
            if genres is not _UNSET:
                clean = []
                for g in genres or []:
                    g = str(g).strip()[:40]
                    if g and g not in clean:
                        clean.append(g)
                fields["genres"] = clean[:6]
            if fields:
                sets = ", ".join(f"{col} = ${i}" for i, col in enumerate(fields, start=3))
                await conn.execute(
                    f"UPDATE series SET {sets}, meta_status = 'manual', "
                    "meta_checked_at = $2, updated_at = $2 WHERE id = $1",
                    series_id, now, *fields.values())
    return True


async def set_series_poster(series_id: int, file_id: str) -> str:
    """Admin yuborgan rasm serial posteri bo'ladi. Yangi poster_url qaytadi."""
    now = int(time.time())
    url = f"/api/series-posters/{int(series_id)}?v={now}"
    async with get_pool().acquire() as conn:
        await conn.execute(
            "UPDATE series SET poster_url = $2, poster_file_id = $3, "
            "meta_status = 'manual', meta_checked_at = $4, updated_at = $4 "
            "WHERE id = $1",
            int(series_id), url, file_id, now)
    return url


async def series_poster_file_id(series_id: int) -> Optional[str]:
    async with get_pool().acquire() as conn:
        return await conn.fetchval(
            "SELECT poster_file_id FROM series WHERE id = $1", int(series_id))


# ------------------------------------------------------------------
# O'qish
# ------------------------------------------------------------------
async def get_series(series_id: int) -> Optional[dict]:
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT s.id, s.name,
                   (SELECT COUNT(*) FROM episodes e WHERE e.series_id = s.id) AS episodes
            FROM series s WHERE s.id = $1
            """,
            int(series_id),
        )
    return dict(row) if row else None


async def list_seasons(series_id: int) -> list[dict]:
    """[{number, episodes}] tartib bilan."""
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT se.number, COUNT(e.id) AS episodes
            FROM seasons se
            JOIN episodes e ON e.season_id = se.id
            WHERE se.series_id = $1
            GROUP BY se.number
            ORDER BY se.number
            """,
            int(series_id),
        )
    return [dict(r) for r in rows]


async def list_episodes(series_id: int, season: int, *, offset: int = 0,
                        limit: int = 30) -> tuple[list[dict], int]:
    """Fasldagi qismlar (qism raqami, keyin post tartibi) va jami soni."""
    async with get_pool().acquire() as conn:
        total = await conn.fetchval(
            """
            SELECT COUNT(*) FROM episodes e
            JOIN seasons se ON se.id = e.season_id
            WHERE se.series_id = $1 AND se.number = $2
            """,
            int(series_id), int(season),
        )
        rows = await conn.fetch(
            """
            SELECT e.id, e.episode, e.title_raw, e.channel_id, e.message_id
            FROM episodes e
            JOIN seasons se ON se.id = e.season_id
            WHERE se.series_id = $1 AND se.number = $2
            ORDER BY e.episode NULLS LAST, e.message_id
            OFFSET $3 LIMIT $4
            """,
            int(series_id), int(season), max(0, int(offset)), max(1, int(limit)),
        )
    return [dict(r) for r in rows], int(total or 0)


async def get_episode(episode_id: int) -> Optional[dict]:
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT e.id, e.series_id, e.episode, e.title_raw, e.channel_id,
                   e.message_id, se.number AS season, s.name AS series_name
            FROM episodes e
            JOIN seasons se ON se.id = e.season_id
            JOIN series s ON s.id = e.series_id
            WHERE e.id = $1
            """,
            int(episode_id),
        )
    return dict(row) if row else None


async def list_series(*, offset: int = 0, limit: int = 24) -> tuple[list[dict], int]:
    """Katalog: eng oxirgi qism qo'shilgan seriallar birinchi. ([..], jami)."""
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 50))
    async with get_pool().acquire() as conn:
        total = await conn.fetchval(
            "SELECT COUNT(*) FROM series s "
            "WHERE EXISTS (SELECT 1 FROM episodes e WHERE e.series_id = s.id)")
        rows = await conn.fetch(
            """
            SELECT s.id, s.name, s.poster_url, s.first_year, COUNT(DISTINCT e.season_id::text || ':' || COALESCE(e.episode, -e.id)::text) AS episodes,
                   COUNT(DISTINCT e.season_id) AS seasons,
                   MAX(e.created_at) AS last_added
            FROM series s
            JOIN episodes e ON e.series_id = s.id
            GROUP BY s.id
            ORDER BY MAX(e.created_at) DESC, s.id DESC
            OFFSET $1 LIMIT $2
            """,
            offset, limit,
        )
    return [_card(r) for r in rows], int(total or 0)


async def series_cards(ids: list[int]) -> list[dict]:
    """Berilgan seriallar kartochkalari (tartib saqlanadi)."""
    if not ids:
        return []
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT s.id, s.name, s.poster_url, s.first_year, COUNT(DISTINCT e.season_id::text || ':' || COALESCE(e.episode, -e.id)::text) AS episodes,
                   COUNT(DISTINCT e.season_id) AS seasons,
                   MAX(e.created_at) AS last_added
            FROM series s
            JOIN episodes e ON e.series_id = s.id
            WHERE s.id = ANY($1::bigint[])
            GROUP BY s.id
            """,
            [int(i) for i in ids],
        )
    by_id = {int(r["id"]): _card(r) for r in rows}
    return [by_id[i] for i in map(int, ids) if i in by_id]


def _card(r) -> dict:
    return {
        "id": int(r["id"]),
        "name": r["name"],
        "episodes": int(r["episodes"]),
        "seasons": int(r["seasons"]),
        "last_added": int(r["last_added"] or 0),
        "poster_url": r["poster_url"],
        "year": r["first_year"],
    }


async def get_series_detail(series_id: int) -> Optional[dict]:
    """Serial sahifasi: nomi, muqobil nomlari va fasllar bo'yicha barcha qismlar."""
    async with get_pool().acquire() as conn:
        s = await conn.fetchrow(
            "SELECT id, name, poster_url, overview, first_year, genres "
            "FROM series WHERE id = $1", int(series_id))
        if not s:
            return None
        aliases = await conn.fetch(
            "SELECT alias FROM series_aliases "
            "WHERE series_id = $1 AND NOT hidden ORDER BY id",
            int(series_id))
        rows = await conn.fetch(
            """
            SELECT e.id, e.episode, se.number AS season, e.quality, e.file_size,
                   e.file_unique_id, e.created_at
            FROM episodes e
            JOIN seasons se ON se.id = e.season_id
            WHERE e.series_id = $1
            ORDER BY se.number, e.episode NULLS LAST, e.message_id
            """,
            int(series_id),
        )
    if not rows:
        return None

    # Bitta qism = (fasl, qism raqami); raqamsiz post - alohida qism.
    groups: dict[tuple, list] = {}
    for r in rows:
        key = (int(r["season"]),
               r["episode"] if r["episode"] is not None else -r["id"])
        groups.setdefault(key, []).append(r)

    seasons: dict[int, list] = {}
    total = 0
    for (season, _), posts in groups.items():
        # Har xil fayllar - sifat variantlari; bir faylning takrori bittaga yig'iladi.
        variants = dedupe_variants(posts)
        number = posts[0]["episode"]
        eps = seasons.setdefault(season, [])
        eps.append({
            "id": int(variants[0]["id"]),
            "episode": number,
            # Raqamsiz qism: fasldagi tartib raqami ko'rsatiladi
            "label": number if number is not None else len(eps) + 1,
            "variants": _variant_list(variants),
        })
        total += 1
    return {
        "id": int(s["id"]),
        "name": s["name"],
        "aliases": [a["alias"] for a in aliases],
        "poster_url": s["poster_url"],
        "overview": s["overview"],
        "year": s["first_year"],
        "genres": list(s["genres"] or []),
        "episodes": total,
        "seasons": [{"number": n, "episodes": eps} for n, eps in seasons.items()],
    }


def _variant_list(variants: list[dict]) -> list[dict]:
    """Sifat tugmalari: [{id, label}]; tanlov bo'lmasa bo'sh."""
    # Bir xil yozuvli tugmalar ma'nosiz: har biridan eng yangisi qoladi.
    by_label: dict[str, int] = {}
    for v in variants:
        by_label.setdefault(variant_label(v["quality"], v["file_size"]), int(v["id"]))
    if len(by_label) < 2:
        return []
    return [{"id": i, "label": label} for label, i in by_label.items()]


# ------------------------------------------------------------------
# Qidiruv
# ------------------------------------------------------------------
def _escape_like(value: str) -> str:
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


async def search_series(query: str, limit: int = 20) -> list[dict]:
    """Serial nomi va muqobil nomlari bo'yicha qidiruv (Kino MOZ kabi).

    1) Har bir so'z nomda (yoki aliasda) bor - DB, aniqlik bo'yicha tartib.
    2) Topilmasa: pg_trgm o'xshashlik nomzodlari + RapidFuzz (imlo xatolari).
    Natija: [{id, name, episodes, score}].
    """
    q = normalize(query or "").strip()
    tokens = [t for t in q.split() if len(t) >= 2] or ([q] if q else [])
    if not tokens:
        return []
    limit = max(1, min(int(limit), 50))

    async with get_pool().acquire() as conn:
        params = [f"%{_escape_like(t)}%" for t in tokens]
        t_where = " AND ".join(f"s.name_norm LIKE ${i} ESCAPE '!'"
                               for i in range(1, len(params) + 1))
        a_where = " AND ".join(f"a.alias_norm LIKE ${i} ESCAPE '!'"
                               for i in range(1, len(params) + 1))
        rows = await conn.fetch(
            f"""
            SELECT s.id, s.name, s.name_norm AS match_norm FROM series s
            WHERE {t_where}
            UNION ALL
            SELECT s.id, s.name, a.alias_norm FROM series_aliases a
            JOIN series s ON s.id = a.series_id
            WHERE {a_where}
            """,
            *params,
        )
        exact = True

        if not rows and len(q) >= 3:
            exact = False
            rows = await _fuzzy_candidates(conn, q)

        found = _rank(q, [dict(r) for r in rows], exact)[:limit]
        if not found:
            return []

        counts = {
            r["series_id"]: int(r["n"])
            for r in await conn.fetch(
                "SELECT series_id, COUNT(*) AS n FROM episodes "
                "WHERE series_id = ANY($1::bigint[]) GROUP BY series_id",
                [f["id"] for f in found],
            )
        }
    for f in found:
        f["episodes"] = counts.get(f["id"], 0)
    return [f for f in found if f["episodes"] > 0]


async def _fuzzy_candidates(conn, q: str):
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('pg_trgm.word_similarity_threshold', $1, true)",
                str(FUZZY_WORD_SIMILARITY),
            )
            return await conn.fetch(
                """
                SELECT s.id, s.name, s.name_norm AS match_norm FROM series s
                WHERE s.name_norm %> $1
                UNION ALL
                SELECT s.id, s.name, a.alias_norm FROM series_aliases a
                JOIN series s ON s.id = a.series_id
                WHERE a.alias_norm %> $1
                LIMIT 300
                """,
                q,
            )
    except Exception:
        # pg_trgm yo'q: seriallar soni kichik, hammasini RapidFuzz tekshiradi
        logger.warning("pg_trgm unavailable, fuzzy search over all series")
        return await conn.fetch(
            """
            SELECT s.id, s.name, s.name_norm AS match_norm FROM series s
            UNION ALL
            SELECT s.id, s.name, a.alias_norm FROM series_aliases a
            JOIN series s ON s.id = a.series_id
            LIMIT 5000
            """
        )


def _rank(q: str, rows: list[dict], exact: bool) -> list[dict]:
    """Har bir serial bir marta, eng yaxshi mos nomi bo'yicha."""
    best: dict[int, dict] = {}
    for r in rows:
        m = r["match_norm"] or ""
        if exact:
            score = 100 if m == q else (95 if m.startswith(q) else 90)
            score -= min(len(m) - len(q), 30) / 100    # qisqaroq - aniqroq
        else:
            score = fuzz.WRatio(q, m)
            if score < FUZZY_SCORE_CUTOFF:
                continue
        cur = best.get(r["id"])
        if cur is None or score > cur["score"]:
            best[r["id"]] = {"id": r["id"], "name": r["name"], "score": score}
    return sorted(best.values(), key=lambda x: (-x["score"], x["name"]))


# ------------------------------------------------------------------
# Statistika
# ------------------------------------------------------------------
async def content_counts() -> dict:
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT (SELECT COUNT(*) FROM series)   AS series,
                   (SELECT COUNT(*) FROM seasons)  AS seasons,
                   (SELECT COUNT(*) FROM episodes) AS episodes
            """
        )
    return dict(row)


__all__ = [
    "upsert_episode", "delete_episode_by_post", "get_series", "list_seasons",
    "list_episodes", "get_episode", "search_series", "content_counts",
    "list_series", "series_cards", "get_series_detail", "merge_series",
    "update_series_info", "set_series_poster", "series_poster_file_id",
    "SeriesNameTaken", "delete_series", "episodes_without_file_info",
    "set_episode_file", "clean_series_names",
]
