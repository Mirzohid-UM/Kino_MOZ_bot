"""PostgreSQL: admin qarorlarini /kinds guruhlariga bir yo'la yozish.

scripts/kind_decisions.json da series_key bo'yicha qaror bor: film yoki
series. Skript bazadagi shubhali guruhlarni (R2-R4, db.kinds) topadi va
mos guruhlarga xuddi /kinds tugmasi kabi yozadi: kind_source='manual' va
audit_log'da 'set_kind'. Hech narsa o'chirilmaydi.

Qayta ishga tushirsa xavfsiz: manual qatorlar guruhlarga kirmaydi, shuning
uchun ikkinchi marta hech narsa o'zgarmaydi.

Standart rejim - dry-run: ulanish read-only, hech narsa yozilmaydi.

    python -m scripts.apply_kind_decisions                  # dry-run
    python -m scripts.apply_kind_decisions --apply          # faqat localhost
    python -m scripts.apply_kind_decisions --apply --i-know-this-is-prod

Oldin classify_kinds_pg ni ishlatish tavsiya etiladi (R1/R5).
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_FILE = Path(__file__).with_name("kind_decisions.json")


def load_decisions(path: Path) -> dict[tuple[int, str], str]:
    """(channel_id, series_key) -> kind."""
    from service.kinds import KIND_FILM, KIND_SERIES

    data = json.loads(path.read_text(encoding="utf-8"))
    channel = int(data["channel_id"])
    out: dict[tuple[int, str], str] = {}
    for kind in (KIND_FILM, KIND_SERIES):
        for key in data.get(kind, []):
            k = (channel, key)
            if k in out and out[k] != kind:
                raise ValueError(f"{key!r} ham film, ham series deb yozilgan")
            out[k] = kind
    return out


def match(groups, decisions):
    """Guruhlarni qarorlarga bog'laydi.

    Qaytaradi: [(group, kind)], topilmagan qarorlar, qarorsiz guruhlar.
    """
    found, undecided, seen = [], [], set()
    for g in groups:
        k = (int(g.channel_id), g.key)
        if k in decisions:
            found.append((g, decisions[k]))
            seen.add(k)
        else:
            undecided.append(g)
    missing = sorted(set(decisions) - seen)
    return found, missing, undecided


def main() -> None:
    import argparse
    import asyncio
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(
        description="kind_decisions.json dagi qarorlarni /kinds guruhlariga yozish"
    )
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--apply", action="store_true",
                        help="bazaga yozish (aks holda dry-run)")
    parser.add_argument("--i-know-this-is-prod", action="store_true",
                        help="localhost bo'lmagan bazaga --apply bilan yozishga ruxsat")
    parser.add_argument("--actor", type=int, default=0,
                        help="audit_log.actor_id (standart 0 = skript)")
    args = parser.parse_args()

    import asyncpg

    import db.core as core
    from db.core import _dsn
    from db.kinds import get_review_groups, set_group_kind

    decisions = load_decisions(args.file)

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")

    print(f"Baza: host={host or '(unix socket)'} local={is_local}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}")
    print(f"Qarorlar: {len(decisions)} ta ({args.file.name})")

    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit(
            "Rad etildi: DATABASE_URL localhost emas. Haqiqiy bazaga yozish "
            "uchun --i-know-this-is-prod ni ham qo'shing."
        )

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        core._pool = await asyncpg.create_pool(
            dsn=dsn, min_size=1, max_size=2, command_timeout=120,
            server_settings=settings,
        )
        try:
            async with core._pool.acquire() as conn:
                have = {
                    r["column_name"]
                    for r in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'movies'"
                    )
                }
            if not {"kind", "kind_source", "series_key"} <= have:
                raise SystemExit(
                    "Rad etildi: movies.kind ustunlari yo'q. Avval migratsiya "
                    "(bot yoki API deploy) kerak."
                )

            groups = await get_review_groups()
            found, missing, undecided = match(groups, decisions)

            print(f"\nShubhali guruhlar: {len(groups)} ta; qaror topildi: "
                  f"{len(found)}; qarorsiz: {len(undecided)}")
            for g, kind in found:
                print(f"  {kind:6} {len(g.rows):3} ta  {g.key!r}")
            for g in undecided:
                print(f"  ?      {len(g.rows):3} ta  {g.key!r} (qaror yo'q, tegilmaydi)")
            for ch, key in missing:
                print(f"  -- {key!r}: guruh topilmadi (hal qilingan yoki yo'q)")

            if not args.apply:
                print("\nDRY-RUN: hech narsa yozilmadi. Yozish uchun --apply.")
                return

            total = 0
            for g, kind in found:
                total += await set_group_kind(g, kind, args.actor)
            print(f"\nAPPLY: {len(found)} ta guruh, {total} ta qator yozildi.")
        finally:
            await core._pool.close()
            core._pool = None

    asyncio.run(run())


if __name__ == "__main__":
    main()
