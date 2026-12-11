import time
import asyncpg
from .core import get_pool
from .users import ensure_user_exists





async def grant_access(user_id: int, days: int, admin_id: int) -> bool:
    if days not in (1, 7, 10, 20, 30, 90):
        return False

    await ensure_user_exists(user_id)

    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            granted = await conn.fetchval(
                """
                INSERT INTO user_access (user_id, expires_at, granted_by)
                VALUES ($1, $2 + $3::BIGINT * 86400, $4)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    expires_at = GREATEST(user_access.expires_at, $2)
                        + $3::BIGINT * 86400,
                    granted_by = EXCLUDED.granted_by
                RETURNING user_id
                """,
                user_id,
                now,
                days,
                admin_id
            )

            if granted is None:
                return False

            await conn.execute(
                """
                INSERT INTO audit_log
                    (actor_id, action, target_id, meta, created_at)
                VALUES
                    ($1, 'grant_access', $2,
                     jsonb_build_object('days', $3), $4)
                """,
                admin_id,
                user_id,
                days,
                now
            )

            return True



# =========================
# EXTEND ACCESS
# =========================

async def extend_access(user_id: int, days: int = 30) -> int:
    if days <= 0:
        raise ValueError("days must be greater than zero")

    await ensure_user_exists(user_id)

    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        new_expires = await conn.fetchval(
            """
            INSERT INTO user_access (user_id, expires_at)
            VALUES ($1, $2 + $3::BIGINT * 86400)
            ON CONFLICT (user_id)
            DO UPDATE SET expires_at =
                GREATEST(user_access.expires_at, $2)
                + $3::BIGINT * 86400
            RETURNING expires_at
            """,
            user_id,
            now,
            days
        )

    return int(new_expires)



# =========================
# CHECK ACCESS
# =========================
async def has_access(user_id: int) -> bool:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT expires_at FROM user_access WHERE user_id=$1",
            user_id
        )
        return bool(row and int(row["expires_at"]) > now)


# =========================
# COUNT
# =========================
async def count_active_subs() -> int:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        val = await conn.fetchval(
            "SELECT COUNT(*) FROM user_access WHERE expires_at > $1",
            now
        )
        return int(val or 0)


# =========================
# LIST USERS
# =========================
async def list_active_users(limit: int = 50) -> list[asyncpg.Record]:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT user_id, expires_at
            FROM user_access
            WHERE expires_at > $1
            ORDER BY expires_at ASC
            LIMIT $2
            """,
            now,
            limit
        )


async def list_active_user_ids() -> list[int]:
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT ua.user_id
            FROM user_access AS ua
            INNER JOIN users AS u
                ON u.user_id = ua.user_id
            WHERE ua.expires_at > $1
              AND u.is_banned = 0
              AND u.is_bot_blocked = 0
            """,
            now,
        )

    return [int(row["user_id"]) for row in rows]



async def list_active_users_with_profiles(limit: int = 200) -> list[asyncpg.Record]:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT ua.user_id, ua.expires_at, u.username, u.full_name
            FROM user_access ua
            LEFT JOIN users u ON u.user_id = ua.user_id
            WHERE ua.expires_at > $1
            ORDER BY ua.expires_at ASC
            LIMIT $2
            """,
            now,
            limit
        )


# =========================
# EXPIRING USERS
# =========================
async def get_expiring_between(start_ts: int, end_ts: int, limit: int = 500):
    pool =  get_pool()

    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT ua.user_id, ua.expires_at, u.username, u.full_name
            FROM user_access ua
            LEFT JOIN users u ON u.user_id = ua.user_id
            WHERE ua.expires_at >= $1 AND ua.expires_at < $2
            ORDER BY ua.expires_at ASC
            LIMIT $3
            """,
            start_ts,
            end_ts,
            limit
        )


# =========================
# NOTIFICATIONS
# =========================


async def was_notified(user_id: int, kind: str, expires_at: int) -> bool:
    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT 1
            FROM access_notifs
            WHERE user_id = $1
              AND kind = $2
              AND expires_at = $3
            """,
            user_id,
            kind,
            expires_at
        )
        return bool(row)


async def mark_notified(
    user_id: int,
    kind: str,
    expires_at: int,
    status: str = "sent"
) -> None:
    if status not in ("sent", "blocked"):
        raise ValueError("Invalid notification status")

    pool = get_pool()
    sent_at = int(time.time())

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO access_notifs
                (user_id, kind, expires_at, sent_at, status)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id, kind, expires_at)
            DO UPDATE SET
                sent_at = EXCLUDED.sent_at,
                status = EXCLUDED.status
            """,
            user_id,
            kind,
            expires_at,
            sent_at,
            status
        )


async def clear_blocked_notifications(user_id: int) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            DELETE FROM access_notifs
            WHERE user_id = $1
              AND status = 'blocked'
            """,
            user_id
        )

# =========================
# ACCESS INFO
# =========================
async def get_access_info(user_id: int) -> dict | None:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT expires_at FROM user_access WHERE user_id=$1",
            user_id
        )

        if not row:
            return None

        exp = int(row["expires_at"])

        return {
            "expires_at": exp,
            "is_active": exp > now,
            "remaining": max(0, exp - now)
        }