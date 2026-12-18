"""Seriallarga TMDB'dan poster, tavsif, yil va janr qo'shish.

Faqat ishonchli moslik yoziladi (nom yoki muqobil nom TMDB nomiga deyarli aynan
mos). Topilmaganlarni admin qo'lda bog'lashi mumkin: --set "Nomi=TMDB_ID".

    python -m scripts.fetch_series_posters                      # dry-run
    python -m scripts.fetch_series_posters --apply --i-know-this-is-prod
    python -m scripts.fetch_series_posters --set "Tungi bo'rilar=12345" --apply --i-know-this-is-prod
    python -m scripts.fetch_series_posters --all ...            # avval tekshirilganlarni ham

TMDB kaliti: TMDB_API_KEY (v3) yoki TMDB_READ_TOKEN (v4). Admin tanlagani
(meta_status = 'manual') hech qachon avtomatik qayta yozilmaydi.
"""

from __future__ import annotations

TODO_SQL = """
SELECT s.id, s.name FROM series s
WHERE EXISTS (SELECT 1 FROM episodes e WHERE e.series_id = s.id)
  AND COALESCE(s.meta_status, '') <> 'manual'
  AND ($1 OR s.meta_checked_at IS NULL)
ORDER BY s.name
"""


async def run_auto(conn, api, *, apply: bool, everything: bool) -> list[tuple]:
    from service.series_meta import match_series, our_seasons, save_meta, tv_details

    out = []
    for r in await conn.fetch(TODO_SQL, everything):
        aliases = [a["alias"] for a in await conn.fetch(
            "SELECT alias FROM series_aliases WHERE series_id = $1 ORDER BY id", r["id"])]
        found = await match_series(api, r["name"], aliases, await our_seasons(conn, r["id"]))
        meta = await tv_details(api, found["tmdb_id"]) if found else None
        out.append((r["name"], found, meta))
        if apply:
            await save_meta(conn, r["id"], meta, "auto")
    return out


async def run_manual(conn, api, name: str, tmdb_id: int, *, apply: bool):
    from db.utils import normalize
    from service.series_meta import save_meta, tv_details

    sid = await conn.fetchval("SELECT id FROM series WHERE name_norm = $1", normalize(name))
    if sid is None:
        raise SystemExit(f"Serial topilmadi: {name!r}")
    meta = await tv_details(api, tmdb_id)
    if apply:
        await save_meta(conn, sid, meta, "manual")
    return meta


def main() -> None:
    import argparse
    import asyncio
    import os
    from urllib.parse import urlsplit

    import aiohttp
    import asyncpg

    from db.core import _dsn
    from scripts.fetch_tmdb_posters import Tmdb
    from service.series_meta import _api_keys

    ap = argparse.ArgumentParser(description="Seriallarga TMDB posterlari")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-know-this-is-prod", action="store_true")
    ap.add_argument("--all", action="store_true", help="avval tekshirilganlarni ham")
    ap.add_argument("--set", metavar="NOMI=TMDB_ID", help="serialni qo'lda bog'lash")
    args = ap.parse_args()

    key, token = _api_keys()
    if not (key or token):
        raise SystemExit("TMDB_API_KEY yoki TMDB_READ_TOKEN berilmagan.")
    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    local = host in ("", "localhost", "127.0.0.1", "::1")
    print(f"Baza: host={host} local={local}; rejim: {'APPLY' if args.apply else 'DRY-RUN'}")
    if args.apply and not local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: --i-know-this-is-prod ni ham qo'shing.")

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        conn = await asyncpg.connect(dsn, server_settings=settings)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                api = Tmdb(s, api_key=key, token=token)
                if args.set:
                    name, _, tid = args.set.rpartition("=")
                    meta = await run_manual(conn, api, name.strip(), int(tid), apply=args.apply)
                    print(f"{name.strip()!r} -> TMDB {tid}: yil={meta['first_year']} "
                          f"poster={'bor' if meta['poster_url'] else 'yo`q'}")
                else:
                    res = await run_auto(conn, api, apply=args.apply, everything=args.all)
                    ok = [r for r in res if r[1]]
                    print(f"Seriallar: {len(res)}; topildi: {len(ok)}; topilmadi: {len(res) - len(ok)}")
                    for name, found, meta in res:
                        if found:
                            print(f"  + {name!r} -> {found['title']!r} ({meta['first_year']}), "
                                  f"TMDB {found['tmdb_id']}, {found['via']} {found['score']}%, "
                                  f"poster: {'bor' if meta['poster_url'] else 'yo`q'}")
                    for name, found, _ in res:
                        if not found:
                            print(f"  - {name!r}: topilmadi")
            print("Yozildi." if args.apply else "DRY-RUN: hech narsa yozilmadi.")
        finally:
            await conn.close()

    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    asyncio.run(run())


if __name__ == "__main__":
    main()
