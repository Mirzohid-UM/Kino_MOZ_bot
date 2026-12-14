"""TMDB'dan kinolar uchun poster, yil, janr va tavsif olish (movie_metadata).

Faqat kind='film' qatorlar (Mini App faqat filmlarni ko'rsatadi).
Har bir kino uchun TMDB'da nomi va aliaslari bo'yicha qidiriladi;
scripts/tmdb_titles.json da inglizcha nom (yoki aniq tmdb_id) berilsa,
avval o'sha ishlatiladi. Natija:

    approved  - ishonchli moslik, Mini App'da darhol ko'rinadi;
    pending   - shubhali moslik, saqlanadi, lekin ko'rinmaydi;
    (yozuv yo'q) - topilmadi.

Qo'lda kiritilgan (metadata_source 'tmdb' bilan boshlanmaydigan) yoki
rad etilgan (rejected) yozuvlarga tegilmaydi.

Kalit muhitdan yoki .env dan: TMDB_API_KEY (v3) yoki TMDB_READ_TOKEN (v4).
Kalit hech qachon chop etilmaydi.

    python -m scripts.fetch_tmdb_posters --limit 30          # dry-run, hisobot
    python -m scripts.fetch_tmdb_posters --apply             # faqat localhost
    python -m scripts.fetch_tmdb_posters --apply --i-know-this-is-prod

Dry-run bazaga yozmaydi (ulanish read-only), lekin TMDB'ga so'rov yuboradi.
--report fayliga har bir kino uchun natija CSV ko'rinishida yoziladi.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

TITLES_FILE = Path(__file__).with_name("tmdb_titles.json")
IMG_BASE = "https://image.tmdb.org/t/p/w500"
API_BASE = "https://api.themoviedb.org/3"

APPROVE_SCORE = 90        # nomi bo'yicha (tarjimasiz)
APPROVE_SCORE_EN = 80     # tmdb_titles.json dagi inglizcha nom bo'yicha
PENDING_SCORE = 70
MIN_VOTES = 200          # tarjimasiz tasdiqlash uchun TMDB ovozlari

GENRES_UZ = {
    28: "Jangari", 12: "Sarguzasht", 16: "Multfilm", 35: "Komediya",
    80: "Kriminal", 99: "Hujjatli", 18: "Drama", 10751: "Oilaviy",
    14: "Fentezi", 36: "Tarixiy", 27: "Qo'rqinchli", 10402: "Musiqiy",
    9648: "Sirli", 10749: "Romantik", 878: "Ilmiy-fantastik",
    10770: "TV film", 53: "Triller", 10752: "Urush", 37: "Vestern",
}

_PREFIX = re.compile(r"^\s*(?:film|kino|multfilm)?\s*nomi\s*[:\-]?\s*", re.I)
_JUNK = re.compile(r"[^\w\s'’ʻʼ:\-&.,!?]", re.U)
_YEAR = re.compile(r"\b(19[0-9]{2}|20[0-9]{2})\b")


def clean_query(title: str | None) -> str:
    """Emoji, qavslar va "Nomi:" ni olib tashlaydi; raqamlar qoladi."""
    s = _JUNK.sub(" ", title or "")
    s = s.replace("_", " ")
    s = _PREFIX.sub("", s)
    s = _YEAR.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip(" .,:-")
    return s


def year_in(title: str | None) -> int | None:
    m = _YEAR.search(title or "")
    return int(m.group(1)) if m else None


def score(query: str, result: dict) -> int:
    """So'rov va TMDB nomlari orasidagi eng yaxshi o'xshashlik (0-100)."""
    from rapidfuzz import fuzz

    from db.utils import normalize

    q = normalize(query)
    if not q:
        return 0
    best = 0
    for key in ("title", "original_title"):
        t = normalize(result.get(key) or "")
        if t:
            best = max(best, int(fuzz.ratio(q, t)))
    return best


def result_year(result: dict) -> int | None:
    d = (result.get("release_date") or "")[:4]
    return int(d) if d.isdigit() else None


@dataclass
class Match:
    movie_id: int
    title: str
    query: str = ""
    tmdb: dict | None = None
    score: int = 0
    status: str = "none"        # approved / pending / none
    via: str = ""               # title / alias / en / tmdb_id


def choose(results: list[dict], query: str, year: int | None,
           approve: int) -> tuple[dict | None, int, str]:
    """Eng mos natija, ball va holat."""
    best, best_s = None, -1
    for i, r in enumerate(results[:10]):
        if not r.get("poster_path"):
            continue
        s = score(query, r)
        ry = result_year(r)
        if year and ry:
            s += 5 if ry == year else -15
        s -= i            # TMDB tartibi: yuqoridagi biroz afzal
        if s > best_s:
            best, best_s = r, s
    if best is None:
        return None, 0, "none"
    if best_s >= approve:
        return best, best_s, "approved"
    if best_s >= PENDING_SCORE:
        return best, best_s, "pending"
    return best, best_s, "none"


class Tmdb:
    """Juda kichik TMDB klienti (aiohttp). Natijalar keshlanadi."""

    def __init__(self, session, api_key: str = "", token: str = ""):
        if not (api_key or token):
            raise ValueError("TMDB kaliti yo'q")
        self.s = session
        self.key = api_key
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._cache: dict = {}
        self.calls = 0

    async def _get(self, path: str, **params):
        import asyncio

        if self.key:
            params["api_key"] = self.key
        ck = (path, tuple(sorted((k, v) for k, v in params.items() if k != "api_key")))
        if ck in self._cache:
            return self._cache[ck]
        for attempt in range(4):
            self.calls += 1
            async with self.s.get(API_BASE + path, params=params,
                                  headers=self.headers) as r:
                if r.status == 429:
                    await asyncio.sleep(float(r.headers.get("Retry-After", 2)))
                    continue
                if r.status == 401:
                    raise SystemExit("TMDB kaliti noto'g'ri (401).")
                if r.status == 404:
                    self._cache[ck] = None
                    return None
                r.raise_for_status()
                data = await r.json()
                self._cache[ck] = data
                return data
        raise RuntimeError(f"TMDB: ko'p urinishdan keyin ham 429 ({path})")

    async def search(self, query: str, year: int | None = None) -> list[dict]:
        params = {"query": query, "include_adult": "false", "language": "en-US"}
        if year:
            params["year"] = str(year)
        data = await self._get("/search/movie", **params)
        return (data or {}).get("results", [])

    async def movie(self, tmdb_id: int, lang: str = "en-US") -> dict | None:
        return await self._get(f"/movie/{int(tmdb_id)}", language=lang)

    async def overview(self, tmdb_id: int) -> str:
        for lang in ("uz-UZ", "ru-RU", "en-US"):
            d = await self.movie(tmdb_id, lang)
            text = ((d or {}).get("overview") or "").strip()
            if text:
                return text
        return ""


async def match_movie(api: Tmdb, movie: dict, titles: dict) -> Match:
    """Bitta kino uchun TMDB mosligi.

    movie: id, title_raw, title_norm, aliases (list[str]).
    titles: title_norm -> {"en": ..., "year": ..., "tmdb_id": ..., "skip": ...}
    """
    m = Match(movie_id=int(movie["id"]), title=movie["title_raw"] or "")
    hint = titles.get(movie.get("title_norm") or "") or {}
    if hint.get("skip"):
        m.via = "skip"
        return m

    year = hint.get("year") or year_in(m.title)

    if hint.get("tmdb_id"):
        d = await api.movie(int(hint["tmdb_id"]))
        if d and d.get("poster_path"):
            m.tmdb, m.score, m.status, m.via = d, 100, "approved", "tmdb_id"
            m.query = f"tmdb:{hint['tmdb_id']}"
        return m

    tries: list[tuple[str, int, str]] = []
    if hint.get("en"):
        tries.append((hint["en"], APPROVE_SCORE_EN, "en"))
    seen = set()
    for i, raw in enumerate([m.title, *movie.get("aliases", [])]):
        q = clean_query(raw)
        if q and q.casefold() not in seen:
            seen.add(q.casefold())
            tries.append((q, APPROVE_SCORE, "title" if i == 0 else "alias"))

    for q, approve, via in tries:
        results = await api.search(q, year)
        if not results and year:
            results = await api.search(q)
        best, s, status = choose(results, q, year, approve)
        # O'zbekcha nom tasodifan kam taniqli filmga mos tushishi mumkin
        # ("Tor 2" -> 1979 yilgi film): tarjimasiz moslik faqat taniqli
        # (ovozi ko'p) film bo'lsa tasdiqlanadi.
        if (status == "approved" and via != "en"
                and int((best or {}).get("vote_count") or 0) < MIN_VOTES):
            status = "pending"
        if best is not None and s > m.score:
            m.tmdb, m.score, m.status, m.via, m.query = best, s, status, via, q
        if m.status == "approved":
            break
    if m.status == "none":
        m.tmdb = None
    return m


def metadata_row(m: Match, overview: str) -> dict:
    d = m.tmdb or {}
    gids = d.get("genre_ids") or [g.get("id") for g in d.get("genres", [])]
    runtime = d.get("runtime")
    return {
        "movie_id": m.movie_id,
        "poster_url": IMG_BASE + d["poster_path"],
        "description": overview or None,
        "release_year": result_year(d),
        "genres": [GENRES_UZ[g] for g in gids if g in GENRES_UZ],
        "duration_minutes": runtime if runtime and runtime > 0 else None,
        "metadata_source": f"tmdb:{int(d['id'])}",
        "review_status": m.status,
    }


UPSERT_SQL = """
INSERT INTO movie_metadata (
    movie_id, poster_url, description, release_year, genres,
    duration_minutes, metadata_source, review_status, created_at, updated_at
)
VALUES ($1, $2, $3, $4, $5::text[], $6, $7, $8, $9, $9)
ON CONFLICT (movie_id) DO UPDATE SET
    poster_url = EXCLUDED.poster_url,
    description = EXCLUDED.description,
    release_year = EXCLUDED.release_year,
    genres = EXCLUDED.genres,
    duration_minutes = EXCLUDED.duration_minutes,
    metadata_source = EXCLUDED.metadata_source,
    review_status = EXCLUDED.review_status,
    updated_at = EXCLUDED.updated_at
WHERE movie_metadata.metadata_source LIKE 'tmdb%'
  AND movie_metadata.review_status <> 'rejected'
"""


async def write_rows(conn, rows: list[dict]) -> int:
    now = int(time.time())
    async with conn.transaction():
        await conn.executemany(UPSERT_SQL, [
            (r["movie_id"], r["poster_url"], r["description"], r["release_year"],
             r["genres"], r["duration_minutes"], r["metadata_source"],
             r["review_status"], now)
            for r in rows
        ])
    return len(rows)


FILMS_SQL = """
SELECT m.id, COALESCE(m.title_raw, m.title) AS title_raw, m.title_norm,
       COALESCE(array_agg(a.alias_raw ORDER BY a.id)
                FILTER (WHERE a.alias_raw IS NOT NULL), '{}') AS aliases
FROM movies m
LEFT JOIN movie_aliases a
       ON a.channel_id = m.channel_id AND a.message_id = m.message_id
LEFT JOIN movie_metadata md ON md.movie_id = m.id
WHERE m.kind = 'film'
  AND (md.movie_id IS NULL
       OR ($1 AND md.metadata_source LIKE 'tmdb%'
              AND md.review_status <> 'rejected'))
GROUP BY m.id
ORDER BY m.id
"""


def main() -> None:
    import argparse
    import asyncio
    import collections
    import csv
    import os
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(description="TMDB posterlari -> movie_metadata")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--i-know-this-is-prod", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="faqat birinchi N ta kino")
    parser.add_argument("--redo", action="store_true",
                        help="TMDB'dan olingan yozuvlarni ham qayta tekshirish")
    parser.add_argument("--report", type=Path, default=Path("tmdb_report.csv"))
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    import aiohttp
    import asyncpg

    from db.core import _dsn

    api_key = os.getenv("TMDB_API_KEY", "").strip()
    token = os.getenv("TMDB_READ_TOKEN", "").strip()
    if not (api_key or token):
        raise SystemExit("TMDB_API_KEY yoki TMDB_READ_TOKEN berilmagan (.env).")
    if api_key and not token and (len(api_key) > 40 or api_key.startswith("eyJ")):
        # v4 "Read Access Token" TMDB_API_KEY ga yozilgan: Bearer sifatida.
        api_key, token = "", api_key

    titles = json.loads(TITLES_FILE.read_text(encoding="utf-8")) if TITLES_FILE.exists() else {}
    titles = {k: v for k, v in titles.items() if not k.startswith("_")}

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")
    print(f"Baza: host={host or '(unix socket)'} local={is_local}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}; tarjimalar: {len(titles)} ta")

    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: DATABASE_URL localhost emas. "
                         "--i-know-this-is-prod ni ham qo'shing.")

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120,
                                     server_settings=settings)
        try:
            films = [dict(r) for r in await conn.fetch(FILMS_SQL, args.redo)]
            if args.limit:
                films = films[: args.limit]
            print(f"Kinolar: {len(films)} ta")

            sem = asyncio.Semaphore(max(1, args.concurrency))
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30)
            ) as session:
                api = Tmdb(session, api_key=api_key, token=token)

                async def one(f):
                    async with sem:
                        m = await match_movie(api, f, titles)
                        ov = await api.overview(m.tmdb["id"]) if m.tmdb else ""
                        return m, ov

                done = []
                for i in range(0, len(films), 50):
                    done += await asyncio.gather(*(one(f) for f in films[i:i + 50]))
                    print(f"  {len(done)}/{len(films)} (TMDB so'rov: {api.calls})", flush=True)

            stats = collections.Counter(m.status for m, _ in done)
            vias = collections.Counter(m.via for m, _ in done if m.status == "approved")
            print(f"\nNatija: {dict(stats)}; approved manbasi: {dict(vias)}")

            with args.report.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["movie_id", "title", "status", "score", "via", "query",
                            "tmdb_id", "tmdb_title", "year"])
                for m, _ in done:
                    d = m.tmdb or {}
                    w.writerow([m.movie_id, m.title, m.status, m.score, m.via, m.query,
                                d.get("id", ""), d.get("title", ""), result_year(d) or ""])
            print(f"Hisobot: {args.report}")

            rows = [metadata_row(m, ov) for m, ov in done if m.tmdb and m.status != "none"]
            if not args.apply:
                print(f"\nDRY-RUN: {len(rows)} ta yozuv yozilardi. Yozish uchun --apply.")
                return
            n = await write_rows(conn, rows)
            print(f"\nAPPLY: {n} ta yozuv (approved: {stats['approved']}, "
                  f"pending: {stats['pending']}).")
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
