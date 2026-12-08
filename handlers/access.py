#
# handlers/access.py
import logging
import time

from aiogram import Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.core import get_pool
from db.access import grant_access
from db.users import upsert_user

router = Router()
logger = logging.getLogger(__name__)

# Spamdan saqlash
_REQ_COOLDOWN_SEC = 30
_LAST_REQ: dict[int, float] = {}

ALLOWED_DAYS = (1, 7, 10, 20, 30, 90)


async def is_user_active(user_id: int) -> bool:
    pool = get_pool()

    async with pool.acquire() as conn:
        expires_at = await conn.fetchval(
            "SELECT expires_at FROM user_access WHERE user_id=$1",
            user_id,
        )

    return bool(expires_at and int(expires_at) > int(time.time()))


def _can_request(user_id: int) -> bool:
    now = time.time()
    last = _LAST_REQ.get(user_id, 0.0)

    if now - last < _REQ_COOLDOWN_SEC:
        return False

    _LAST_REQ[user_id] = now
    return True


def make_admin_approve_kb(user_id: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()

    for days in ALLOWED_DAYS:
        kb.button(
            text=f"✅ Approve ({days} kun)",
            callback_data=f"access:approve:{user_id}:{days}",
        )

    kb.button(
        text="❌ Reject",
        callback_data=f"access:reject:{user_id}",
    )
    kb.adjust(1)

    return kb.as_markup()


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

    # User profilini DB ga yozish
    try:
        await upsert_user(
            user_id,
            user.username or None,
            user.full_name or None,
        )
    except Exception:
        logger.exception("upsert_user failed (non-fatal)")

    text = (
        "🔔 Yangi ruxsat so‘rovi\n\n"
        f"👤 Ism: {user.full_name}\n"
        + (f"🧾 Username: @{user.username}\n" if user.username else "")
        + f"🆔 User ID: {user_id}\n"
    )

    sent_any = False

    for admin_id in ADMIN_IDS:
        try:
            await call.bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=make_admin_approve_kb(user_id),
            )
            sent_any = True
        except Exception:
            logger.exception(
                "Failed to notify admin %s",
                admin_id,
            )

    if sent_any:
        await call.answer(
            "✅ So‘rov yuborildi. Admin tasdiqlashini kuting.",
            show_alert=True,
        )
    else:
        await call.answer(
            "❌ Adminlarga yuborib bo‘lmadi. Bot adminlarga yoza olmayapti.",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("access:approve:"))
async def access_approve(call: types.CallbackQuery):
    parts = (call.data or "").split(":")

    if len(parts) != 4:
        await call.answer("❌ Noto‘g‘ri callback.", show_alert=True)
        return

    _, _, user_id_s, days_s = parts

    admin_id = int(call.from_user.id)

    if admin_id not in ADMIN_IDS:
        await call.answer("⛔ Siz admin emassiz.", show_alert=True)
        return

    # Callback parametrlarini tekshirish
    try:
        user_id = int(user_id_s)
        days = int(days_s)
    except (TypeError, ValueError):
        await call.answer("❌ Parametrlar noto‘g‘ri.", show_alert=True)
        return

    if user_id <= 0 or days not in ALLOWED_DAYS:
        await call.answer("❌ Noto‘g‘ri user ID yoki muddat.", show_alert=True)
        return

    # Birinchi admin tasdiqlashi
    try:
        success = await grant_access(user_id, days, admin_id)
    except Exception:
        logger.exception("grant_access failed")
        await call.answer("❌ Ruxsat berishda xatolik.", show_alert=True)
        return

    if not success:
        await call.answer(
            "⚠️ Bu user allaqachon tasdiqlangan!",
            show_alert=True,
        )
        return

    # Userga xabar
    try:
        await call.bot.send_message(
            chat_id=user_id,
            text=f"✅ Sizga {days} kunlik obuna berildi 🎬",
        )
    except Exception:
        logger.exception("Failed to notify user %s about access", user_id)

    # Adminlarga log
    log_text = (
        "✅ RUXSAT BERILDI\n\n"
        f"👤 User: {user_id}\n"
        f"👮 Admin: {admin_id}\n"
        f"📅 Kun: {days}"
    )

    for aid in ADMIN_IDS:
        try:
            await call.bot.send_message(aid, log_text)
        except Exception:
            logger.exception("Failed to send access log to admin %s", aid)

    # Joriy admin xabaridagi tugmalarni olib tashlash
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        logger.exception("Failed to remove approval buttons")

    await call.answer("✅ Tasdiqlandi", show_alert=True)


@router.callback_query(F.data.startswith("access:reject:"))
async def access_reject(call: types.CallbackQuery):
    parts = (call.data or "").split(":")

    if len(parts) != 3:
        await call.answer("❌ Noto‘g‘ri callback.", show_alert=True)
        return

    _, action, user_id_s = parts

    if action != "reject":
        await call.answer()
        return

    admin_id = int(call.from_user.id)

    if admin_id not in ADMIN_IDS:
        await call.answer("⛔ Siz admin emassiz.", show_alert=True)
        return

    try:
        user_id = int(user_id_s)
    except (TypeError, ValueError):
        await call.answer("❌ Parametr xato.", show_alert=True)
        return

    if user_id <= 0:
        await call.answer("❌ User ID noto‘g‘ri.", show_alert=True)
        return

    # Userga xabar
    try:
        await call.bot.send_message(
            chat_id=user_id,
            text="❌ So‘rovingiz rad etildi. Admin bilan bog‘laning.",
        )
    except Exception:
        logger.exception("Failed to notify rejected user %s", user_id)

    # Joriy admin xabaridan tugmalarni olib tashlash
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        logger.exception("Failed to remove rejection buttons")

    await call.answer("✅ Rad etildi.", show_alert=True)
