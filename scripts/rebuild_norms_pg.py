"""PostgreSQL: movies.title_norm va movie_aliases.alias_norm ni qayta hisoblash.

Barcha qatorlar uchun loyihadagi joriy normalize() bilan yangi qiymat
hisoblanadi va faqat farq qiladigan qatorlar yangilanadi.

Standart rejim - dry-run: hech narsa yozilmaydi, faqat nechta qator
o'zgarishi va bir nechta misol chiqariladi.

    python -m scripts.rebuild_norms_pg                 # dry-run
    python -m scripts.rebuild_norms_pg --apply         # faqat localhost
    python -m scripts.rebuild_norms_pg --apply --i-know-this-is-prod

DATABASE_URL muhitdan (yoki .env dan) olinadi.
"""


def main() -> None:
    import argparse
    import asyncio
    import os
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(
        description="title_norm / alias_norm ni normalize() bilan qayta hisoblash"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="o'zgarishlarni bazaga yozish (aks holda dry-run)",
    )
    parser.add_argument(
        "--i-know-this-is-prod",
        action="store_true",
        help="localhost bo'lmagan bazaga --apply bilan yozishga ruxsat",
    )
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument("--examples", type=int, default=10)
    args = parser.parse_args()

    # db paketi .env ni yuklaydi (override=False), shuning uchun import
    # qilingandan keyin DATABASE_URL ni o'qiymiz.
    import asyncpg

    from db.core import _dsn
    from db.utils import normalize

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

    def chunks(items):
        for i in range(0, len(items), batch):
            yield items[i:i + batch]

    def show_examples(label, changes):
        print(f"\n{label}: {len(changes)} ta qator o'zgaradi")
        for c in changes[: args.examples]:
            print(f"  id={c['id']}: {c['old']!r} -> {c['new']!r}   ({c['src']!r})")

    async def plan_titles(conn):
        rows = await conn.fetch(
            """
            SELECT id, COALESCE(title_raw, title) AS src, title_norm
            FROM movies
            ORDER BY id
            """
        )
        changes, skipped_empty = [], 0
        for r in rows:
            new = normalize(r["src"])
            if not new:
                skipped_empty += 1
                continue
            if new != r["title_norm"]:
                changes.append(
                    {"id": r["id"], "src": r["src"], "old": r["title_norm"], "new": new}
                )
        return len(rows), changes, skipped_empty

    async def plan_aliases(conn):
        rows = await conn.fetch(
            """
            SELECT id, channel_id, message_id, alias_raw, alias_norm
            FROM movie_aliases
            ORDER BY channel_id, message_id, id
            """
        )
        # (channel_id, message_id, alias_norm) noyob, shuning uchun har bir
        # kino bo'yicha yakuniy qiymatlar to'qnashmasligini tekshiramiz.
        final = {}
        groups = {}
        skipped_empty = 0
        for r in rows:
            new = normalize(r["alias_raw"])
            if not new:
                skipped_empty += 1
                new = r["alias_norm"]
            final[r["id"]] = new
            groups.setdefault((r["channel_id"], r["message_id"]), []).append(r)

        collisions = []
        for members in groups.values():
            while True:
                seen = {}
                clash = None
                for r in members:
                    v = final[r["id"]]
                    if v in seen:
                        clash = (seen[v], r)
                        break
                    seen[v] = r
                if clash is None:
                    break
                # O'zgarayotgan qatorni eski qiymatida qoldiramiz.
                a, b = clash
                victim = b if final[b["id"]] != b["alias_norm"] else a
                if final[victim["id"]] == victim["alias_norm"]:
                    # Ikkalasi ham o'zgarmaydi - bazada bo'lishi mumkin emas.
                    break
                collisions.append(
                    {
                        "id": victim["id"],
                        "src": victim["alias_raw"],
                        "old": victim["alias_norm"],
                        "new": final[victim["id"]],
                    }
                )
                final[victim["id"]] = victim["alias_norm"]

        changes = [
            {"id": r["id"], "src": r["alias_raw"], "old": r["alias_norm"], "new": final[r["id"]]}
            for r in rows
            if final[r["id"]] != r["alias_norm"]
        ]
        return len(rows), changes, skipped_empty, collisions

    async def run():
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120)
        try:
            async with conn.transaction():
                m_total, m_changes, m_empty = await plan_titles(conn)
                a_total, a_changes, a_empty, a_coll = await plan_aliases(conn)

                print(f"\nmovies: jami {m_total}, bo'sh normalize natijasi (o'tkazildi): {m_empty}")
                show_examples("movies.title_norm", m_changes)
                print(f"\nmovie_aliases: jami {a_total}, bo'sh natija (o'tkazildi): {a_empty}")
                show_examples("movie_aliases.alias_norm", a_changes)
                if a_coll:
                    print(
                        f"\nDiqqat: {len(a_coll)} ta alias o'zgartirilmaydi, chunki o'sha "
                        "kinoning boshqa aliasi bilan bir xil bo'lib qoladi:"
                    )
                    for c in a_coll[: args.examples]:
                        print(f"  id={c['id']}: {c['old']!r} (-> {c['new']!r} bo'lardi)")

                if not args.apply:
                    print("\nDRY-RUN: hech narsa yozilmadi. Yozish uchun --apply.")
                    return

                for part in chunks(m_changes):
                    await conn.executemany(
                        "UPDATE movies SET title_norm = $2 WHERE id = $1",
                        [(c["id"], c["new"]) for c in part],
                    )

                # Noyob indeks qator-baqator tekshiriladi: avval vaqtinchalik
                # noyob qiymat, keyin yakuniy qiymat.
                for part in chunks(a_changes):
                    await conn.executemany(
                        "UPDATE movie_aliases SET alias_norm = $2 WHERE id = $1",
                        [(c["id"], f"\x01tmp:{c['id']}") for c in part],
                    )
                for part in chunks(a_changes):
                    await conn.executemany(
                        "UPDATE movie_aliases SET alias_norm = $2 WHERE id = $1",
                        [(c["id"], c["new"]) for c in part],
                    )

                print(
                    f"\nAPPLY: movies {len(m_changes)} ta, "
                    f"movie_aliases {len(a_changes)} ta qator yangilandi."
                )
        finally:
            await conn.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
