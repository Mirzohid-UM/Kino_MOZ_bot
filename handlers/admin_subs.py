# handlers/admin_subs.py
from __future__ import annotations
from html import escape
import time
import logging
from datetime import datetime
from aiogram.utils.keyboard import InlineKeyboardBuilder
from zoneinfo import ZoneInfo
from typing import Any, Dict, List
from aiogram import Bot, Router, F, types
from aiogram.filters import Command
from config import ADMIN_IDS
from db.users import get_user_profile, is_user_banned, set_user_banned
from db.access import (
    get_expiring_between,
    was_notified,
    mark_notified,
    list_active_users_with_profiles,
    get_access_info,
    grant_access,
    extend_access,
)
from db.subscription_requests import get_pending_request
from handlers.access import remove_request_buttons
router = Router()
logger = logging.getLogger(__name__)

  # o'zingizniki

TZ = ZoneInfo("Asia/Tashkent")
TZ_LABEL = "Toshkent"


def _fmt_ts(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d %H:%M")
async def _notify_subscription(
    bot: Bot,
    user_id: int,
    days: int,
    expires_at: int,
    extended: bool = False,
) -> bool:
    profile = await get_user_profile(user_id) or {}

    name = escape((profile.get("full_name") or "").strip())
    if not name:
        name = "Qadrli obunachi"

    if extended:
        title = "OBUNANGIZ UZAYTIRILDI"
        description = (
            f"Obunangiz admin tomonidan yana {days} kunga uzaytirildi."
        )
    else:
        title = "OBUNANGIZ FAOLLASHTIRILDI"
        description = (
            f"Sizga admin tomonidan {days} kunlik obuna taqdim etildi."
        )

    text = (
        "🎬 <b>KINO MOZ</b>\n"
        f"<b>{title}</b>\n\n"
        f"Assalomu alaykum, {name}! 👋\n\n"
        f"✨ {description}\n\n"
        f"📅 <b>Amal qilish muddati:</b>\n"
        f"{_fmt_ts(expires_at)} gacha\n\n"
        "🍿 Sizga yoqimli tomosha tilaymiz!\n\n"
        '💬 <a href="https://t.me/mozcyberr">Admin bilan bog‘lanish</a>'
    )

    try:
        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode="HTML",
        )
        return True
    except Exception:
        logger.exception(
            "Subscription notification failed: user_id=%s",
            user_id,
        )
        return False


def _remains(expires_at: int) -> str:
    sec = max(0, int(expires_at - time.time()))
    d = sec // 86400
    h = (sec % 86400) // 3600
    m = (sec % 3600) // 60
    if d > 0:
        return f"{d}d {h}h"
    return f"{h}h {m}m"


def _who_row(r: Dict[str, Any]) -> str:
    user_id = int(r["user_id"])
    uname = (r.get("username") or "").strip()
    fname = (r.get("full_name") or "").strip()

    label = fname if fname else str(user_id)
    if uname:
        label = f"{label} (@{uname})"
    if str(user_id) not in label:
        label = f"{label} | ID: {user_id}"
    return label

ALLOWED_DAYS = (1, 7, 10, 20, 30, 90)


async def _clear_request_buttons(bot: Bot, pending: dict | None) -> None:
    """Admin qo'lda obuna berdi: ochiq so'rov tugmalarini adminlardan olib tashlaymiz."""
    if not pending:
        return
    try:
        await remove_request_buttons(bot, int(pending["id"]))
    except Exception:
        logger.exception("Failed to clear request buttons: %s", pending.get("id"))


def _parse_access_args(message: types.Message):
    parts = (message.text or "").split()

    if len(parts) != 3:
        return None

    try:
        user_id = int(parts[1])
        days = int(parts[2])
    except ValueError:
        return None

    if user_id <= 0 or days not in ALLOWED_DAYS:
        return None

    return user_id, days


def _banned_note(info: dict | None) -> str:
    if info and info.get("banned"):
        return (
            "\n\n⚠️ Bu foydalanuvchi ban qilingan, obuna ishlamaydi. "
            "Ochish uchun /unban buyrug‘idan foydalaning."
        )
    return ""


@router.message(Command("grant"))
async def grant_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    parsed = _parse_access_args(message)
    if not parsed:
        await message.answer(
            "❌ Format noto‘g‘ri.\n"
            "Ishlatish: /grant <user_id> <days>\n"
            "Kunlar: 1, 7, 10, 20, 30, 90"
        )
        return

    user_id, days = parsed

    try:
        pending = await get_pending_request(user_id)
        success = await grant_access(
            user_id,
            days,
            admin_id=message.from_user.id
        )

        if not success:
            await message.answer("❌ Obunani berishda xatolik yuz berdi.")
            return

        await _clear_request_buttons(message.bot, pending)

        info = await get_access_info(user_id)
        expires_at = int(info["expires_at"])

        await message.answer(
            "✅ Obuna muvaffaqiyatli berildi!\n\n"
            f"👤 User ID: {user_id}\n"
            f"📅 Muddat: {days} kun\n"
            f"🕒 Tugash vaqti: {_fmt_ts(expires_at)}"
            + _banned_note(info)
        )
        notified = await _notify_subscription(
            message.bot,
            user_id,
            days,
            expires_at,
        )

        if not notified:
            await message.answer(
                "⚠️ Obuna berildi, ammo foydalanuvchiga xabar yetkazilmadi. "
                "Bot bloklangan yoki foydalanuvchi botni hali ochmagan bo‘lishi mumkin."
            )

    except Exception:
        logger.exception("Grant command failed: user_id=%s", user_id)
        await message.answer("❌ Obuna berishda ichki xatolik yuz berdi.")


@router.message(Command("extend"))
async def extend_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    parsed = _parse_access_args(message)
    if not parsed:
        await message.answer(
            "❌ Format noto‘g‘ri.\n"
            "Ishlatish: /extend <user_id> <days>\n"
            "Kunlar: 1, 7, 10, 20, 30, 90"
        )
        return

    user_id, days = parsed

    try:
        pending = await get_pending_request(user_id)
        expires_at = await extend_access(
            user_id,
            days,
            admin_id=message.from_user.id
        )

        if expires_at is None:
            await message.answer(
                "❌ Bu foydalanuvchida obuna yozuvi mavjud emas.\n"
                "Yangi obuna berish uchun /grant buyrug‘idan foydalaning."
            )
            return

        await _clear_request_buttons(message.bot, pending)

        await message.answer(
            "✅ Obuna muddati uzaytirildi!\n\n"
            f"👤 User ID: {user_id}\n"
            f"➕ Qo‘shilgan muddat: {days} kun\n"
            f"🕒 Yangi tugash vaqti: {_fmt_ts(expires_at)}"
            + _banned_note(await get_access_info(user_id))
        )
        notified = await _notify_subscription(
            message.bot,
            user_id,
            days,
            expires_at,
            extended=True,
        )

        if not notified:
            await message.answer(
                "⚠️ Obuna uzaytirildi, ammo foydalanuvchiga xabar yetkazilmadi. "
                "Bot bloklangan yoki foydalanuvchi botni hali ochmagan bo‘lishi mumkin."
            )

    except Exception:
        logger.exception("Extend command failed: user_id=%s", user_id)
        await message.answer("❌ Obunani uzaytirishda ichki xatolik yuz berdi.")



@router.message(Command("subs"))
async def subs_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    now = int(time.time())

    # ✅ endi async
    rows = await list_active_users_with_profiles(limit=5000)

    # bucketlar
    b_48h: List[Dict[str, Any]] = []
    b_3d: List[Dict[str, Any]] = []
    b_7d: List[Dict[str, Any]] = []
    b_after: List[Dict[str, Any]] = []

    for r in rows:
        exp = int(r["expires_at"])
        left = exp - now

        if left <= 48 * 3600:
            b_48h.append(r)
        elif left <= 3 * 86400:
            b_3d.append(r)
        elif left <= 7 * 86400:
            b_7d.append(r)
        else:
            b_after.append(r)

    # tartiblash (yaxshi ko‘rinadi)
    b_48h.sort(key=lambda x: int(x["expires_at"]))
    b_3d.sort(key=lambda x: int(x["expires_at"]))
    b_7d.sort(key=lambda x: int(x["expires_at"]))
    b_after.sort(key=lambda x: int(x["expires_at"]))

    lines: List[str] = []
    lines.append(f"👥 Aktiv obunachilar: {len(rows)} ta")
    lines.append(f"🕒 Hisobot vaqti: {_fmt_ts(now)} ({TZ_LABEL})")
    lines.append("")

    def add_bucket(title: str, bucket: List[Dict[str, Any]]):
        lines.append(f"{title} ({len(bucket)} ta):")
        if not bucket:
            lines.append("— yo‘q")
        else:
            for i, r in enumerate(bucket, 1):
                exp = int(r["expires_at"])
                lines.append(f"{i}) {_who_row(r)} — {_fmt_ts(exp)} (qoldi: {_remains(exp)})")
        lines.append("")

    add_bucket("🚨 48 soat ichida tugaydi", b_48h)
    add_bucket("⚠️ 3 kun ichida tugaydi", b_3d)
    add_bucket("⏳ 7 kun ichida tugaydi", b_7d)

    # after 7d (faqat summary)
    lines.append(f"✅ 7 kundan keyin ({len(b_after)} ta):")
    if not b_after:
        lines.append("— yo‘q")
    else:
        nearest = b_after[0]
        farthest = b_after[-1]
        lines.append(f"Eng yaqin: {_who_row(nearest)} — {_fmt_ts(int(nearest['expires_at']))}")
        lines.append(f"Eng uzoq: {_who_row(farthest)} — {_fmt_ts(int(farthest['expires_at']))}")

    lines.append("")
    lines.append("📌 Buyruqlar:")
    lines.append("- /grant <id> <days>")
    lines.append("- /extend <id> <days>")

    text = "\n".join(lines)

    # Telegram limit: 4096 (xavfsiz 3900)
    if len(text) <= 3900:
        await message.answer(text)
        return

    chunk: List[str] = []
    cur = 0
    for line in lines:
        if cur + len(line) + 1 > 3900:
            await message.answer("\n".join(chunk))
            chunk = []
            cur = 0
        chunk.append(line)
        cur += len(line) + 1
    if chunk:
        await message.answer("\n".join(chunk))



def _subscription_request_kb(request_type: str):
    kb = InlineKeyboardBuilder()

    if request_type == "renewal":
        kb.button(
            text="💎 Obunani uzaytirish",
            callback_data="subscription:request:renewal",
        )
    else:
        kb.button(
            text="🔐 Obuna olish",
            callback_data="subscription:request:new",
        )

    return kb.as_markup()


async def _build_subscription_info(user_id: int):
    # Ban qilinganga "obuna tugagan" deb uzaytirish tugmasini ko'rsatmaymiz.
    if await is_user_banned(user_id):
        return "⛔ Siz admin tomonidan bloklangansiz.", None

    info = await get_access_info(user_id)

    if not info:
        return (
            "💎 Sizda hozircha obuna mavjud emas.\n\n"
            "🔐 Obuna olish uchun quyidagi tugmani bosing.",
            _subscription_request_kb("new"),
        )

    exp = int(info["expires_at"])

    if not info["is_active"]:
        msg = (
            "❌ OBUNANGIZ TUGAGAN\n\n"
            f"🕒 Tugagan vaqt: {_fmt_ts(exp)}\n"
            "⏳ Qolgan muddat: 0\n\n"
            "💎 Obunani qayta uzaytirish uchun tugmani bosing."
        )
    else:
        msg = (
            "💎 PREMIUM STATUS: AKTIV\n\n"
            f"🕒 Tugash: {_fmt_ts(exp)}\n"
            f"⏳ Qoldi: {_remains(exp)}\n\n"
            "━━━━━━━━━━━━━━━\n"
            "🔥 Siz hozir VIP foydalanuvchisiz!\n\n"
            "🚀 Obunani oldindan uzaytiring va "
            "imkoniyatlardan foydalanishda davom eting."
        )

    return msg, _subscription_request_kb("renewal")


@router.message(Command("obuna"))
async def subscription_info_command(message: types.Message):
    msg, keyboard = await _build_subscription_info(
        message.from_user.id
    )

    await message.answer(
        msg,
        reply_markup=keyboard,
    )


@router.callback_query(F.data == "sub:info")
async def sub_info(call: types.CallbackQuery):
    await call.answer()

    msg, keyboard = await _build_subscription_info(
        call.from_user.id
    )

    await call.bot.send_message(
        chat_id=call.from_user.id,
        text=msg,
        reply_markup=keyboard,
    )

def _parse_user_id_arg(message: types.Message) -> int | None:
    parts = (message.text or "").split()
    if len(parts) != 2:
        return None
    try:
        user_id = int(parts[1])
    except ValueError:
        return None
    return user_id if user_id > 0 else None


@router.message(Command("ban"))
async def ban_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    user_id = _parse_user_id_arg(message)
    if not user_id:
        await message.answer("❌ Format noto‘g‘ri.\nIshlatish: /ban <user_id>")
        return

    if user_id in ADMIN_IDS:
        await message.answer("❌ Adminni ban qilib bo‘lmaydi.")
        return

    try:
        closed_request_id = await set_user_banned(
            user_id, True, admin_id=message.from_user.id
        )
    except Exception:
        logger.exception("Ban failed: user_id=%s", user_id)
        await message.answer("❌ Ban qilishda xatolik yuz berdi.")
        return

    if closed_request_id:
        try:
            await remove_request_buttons(message.bot, int(closed_request_id))
        except Exception:
            logger.exception("Failed to clear request buttons after ban")

    await message.answer(
        f"🚫 {user_id} ban qilindi.\n"
        "Qidiruv, Mini App va ruxsat so‘rash unga yopiq. Ochish: /unban"
    )


@router.message(Command("unban"))
async def unban_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    user_id = _parse_user_id_arg(message)
    if not user_id:
        await message.answer("❌ Format noto‘g‘ri.\nIshlatish: /unban <user_id>")
        return

    try:
        if not await is_user_banned(user_id):
            await message.answer(f"ℹ️ {user_id} ban qilinmagan edi.")
            return
        await set_user_banned(user_id, False)
    except Exception:
        logger.exception("Unban failed: user_id=%s", user_id)
        await message.answer("❌ Bandan chiqarishda xatolik yuz berdi.")
        return

    await message.answer(
        f"✅ {user_id} bandan chiqarildi. Obunasi bo‘lsa, yana ishlaydi."
    )
