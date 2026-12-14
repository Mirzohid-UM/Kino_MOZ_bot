
# db/subscription_requests.py

import time

from db.core import get_pool


# Kutish muddatlari
NO_RESPONSE_BASE_WAIT = 10 * 60       # 10 daqiqa
MAX_RESPONSE_WAIT = 60 * 60           # 1 soat
REJECTION_COOLDOWN = 2 * 60 * 60      # 2 soat
REJECTION_RESET_PERIOD = 24 * 60 * 60 # 24 soat

ALLOWED_REQUEST_TYPES = {"new", "renewal"}


def _get_retry_wait(attempts: int) -> int:
    """Qayta urinishlar soniga qarab kutish muddatini hisoblaydi."""
    wait = NO_RESPONSE_BASE_WAIT * (2 ** max(0, attempts))
    return min(wait, MAX_RESPONSE_WAIT)

async def _ensure_limits(conn, user_id: int) -> None:
    await conn.execute(
        """
        INSERT INTO subscription_request_limits (user_id)
        VALUES ($1)
        ON CONFLICT (user_id) DO NOTHING
        """,
        int(user_id),
    )


async def _reset_old_rejections(conn, user_id: int, now: int) -> None:
    """Oxirgi rad javobidan 24 soat o'tgan bo'lsa hisoblagichni tozalaydi."""
    await conn.execute(
        """
        UPDATE subscription_request_limits
        SET reject_count = 0,
            last_rejected_at = NULL,
            updated_at = $2
        WHERE user_id = $1
          AND last_rejected_at IS NOT NULL
         AND last_rejected_at <= ($2::BIGINT - $3::BIGINT)
        """,
        int(user_id),
        now,
        REJECTION_RESET_PERIOD,
    )


async def get_pending_request(user_id: int) -> dict | None:
    """Foydalanuvchining pending so'rovini qaytaradi."""
    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, user_id, request_type, status, created_at
            FROM access_requests
            WHERE user_id = $1
              AND status = 'pending'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            int(user_id),
        )

    return dict(row) if row else None


async def get_request_info(request_id: int) -> dict | None:
    """So'rov va foydalanuvchi ma'lumotlarini qaytaradi."""
    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                ar.id,
                ar.user_id,
                ar.request_type,
                ar.status,
                ar.created_at,
                ar.decided_at,
                ar.decided_by,
                ar.granted_days,
                u.username,
                u.full_name
            FROM access_requests ar
            LEFT JOIN users u ON u.user_id = ar.user_id
            WHERE ar.id = $1
            """,
            int(request_id),
        )

    return dict(row) if row else None


async def get_user_request_status(user_id: int) -> dict:
    """Pending, kutish muddati va blok holatini tekshiradi."""
    pool = get_pool()
    now = int(time.time())
    user_id = int(user_id)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await _ensure_limits(conn, user_id)
            await _reset_old_rejections(conn, user_id, now)

            limits = await conn.fetchrow(
                """
                SELECT *
                FROM subscription_request_limits
                WHERE user_id = $1
                FOR UPDATE
                """,
                user_id,
            )

            pending = await conn.fetchrow(
                """
                SELECT id, request_type, created_at
                FROM access_requests
                WHERE user_id = $1
                  AND status = 'pending'
                LIMIT 1
                """,
                user_id,
            )

    cooldown_until = limits["cooldown_until"]
    no_response_until = limits["no_response_until"]

    cooldown_remaining = (
        max(0, cooldown_until - now) if cooldown_until else 0
    )
    wait_remaining = (
        max(0, no_response_until - now) if no_response_until else 0
    )

    return {
        "pending": dict(pending) if pending else None,
        "cooldown": cooldown_remaining > 0,
        "cooldown_remaining": cooldown_remaining,
        "waiting": wait_remaining > 0,
        "wait_remaining": wait_remaining,
        "no_response_attempts": limits["no_response_attempts"],
        "reject_count": limits["reject_count"],
    }


async def create_or_retry_request(
    user_id: int,
    request_type: str = "new",
) -> dict:
    """
    Yangi so'rov yaratadi yoki mavjud pending so'rovni
    belgilangan muddatdan keyin qayta yuborishga ruxsat beradi.

    Natijalar:
      created       - yangi so'rov yaratildi
      retry_pending - mavjud so'rovni qayta yuborish mumkin
      pending_wait  - kutish muddati tugamagan
      cooldown      - 2 soatlik blok faol
      error         - so'rov yaratilmadi
    """
    if request_type not in ALLOWED_REQUEST_TYPES:
        raise ValueError("Noto'g'ri request_type")

    pool = get_pool()
    now = int(time.time())
    user_id = int(user_id)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await _ensure_limits(conn, user_id)
            await _reset_old_rejections(conn, user_id, now)

            limits = await conn.fetchrow(
                """
                SELECT *
                FROM subscription_request_limits
                WHERE user_id = $1
                FOR UPDATE
                """,
                user_id,
            )

            cooldown_until = limits["cooldown_until"]

            if cooldown_until and cooldown_until > now:
                return {
                    "status": "cooldown",
                    "remaining": cooldown_until - now,
                }

            if cooldown_until and cooldown_until <= now:
                await conn.execute(
                    """
                    UPDATE subscription_request_limits
                    SET cooldown_until = NULL,
                        updated_at = $2
                    WHERE user_id = $1
                    """,
                    user_id,
                    now,
                )

            # So'rov turini tugmadan emas, haqiqiy obuna holatidan olamiz.
            # Aks holda obunasi tugagan foydalanuvchi "Obunani uzaytirish"
            # tugmasini bossa, so'rov umuman yaratilmay qoladi.
            access_row = await conn.fetchrow(
                """
                SELECT expires_at
                FROM user_access
                WHERE user_id = $1
                """,
                user_id,
            )

            has_active_access = bool(
                access_row
                and int(access_row["expires_at"]) > now
            )
            request_type = "renewal" if has_active_access else "new"

            pending = await conn.fetchrow(
                """
                SELECT id, request_type, created_at
                FROM access_requests
                WHERE user_id = $1
                  AND status = 'pending'
                LIMIT 1
                """,
                user_id,
            )

            if pending:
                # Ochiq so'rov turi qanday bo'lmasin, o'shani qayta eslatamiz.
                no_response_until = limits["no_response_until"]

                if no_response_until and no_response_until > now:
                    return {
                        "status": "pending_wait",
                        "request_id": pending["id"],
                        "remaining": no_response_until - now,
                    }

                attempts = limits["no_response_attempts"] + 1
                next_wait = _get_retry_wait(attempts)

                await conn.execute(
                    """
                    UPDATE subscription_request_limits
                    SET no_response_attempts = $2,
                        no_response_until = $3,
                        last_attempt_at = $4,
                        updated_at = $4
                    WHERE user_id = $1
                    """,
                    user_id,
                    attempts,
                    now + next_wait,
                    now,
                )

                return {
                    "status": "retry_pending",
                    "request_id": pending["id"],
                    "request_type": pending["request_type"],
                    "attempts": attempts,
                    "next_wait": next_wait,
                }
            request_id = await conn.fetchval(
                """
                INSERT INTO access_requests (
                    user_id,
                    request_type,
                    status,
                    created_at
                )
                VALUES ($1, $2, 'pending', $3)
                ON CONFLICT (user_id)
                WHERE status = 'pending'
                DO NOTHING
                RETURNING id
                """,
                user_id,
                request_type,
                now,
            )

            if request_id is None:
                return {"status": "error"}

            await conn.execute(
                """
                UPDATE subscription_request_limits
                SET no_response_attempts = 0,
                    no_response_until = $2,
                    last_attempt_at = $3,
                    updated_at = $3
                WHERE user_id = $1
                """,
                user_id,
                now + NO_RESPONSE_BASE_WAIT,
                now,
            )

            return {
                "status": "created",
                "request_id": request_id,
                "request_type": request_type,
                "next_wait": NO_RESPONSE_BASE_WAIT,
            }


async def _apply_rejection(conn, user_id: int, now: int) -> dict:
    """Rad hisoblagichi va 2 soatlik blokni berilgan tranzaksiya ichida yangilaydi."""
    await _ensure_limits(conn, user_id)
    await _reset_old_rejections(conn, user_id, now)

    limits = await conn.fetchrow(
        """
        SELECT reject_count
        FROM subscription_request_limits
        WHERE user_id = $1
        FOR UPDATE
        """,
        user_id,
    )

    reject_count = limits["reject_count"] + 1

    if reject_count >= 2:
        cooldown_until = now + REJECTION_COOLDOWN

        await conn.execute(
            """
            UPDATE subscription_request_limits
            SET reject_count = 2,
                cooldown_until = $2,
                no_response_until = NULL,
                no_response_attempts = 0,
                last_rejected_at = $3,
                updated_at = $3
            WHERE user_id = $1
            """,
            user_id,
            cooldown_until,
            now,
        )

        return {
            "blocked": True,
            "reject_count": 2,
            "cooldown_until": cooldown_until,
            "remaining": REJECTION_COOLDOWN,
        }

    await conn.execute(
        """
        UPDATE subscription_request_limits
        SET reject_count = $2,
            no_response_until = NULL,
            no_response_attempts = 0,
            last_rejected_at = $3,
            updated_at = $3
        WHERE user_id = $1
        """,
        user_id,
        reject_count,
        now,
    )

    return {"blocked": False, "reject_count": reject_count}


async def record_request_rejection(user_id: int) -> dict:
    """Eski chaqiruvlar uchun qoldirilgan (alohida tranzaksiya)."""
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            return await _apply_rejection(conn, int(user_id), now)


async def reject_request_atomic(request_id: int, admin_id: int) -> dict | None:
    """So'rovni rad etadi VA rad hisoblagichini BITTA tranzaksiyada yangilaydi.

    None -> so'rov allaqachon hal qilingan (boshqa admin bosgan).
    """
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            user_id = await conn.fetchval(
                """
                UPDATE access_requests
                SET status = 'rejected',
                    decided_at = $2,
                    decided_by = $3
                WHERE id = $1 AND status = 'pending'
                RETURNING user_id
                """,
                int(request_id),
                now,
                int(admin_id),
            )

            if user_id is None:
                return None

            result = await _apply_rejection(conn, int(user_id), now)
            result["user_id"] = int(user_id)
            return result


async def clear_request_wait(user_id: int) -> None:
    """Adminlarga xabar yetmagan bo'lsa, foydalanuvchini kutishga qo'ymaymiz."""
    pool = get_pool()
    now = int(time.time())

    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE subscription_request_limits
            SET no_response_until = NULL,
                no_response_attempts = GREATEST(no_response_attempts - 1, 0),
                updated_at = $2
            WHERE user_id = $1
            """,
            int(user_id),
            now,
        )


async def reset_request_limits(user_id: int) -> None:
    """Tasdiqlangan so'rovdan keyin barcha cheklovlarni tozalaydi."""
    pool = get_pool()
    now = int(time.time())
    user_id = int(user_id)

    async with pool.acquire() as conn:
        await _ensure_limits(conn, user_id)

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
            user_id,
            now,
        )
