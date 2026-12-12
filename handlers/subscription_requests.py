
# handlers/subscription_requests.py

import logging

from aiogram import Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import save_access_request_message
from db.users import upsert_user
from service.subscription_request_service import (
    submit_request,
    format_duration,
)

router = Router()
logger = logging.getLogger(__name__)

ALLOWED_DAYS = (1, 7, 10, 20, 30, 90)


def make_admin_approve_kb(
    request_id: int,
) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()

    for days in ALLOWED_DAYS:
        kb.button(
            text=f"✅ Approve ({days} kun)",
            callback_data=f"access:approve:{request_id}:{days}",
        )

    kb.button(
        text="❌ Reject",
        callback_data=f"access:reject:{request_id}",
    )
    kb.adjust(1)

    return kb.as_markup()


async def _handle_request(
    call: types.CallbackQuery,
    request_type: str,
) -> None:
    user = call.from_user
    user_id = int(user.id)

    try:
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

    first_name = user.first_name or "Obunachi"

    if request_type == "renewal":
        request_title = "🔁 OBUNANI UZAYTIRISH SO‘ROVI"
    else:
        request_title = "🔔 YANGI OBUNA SO‘ROVI"

    text = (
        f"{request_title}\n\n"
        f"👤 Ism: {user.full_name or first_name}\n"
        + (f"🧾 Username: @{user.username}\n" if user.username else "")
        + f"🆔 User ID: {user_id}\n"
        f"🔢 Request ID: {request_id}\n"
    )

    if is_retry:
        text += "\n⏰ Foydalanuvchi so‘rovini qayta eslatmoqda."

    sent_any = False

    for admin_id in ADMIN_IDS:
        try:
            msg = await call.bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=make_admin_approve_kb(request_id),
            )

            await save_access_request_message(
                request_id=request_id,
                admin_id=admin_id,
                chat_id=msg.chat.id,
                message_id=msg.message_id,
            )

            sent_any = True

        except Exception:
            logger.exception(
                "Failed to notify admin: admin=%s request=%s",
                admin_id,
                request_id,
            )

    if not sent_any:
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
