"""Eski kinolarga TMDB'dagi asl tilni yozadi (movie_metadata.original_language).

Bo'limlar (Anime, K-drama, Hind, Turk) shu tildan hisoblanadi. Yangi kinolarda
til TMDB moslik paytida o'zi saqlanadi; bu skript faqat undan oldin qo'shilgan,
metadata_source = 'tmdb:<id>' bo'lgan va tili hali yo'q yozuvlar uchun.
Har bir film uchun TMDB'ga bitta so'rov (/movie/<id>). Boshqa maydonlarga tegilmaydi.

Kalit muhitdan yoki .env dan: TMDB_API_KEY (v3) yoki TMDB_READ_TOKEN (v4).

    python -m scripts.backfill_tmdb_language                 # dry-run, hisobot
    python -m scripts.backfill_tmdb_language --apply         # faqat localhost
    python -m scripts.backfill_tmdb_language --apply --i-know-this-is-prod

Dry-run bazaga yozmaydi (ulanish read-only), lekin TMDB'ga so'rov yuboradi.
"""

from __future__ import annotations

import re

TODO_SQL = """
SELECT DISTINCT substring(metadata_source FROM 6)::bigint AS tmdb_id
FROM movie_metadata
WHERE metadata_source ~ '^tmdb:[0-9]+$' AND original_language IS NULL
ORDER BY 1
"""

SET_SQL = """
UPDATE movie_metadata SET original_language = $2
WHERE metadata_source = 'tmdb:' || $1::text AND original_language IS NULL
"""

_LANG = re.compile(r"^[a-z]{2,3}$")


async def backfill_languages(conn, api, *, apply: bool, concurrency: int = 4) -> dict:
    """Tilsiz TMDB yozuvlarini to'ldiradi. Natija: {'todo', 'found', 'missing', 'langs'}."""
    import asyncio
    import collections

    ids = [int(r["tmdb_id"]) for r in await conn.fetch(TODO_SQL)]
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(tmdb_id: int):
        async with sem:
            d = await api.movie(tmdb_id) or {}
        lang = (d.get("original_language") or "").lower()
        return tmdb_id, lang if _LANG.match(lang) else None

    found = [r for r in await asyncio.gather(*(one(i) for i in ids)) if r[1]]
    if apply and found:
        async with conn.transaction():
            await conn.executemany(SET_SQL, [(str(i), lang) for i, lang in found])
    return {
        "todo": len(ids),
        "found": len(found),
        "missing": len(ids) - len(found),
        "langs": dict(collections.Counter(lang for _, lang in found).most_common(10)),
    }


def main() -> None:
    import argparse
    import asyncio
    import os
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(description="TMDB asl tili -> movie_metadata")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--i-know-this-is-prod", action="store_true")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    import aiohttp
    import asyncpg

    from db.core import _dsn
    from scripts.fetch_tmdb_posters import Tmdb

    api_key = os.getenv("TMDB_API_KEY", "").strip()
    token = os.getenv("TMDB_READ_TOKEN", "").strip()
    if not (api_key or token):
        raise SystemExit("TMDB_API_KEY yoki TMDB_READ_TOKEN berilmagan (.env).")
    if api_key and not token and (len(api_key) > 40 or api_key.startswith("eyJ")):
        api_key, token = "", api_key        # v4 token TMDB_API_KEY ga yozilgan

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")
    print(f"Baza: host={host or '(unix socket)'} local={is_local}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}")
    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: DATABASE_URL localhost emas. "
                         "--i-know-this-is-prod ni ham qo'shing.")

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120, server_settings=settings)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                api = Tmdb(s, api_key=api_key, token=token)
                res = await backfill_languages(conn, api, apply=args.apply,
                                               concurrency=args.concurrency)
            print(f"Tilsiz TMDB filmlar: {res['todo']}; topildi: {res['found']}; "
                  f"TMDB javob bermadi: {res['missing']}")
            print(f"Eng ko'p tillar: {res['langs']}")
            print("Yozildi." if args.apply else "DRY-RUN: hech narsa yozilmadi. Yozish uchun --apply.")
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
