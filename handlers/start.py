
import logging

from aiogram import Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters import CommandStart

from config import WEBAPP_URL
from db.access import has_access, clear_blocked_notifications
from db.users import upsert_user

router = Router()
logger = logging.getLogger(__name__)


def _add_catalog_button(kb: InlineKeyboardBuilder) -> None:
    # Mini App faqat shu tugmadan ochiladi (pastki menyu tugmasi ishlatilmaydi).
    if WEBAPP_URL:
        kb.button(
            text="🎬 Kino katalogi",
            web_app=types.WebAppInfo(url=WEBAPP_URL),
        )


def request_access_kb() -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔐 Ruxsat so‘rash", callback_data="subscription:request:new")
    _add_catalog_button(kb)
    kb.adjust(1)
    return kb.as_markup()


def catalog_kb() -> types.InlineKeyboardMarkup | None:
    if not WEBAPP_URL:
        return None
    kb = InlineKeyboardBuilder()
    _add_catalog_button(kb)
    return kb.as_markup()


@router.message(CommandStart())
async def start_cmd(message: types.Message):
    user = message.from_user
    user_id = int(user.id)
    username = user.username or None
    full_name = user.full_name or None

    # User profiling
    try:
        await upsert_user(user_id, username, full_name)
    except Exception:
        logger.exception("upsert_user failed (non-fatal)")


    try:
        await clear_blocked_notifications(user_id)
    except Exception:
        logger.exception("clear_blocked_notifications failed")

    base_text = (
        "🎬 Kino botga xush kelib xush kelibsiz!\n\n"
        f"🆔 Sizning ID: {user_id}\n\n"
    )

    try:
        allowed = await has_access(user_id)
    except Exception:
        logger.exception("has_access failed, defaulting to no-access")
        allowed = False

    if allowed:
        await message.answer(
            base_text
            + "✅ Sizda ruxsat bor.\n"
            + "Kino nomini yozing (masalan: Avatar 2)",
            reply_markup=catalog_kb(),
        )
        return

    await message.answer(
        base_text
        + "⛔ Sizda ruxsat yo‘q.\n"
        + "Admin ruxsat bergandan keyin qidirish ishlaydi.\n\n"
        + "Quyidagi tugma orqali ruxsat so‘rashingiz mumkin:",
        reply_markup=request_access_kb(),
    )
