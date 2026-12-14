import time
import asyncpg
from .core import get_pool
from .users import ensure_user_exists


async def _close_pending_requests(
    conn,
    user_id: int,
    days: int,
    admin_id: int,
    now: int,
) -> None:
    """
    Admin /grant yoki /extend bilan obuna bersa, foydalanuvchining ochiq
    so'rovini ham yopamiz. Aks holda so'rov "pending" qolib ketadi va
    keyin Approve bosilsa, kunlar ikki marta qo'shiladi.
    """
    await conn.execute(
        """
        UPDATE access_requests
        SET status = 'approved',
            decided_at = $2,
            decided_by = $3,
            granted_days = $4
        WHERE user_id = $1
          AND status = 'pending'
        """,
        int(user_id),
        now,
        int(admin_id),
        int(days),
    )

    await conn.execute(
        """
        UPDATE subscription_request_limits
        SET no_response_attempts = 0,
            reject_count = 0,
            no_response_until = NULL,
            cooldown_until = NULL,
            last_attempt_at = NULL,
            last_rejected_at = NULL,
            updated_at = $2
        WHERE user_id = $1
        """,
        int(user_id),
        now,
    )


# Eslatma oynalari (utils/sub_notifier.py bilan bir xil).
_REMINDER_WINDOWS = (("d1", 1 * 86400), ("d3", 3 * 86400))
_REMINDER_SLACK = 1800


async def _skip_immediate_reminders(
    conn,
    user_id: int,
    expires_at: int,
    now: int,
) -> None:
    """
    Masalan 1 kunlik obuna berilganda muddat darhol "1 kun qoldi"
    oynasiga tushadi va foydalanuvchi obuna olgan zahoti
    "uzaytirasizmi?" xabarini olardi. Shunday eslatmalarni
    yuborilgan deb belgilab qo'yamiz.
    """
    for kind, seconds in _REMINDER_WINDOWS:
        if int(expires_at) - now <= seconds + _REMINDER_SLACK:
            await conn.execute(
                """
                INSERT INTO access_notifs
                    (user_id, kind, expires_at, sent_at, status)
                VALUES ($1, $2, $3, $4, 'sent')
                ON CONFLICT (user_id, kind, expires_at) DO NOTHING
                """,
                int(user_id),
                kind,
                int(expires_at),
                now,
            )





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
                RETURNING expires_at
                """,
                user_id,
                now,
                days,
                admin_id
            )

            if granted is None:
                return False

            await _close_pending_requests(conn, user_id, days, admin_id, now)
            await _skip_immediate_reminders(conn, user_id, granted, now)

            await conn.execute(
                """
                INSERT INTO audit_log
                    (actor_id, action, target_id, meta, created_at)
                VALUES
                    ($1, 'grant_access', $2,
                     jsonb_build_object('days', $3::INTEGER), $4)
                """,
                admin_id,
                user_id,
                days,
                now
            )

            return True

# =========================
# ACCESS REQUESTS
# =========================

async def create_access_request(
    user_id: int,
    request_type: str = "new",
) -> int | None:
    if request_type not in ("new", "renewal"):
        raise ValueError("Invalid access request type")

    now = int(time.time())
    pool = get_pool()

    async with pool.acquire() as conn:
        request_id = await conn.fetchval(
            """
            INSERT INTO access_requests (
                user_id,
                created_at,
                request_type
            )
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) WHERE status = 'pending'
            DO NOTHING
            RETURNING id
            """,
            user_id,
            now,
            request_type,
        )

        if request_id is not None:
            return request_id

        return await conn.fetchval(
            """
            SELECT id
            FROM access_requests
            WHERE user_id = $1 AND status = 'pending'
            """,
            user_id,
        )


async def save_access_request_message(
    request_id: int,
    admin_id: int,
    chat_id: int,
    message_id: int
) -> None:
    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO access_request_messages
                (request_id, admin_id, chat_id, message_id)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT DO NOTHING
            """,
            request_id,
            admin_id,
            chat_id,
            message_id
        )


async def get_access_request_messages(request_id: int) -> list[asyncpg.Record]:
    pool = get_pool()

    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT chat_id, message_id
            FROM access_request_messages
            WHERE request_id = $1
            """,
            request_id
        )

async def get_access_request_info(
    request_id: int,
) -> dict | None:
    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                ar.id AS request_id,
                ar.user_id,
                ar.request_type,
                ar.created_at,
                u.username,
                u.full_name,
                ua.expires_at,
                ua.granted_by AS last_admin_id,
                admin.full_name AS last_admin_name,
                (
                    SELECT COUNT(*)
                    FROM access_requests history
                    WHERE history.user_id = ar.user_id
                      AND history.status = 'approved'
                      AND history.request_type = 'renewal'
                ) AS renewal_count
            FROM access_requests ar
            LEFT JOIN users u
                ON u.user_id = ar.user_id
            LEFT JOIN user_access ua
                ON ua.user_id = ar.user_id
            LEFT JOIN users admin
                ON admin.user_id = ua.granted_by
            WHERE ar.id = $1
            """,
            request_id,
        )

    return dict(row) if row else None

async def approve_access_request(
    request_id: int,
    days: int,
    admin_id: int
) -> int | None:
    if days not in (1, 7, 10, 20, 30, 90):
        return None

    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            request = await conn.fetchrow(
                """
                UPDATE access_requests
                SET status = 'approved',
                    decided_at = $2,
                    decided_by = $3,
                    granted_days = $4
                WHERE id = $1 AND status = 'pending'
                RETURNING user_id
                """,
                request_id,
                now,
                admin_id,
                days
            )

            if request is None:
                return None

            user_id = request["user_id"]


            await conn.execute(
                """
                INSERT INTO user_access (user_id, expires_at, granted_by)
                VALUES ($1, $2 + $3::BIGINT * 86400, $4)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    expires_at = GREATEST(user_access.expires_at, $2)
                        + $3::BIGINT * 86400,
                    granted_by = EXCLUDED.granted_by
                """,
                user_id,
                now,
                days,
                admin_id
            )

            new_expires = await conn.fetchval(
                "SELECT expires_at FROM user_access WHERE user_id = $1",
                user_id,
            )
            await _skip_immediate_reminders(conn, user_id, new_expires, now)

            await conn.execute(
                """
                INSERT INTO audit_log
                    (actor_id, action, target_id, meta, created_at)
                VALUES
                    ($1, 'grant_access', $2,
                    jsonb_build_object(
                         'days', $3::INTEGER,
                         'request_id', $4::BIGINT
                     ), $5)
                """,
                admin_id,
                user_id,
                days,
                request_id,
                now
            )

            return user_id


async def reject_access_request(
    request_id: int,
    admin_id: int
) -> int | None:
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            UPDATE access_requests
            SET status = 'rejected',
                decided_at = $2,
                decided_by = $3
            WHERE id = $1 AND status = 'pending'
            RETURNING user_id
            """,
            request_id,
            now,
            admin_id
        )

# =========================
# EXTEND ACCESS
# =========================
async def extend_access(
    user_id: int,
    days: int,
    admin_id: int
) -> int | None:
    if days not in (1, 7, 10, 20, 30, 90):
        raise ValueError("Invalid subscription duration")

    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            new_expires = await conn.fetchval(
                """
                UPDATE user_access
                SET
                    expires_at = GREATEST(expires_at, $2)
                        + $3::BIGINT * 86400,
                    granted_by = $4
                WHERE user_id = $1
                RETURNING expires_at
                """,
                user_id,
                now,
                days,
                admin_id
            )

            if new_expires is None:
                return None

            await _close_pending_requests(conn, user_id, days, admin_id, now)
            await _skip_immediate_reminders(conn, user_id, new_expires, now)

            await conn.execute(
                """
                INSERT INTO audit_log
                    (actor_id, action, target_id, meta, created_at)
                VALUES
                    ($1, 'grant_access', $2,
                     jsonb_build_object(
                         'days', $3::INTEGER,
                         'method', 'extend'
                     ), $4)
                """,
                admin_id,
                user_id,
                days,
                now
            )

            return int(new_expires)



# =========================
# CHECK ACCESS
# =========================
async def has_access(user_id: int) -> bool:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        # Ban qilingan foydalanuvchida obuna bo'lsa ham ruxsat yo'q.
        row = await conn.fetchrow(
            """
            SELECT ua.expires_at, COALESCE(u.is_banned, 0) AS is_banned
            FROM user_access AS ua
            LEFT JOIN users AS u ON u.user_id = ua.user_id
            WHERE ua.user_id = $1
            """,
            user_id
        )
        return bool(
            row
            and not row["is_banned"]
            and int(row["expires_at"]) > now
        )


# =========================
# COUNT
# =========================
async def count_active_subs() -> int:
    pool =  get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        # Ban qilinganlar faol obunachi hisoblanmaydi (has_access bilan bir xil).
        val = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM user_access AS ua
            LEFT JOIN users AS u ON u.user_id = ua.user_id
            WHERE ua.expires_at > $1
              AND COALESCE(u.is_banned, 0) = 0
            """,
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
              -- Ban qilinganlarga "uzaytirasizmi?" eslatmasi yuborilmaydi.
              AND COALESCE(u.is_banned, 0) = 0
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
            """
            SELECT ua.expires_at, COALESCE(u.is_banned, 0) AS is_banned
            FROM user_access AS ua
            LEFT JOIN users AS u ON u.user_id = ua.user_id
            WHERE ua.user_id = $1
            """,
            user_id
        )

        if not row:
            return None

        exp = int(row["expires_at"])
        banned = bool(row["is_banned"])

        return {
            "expires_at": exp,
            # Ban qilingan bo'lsa obuna faol hisoblanmaydi (bot va Mini App).
            "is_active": exp > now and not banned,
            "remaining": max(0, exp - now),
            "banned": banned,
        }