"""Seriallar uchun TMDB ma'lumoti: poster, tavsif, yil va janrlar.

Moslik faqat ishonchli bo'lsa olinadi: serial nomi yoki muqobil nomi TMDB'dagi
nomga (yoki uning tarjimasi/muqobil nomiga) deyarli aynan mos kelishi kerak.
Shubhali holatda hech narsa yozilmaydi: noto'g'ri poster yo'q posterdan yomon.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

from rapidfuzz import fuzz

from db.utils import normalize

logger = logging.getLogger(__name__)

IMG_BASE = "https://image.tmdb.org/t/p/w500"
MATCH_SCORE = 92
SEARCH_LIMIT = 5        # har bir so'rovda ko'riladigan natijalar
NAMES_LIMIT = 3         # tarjimalari tekshiriladigan natijalar

# TMDB serial janrlari -> katalogdagi nom (kinolar bilan bir xil nomlar)
TV_GENRES_UZ = {
    10759: "Jangari", 16: "Multfilm", 35: "Komediya", 80: "Kriminal",
    99: "Hujjatli", 18: "Drama", 10751: "Oilaviy", 9648: "Sirli",
    10765: "Ilmiy-fantastik", 10768: "Urush", 37: "Vestern", 10749: "Romantik",
}

_TASKS: set = set()


_FOLD = str.maketrans("ıİşŞçÇğĞöÖüÜâÂîÎ", "iIsScCgGoOuUaAiI")


def _norm(text: str) -> str:
    """normalize() + turkcha harflar (ı, ş, ğ...) lotinchaga: "Kızıl" == "Kizil"."""
    return normalize((text or "").translate(_FOLD))


def _score(query_norms: list[str], names: list[str]) -> int:
    best = 0
    for n in names:
        key = _norm(n or "")
        if not key:
            continue
        for q in query_norms:
            best = max(best, 100 if key == q else int(fuzz.ratio(q, key)))
    return best


async def match_series(api, name: str, aliases: list[str],
                       seasons: dict[int, int] | None = None) -> dict | None:
    """TMDB'dan serialni topadi. Natija: {tmdb_id, title, score, via} yoki None."""
    queries = [a for a in aliases if a] + [name]
    norms = [k for k in (_norm(q) for q in queries) if k]
    seen: dict[int, dict] = {}
    for q in queries:
        for r in (await api.search_tv(q))[:SEARCH_LIMIT]:
            seen.setdefault(int(r["id"]), r)
    if not seen:
        return None

    ranked = sorted(seen.values(), key=lambda r: -float(r.get("popularity") or 0))
    hits = []
    for r in ranked:
        sc = _score(norms, [r.get("name"), r.get("original_name")])
        if sc >= MATCH_SCORE:
            hits.append({"tmdb_id": int(r["id"]), "title": r.get("name"), "score": sc,
                         "via": "nom"})
    if not hits:
        # O'zbekcha nom ko'pincha faqat tarjimalarda bo'ladi
        for r in ranked[:NAMES_LIMIT]:
            sc = _score(norms, await api.tv_names(int(r["id"])))
            if sc >= MATCH_SCORE:
                hits.append({"tmdb_id": int(r["id"]), "title": r.get("name"), "score": sc,
                             "via": "tarjima"})
    if len(hits) > 1 and seasons:
        # Bir xil nomli seriallar ("One Piece" anime va film-serial): fasllar va
        # qismlar soni bizdagiga eng yaqini olinadi.
        for h in hits:
            h["fit"] = await _season_fit(api, h["tmdb_id"], seasons)
        hits.sort(key=lambda h: (-h["score"], h["fit"]))
    elif hits:
        hits.sort(key=lambda h: -h["score"])
    return hits[0] if hits else None


async def _season_fit(api, tmdb_id: int, seasons: dict[int, int]) -> float:
    """Kichik - yaxshi: bizdagi har bir fasl qismlari TMDB'dagiga qanchalik yaqin."""
    d = await api.tv(tmdb_id, "en-US") or {}
    counts = {int(x.get("season_number") or 0): int(x.get("episode_count") or 0)
              for x in d.get("seasons") or []}
    fit = 0.0
    for number, ours in seasons.items():
        theirs = counts.get(int(number))
        fit += 1000 if theirs is None else abs(theirs - ours) / max(ours, 1)
    return fit


async def tv_details(api, tmdb_id: int) -> dict:
    """Poster, tavsif (o'zbekcha, bo'lmasa inglizcha), birinchi yil, janrlar."""
    en = await api.tv(tmdb_id, "en-US") or {}
    overview = ""
    for lang in ("uz-UZ", "en-US"):
        d = en if lang == "en-US" else (await api.tv(tmdb_id, lang) or {})
        overview = (d.get("overview") or "").strip()
        if overview:
            break
    year = (en.get("first_air_date") or "")[:4]
    genres = [TV_GENRES_UZ[g["id"]] for g in en.get("genres") or [] if g.get("id") in TV_GENRES_UZ]
    return {
        "tmdb_id": int(tmdb_id),
        "poster_url": IMG_BASE + en["poster_path"] if en.get("poster_path") else None,
        "overview": overview or None,
        "first_year": int(year) if year.isdigit() else None,
        "genres": genres or None,
    }


SAVE_SQL = """
UPDATE series SET tmdb_id = $2, poster_url = $3, overview = $4, first_year = $5,
                  genres = $6, meta_status = $7, meta_checked_at = $8
WHERE id = $1
"""


async def save_meta(conn, series_id: int, meta: dict | None, status: str) -> None:
    now = int(time.time())
    if meta is None:
        await conn.execute(
            "UPDATE series SET meta_status = 'none', meta_checked_at = $2 WHERE id = $1",
            int(series_id), now)
        return
    await conn.execute(SAVE_SQL, int(series_id), meta["tmdb_id"], meta["poster_url"],
                       meta["overview"], meta["first_year"], meta["genres"], status, now)


async def lookup_and_save(conn, api, series_id: int) -> dict | None:
    """Bitta serial: topilsa saqlaydi (auto), topilmasa 'none' deb belgilaydi."""
    row = await conn.fetchrow("SELECT name FROM series WHERE id = $1", int(series_id))
    if not row:
        return None
    aliases = [r["alias"] for r in await conn.fetch(
        "SELECT alias FROM series_aliases WHERE series_id = $1 ORDER BY id", int(series_id))]
    found = await match_series(api, row["name"], aliases, await our_seasons(conn, series_id))
    meta = await tv_details(api, found["tmdb_id"]) if found else None
    await save_meta(conn, series_id, meta, "auto")
    return found


SEASONS_SQL = """
SELECT se.number, MAX(COALESCE(e.episode, 0)) AS last, COUNT(*) AS n
FROM episodes e JOIN seasons se ON se.id = e.season_id
WHERE e.series_id = $1 GROUP BY se.number
"""


async def our_seasons(conn, series_id: int) -> dict[int, int]:
    """{fasl: eng katta qism raqami (yoki qismlar soni)}."""
    return {int(r["number"]): max(int(r["last"]), int(r["n"]))
            for r in await conn.fetch(SEASONS_SQL, int(series_id))}


def _api_keys() -> tuple[str, str]:
    key = os.getenv("TMDB_API_KEY", "").strip()
    token = os.getenv("TMDB_READ_TOKEN", "").strip()
    if key and not token and (len(key) > 40 or key.startswith("eyJ")):
        key, token = "", key
    return key, token


async def _run_for_episode(episode_id: int) -> None:
    import aiohttp

    from db.core import get_pool
    from scripts.fetch_tmdb_posters import Tmdb

    key, token = _api_keys()
    if not (key or token):
        return
    try:
        async with get_pool().acquire() as conn:
            series_id = await conn.fetchval(
                """SELECT s.id FROM episodes e JOIN series s ON s.id = e.series_id
                   WHERE e.id = $1 AND s.meta_checked_at IS NULL""", int(episode_id))
            if series_id is None:
                return
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                found = await lookup_and_save(conn, Tmdb(s, api_key=key, token=token), series_id)
        logger.info("Series %s TMDB: %s", series_id, found)
    except Exception:
        logger.exception("series TMDB lookup failed (episode=%s)", episode_id)


def schedule_for_episode(episode_id: int) -> None:
    """Yangi serial birinchi qismi saqlanganda fonda TMDB'dan ma'lumot qidiradi."""
    task = asyncio.create_task(_run_for_episode(episode_id))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
