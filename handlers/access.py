
# handlers/access.py

import logging
import time

from aiogram import Router, F, types, Bot
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import (
    create_access_request,
    save_access_request_message,
    get_access_request_messages,
    approve_access_request,
    reject_access_request,
)
from db.users import upsert_user, get_user_profile

from service.subscription_request_service import (
    after_request_approved,
    after_request_rejected,
)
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
    bot: Bot,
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


async def get_user_name(user_id: int) -> str:
    try:
        profile = await get_user_profile(user_id) or {}
        return profile.get("full_name") or "Noma'lum foydalanuvchi"
    except Exception:
        logger.exception("Failed to get user name: %s", user_id)
        return "Noma'lum foydalanuvchi"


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

    user_name = await get_user_name(user_id)

    try:
        await after_request_approved(user_id)
    except Exception:
        logger.exception(
            "Failed to reset request limits: user=%s",
            user_id,
        )

    await remove_request_buttons(call.bot, request_id)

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

    log_text = (
        "✅ RUXSAT BERILDI\n\n"
        f"👤 Foydalanuvchi: {user_name}\n"
        f"🆔 User ID: {user_id}\n"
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

    user_name = await get_user_name(user_id)

    try:
        reject_result = await after_request_rejected(user_id)
    except Exception:
        logger.exception(
            "Failed to update rejection limits: user=%s",
            user_id,
        )
        reject_result = {"blocked": False}

    await remove_request_buttons(call.bot, request_id)

    try:
        await call.bot.send_message(
            chat_id=user_id,
            text=(
                f"❌ Hurmatli {user_name}, "
                "so‘rovingiz rad etildi. Admin bilan bog‘lanishingiz mumkin."
            ),
        )
    except Exception:
        logger.exception(
            "Failed to notify rejected user %s",
            user_id,
        )

    log_text = (
        "❌ SO‘ROV RAD ETILDI\n\n"
        f"👤 Foydalanuvchi: {user_name}\n"
        f"🆔 User ID: {user_id}\n"
        f"👮 Admin: {admin_id}\n"
        f"🔢 Request ID: {request_id}\n"
        f"⛔ 2 soatlik blok: "
        f"{'Ha' if reject_result.get('blocked') else 'Yo‘q'}"
    )

    for aid in ADMIN_IDS:
        try:
            await call.bot.send_message(aid, log_text)
        except Exception:
            logger.exception(
                "Failed to send rejection log: admin=%s",
                aid,
            )

    await call.answer("✅ So‘rov rad etildi.", show_alert=True)