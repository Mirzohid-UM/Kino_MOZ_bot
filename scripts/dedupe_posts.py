"""Takroriy kino postlarini tozalash: bo'sh va bir xil faylli nusxalar.

Bitta kino bazada bir necha marta uchraydi (qayta joylangan postlar). Ular:
  - kanalda o'chirilgan yoki ichida video/fayl yo'q ("bo'sh") -> bazadan o'chadi;
  - aynan bir xil fayl (Telegram file_unique_id bir xil) -> eng yangisi
    qoladi, qolganlari bazadan o'chadi;
  - har xil fayl (boshqa sifat yoki hajm) -> hammasi qoladi; hajmi, sifati
    yoziladi va bot "720p · 1.4 GB" kabi tanlash tugmalarini ko'rsatadi.

Kanaldagi postlarga TEGILMAYDI: faqat bot bazasidagi yozuvlar o'chadi.
Baho va fikrlar kino nomiga (film_key) bog'langan, ular saqlanadi.

Bot kanaldagi eski postni o'qiy olmaydi, shuning uchun --probe har bir
postni admin chatiga ovozsiz forward qiladi, faylini o'qiydi va forward
qilingan xabarni darhol o'chiradi. Natija --cache faylida saqlanadi;
to'xtab qolsa, qayta ishga tushirganda davom etadi.

    python -m scripts.dedupe_posts --probe                 # tekshirish (bazaga yozmaydi)
    python -m scripts.dedupe_posts                         # keshdan reja (dry-run)
    python -m scripts.dedupe_posts --apply --i-know-this-is-prod

DATABASE_URL va BOT_TOKEN .env dan. --chat berilmasa, birinchi admin.
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_CACHE = Path("dedupe_probe.json")

_MISSING = ("message to forward not found", "message_id_invalid",
            "message not found", "message to copy not found")


def _key(channel_id: int, message_id: int) -> str:
    return f"{int(channel_id)}:{int(message_id)}"


def media_info(msg) -> dict:
    """Forward qilingan xabardagi fayl: video, hujjat yoki animatsiya."""
    f = msg.video or msg.document or msg.animation
    if f is None:
        return {"status": "empty"}
    return {
        "status": "ok",
        "file_unique_id": f.file_unique_id,
        "file_size": getattr(f, "file_size", None),
        "width": getattr(f, "width", None),
        "height": getattr(f, "height", None),
        "duration": getattr(f, "duration", None),
    }


async def probe_post(bot, chat_id: int, channel_id: int, message_id: int) -> dict:
    """Bitta postni tekshiradi. RetryAfter chaqiruvchiga ko'tariladi."""
    from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

    try:
        fwd = await bot.forward_message(
            chat_id=chat_id, from_chat_id=channel_id, message_id=message_id,
            disable_notification=True,
        )
    except TelegramBadRequest as e:
        s = str(e).lower()
        if any(m in s for m in _MISSING):
            return {"status": "missing"}
        return {"status": "error", "error": str(e)[:200]}
    except TelegramForbiddenError as e:
        return {"status": "error", "error": str(e)[:200]}

    info = media_info(fwd)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=fwd.message_id)
    except Exception:
        info["undeleted"] = fwd.message_id
    return info


def plan(rows: list[dict], cache: dict) -> tuple[list[dict], list[dict], list[str]]:
    """O'chiriladigan va yangilanadigan qatorlar.

    rows: id, channel_id, message_id, variant_key, quality, title.
    Natija: (deletes, updates, unknown) - unknown: keshda yo'q yoki xato.
    """
    from service.quality import quality_from_size

    deletes, updates, unknown = [], [], []
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["variant_key"], []).append(r)

    for vkey, items in groups.items():
        alive = []
        for r in items:
            info = cache.get(_key(r["channel_id"], r["message_id"]))
            st = (info or {}).get("status")
            if st in ("missing", "empty"):
                deletes.append({**r, "reason": st})
            elif st == "ok":
                alive.append((r, info))
            else:
                unknown.append(_key(r["channel_id"], r["message_id"]))

        # Bir xil fayl: eng yangi post (katta message_id) qoladi.
        by_file: dict[str, list] = {}
        for r, info in alive:
            by_file.setdefault(info["file_unique_id"], []).append((r, info))
        for same in by_file.values():
            same.sort(key=lambda x: int(x[0]["message_id"]), reverse=True)
            keep, info = same[0]
            for r, _ in same[1:]:
                deletes.append({**r, "reason": "same_file", "kept": keep["id"]})
            updates.append({
                "id": keep["id"],
                "file_size": info.get("file_size"),
                "file_unique_id": info["file_unique_id"],
                "duration": info.get("duration"),
                "quality": keep.get("quality")
                or quality_from_size(info.get("width"), info.get("height")),
            })
    return deletes, updates, unknown


SPLIT_GAP_SEC = 600


def split_by_duration(rows: list[dict], cache: dict, deletes: list[dict]) -> list[dict]:
    """Nomi bir xil, lekin uzunligi 10+ daqiqa farq qiladigan videolar - boshqa kinolar.

    Har guruhda videolar uzunligi bo'yicha to'planadi; eng katta to'plam asl
    variant_key da qoladi, qolganlari "<key>#2", "<key>#3" oladi (alohida kino).
    """
    gone = {d["id"] for d in deletes}
    groups: dict[str, list] = {}
    for r in rows:
        if r["id"] in gone:
            continue
        info = cache.get(_key(r["channel_id"], r["message_id"])) or {}
        if info.get("status") == "ok" and info.get("duration"):
            groups.setdefault(r["variant_key"], []).append((int(info["duration"]), r))

    out = []
    for vkey, items in groups.items():
        items.sort(key=lambda x: x[0])
        clusters: list[list] = []
        for dur, r in items:
            if clusters and dur - clusters[-1][0][0] <= SPLIT_GAP_SEC:
                clusters[-1].append((dur, r))
            else:
                clusters.append([(dur, r)])
        if len(clusters) < 2:
            continue
        # Eng ko'p postli (teng bo'lsa eng yangi postli) to'plam asl kalitda qoladi.
        clusters.sort(key=lambda c: (len(c), max(int(r["message_id"]) for _, r in c)),
                      reverse=True)
        for n, cl in enumerate(clusters[1:], 2):
            for _, r in cl:
                out.append({"id": r["id"], "variant_key": f"{vkey}#{n}",
                            "title": r["title"], "message_id": r["message_id"]})
    return out


TARGETS_SQL = """
SELECT m.id, m.channel_id, m.message_id, m.variant_key, m.quality,
       COALESCE(m.title_raw, m.title) AS title
FROM movies m
WHERE m.kind = 'film'
  AND m.variant_key IN (
      SELECT variant_key FROM movies
      WHERE kind = 'film' AND variant_key IS NOT NULL
      GROUP BY variant_key HAVING COUNT(*) > 1
  )
ORDER BY m.variant_key, m.message_id
"""


async def apply_plan(conn, deletes: list[dict], updates: list[dict],
                     splits: list[dict] | None = None) -> None:
    import time

    async with conn.transaction():
        if deletes:
            pairs = ([int(d["channel_id"]) for d in deletes],
                     [int(d["message_id"]) for d in deletes])
            await conn.execute(
                """
                DELETE FROM movie_aliases a
                USING UNNEST($1::BIGINT[], $2::BIGINT[]) AS r(channel_id, message_id)
                WHERE a.channel_id = r.channel_id AND a.message_id = r.message_id
                """, *pairs)
            await conn.execute(
                "DELETE FROM movies WHERE id = ANY($1::BIGINT[])",
                [int(d["id"]) for d in deletes])
        if updates:
            await conn.executemany(
                """
                UPDATE movies
                SET file_size = COALESCE($2, file_size),
                    file_unique_id = $3,
                    duration = COALESCE($4, duration),
                    quality = COALESCE(quality, $5)
                WHERE id = $1
                """,
                [(u["id"], u["file_size"], u["file_unique_id"], u["duration"],
                  u["quality"]) for u in updates],
            )
        if splits:
            await conn.executemany(
                "UPDATE movies SET variant_key = $2 WHERE id = $1",
                [(x["id"], x["variant_key"]) for x in splits],
            )
        await conn.execute(
            """
            INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
            VALUES (0, 'dedupe_posts', 0, $1::jsonb, $2)
            """,
            json.dumps({
                "deleted": [[d["channel_id"], d["message_id"], d["reason"]] for d in deletes],
                "updated": len(updates),
                "split": [[x["id"], x["variant_key"]] for x in splits or []],
            }),
            int(time.time()),
        )


def main() -> None:
    import argparse
    import asyncio
    import collections
    from urllib.parse import urlsplit

    parser = argparse.ArgumentParser(description="Takroriy kino postlarini tozalash")
    parser.add_argument("--probe", action="store_true",
                        help="postlarni Telegram orqali tekshirish (admin chatiga forward)")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--i-know-this-is-prod", action="store_true")
    parser.add_argument("--chat", type=int, default=0, help="forward qilinadigan chat")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--delay", type=float, default=1.1)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    import asyncpg

    from db.core import _dsn

    dsn = _dsn()
    host = urlsplit(dsn).hostname or ""
    is_local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")
    print(f"Baza: host={host or '(unix socket)'} local={is_local}")
    print(f"Rejim: {'APPLY' if args.apply else 'DRY-RUN'}{' + PROBE' if args.probe else ''}")
    if args.apply and not is_local and not args.i_know_this_is_prod:
        raise SystemExit("Rad etildi: DATABASE_URL localhost emas. "
                         "--i-know-this-is-prod ni ham qo'shing.")

    cache = json.loads(args.cache.read_text()) if args.cache.exists() else {}

    async def run():
        settings = {} if args.apply else {"default_transaction_read_only": "on"}
        conn = await asyncpg.connect(dsn=dsn, command_timeout=120, server_settings=settings)
        try:
            rows = [dict(r) for r in await conn.fetch(TARGETS_SQL)]
            print(f"Takroriy guruhlardagi postlar: {len(rows)} ta "
                  f"({len({r['variant_key'] for r in rows})} ta kino)")

            if args.probe:
                await probe_all(rows)

            deletes, updates, unknown = plan(rows, cache)
            why = collections.Counter(d["reason"] for d in deletes)
            print(f"\nO'chiriladi (faqat bazadan): {len(deletes)} ta {dict(why)}")
            for d in deletes[:15]:
                print(f"  {d['reason']:9} msg={d['message_id']}  {d['title'][:50]!r}")
            splits = split_by_duration(rows, cache, deletes)
            print(f"Alohida kino qilib ajratiladi: {len(splits)} ta post "
                  f"({len({x['variant_key'].split('#')[0] for x in splits})} ta nomda)")
            for x in splits[:15]:
                print(f"  {x['variant_key']:30} msg={x['message_id']}  {x['title'][:40]!r}")
            split_ids = {x["id"]: x["variant_key"] for x in splits}
            groups_left = collections.Counter(
                split_ids.get(r["id"], r["variant_key"])
                for r in rows if r["id"] not in {d["id"] for d in deletes})
            multi = sum(1 for n in groups_left.values() if n > 1)
            print(f"Fayl ma'lumoti yoziladi: {len(updates)} ta post; "
                  f"variant tanlash chiqadigan kinolar: {multi}")
            if unknown:
                print(f"Tekshirilmagan / xato: {len(unknown)} ta (o'zgarmaydi)")

            if not args.apply:
                print("\nDRY-RUN: bazaga hech narsa yozilmadi.")
                return
            await apply_plan(conn, deletes, updates, splits)
            print(f"\nAPPLY: {len(deletes)} ta o'chirildi, {len(updates)} ta yangilandi.")
        finally:
            await conn.close()

    async def probe_all(rows):
        from aiogram import Bot
        from aiogram.exceptions import TelegramRetryAfter

        from config import ADMIN_IDS, TOKEN

        chat = args.chat or min(ADMIN_IDS)
        todo = [r for r in rows if _key(r["channel_id"], r["message_id"]) not in cache]
        if args.limit:
            todo = todo[: args.limit]
        print(f"Tekshiriladi: {len(todo)} ta post (chat {chat}), "
              f"taxminan {int(len(todo) * args.delay / 60) + 1} daqiqa")
        bot = Bot(token=TOKEN)
        errors = 0
        try:
            for i, r in enumerate(todo, 1):
                while True:
                    try:
                        info = await probe_post(bot, chat, r["channel_id"], r["message_id"])
                        break
                    except TelegramRetryAfter as e:
                        await asyncio.sleep(e.retry_after + 1)
                cache[_key(r["channel_id"], r["message_id"])] = info
                if info["status"] == "error":
                    errors += 1
                    print(f"  xato msg={r['message_id']}: {info['error']}")
                    if errors >= 5 and errors == i:
                        raise SystemExit("Birinchi postlarning hammasi xato: to'xtatildi "
                                         "(bot kanalda admin emasmi yoki forward taqiqlanganmi?).")
                if i % 25 == 0 or i == len(todo):
                    args.cache.write_text(json.dumps(cache))
                    print(f"  {i}/{len(todo)}", flush=True)
                await asyncio.sleep(args.delay)
        finally:
            args.cache.write_text(json.dumps(cache))
            await bot.session.close()
        st = collections.Counter(v["status"] for v in cache.values())
        print(f"Tekshiruv natijasi: {dict(st)}")

    asyncio.run(run())


if __name__ == "__main__":
    main()
