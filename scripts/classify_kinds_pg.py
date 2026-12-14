"""PostgreSQL: mavjud kinolarni film / series / junk ga ajratish.

Qoidalar service/kinds.py da:
    R1 aniq serial (S01E03, "1-fasl", "5-seriya", "serial") -> series (auto)
    R5 chiqindi (bo'sh nom, "random", "premyera", reklama)   -> junk   (auto)
    R2-R4 shubhali guruhlar -> faqat ro'yxat, hech narsa o'zgarmaydi;
          admin ularni botda /kinds buyrug'i bilan hal qiladi.

Admin qo'lda belgilagan (kind_source='manual') qatorlarga tegilmaydi.
Avtomatik qoida turini faqat "ko'taradi": parser caption'dan serial deb
aniqlagan qator nomida belgi bo'lmasa ham film'ga qaytarilmaydi.
series_key bo'sh qatorlarga guruhlash kaliti yoziladi.

Standart rejim - dry-run: hech narsa yozilmaydi (ulanish read-only).

    python -m scripts.classify_kinds_pg                 # dry-run
    python -m scripts.classify_kinds_pg --apply         # faqat localhost
    python -m scripts.classify_kinds_pg --apply --i-know-this-is-prod

DATABASE_URL muhitdan (yoki .env dan) olinadi. Migratsiya (bot ishga
tushganda init_db) bajarilmagan bazada faqat dry-run ishlaydi.
"""

KIND_COLUMNS = ("kind", "kind_source", "season", "episode", "series_key")


def plan(rows):
    """Qatorlar bo'yicha o'zgarishlar va ko'rib chiqish guruhlari.

    rows: id, channel_id, message_id, title_raw, title_norm, kind,
    kind_source, season, episode, series_key bo'lgan dict'lar.
    """
    from service.kinds import (
        SOURCE_MANUAL, auto_decision, review_groups, series_key_for,
    )

    changes = []        # turini o'zgartiradigan qatorlar
    key_fills = []      # faqat series_key yoziladigan qatorlar
    for r in rows:
        key = r["series_key"] or series_key_for(r["title_raw"]) or None
        change = None
        # Qoida faqat R1/R5 da qaror beradi; qolganlarida joriy tur qoladi
        # (parser caption'dan aniqlagan serial film'ga qaytarilmaydi).
        d = auto_decision(r["title_raw"]) if r["kind_source"] != SOURCE_MANUAL else None
        if d is not None:
            season = d.season if d.season is not None else r["season"]
            episode = d.episode if d.episode is not None else r["episode"]
            if (d.kind, season, episode) != (r["kind"], r["season"], r["episode"]):
                change = {
                    "id": r["id"], "title": r["title_raw"], "rule": d.rule,
                    "old": r["kind"], "new": d.kind,
                    "season": season, "episode": episode, "series_key": key,
                }
        if change is not None:
            changes.append(change)
        elif key and key != r["series_key"]:
            key_fills.append({"id": r["id"], "series_key": key})

    groups = review_groups(rows)
    return changes, key_fills, groups


def main() -> None:
    import argparse
    import asyncio
    import collections
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(
        description="Kinolarni film / series / junk ga ajratish (R1, R5) va "
                    "shubhali guruhlar ro'yxati (R2-R4)"
    )
    parser.add_argument("--apply", action="store_true",
                        help="o'zgarishlarni bazaga yozish (aks holda dry-run)")
    parser.add_argument("--i-know-this-is-prod", action="store_true",
                        help="localhost bo'lmagan bazaga --apply bilan yozishga ruxsat")
    parser.add_argument("--examples", type=int, default=12)
    parser.add_argument("--groups", type=int, default=40,
                        help="nechta ko'rib chiqish guruhini chiqarish")
    parser.add_argument("--batch", type=int, default=500)
    args = parser.parse_args()

    # db paketi .env ni yuklaydi (override=False)
    import asyncpg

    from db.core import _dsn

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")

    print(f"Baza: host={host or '(unix socket)'} local={is_local}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}")

    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit(
            "Rad etildi: DATABASE_URL localhost emas. Haqiqiy bazaga yozish "
            "uchun --i-know-this-is-prod ni ham qo'shing."
        )

    batch = max(1, args.batch)

    async def run():
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120)
        try:
            if not args.apply:
                await conn.execute(
                    "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"
                )

            have = {
                r["column_name"]
                for r in await conn.fetch(
                    """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'movies'
                    """
                )
            }
            migrated = all(c in have for c in KIND_COLUMNS)
            if not migrated:
                print("Diqqat: movies.kind ustunlari hali yo'q (migratsiya "
                      "bajarilmagan). Hamma qator film/auto deb hisoblanadi.")
                if args.apply:
                    raise SystemExit(
                        "Rad etildi: avval migratsiya kerak (bot init_db)."
                    )

            cols = (
                "kind, kind_source, season, episode, series_key"
                if migrated else
                "'film' AS kind, 'auto' AS kind_source, NULL::int AS season, "
                "NULL::int AS episode, NULL::text AS series_key"
            )
            rows = [
                dict(r) for r in await conn.fetch(
                    f"""
                    SELECT id, channel_id, message_id,
                           COALESCE(title_raw, title) AS title_raw,
                           title_norm, {cols}
                    FROM movies
                    ORDER BY id
                    """
                )
            ]

            changes, key_fills, groups = plan(rows)

            by_kind = collections.Counter(r["kind"] for r in rows)
            print(f"\nmovies: jami {len(rows)}; hozir: {dict(by_kind)}; "
                  f"manual: {sum(r['kind_source'] == 'manual' for r in rows)}")

            by_rule = collections.Counter(c["rule"] for c in changes)
            print(f"\nAvtomatik o'zgarish: {len(changes)} ta qator {dict(by_rule)}")
            for rule in sorted(by_rule):
                items = [c for c in changes if c["rule"] == rule]
                print(f"\n  {rule}: {len(items)} ta")
                for c in items[: args.examples]:
                    se = ""
                    if c["season"] is not None or c["episode"] is not None:
                        se = f"  s={c['season']} e={c['episode']}"
                    print(f"    id={c['id']}: {c['old']} -> {c['new']}{se}  {c['title']!r}")

            print(f"\nseries_key yoziladi: {len(key_fills)} ta qator")

            g_rows = sum(len(g.rows) for g in groups)
            by_reason = collections.Counter(x for g in groups for x in g.reasons)
            print(f"\nKo'rib chiqish (R2-R4, o'zgarmaydi): {len(groups)} ta guruh, "
                  f"{g_rows} ta qator; sabablar: {dict(by_reason)}")
            for g in groups[: args.groups]:
                nums = [r["message_id"] for r in g.rows]
                sample = [r["title_raw"] for r in g.rows[:3]]
                print(f"  [{','.join(g.reasons)}] {len(g.rows):3} ta  {g.key!r}  "
                      f"ch={g.channel_id} msg {min(nums)}..{max(nums)}  {sample}")
            if len(groups) > args.groups:
                print(f"  ... yana {len(groups) - args.groups} ta guruh")

            if not args.apply:
                print("\nDRY-RUN: hech narsa yozilmadi. Yozish uchun --apply.")
                return

            async with conn.transaction():
                for i in range(0, len(changes), batch):
                    part = changes[i:i + batch]
                    await conn.executemany(
                        """
                        UPDATE movies
                        SET kind = $2, season = $3, episode = $4,
                            series_key = COALESCE(series_key, $5)
                        WHERE id = $1 AND kind_source = 'auto'
                        """,
                        [(c["id"], c["new"], c["season"], c["episode"],
                          c["series_key"]) for c in part],
                    )
                for i in range(0, len(key_fills), batch):
                    part = key_fills[i:i + batch]
                    await conn.executemany(
                        "UPDATE movies SET series_key = $2 "
                        "WHERE id = $1 AND series_key IS NULL",
                        [(k["id"], k["series_key"]) for k in part],
                    )

            print(f"\nAPPLY: {len(changes)} ta qator turi, "
                  f"{len(key_fills)} ta series_key yozildi.")
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
