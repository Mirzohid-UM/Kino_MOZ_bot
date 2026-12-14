
# db/stats.py
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from db.core import get_pool


TZ = ZoneInfo("Asia/Tashkent")


async def get_today_stats():
    pool = get_pool()

    now = datetime.now(TZ)

    today_start = int(
        datetime.combine(
            now.date(), time.min, tzinfo=TZ
        ).timestamp()
    )

    tomorrow_start = int(
        (
            datetime.combine(
                now.date(), time.min, tzinfo=TZ
            ) + timedelta(days=1)
        ).timestamp()
    )

    async with pool.acquire() as conn:
        new_users = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM users
            WHERE joined_at >= $1 AND joined_at < $2
            """,
            today_start, tomorrow_start
        )

        bot_blocked = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM users
            WHERE is_bot_blocked = 1
            """
        )

        banned = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM users
            WHERE is_banned = 1
            """
        )

        # Faqat bugun ALLAQACHON tugaganlar: kun oxirigacha tugaydiganlar
        # "tugagan" deb sanalmaydi (yuqori chegara - hozirgi vaqt).
        expired = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM user_access
            WHERE expires_at >= $1 AND expires_at <= $2
            """,
            today_start, int(now.timestamp())
        )

        grants = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM audit_log
            WHERE action = 'grant_access'
              AND created_at >= $1 AND created_at < $2
            """,
            today_start, tomorrow_start
        )

        total_days = await conn.fetchval(
            """
            SELECT COALESCE(
                SUM(
                    CASE
                        WHEN meta->>'days' ~ '^[0-9]+$'
                        THEN (meta->>'days')::int
                        ELSE 0
                    END
                ),
                0
            )
            FROM audit_log
            WHERE action = 'grant_access'
              AND created_at >= $1 AND created_at < $2
            """,
            today_start, tomorrow_start
        )

        # Kinolar soni: junk (reklama, bo'sh nom) hisobga olinmaydi.
        kinds = {
            r["kind"]: int(r["n"])
            for r in await conn.fetch(
                """
                SELECT kind, COUNT(*) AS n
                FROM movies
                WHERE kind <> 'junk'
                GROUP BY kind
                """
            )
        }
        new_movies = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM movies
            WHERE kind <> 'junk'
              AND created_at >= $1 AND created_at < $2
            """,
            today_start, tomorrow_start
        )

    return {
        "films": kinds.get("film", 0),
        "series": kinds.get("series", 0),
        "new_movies": int(new_movies or 0),
        "new_users": int(new_users or 0),
        "bot_blocked": int(bot_blocked or 0),
        "banned": int(banned or 0),
        "expired": int(expired or 0),
        "grants": int(grants or 0),
        "total_days": int(total_days or 0),
    }
