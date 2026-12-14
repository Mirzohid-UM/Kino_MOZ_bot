# handlers/feedback.py
"""Sifat tanlash, kinoga baho (1-10) va fikrlar.

Callback'lar:
    q:<movie_id>          - tanlangan sifatdagi postni yuborish
    rt:<movie_id>:<1-10>  - baho
    cw:<movie_id>         - fikr yozish (keyingi xabar fikr matni)
    cr:<movie_id>         - tasdiqlangan fikrlarni ko'rish
    cx                    - fikr yozishni bekor qilish
    cmok:<id> / cmno:<id> - admin: fikrni tasdiqlash / rad etish

Fikrlar admin tasdiqlagandan keyingina boshqalarga ko'rinadi.
"""

from __future__ import annotations

import html
import logging
import time

from aiogram import Bot, F, Router, types
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import has_access
from db.catalog import get_movie_source
from db.feedback import (
    CommentRejected, add_comment, approved_comments, comment_count,
    film_key_of, has_choice, my_rating, pending_comments, rating_summary,
    review_comment, set_rating, variants_for_post,
)
from db.movies import delete_movie_by_message_id
from db.users import is_user_banned
from service.quality import quality_label
from utils.copy import safe_copy_with_ttl

router = Router()
logger = logging.getLogger(__name__)

TTL = 6 * 60 * 60
COMMENT_WAIT_SEC = 10 * 60   # shundan keyin oddiy xabar yana qidiruvga ketadi
SEND_FAILED_TEXT = "⚠️ Kinoni yuborib bo‘lmadi. Birozdan keyin qayta urinib ko‘ring."


class CommentForm(StatesGroup):
    text = State()


def _esc(s) -> str:
    return html.escape(str(s or ""))


def _stars(summary: dict | None) -> str:
    if not summary or not summary.get("count"):
        return "⭐ Hali baho yo‘q"
    return f"⭐ {summary['avg']:.1f}/10 · {summary['count']} ta baho"


# ------------------------------------------------------------ qualities

async def offer_qualities(message: types.Message, item: dict) -> bool:
    """Kinoning bir necha sifati bo'lsa, tugmalarni ko'rsatadi (True)."""
    if item.get("kind", "film") != "film":
        return False
    try:
        variants = await variants_for_post(int(item["channel_id"]), int(item["message_id"]))
    except Exception:
        logger.exception("variants lookup failed")
        return False
    if not has_choice(variants):
        return False

    kb = InlineKeyboardBuilder()
    for v in sorted(variants, key=lambda v: -(v["quality"] or 0)):
        kb.button(text=f"🎞 {quality_label(v['quality'])}", callback_data=f"q:{v['id']}")
    kb.adjust(3)
    title = (item.get("title") or variants[0]["title"] or "").strip()
    await message.answer(
        f"🎬 <b>{_esc(title)}</b>\n\nQaysi sifatda ko‘rasiz?",
        reply_markup=kb.as_markup(),
        parse_mode="HTML",
    )
    return True


@router.callback_query(F.data.startswith("q:"))
async def quality_callback(call: types.CallbackQuery):
    if not await has_access(call.from_user.id):
        await call.answer(
            "⛔ Obunangiz tugagan. Qayta obuna olish uchun /start ni bosing.",
            show_alert=True,
        )
        return
    try:
        movie_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        await call.answer("Xatolik", show_alert=True)
        return

    src = await get_movie_source(movie_id)
    if not src:
        await call.answer("❌ Bu kino o‘chirilgan.", show_alert=True)
        return

    try:
        ok = await safe_copy_with_ttl(
            bot=call.bot,
            chat_id=call.from_user.id,
            from_chat_id=int(src["channel_id"]),
            message_id=int(src["message_id"]),
            ttl_sec=TTL,
            protect=True,
            disable_notification=True,
        )
    except TelegramAPIError:
        logger.exception("quality: copy failed movie=%s", movie_id)
        await call.answer(SEND_FAILED_TEXT, show_alert=True)
        return

    if not ok:
        try:
            await delete_movie_by_message_id(
                message_id=int(src["message_id"]), channel_id=int(src["channel_id"])
            )
        except Exception:
            logger.exception("delete failed")
        await call.answer("❌ Bu sifat o‘chirilgan, boshqasini tanlang.", show_alert=True)
        return

    await call.answer()
    await send_rating_prompt(call.bot, call.from_user.id, movie_id)


# --------------------------------------------------------------- rating

def _rating_kb(movie_id: int, comments: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for n in range(1, 11):
        kb.button(text=str(n), callback_data=f"rt:{movie_id}:{n}")
    kb.button(text="💬 Fikr yozish", callback_data=f"cw:{movie_id}")
    if comments:
        kb.button(text=f"🗨 Fikrlar ({comments})", callback_data=f"cr:{movie_id}")
    kb.adjust(5, 5, 2)
    return kb.as_markup()


async def send_rating_prompt(bot: Bot, user_id: int, movie_id: int) -> None:
    """Kino yuborilgandan keyin: baho tugmalari va fikrlar.

    Faqat filmlar uchun. Xato bo'lsa jim o'tadi: kino allaqachon yuborilgan.
    """
    try:
        fk = await film_key_of(movie_id)
        if fk is None:
            return
        summary = (await rating_summary([fk])).get(fk)
        mine = await my_rating(user_id, fk)
        n_comments = await comment_count(fk)
        text = f"{_stars(summary)}\n\nKino sizga yoqdimi? 1 dan 10 gacha baho bering 👇"
        if mine:
            text = f"{_stars(summary)}\n\nSizning bahoyingiz: {mine}/10. O‘zgartirish mumkin 👇"
        await bot.send_message(
            user_id, text, reply_markup=_rating_kb(movie_id, n_comments),
            disable_notification=True,
        )
    except Exception:
        logger.exception("rating prompt failed movie=%s", movie_id)


@router.callback_query(F.data.startswith("rt:"))
async def rating_callback(call: types.CallbackQuery):
    try:
        _, mid, n = call.data.split(":")
        movie_id, score = int(mid), int(n)
        if not 1 <= score <= 10:
            raise ValueError
    except ValueError:
        await call.answer("Xatolik", show_alert=True)
        return

    if await is_user_banned(call.from_user.id):
        await call.answer("⛔ Sizga ruxsat yo‘q.", show_alert=True)
        return

    res = await set_rating(call.from_user.id, movie_id, score)
    if res is None:
        await call.answer("Kino topilmadi", show_alert=True)
        return

    await call.answer(f"Rahmat! Bahoyingiz: {score}/10")
    n_comments = await comment_count(res["film_key"])
    try:
        await call.message.edit_text(
            f"{_stars(res)}\n\nSizning bahoyingiz: {score}/10. Rahmat! 🙌",
            reply_markup=_rating_kb(movie_id, n_comments),
        )
    except TelegramAPIError:
        pass   # matn o'zgarmagan (xuddi shu baho qayta bosilgan)


# -------------------------------------------------------------- comments

@router.callback_query(F.data.startswith("cr:"))
async def read_comments(call: types.CallbackQuery):
    try:
        movie_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        await call.answer("Xatolik", show_alert=True)
        return
    fk = await film_key_of(movie_id)
    items = await approved_comments(fk, limit=10) if fk else []
    if not items:
        await call.answer("Hali fikrlar yo‘q", show_alert=True)
        return
    lines = [f"💬 <b>{_esc(c['user_name'] or 'Obunachi')}</b>: {_esc(c['text'])}" for c in items]
    await call.answer()
    await call.message.answer(
        "🗨 <b>Obunachilar fikrlari</b>\n\n" + "\n\n".join(lines),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("cw:"))
async def write_comment(call: types.CallbackQuery, state: FSMContext):
    try:
        movie_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        await call.answer("Xatolik", show_alert=True)
        return
    if await is_user_banned(call.from_user.id):
        await call.answer("⛔ Sizga ruxsat yo‘q.", show_alert=True)
        return

    await state.set_state(CommentForm.text)
    await state.update_data(movie_id=movie_id, since=time.time())
    kb = InlineKeyboardBuilder()
    kb.button(text="❌ Bekor qilish", callback_data="cx")
    await call.answer()
    await call.message.answer(
        "✍️ Kino haqidagi fikringizni bitta xabarda yozing.\n"
        "Fikr admin tekshirgandan keyin boshqalarga ko‘rinadi.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data == "cx")
async def cancel_comment(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await call.answer("Bekor qilindi")
    try:
        await call.message.edit_text("Fikr yozish bekor qilindi.")
    except TelegramAPIError:
        pass


@router.message(StateFilter(CommentForm.text), F.chat.type == "private")
async def comment_text(message: types.Message, state: FSMContext):
    text = message.text or ""
    data = await state.get_data()
    expired = time.time() - float(data.get("since") or 0) > COMMENT_WAIT_SEC
    if text.startswith("/") or expired:
        # Buyruq yoki eskirgan kutish: fikr emas. Holatni tozalab, xabarni
        # keyingi handler'larga (buyruqlar, qidiruv) o'tkazamiz.
        await state.clear()
        raise SkipHandler()
    if not text:
        await message.answer("✍️ Fikrni matn ko‘rinishida yozing yoki «Bekor qilish» ni bosing.")
        return

    await state.clear()
    movie_id = int(data.get("movie_id") or 0)

    if await is_user_banned(message.from_user.id):
        await message.answer("⛔ Sizga ruxsat yo‘q.")
        return

    user = message.from_user
    # Boshqalarga faqat ism ko'rinadi (familiya va username emas).
    name = (user.first_name or "").strip() or None
    try:
        c = await add_comment(user.id, name, movie_id, text)
    except CommentRejected as e:
        await message.answer(f"⚠️ {e}")
        return

    await message.answer("✅ Rahmat! Fikringiz admin tekshirgandan keyin e’lon qilinadi.")
    await notify_admins(message.bot, c)


def _review_kb(comment_id: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Tasdiqlash", callback_data=f"cmok:{comment_id}")
    kb.button(text="❌ Rad etish", callback_data=f"cmno:{comment_id}")
    kb.adjust(2)
    return kb.as_markup()


def _review_text(c: dict, title: str | None) -> str:
    who = _esc(c.get("user_name") or "Obunachi")
    return (
        f"💬 <b>Yangi fikr</b>\n"
        f"🎬 {_esc(title or '')}\n"
        f"👤 {who} (<code>{int(c['user_id'])}</code>)\n\n"
        f"{_esc(c['text'])}"
    )


async def notify_admins(bot: Bot, c: dict) -> None:
    src_title = None
    try:
        from db.catalog import get_catalog_movie
        m = await get_catalog_movie(int(c["movie_id"]))
        src_title = m and m.get("title")
    except Exception:
        logger.exception("comment title lookup failed")
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id, _review_text(c, src_title),
                reply_markup=_review_kb(int(c["id"])), parse_mode="HTML",
            )
        except TelegramAPIError:
            logger.warning("comment notify failed admin=%s", admin_id)


@router.callback_query(F.data.startswith("cmok:") | F.data.startswith("cmno:"))
async def review_callback(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("⛔ Faqat admin uchun.", show_alert=True)
        return
    action, _, cid = call.data.partition(":")
    try:
        comment_id = int(cid)
    except ValueError:
        await call.answer("Xatolik", show_alert=True)
        return

    approve = action == "cmok"
    res = await review_comment(comment_id, approve, call.from_user.id)
    if res is None:
        await call.answer("Bu fikr allaqachon ko‘rib chiqilgan.", show_alert=True)
        return

    mark = "✅ Tasdiqlandi" if approve else "❌ Rad etildi"
    await call.answer(mark)
    try:
        await call.message.edit_text(
            f"{call.message.html_text}\n\n<b>{mark}</b>", parse_mode="HTML"
        )
    except TelegramAPIError:
        pass

    if approve:
        try:
            await call.bot.send_message(
                int(res["user_id"]),
                f"✅ «{res.get('title') or 'Kino'}» haqidagi fikringiz e’lon qilindi. Rahmat!",
                disable_notification=True,
            )
        except TelegramAPIError:
            pass


@router.message(Command("comments"), F.chat.type == "private")
async def comments_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    items = await pending_comments(limit=10)
    if not items:
        await message.answer("💬 Tasdiq kutayotgan fikr yo‘q.")
        return
    await message.answer(f"💬 Tasdiq kutayotgan fikrlar: {len(items)} ta (eng eskisi birinchi)")
    for c in items:
        await message.answer(
            _review_text(c, c.get("title")),
            reply_markup=_review_kb(int(c["id"])), parse_mode="HTML",
        )
