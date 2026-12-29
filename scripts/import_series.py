"""Seriallarni Kino MOZ'ning Seriallar bo'limiga (series/seasons/episodes) ko'chirish.

Ikki manba (ikkalasi ham faqat o'qiladi):
  --from-kino    Kino MOZ'ning o'zidagi serial postlari (movies.kind = 'series')
  --from-serial  eski Serial MOZ bot bazasi (SERIAL_DATABASE_URL)

Maqsad - DATABASE_URL (Kino MOZ bazasi). Shu post (channel_id, message_id)
allaqachon bo'lsa, tegilmaydi. Standart rejim - dry-run: hech narsa yozilmaydi.

    python -m scripts.import_series --from-kino --from-serial            # dry-run
    python -m scripts.import_series --from-kino --from-serial --apply    # faqat localhost
    python -m scripts.import_series --from-kino --from-serial --apply --i-know-this-is-prod

Qismni yuborish uchun Kino MOZ boti qism turgan kanalda (seriallar kanali)
a'zo yoki admin bo'lishi kerak: copy_message o'sha kanaldan oladi.
"""

from __future__ import annotations

import collections

KINO_ROWS_SQL = """
SELECT id, channel_id, message_id, COALESCE(title_raw, title) AS title, season, episode,
       quality, file_size, file_unique_id
FROM movies
WHERE kind = 'series'
ORDER BY channel_id, message_id
"""

KINO_ALIASES_SQL = """
SELECT a.channel_id, a.message_id, a.alias_raw
FROM movie_aliases a
JOIN movies m ON m.channel_id = a.channel_id AND m.message_id = a.message_id
WHERE m.kind = 'series'
ORDER BY a.id
"""

SERIAL_ROWS_SQL = """
SELECT e.channel_id, e.message_id, e.episode, e.title_raw,
       se.number AS season, s.id AS series_id, s.name, s.name_norm
FROM episodes e
JOIN seasons se ON se.id = e.season_id
JOIN series s ON s.id = e.series_id
ORDER BY e.channel_id, e.message_id
"""

SERIAL_ALIASES_SQL = "SELECT series_id, alias FROM series_aliases ORDER BY id"


def episode_from_kino(row: dict, aliases: list[str]):
    """Kino MOZ qatoridan EpisodeInfo. Kino aniqlagan fasl/qism ustun turadi."""
    from dataclasses import replace

    from db.utils import normalize
    from service.episodes import DEFAULT_SEASON, parse_episode_post, series_name

    info = parse_episode_post(row["title"])
    if info is None:
        return None
    season = row["season"] if row["season"] is not None else info.season
    episode = row["episode"] if row["episode"] is not None else info.episode

    extra, seen = list(info.aliases), {info.name_norm, *map(normalize, info.aliases)}
    for a in aliases:
        name, _ = series_name(a)
        key = normalize(name)
        if key and key not in seen:
            seen.add(key)
            extra.append(name)
    return replace(info, season=season or DEFAULT_SEASON, episode=episode, aliases=extra)


def episode_from_serial(row: dict, aliases: list[str]):
    """Serial MOZ bazasidagi qism: nom, fasl va qism raqami o'zgarmasdan."""
    from service.episodes import EpisodeInfo

    if not (row["name"] and row["name_norm"]):
        return None
    return EpisodeInfo(
        name=row["name"],
        name_norm=row["name_norm"],
        season=int(row["season"]),
        episode=row["episode"],
        title_raw=row["title_raw"] or row["name"],
        aliases=list(aliases),
    )


async def read_kino(conn) -> list[tuple[dict, object]]:
    rows = [dict(r) for r in await conn.fetch(KINO_ROWS_SQL)]
    aliases = collections.defaultdict(list)
    for r in await conn.fetch(KINO_ALIASES_SQL):
        aliases[(r["channel_id"], r["message_id"])].append(r["alias_raw"])
    return [(r, episode_from_kino(r, aliases.get((r["channel_id"], r["message_id"]), [])))
            for r in rows]


async def read_serial(conn) -> list[tuple[dict, object]]:
    rows = [dict(r) for r in await conn.fetch(SERIAL_ROWS_SQL)]
    aliases = collections.defaultdict(list)
    for r in await conn.fetch(SERIAL_ALIASES_SQL):
        aliases[r["series_id"]].append(r["alias"])
    return [(r, episode_from_serial(r, aliases.get(r["series_id"], []))) for r in rows]


async def plan_import(dst_conn, sources: list[tuple[str, list]]) -> dict:
    """Qaysi qismlar yoziladi: allaqachon borlari va nomsizlari o'tkaziladi.

    sources: [(source_name, [(row, info|None), ...])]. Bir post ikki manbada
    bo'lsa, birinchi manba (ro'yxatdagi tartib) olinadi.
    """
    exists = {(r["channel_id"], r["message_id"]) for r in await dst_conn.fetch(
        "SELECT channel_id, message_id FROM episodes")}
    plan, skipped, already = [], [], 0
    for source, items in sources:
        for row, info in items:
            key = (row["channel_id"], row["message_id"])
            if key in exists:
                already += 1
                continue
            if info is None:
                skipped.append(row)
                continue
            exists.add(key)
            plan.append((source, row, info))
    return {"plan": plan, "skipped": skipped, "already": already}


async def apply_plan(conn, plan) -> int:
    from db.series import upsert_episode

    async with conn.transaction():
        for source, row, info in plan:
            await upsert_episode(info, channel_id=row["channel_id"],
                                 message_id=row["message_id"], source=source, conn=conn,
                                 quality=row.get("quality"), file_size=row.get("file_size"),
                                 file_unique_id=row.get("file_unique_id"))
    return len(plan)


def main() -> None:
    import argparse
    import asyncio
    import os
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(description="Seriallarni Kino MOZ Seriallar bo'limiga")
    parser.add_argument("--from-kino", action="store_true")
    parser.add_argument("--from-serial", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--i-know-this-is-prod", action="store_true")
    parser.add_argument("--examples", type=int, default=10)
    args = parser.parse_args()
    if not (args.from_kino or args.from_serial):
        raise SystemExit("Manba tanlang: --from-kino va/yoki --from-serial.")

    import asyncpg

    from db.core import _dsn

    dst = _dsn()
    serial = os.getenv("SERIAL_DATABASE_URL", "").strip()
    if args.from_serial and not serial:
        raise SystemExit("SERIAL_DATABASE_URL (eski Serial MOZ bazasi) berilmagan.")

    host = urlsplit(dst).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")
    print(f"Kino MOZ bazasi: host={host or '(unix socket)'} local={is_local}")
    if args.from_serial:
        print(f"Serial MOZ bazasi (read-only): host={urlsplit(serial).hostname}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}")
    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: DATABASE_URL localhost emas. "
                         "--i-know-this-is-prod ni ham qo'shing.")

    read_only = {"default_transaction_read_only": "on"}

    async def run():
        sources = []
        if args.from_serial:
            sconn = await asyncpg.connect(dsn=serial, command_timeout=120,
                                          server_settings=read_only)
            try:
                sources.append(("serial_import", await read_serial(sconn)))
            finally:
                await sconn.close()

        if args.apply:
            import db.core as core
            from db.migrations import init_db

            await core.init_pool(dsn=dst, min_size=1, max_size=2)
            try:
                await init_db()
                async with core.get_pool().acquire() as conn:
                    if args.from_kino:
                        sources.insert(0, ("kino_import", await read_kino(conn)))
                    res = await plan_import(conn, sources)
                    report(res)
                    n = await apply_plan(conn, res["plan"])
            finally:
                if core._pool is not None:
                    await core._pool.close()
                    core._pool = None
            print(f"\nAPPLY: {n} ta qism yozildi.")
            return

        conn = await asyncpg.connect(dsn=dst, command_timeout=120, server_settings=read_only)
        try:
            if args.from_kino:
                sources.insert(0, ("kino_import", await read_kino(conn)))
            if not await conn.fetchval("SELECT to_regclass('public.episodes') IS NOT NULL"):
                # Jadval hali yo'q (yangi kod deploy qilinmagan): hammasi yangi
                total = [(s, r, i) for s, items in sources for r, i in items if i]
                res = {"plan": total, "already": 0,
                       "skipped": [r for _, items in sources for r, i in items if not i]}
            else:
                res = await plan_import(conn, sources)
            report(res)
        finally:
            await conn.close()
        print("\nDRY-RUN: hech narsa yozilmadi. Yozish uchun --apply.")

    def report(res):
        plan = res["plan"]
        by_source = collections.Counter(s for s, _, _ in plan)
        by_series = {i.name_norm for _, _, i in plan}
        print(f"\nAllaqachon bor: {res['already']}")
        print(f"Nomi aniqlanmadi (o'tkaziladi): {len(res['skipped'])}")
        print(f"Ko'chiriladi: {len(plan)} ta qism, {len(by_series)} ta serial; "
              f"manbalar: {dict(by_source)}")
        for s, r, i in plan[: args.examples]:
            print(f"  [{s}] {r.get('title') or r.get('title_raw')!r} -> "
                  f"{i.name!r} {i.season}-fasl {i.episode}-qism")

    asyncio.run(run())


if __name__ == "__main__":
    main()
