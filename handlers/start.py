import html
import logging

from aiogram import Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters import Command, CommandStart

from config import ADMIN_IDS, WEBAPP_URL
from db.access import has_access, clear_blocked_notifications
from db.users import upsert_user, is_user_banned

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


def _display_name(user: types.User) -> str:
    """Foydalanuvchi ismi (HTML uchun xavfsiz, juda uzun bo'lsa qisqartiriladi)."""
    name = (user.first_name or user.full_name or "").strip() or "do‘stim"
    if len(name) > 40:
        name = name[:40].rstrip() + "…"
    return html.escape(name)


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

    greeting = (
        f"👋 Assalomu alaykum, <b>{_display_name(user)}</b>!\n\n"
        "🎬 Kino botimizga xush kelibsiz.\n\n"
    )

    try:
        banned = await is_user_banned(user_id)
    except Exception:
        logger.exception("is_user_banned failed")
        banned = False

    if banned:
        await message.answer(
            greeting + "⛔ Siz admin tomonidan bloklangansiz.",
            parse_mode="HTML",
        )
        return

    try:
        allowed = await has_access(user_id)
    except Exception:
        logger.exception("has_access failed, defaulting to no-access")
        allowed = False

    if allowed:
        text = (
            greeting
            + "✅ Obunangiz faol.\n"
            + "Kino nomini yozing, men topib beraman.\n"
            + "Masalan: <i>Avatar 2</i>"
        )
        if WEBAPP_URL:
            text += "\n\nYoki «🎬 Kino katalogi» tugmasi orqali tanlang."
        await message.answer(text, reply_markup=catalog_kb(), parse_mode="HTML")
        return

    await message.answer(
        greeting
        + "🔒 Kinolarni ko‘rish uchun ruxsat kerak.\n"
        + "Pastdagi «🔐 Ruxsat so‘rash» tugmasini bosing. "
        + "Admin tasdiqlagach, kino nomini yozib qidirishingiz mumkin.",
        reply_markup=request_access_kb(),
        parse_mode="HTML",
    )


HELP_TEXT = (
    "ℹ️ <b>Yordam</b>\n\n"
    "🔎 <b>Kino topish:</b> kino nomini yozing, masalan <i>Avatar 2</i>.\n"
    "💎 <b>Obunangiz holati:</b> /obuna\n"
    "🔐 <b>Ruxsat yo‘qmi?</b> /start bosing va «Ruxsat so‘rash» tugmasini tanlang."
)

ADMIN_HELP_TEXT = (
    "\n\n🛠 <b>Admin buyruqlari</b>\n"
    "/admin — admin panel\n"
    "/subs — faol obunachilar\n"
    "/grant ID kun — obuna berish\n"
    "/extend ID kun — obunani uzaytirish\n"
    "/ban ID, /unban ID — bloklash va ochish\n"
    "/post, /postobuna, /postbezobuna — postga reply qilib yuborish\n"
    "/cancel — broadcast rejimini bekor qilish"
)


@router.message(Command("help"))
async def help_cmd(message: types.Message):
    text = HELP_TEXT
    if WEBAPP_URL:
        text += "\n🎬 <b>Kino katalogi:</b> /start dagi tugma orqali ochiladi."
    if message.from_user and message.from_user.id in ADMIN_IDS:
        text += ADMIN_HELP_TEXT
    await message.answer(text, parse_mode="HTML")
