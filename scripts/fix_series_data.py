"""Seriallar bo'limini tozalash (bir martalik):

1) Noto'g'ri muqobil nomlar o'chiriladi ("Final", "Nomi: ...", serial nomining bir qismi).
2) Nomi boshqa serialning muqobil nomi bo'lgan serial o'sha serialga qo'shiladi
   ("Wednesday" -> "Venzday | Wednesday").

    python -m scripts.fix_series_data                              # dry-run
    python -m scripts.fix_series_data --apply --i-know-this-is-prod
"""

from __future__ import annotations


async def plan_fixes(conn) -> dict:
    from service.episodes import clean_alias

    bad_aliases = []
    for r in await conn.fetch(
            """SELECT a.id, a.alias, s.name, s.name_norm FROM series_aliases a
               JOIN series s ON s.id = a.series_id
               WHERE NOT a.hidden ORDER BY a.id"""):
        if clean_alias(r["alias"], r["name_norm"]) is None:
            bad_aliases.append(dict(r))
    merges = [dict(r) for r in await conn.fetch(
        """
        SELECT DISTINCT ON (src.id) src.id AS src_id, src.name AS src_name,
               dst.id AS dst_id, dst.name AS dst_name
        FROM series src
        JOIN series_aliases a ON a.alias_norm = src.name_norm AND a.series_id <> src.id
        JOIN series dst ON dst.id = a.series_id
        ORDER BY src.id, dst.id
        """)]
    return {"bad_aliases": bad_aliases, "merges": merges}


async def apply_fixes(conn, plan: dict) -> None:
    from db.series import merge_series

    async with conn.transaction():
        if plan["bad_aliases"]:
            await conn.execute("DELETE FROM series_aliases WHERE id = ANY($1::bigint[])",
                               [a["id"] for a in plan["bad_aliases"]])
        for m in plan["merges"]:
            await merge_series(conn, m["src_id"], m["dst_id"])


def main() -> None:
    import argparse
    import asyncio
    from urllib.parse import urlsplit

    import asyncpg

    from db.core import _dsn

    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-know-this-is-prod", action="store_true")
    args = ap.parse_args()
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
            plan = await plan_fixes(conn)
            print(f"O'chiriladigan muqobil nomlar: {len(plan['bad_aliases'])}")
            for a in plan["bad_aliases"]:
                print(f"  {a['name']!r}: {a['alias']!r}")
            print(f"Birlashtiriladigan seriallar: {len(plan['merges'])}")
            for m in plan["merges"]:
                print(f"  {m['src_name']!r} -> {m['dst_name']!r}")
            if args.apply:
                await apply_fixes(conn, plan)
                print("Bajarildi.")
            else:
                print("DRY-RUN: hech narsa o'zgarmadi.")
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
