"""TMDB'dan kinolar uchun poster, yil, janr va tavsif olish (movie_metadata).

Faqat kind='film' qatorlar (Mini App faqat filmlarni ko'rsatadi).
Har bir kino uchun TMDB'da nomi, aliaslari va ruscha transliteratsiyasi
("Renfild" -> "Ренфилд") bo'yicha, yil ma'lum bo'lsa yil bilan qidiriladi;
scripts/tmdb_titles.json da inglizcha nom, ruscha nom ("ru", ru-RU da
qidiriladi) yoki aniq tmdb_id berilsa, avval o'sha ishlatiladi. Lug'at
kaliti bazadagi title_norm yoki emoji/"Nomi:"/yilsiz tozalangan nom; "check": true bo'lsa, u orqali topilgan moslik
avtomatik tasdiqlanmaydi, /pending ga tushadi. Natija:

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

--overviews: faqat saqlangan ruscha tavsiflarni o'zbekcha / inglizchaga almashtiradi
(poster, janr va qo'lda kiritilgan yozuvlarga tegmaydi); u ham odatda dry-run.

Dry-run bazaga yozmaydi (ulanish read-only), lekin TMDB'ga so'rov yuboradi.
--report fayliga har bir kino uchun natija CSV ko'rinishida yoziladi.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from service.caption_meta import GENRES_UZ, cyrillic_variants, plausible_year

TITLES_FILE = Path(__file__).with_name("tmdb_titles.json")
IMG_BASE = "https://image.tmdb.org/t/p/w500"
API_BASE = "https://api.themoviedb.org/3"

APPROVE_SCORE = 90        # nomi bo'yicha (tarjimasiz)
APPROVE_SCORE_EN = 80     # tmdb_titles.json dagi inglizcha nom bo'yicha
PENDING_SCORE = 70
MIN_VOTES = 200          # tarjimasiz tasdiqlash uchun TMDB ovozlari
MIN_VOTES_YEAR = 20      # post matnidagi yil aynan mos kelsa, shuncha yetadi
ALT_CANDIDATES = 3       # muqobil nomlari tekshiriladigan nomzodlar soni

_PREFIX = re.compile(r"^\s*(?:film|kino|multfilm)?\s*nomi\s*[:\-]?\s*", re.I)
_JUNK = re.compile(r"[^\w\s'’ʻʼ:\-&.,!?]", re.U)
_YEAR = re.compile(r"\b(19[0-9]{2}|20[0-9]{2})\b")


def clean_query(title: str | None) -> str:
    """Emoji, qavslar va "Nomi:" ni olib tashlaydi; raqamlar qoladi."""
    s = _JUNK.sub(" ", title or "")
    s = s.replace("_", " ")
    s = _PREFIX.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" .,:-")
    # Yil olib tashlanadi; nomning o'zi bo'lsa ("1917", "Blade Runner 2049") qoladi.
    no_year = _YEAR.sub(lambda m: " " if plausible_year(int(m[1])) else m[0], s)
    return re.sub(r"\s+", " ", no_year).strip(" .,:-") or s


def year_in(title: str | None) -> int | None:
    m = _YEAR.search(title or "")
    if not m or not plausible_year(int(m.group(1))) or clean_query(title) == m.group(1):
        return None
    return int(m.group(1))


def score(query: str, result: dict) -> int:
    """So'rov va TMDB nomlari orasidagi eng yaxshi o'xshashlik (0-100)."""
    from rapidfuzz import fuzz

    from db.utils import normalize

    q = normalize(query)
    if not q:
        return 0
    best = 0
    for name in (result.get("title"), result.get("original_title"),
                 *result.get("alt_names", ())):
        t = normalize(name or "")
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
    via: str = ""               # title / alias / en / translit / alt / tmdb_id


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
            # 1 yil farq - boshqa davlatdagi premyera, jarima yo'q
            s += {0: 5, 1: 0}.get(abs(ry - year), -15)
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

        import aiohttp

        if self.key:
            params["api_key"] = self.key
        ck = (path, tuple(sorted((k, v) for k, v in params.items() if k != "api_key")))
        if ck in self._cache:
            return self._cache[ck]
        for attempt in range(4):
            self.calls += 1
            # aiohttp xatolari matnida URL (api_key bilan) bo'ladi: logga tushmasin.
            try:
                async with self.s.get(API_BASE + path, params=params,
                                      headers=self.headers) as r:
                    status = r.status
                    retry = r.headers.get("Retry-After", "2")
                    data = await r.json() if status == 200 else None
            except aiohttp.ClientError as e:
                raise RuntimeError(f"TMDB: {type(e).__name__} ({path})") from None
            if status == 429:
                await asyncio.sleep(float(retry))
                continue
            if status == 401:
                raise SystemExit("TMDB kaliti noto'g'ri (401).")
            if status not in (200, 404):
                raise RuntimeError(f"TMDB: HTTP {status} ({path})")
            self._cache[ck] = data
            return data
        raise RuntimeError(f"TMDB: ko'p urinishdan keyin ham 429 ({path})")

    async def search(self, query: str, year: int | None = None,
                     lang: str = "en-US") -> list[dict]:
        params = {"query": query, "include_adult": "false", "language": lang}
        if year:
            params["year"] = str(year)
        data = await self._get("/search/movie", **params)
        return (data or {}).get("results", [])

    async def multi(self, query: str) -> list[dict]:
        """Umumiy qidiruv (/search/multi), faqat filmlar."""
        data = await self._get("/search/multi", query=query, include_adult="false",
                               language="en-US")
        return [x for x in (data or {}).get("results", []) if x.get("media_type") == "movie"]

    async def names(self, tmdb_id: int) -> list[str]:
        """Filmning barcha nomlari: muqobil nomlar va tarjimalar (uz, ru, en...)."""
        d = await self._get(f"/movie/{int(tmdb_id)}", language="en-US",
                            append_to_response="alternative_titles,translations") or {}
        out = [t.get("title") for t in (d.get("alternative_titles") or {}).get("titles", [])]
        out += [(t.get("data") or {}).get("title")
                for t in (d.get("translations") or {}).get("translations", [])]
        return [t for t in out if t]

    async def movie(self, tmdb_id: int, lang: str = "en-US") -> dict | None:
        return await self._get(f"/movie/{int(tmdb_id)}", language=lang)

    async def search_tv(self, query: str, lang: str = "en-US") -> list[dict]:
        data = await self._get("/search/tv", query=query, include_adult="false",
                               language=lang)
        return (data or {}).get("results", [])

    async def tv(self, tmdb_id: int, lang: str = "en-US") -> dict | None:
        return await self._get(f"/tv/{int(tmdb_id)}", language=lang)

    async def tv_names(self, tmdb_id: int) -> list[str]:
        """Serialning barcha nomlari: muqobil nomlar va tarjimalar (uz, ru, tr...)."""
        d = await self._get(f"/tv/{int(tmdb_id)}", language="en-US",
                            append_to_response="alternative_titles,translations") or {}
        out = [t.get("title") for t in (d.get("alternative_titles") or {}).get("results", [])]
        out += [(t.get("data") or {}).get("name")
                for t in (d.get("translations") or {}).get("translations", [])]
        return [t for t in out if t]

    async def overview(self, tmdb_id: int) -> str:
        """Tavsif: o'zbekcha, bo'lmasa inglizcha. Ruscha hech qachon olinmaydi."""
        for lang in ("uz-UZ", "en-US"):
            d = await self.movie(tmdb_id, lang)
            text = ((d or {}).get("overview") or "").strip()
            if text:
                return text
        return ""


def _votes(d: dict) -> int:
    return int(d.get("vote_count") or 0)


def _decide(best: dict, status: str, via: str, year: int | None,
            names: list[str]) -> str:
    """Topilgan filmni avtomatik ulash mumkinmi (approved) yoki admin ko'rsin (pending)."""
    if status != "approved" or via in ("en", "ru"):
        return status
    ry = result_year(best)
    exact = bool(year and ry == year)
    if year and ry and abs(ry - year) > 1:
        return "pending"
    # Transliteratsiya yoki muqobil nom tasodifan mos tushishi mumkin: "Ona" ->
    # "Она" ("Her", 2013). Yil tasdiqlamasa, asl nomi ham o'xshash bo'lishi shart.
    if via in ("translit", "alt") and not exact:
        own = {k: best.get(k) for k in ("title", "original_title")}
        latin = [v for v in own.values() if v and re.search(r"[a-z]", v, re.I)]
        if not any(score(n, {"title": t}) >= APPROVE_SCORE for n in names for t in latin):
            return "pending"
    # O'zbekcha nom tasodifan kam taniqli filmga mos tushishi mumkin
    # ("Tor 2" -> 1979 yilgi film): tarjimasiz moslik faqat taniqli
    # (ovozi ko'p) film bo'lsa tasdiqlanadi.
    need = MIN_VOTES_YEAR if exact and via in ("title", "alias") else MIN_VOTES
    return "approved" if _votes(best) >= need else "pending"


def hint_key(title: str | None) -> str:
    """tmdb_titles.json kaliti: emoji, "Nomi:", yil va qavslarsiz nom."""
    from db.utils import normalize

    return normalize(clean_query(title))


def find_hint(movie: dict, titles: dict) -> dict:
    """Avval bazadagi title_norm, keyin tozalangan nom bo'yicha qidiradi."""
    for key in (movie.get("title_norm"), hint_key(movie.get("title_raw"))):
        if key and key in titles:
            return titles[key] or {}
    return {}


_RANK = {"none": 0, "pending": 1, "approved": 2}


async def match_movie(api: Tmdb, movie: dict, titles: dict) -> Match:
    """Bitta kino uchun TMDB mosligi.

    movie: id, title_raw, title_norm, aliases (list[str]), year (post matnidan).
    titles: title_norm -> {"en": ..., "ru": ..., "year": ..., "tmdb_id": ..., "skip": ...}
    """
    m = Match(movie_id=int(movie["id"]), title=movie["title_raw"] or "")
    hint = find_hint(movie, titles)
    if hint.get("skip"):
        m.via = "skip"
        return m

    post_year = movie.get("year")
    if post_year and hint.get("year") and abs(post_year - hint["year"]) > 1:
        hint = {}         # lug'atdagi boshqa film: nomi bir xil, yili boshqa
    year = hint.get("year") or post_year or year_in(m.title)

    # "check": true - taxminiy tarjima: topilsa ham admin /pending da tasdiqlaydi.
    cap = "pending" if hint.get("check") else "approved"

    if hint.get("tmdb_id"):
        d = await api.movie(int(hint["tmdb_id"]))
        if d and d.get("poster_path"):
            m.tmdb, m.score, m.status, m.via = d, 100, cap, "tmdb_id"
            m.query = f"tmdb:{hint['tmdb_id']}"
        return m

    names: list[str] = []
    for raw in [m.title, *movie.get("aliases", [])]:
        q = clean_query(raw)
        if q and q.casefold() not in {n.casefold() for n in names}:
            names.append(q)

    tries: list[tuple[str, int, str]] = []
    if hint.get("en"):
        tries.append((hint["en"], APPROVE_SCORE_EN, "en"))
    if hint.get("ru"):
        # Ruscha nom: o'zbekcha nomlarning ko'pi ruschadan tarjima qilingan.
        tries.append((hint["ru"], APPROVE_SCORE_EN, "ru"))
    title_q = clean_query(m.title)
    tries += [(q, APPROVE_SCORE, "title" if q == title_q else "alias") for q in names]
    cyr = dict.fromkeys(v for q in names for v in cyrillic_variants(q))
    tries += [(q, APPROVE_SCORE, "translit") for q in cyr]

    found: dict[int, dict] = {}       # ko'rilgan barcha nomzodlar

    def consider(results: list[dict], q: str, approve: int, via: str) -> None:
        best, s, status = choose(results, q, year, approve)
        if best is None:
            return
        if via in ("translit", "alt") and status != "approved":
            return        # taxminiy yozilish + taxminiy moslik = shovqin
        status = _decide(best, status, via, year, names)
        if (_RANK[status], s) > (_RANK[m.status], m.score):
            m.tmdb, m.score, m.status, m.via, m.query = best, s, status, via, q

    for q, approve, via in tries:
        lang = "ru-RU" if via in ("translit", "ru") else "en-US"
        results = await api.search(q, year, lang)
        if not results and year:
            results = await api.search(q, None, lang)
        for r in results:
            found.setdefault(r["id"], r)
        consider(results, q, approve, via)
        if m.status == "approved":
            break

    if not found and names:
        for r in await api.multi(names[0]):
            found.setdefault(r["id"], r)
        consider(list(found.values()), names[0], APPROVE_SCORE, "title")

    if m.status != "approved" and found:
        # TMDB muqobil / tarjima nomi bo'yicha topgan, lekin javobda boshqa nom.
        def far(r):
            ry = result_year(r)
            return abs(ry - year) if year and ry else 0
        top = sorted((r for r in found.values() if r.get("poster_path") and far(r) <= 1),
                     key=lambda r: (far(r), -_votes(r)))[:ALT_CANDIDATES]
        for r in top:
            alt = {**r, "alt_names": await api.names(r["id"])}
            for q in (*names, *cyr):
                consider([alt], q, APPROVE_SCORE, "alt")

    if m.status == "none":
        m.tmdb = None
        return m
    if m.status == "approved" and m.via in ("en", "ru"):
        m.status = cap
    # Qidiruv javobida davomiylik yo'q: to'liq kartadan olinadi.
    details = await api.movie(int(m.tmdb["id"])) or {}
    m.tmdb = {**m.tmdb, **{k: v for k, v in details.items() if v}}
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
        # Bo'limlar uchun (anime, K-drama...): 'ja', 'ko', 'hi'...
        "original_language": (d.get("original_language") or "").lower() or None,
    }


UPSERT_SQL = """
INSERT INTO movie_metadata (
    movie_id, poster_url, description, release_year, genres,
    duration_minutes, metadata_source, review_status, created_at, updated_at,
    original_language
)
VALUES ($1, $2, $3, $4, $5::text[], $6, $7, $8, $9, $9, $10)
ON CONFLICT (movie_id) DO UPDATE SET
    poster_url = EXCLUDED.poster_url,
    description = EXCLUDED.description,
    release_year = COALESCE(EXCLUDED.release_year, movie_metadata.caption_year),
    genres = CASE WHEN EXCLUDED.genres = '{}'
                  THEN COALESCE(movie_metadata.caption_genres, '{}')
                  ELSE EXCLUDED.genres END,
    duration_minutes = EXCLUDED.duration_minutes,
    metadata_source = EXCLUDED.metadata_source,
    review_status = EXCLUDED.review_status,
    updated_at = EXCLUDED.updated_at,
    original_language = COALESCE(EXCLUDED.original_language,
                                 movie_metadata.original_language)
WHERE (movie_metadata.metadata_source LIKE 'tmdb%'
       OR movie_metadata.metadata_source = 'caption')
  AND movie_metadata.review_status <> 'rejected'
"""

# Admin Mini App'da faqat matnni tahrirlagan, poster yo'q: poster qo'shiladi va
# bo'sh maydonlar to'ldiriladi, admin yozganlari o'zgarmaydi.
FILL_MANUAL_SQL = """
UPDATE movie_metadata SET
    poster_url = $2,
    description = COALESCE(description, $3),
    release_year = COALESCE(release_year, $4),
    genres = CASE WHEN genres = '{}' THEN $5::text[] ELSE genres END,
    duration_minutes = COALESCE(duration_minutes, $6),
    updated_at = $7,
    original_language = COALESCE(original_language, $8)
WHERE movie_id = $1 AND metadata_source = 'manual' AND review_status = 'approved'
  AND poster_url IS NULL AND poster_file_id IS NULL
"""


async def write_rows(conn, rows: list[dict]) -> int:
    now = int(time.time())
    async with conn.transaction():
        await conn.executemany(UPSERT_SQL, [
            (r["movie_id"], r["poster_url"], r["description"], r["release_year"],
             r["genres"], r["duration_minutes"], r["metadata_source"],
             r["review_status"], now, r.get("original_language"))
            for r in rows
        ])
        await conn.executemany(FILL_MANUAL_SQL, [
            (r["movie_id"], r["poster_url"], r["description"], r["release_year"],
             r["genres"], r["duration_minutes"], now, r.get("original_language"))
            for r in rows if r["review_status"] == "approved"
        ])
    return len(rows)


FILMS_SQL = """
SELECT m.id, COALESCE(m.title_raw, m.title) AS title_raw, m.title_norm,
       COALESCE(md.caption_year, CASE WHEN md.metadata_source = 'manual'
                                      THEN md.release_year END) AS year,
       COALESCE(array_agg(a.alias_raw ORDER BY a.id)
                FILTER (WHERE a.alias_raw IS NOT NULL), '{}') AS aliases
FROM movies m
LEFT JOIN movie_aliases a
       ON a.channel_id = m.channel_id AND a.message_id = m.message_id
LEFT JOIN movie_metadata md ON md.movie_id = m.id
WHERE m.kind = 'film'
  AND (md.movie_id IS NULL
       OR md.metadata_source = 'caption'
       OR (md.metadata_source = 'manual' AND md.review_status = 'approved'
           AND md.poster_url IS NULL AND md.poster_file_id IS NULL)
       OR ($1 AND md.metadata_source LIKE 'tmdb%'
              AND md.review_status <> 'rejected'))
GROUP BY m.id, md.movie_id
ORDER BY m.id
"""


RUSSIAN_SQL = """
SELECT movie_id, description, split_part(metadata_source, ':', 2)::int AS tmdb_id
FROM movie_metadata
WHERE metadata_source ~ '^tmdb:[0-9]+$' AND review_status <> 'rejected'
  AND description ~ '[а-яёА-ЯЁ]'
ORDER BY movie_id
"""


async def fix_overviews(conn, api, *, apply: bool, concurrency: int = 4) -> dict:
    """Ruscha tavsiflarni almashtiradi; uz / en matni yo'q bo'lsa eskisi qoladi."""
    import asyncio

    rows = await conn.fetch(RUSSIAN_SQL)
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(tmdb_id):
        async with sem:
            return tmdb_id, await api.overview(tmdb_id)

    texts = dict(await asyncio.gather(*(one(t) for t in {r["tmdb_id"] for r in rows})))
    new = [(r["movie_id"], texts[r["tmdb_id"]], r["description"], int(time.time()))
           for r in rows if texts[r["tmdb_id"]]]
    if apply and new:
        async with conn.transaction():
            # Shu orada admin tahrirlagan bo'lsa (tavsif boshqa), tegilmaydi.
            await conn.executemany(
                "UPDATE movie_metadata SET description = $2, updated_at = $4"
                " WHERE movie_id = $1 AND description = $3", new)
    return {"russian": len(rows), "replace": len(new), "no_text": len(rows) - len(new)}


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
    parser.add_argument("--overviews", action="store_true",
                        help="faqat saqlangan ruscha tavsiflarni uz / en ga almashtirish")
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
            if args.overviews:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=30)
                ) as session:
                    api = Tmdb(session, api_key=api_key, token=token)
                    print(await fix_overviews(conn, api, apply=args.apply,
                                              concurrency=args.concurrency))
                print("Yozildi." if args.apply else "DRY-RUN: hech narsa yozilmadi.")
                return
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
