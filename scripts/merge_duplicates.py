"""Nomlarni tozalash va bitta filmning takror kartochkalarini birlashtirish.

1. Nomdagi shovqin ("🎬 Nomi: Morbius", "LOGAN (O'zbek tilida)") tozalanadi;
   eski nom alias bo'lib qoladi, qidiruvda topilaveradi.
2. Bitta filmning har xil nomdagi postlari (bir xil TMDB id yoki nom + yil)
   bitta filmga birlashadi; postlar o'chmaydi, sifat tanlash tugmasiga tushadi.
3. Shubhali juftliklar faqat ro'yxatda ko'rsatiladi. Tekshirib, rozi bo'lsangiz:
   --include tmdb:100402

    python -m scripts.merge_duplicates                      # dry-run
    python -m scripts.merge_duplicates --apply --i-know-this-is-prod

Dry-run ulanishi read-only. Kanaldagi postlarga tegilmaydi.
"""

from __future__ import annotations

import json
import time

from db.film_groups import GROUP_ROWS_SQL, apply_merges, merge_keys, rename_post
from service.film_merge import clean_title, plan_merges
from service.quality import variant_key


def plan_titles(rows: list[dict]) -> list[dict]:
    """Tozalanadigan nomlar: {row, title}."""
    out = []
    for r in rows:
        t = clean_title(r["title"])
        if t and t != r["title"] and variant_key(t):
            out.append({"row": r, "title": t})
    return out


def plan_rekeys(rows: list[dict], merges: list[dict]) -> list[dict]:
    """Shovqinli kalit toza kalitga o'tadi, agar u band bo'lmasa."""
    taken = {r["variant_key"] for r in rows}
    gone = {m["from_key"] for m in merges}
    out = []
    by_key: dict[str, set] = {}
    for r in rows:
        # Nomdan olinmagan kalit (oldin birlashgan, "N qism") o'zgarmaydi.
        own = variant_key(r["title"]) == r["variant_key"]
        by_key.setdefault(r["variant_key"], set()).add(
            variant_key(clean_title(r["title"])) if own else r["variant_key"])
    for key, cleans in by_key.items():
        if key in gone or "#" in key or len(cleans) != 1:
            continue
        new = cleans.pop()
        if new and new != key and new not in taken:
            taken.add(new)
            out.append({"from_key": key, "to_key": new})
    return out


async def apply_all(conn, rows, titles, merges, rekeys) -> None:
    async with conn.transaction():
        for t in titles:
            await rename_post(conn, t["row"], t["title"])
            t["row"]["title"] = t["title"]
        await apply_merges(conn, rows, merges)
        for k in rekeys:
            await merge_keys(conn, k["from_key"], k["to_key"], "nom tozalandi")
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)"
            " VALUES (0, 'merge_duplicates', 0, $1::jsonb, $2)",
            json.dumps({"renamed": len(titles), "rekeyed": rekeys,
                        "merged": [{**m, "ids": [r["id"] for r in rows
                                                 if r["variant_key"] == m["from_key"]]}
                                   for m in merges]}, ensure_ascii=False),
            int(time.time()))


def main() -> None:
    import argparse
    import asyncio
    from urllib.parse import urlsplit

    import asyncpg

    from db.core import _dsn

    p = argparse.ArgumentParser(description="Takror filmlarni birlashtirish")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--i-know-this-is-prod", action="store_true")
    p.add_argument("--include", action="append", default=[], metavar="tmdb:ID",
                   help="shubhali guruhni ham birlashtirish")
    args = p.parse_args()

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1")
    print(f"Baza: local={is_local}; rejim: {'APPLY' if args.apply else 'DRY-RUN'}")
    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: DATABASE_URL localhost emas. "
                         "--i-know-this-is-prod ni ham qo'shing.")

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120, server_settings=settings)
        try:
            sql = GROUP_ROWS_SQL + " ORDER BY m.message_id"
            migrated = await conn.fetchval("SELECT to_regclass('film_key_aliases') IS NOT NULL")
            if not migrated:
                if args.apply:
                    raise SystemExit("Avval bot yangi versiyasi ishga tushsin (migratsiya).")
                sql = sql.replace("md.caption_year", "NULL::smallint")   # faqat ko'rish
            rows = [dict(r) for r in await conn.fetch(sql)]
            titles = plan_titles(rows)
            merges, review = plan_merges(rows, set(args.include))
            rekeys = plan_rekeys(rows, merges)
            print(f"\nFilm postlari: {len(rows)}\n\nNomi tozalanadi: {len(titles)} ta")
            for t in titles:
                print(f"  {t['row']['title']!r} -> {t['title']!r}")
            print(f"\nBirlashadi: {len(merges)} ta")
            for m in merges:
                print(f"  {m['from_key']!r} -> {m['to_key']!r}  ({m['reason']})")
            print(f"\nKo'rib chiqish kerak (o'zgarmaydi): {len(review)} ta")
            for x in review:
                print(f"  {x['a']!r} / {x['b']!r}: {x['why']} {x['tmdb'] or ''}")
            if not args.apply:
                print("\nDRY-RUN: bazaga hech narsa yozilmadi.")
                return
            await apply_all(conn, rows, titles, merges, rekeys)
            print("\nAPPLY: bajarildi.")
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
