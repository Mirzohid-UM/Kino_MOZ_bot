
# handlers/subscription_requests.py

import logging

from aiogram import Router, F, types
from service.subscription_request_notifications import notify_request_admins
from db.users import upsert_user, is_user_banned
from service.subscription_request_service import (
    submit_request,
    format_duration,
    after_admin_notify_failed,
)

router = Router()
logger = logging.getLogger(__name__)





async def _handle_request(
    call: types.CallbackQuery,
    request_type: str,
) -> None:
    user = call.from_user
    user_id = int(user.id)

    try:
        if await is_user_banned(user_id):
            await call.answer(
                "⛔ Siz admin tomonidan bloklangansiz.",
                show_alert=True,
            )
            return

        await upsert_user(
            user_id,
            user.username or None,
            user.full_name or None,
        )

        result = await submit_request(
            user_id=user_id,
            request_type=request_type,
        )

    except Exception:
        logger.exception(
            "Subscription request failed: user=%s type=%s",
            user_id,
            request_type,
        )
        await call.answer(
            "❌ So‘rovni qayta ishlashda xatolik.",
            show_alert=True,
        )
        return

    status = result["status"]

    if status == "cooldown":
        await call.answer(
            "⛔ So‘rov yuborish vaqtincha cheklangan.\n"
            f"Qayta urinishingizga {format_duration(result['remaining'])} qoldi.",
            show_alert=True,
        )
        return

    if status == "pending_wait":
        await call.answer(
            "⏳ So‘rovingiz adminlar ko‘rib chiqishida.\n"
            f"Qayta eslatish uchun {format_duration(result['remaining'])} kuting.",
            show_alert=True,
        )
        return

    if status == "pending_other_type":
        await call.answer(
            "⏳ Sizda boshqa turdagi ochiq so‘rov mavjud.\n"
            "Avval adminlar qarorini kuting.",
            show_alert=True,
        )
        return

    if status not in ("created", "retry_pending"):
        await call.answer(
            "❌ So‘rov yaratilmadi. Keyinroq urinib ko‘ring.",
            show_alert=True,
        )
        return

    request_id = int(result["request_id"])
    is_retry = status == "retry_pending"

    try:
        sent_count = await notify_request_admins(
            call.bot,
            request_id=request_id,
            user_id=user_id,
            full_name=user.full_name or "Obunachi",
            username=user.username or None,
            # Haqiqiy tur DB'dan keladi (tugmadagi tur emas).
            request_type=result.get("request_type", request_type),
            is_retry=is_retry,
        )
    except Exception:
        logger.exception(
            "Failed to notify admins: request=%s",
            request_id,
        )
        sent_count = 0

    if sent_count == 0:
        try:
            await after_admin_notify_failed(user_id)
        except Exception:
            logger.exception("clear_request_wait failed: user=%s", user_id)
        await call.answer(
            "❌ Adminlarga xabar yuborilmadi. "
            "Keyinroq qayta urinib ko‘ring.",
            show_alert=True,
        )
        return

    if is_retry:
        await call.answer(
            "🔔 So‘rovingiz adminlarga qayta eslatildi.",
            show_alert=True,
        )
    else:
        await call.answer(
            "✅ So‘rovingiz adminlarga yuborildi. "
            "Javobni kuting.",
            show_alert=True,
        )


@router.callback_query(F.data == "access:request")
async def legacy_access_request(call: types.CallbackQuery):
    await _handle_request(call, "new")

@router.callback_query(F.data == "subscription:request:new")
async def new_subscription_request(call: types.CallbackQuery):
    await _handle_request(call, "new")


@router.callback_query(F.data == "subscription:request:renewal")
async def renewal_subscription_request(call: types.CallbackQuery):
    await _handle_request(call, "renewal")
