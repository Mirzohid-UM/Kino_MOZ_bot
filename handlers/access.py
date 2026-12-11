
# handlers/access.py

import logging
import time

from aiogram import Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import (
    create_access_request,
    save_access_request_message,
    get_access_request_messages,
    approve_access_request,
    reject_access_request,
)
from db.users import upsert_user

router = Router()
logger = logging.getLogger(__name__)

_REQ_COOLDOWN_SEC = 30
_LAST_REQ: dict[int, float] = {}

ALLOWED_DAYS = (1, 7, 10, 20, 30, 90)


def _can_request(user_id: int) -> bool:
    now = time.time()
    last = _LAST_REQ.get(user_id, 0.0)

    if now - last < _REQ_COOLDOWN_SEC:
        return False

    _LAST_REQ[user_id] = now
    return True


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


async def remove_request_buttons(
    bot: types.Bot,
    request_id: int,
) -> None:
    messages = await get_access_request_messages(request_id)

    for msg in messages:
        try:
            await bot.edit_message_reply_markup(
                chat_id=msg["chat_id"],
                message_id=msg["message_id"],
                reply_markup=None,
            )
        except Exception:
            logger.exception(
                "Failed to remove buttons: request=%s admin=%s message=%s",
                request_id,
                msg["chat_id"],
                msg["message_id"],
            )


@router.callback_query(F.data == "access:request")
async def access_request(call: types.CallbackQuery):
    user = call.from_user
    user_id = int(user.id)

    if not _can_request(user_id):
        await call.answer(
            "⏳ Biroz kuting, keyin qayta yuboring.",
            show_alert=True,
        )
        return

    try:
        await upsert_user(
            user_id,
            user.username or None,
            user.full_name or None,
        )

        request_id = await create_access_request(user_id)

        if request_id is None:
            await call.answer(
                "❌ So‘rov yaratilmadi. Qayta urinib ko‘ring.",
                show_alert=True,
            )
            return

    except Exception:
        logger.exception("Failed to create access request")
        await call.answer(
            "❌ So‘rov yuborishda xatolik.",
            show_alert=True,
        )
        return

    text = (
        "🔔 Yangi ruxsat so‘rovi\n\n"
        f"👤 Ism: {user.full_name}\n"
        + (f"🧾 Username: @{user.username}\n" if user.username else "")
        + f"🆔 User ID: {user_id}\n"
        f"🔢 Request ID: {request_id}"
    )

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
                "Failed to notify/save request message for admin %s",
                admin_id,
            )

    if sent_any:
        await call.answer(
            "✅ So‘rov yuborildi. Admin tasdiqlashini kuting.",
            show_alert=True,
        )
    else:
        await call.answer(
            "❌ Adminlarga yuborib bo‘lmadi.",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("access:approve:"))
async def access_approve(call: types.CallbackQuery):
    parts = (call.data or "").split(":")

    if len(parts) != 4:
        await call.answer("❌ Noto‘g‘ri callback.", show_alert=True)
        return

    _, _, request_id_s, days_s = parts

    admin_id = int(call.from_user.id)

    if admin_id not in ADMIN_IDS:
        await call.answer("⛔ Siz admin emassiz.", show_alert=True)
        return

    try:
        request_id = int(request_id_s)
        days = int(days_s)
    except (TypeError, ValueError):
        await call.answer("❌ Parametrlar noto‘g‘ri.", show_alert=True)
        return

    if request_id <= 0 or days not in ALLOWED_DAYS:
        await call.answer("❌ Noto‘g‘ri parametr.", show_alert=True)
        return

    try:
        user_id = await approve_access_request(
            request_id=request_id,
            days=days,
            admin_id=admin_id,
        )
    except Exception:
        logger.exception(
            "approve_access_request failed: request=%s",
            request_id,
        )
        await call.answer(
            "❌ Ruxsat berishda xatolik.",
            show_alert=True,
        )
        return

    if user_id is None:
        await remove_request_buttons(call.bot, request_id)
        await call.answer(
            "⚠️ Bu so‘rov bo‘yicha boshqa admin qaror qilgan.",
            show_alert=True,
        )
        return

    # Barcha admin xabarlaridan tugmalarni olib tashlash
    await remove_request_buttons(call.bot, request_id)

    # Userga xabar
    try:
        await call.bot.send_message(
            chat_id=user_id,
            text=f"✅ Sizga {days} kunlik obuna berildi 🎬",
        )
    except Exception:
        logger.exception(
            "Failed to notify user %s about access",
            user_id,
        )

    # Adminlarga log
    log_text = (
        "✅ RUXSAT BERILDI\n\n"
        f"👤 User: {user_id}\n"
        f"👮 Admin: {admin_id}\n"
        f"📅 Kun: {days}\n"
        f"🔢 Request ID: {request_id}"
    )

    for aid in ADMIN_IDS:
        try:
            await call.bot.send_message(aid, log_text)
        except Exception:
            logger.exception(
                "Failed to send access log to admin %s",
                aid,
            )

    await call.answer("✅ Tasdiqlandi.", show_alert=True)


@router.callback_query(F.data.startswith("access:reject:"))
async def access_reject(call: types.CallbackQuery):
    parts = (call.data or "").split(":")

    if len(parts) != 3:
        await call.answer("❌ Noto‘g‘ri callback.", show_alert=True)
        return

    try:
        request_id = int(parts[2])
    except (TypeError, ValueError):
        await call.answer("❌ Parametr xato.", show_alert=True)
        return

    admin_id = int(call.from_user.id)

    if admin_id not in ADMIN_IDS:
        await call.answer("⛔ Siz admin emassiz.", show_alert=True)
        return

    if request_id <= 0:
        await call.answer("❌ Request ID noto‘g‘ri.", show_alert=True)
        return

    try:
        user_id = await reject_access_request(
            request_id=request_id,
            admin_id=admin_id,
        )
    except Exception:
        logger.exception(
            "reject_access_request failed: request=%s",
            request_id,
        )
        await call.answer(
            "❌ So‘rovni rad etishda xatolik.",
            show_alert=True,
        )
        return

    if user_id is None:
        await remove_request_buttons(call.bot, request_id)
        await call.answer(
            "⚠️ Bu so‘rov bo‘yicha boshqa admin qaror qilgan.",
            show_alert=True,
        )
        return

    # Barcha admin xabarlaridan tugmalarni olib tashlash
    await remove_request_buttons(call.bot, request_id)

    try:
        await call.bot.send_message(
            chat_id=user_id,
            text="❌ So‘rovingiz rad etildi. Admin bilan bog‘laning.",
        )
    except Exception:
        logger.exception(
            "Failed to notify rejected user %s",
            user_id,
        )

    await call.answer("✅ So‘rov rad etildi.", show_alert=True)
