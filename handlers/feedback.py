# handlers/feedback.py
"""Sifat tanlash, kinoga baho (1-10) va fikrlar.

Callback'lar:
    q:<movie_id>          - tanlangan sifatdagi postni yuborish
    rt:<movie_id>:<1-10>  - baho
    cw: / cr: / cx        - eski xabarlardagi tugmalar: Mini App'ga yo'naltiradi
    cmok:<id>:<tahrir> / cmno:<id>:<tahrir> - admin: fikrni tasdiqlash / rad etish

Izohlar faqat Mini App'da yoziladi va o'qiladi; admin tasdiqlagandan keyingina
boshqalarga ko'rinadi.
"""

from __future__ import annotations

import asyncio
import html
import logging

from aiogram import Bot, F, Router, types
from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter,
)
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import has_access
from db.catalog import get_movie_source
from db.feedback import (
    comment_count, film_key_of, has_choice, my_rating, pending_comments,
    forget_prompt, prompts_for_film, rating_summary, review_comment, save_prompt,
    set_rating, variants_for_post,
)
from db.movies import delete_movie_by_message_id
from db.recommend import record_watch
from db.users import is_user_banned
from service.quality import variant_label
from utils.copy import safe_copy_with_ttl
from utils.webapp_link import movie_webapp

router = Router()
logger = logging.getLogger(__name__)

TTL = 6 * 60 * 60
SEND_FAILED_TEXT = "⚠️ Kinoni yuborib bo‘lmadi. Birozdan keyin qayta urinib ko‘ring."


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
    for v in variants:
        kb.button(text=f"🎞 {variant_label(v['quality'], v['file_size'])}",
                  callback_data=f"q:{v['id']}")
    kb.adjust(2)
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
    if app := movie_webapp(movie_id):
        kb.button(text=f"💬 Izohlar ({comments})", web_app=app)
    kb.adjust(5, 5, 1)
    return kb.as_markup()


async def send_rating_prompt(bot: Bot, user_id: int, movie_id: int) -> None:
    """Kino yuborilgandan keyin: baho tugmalari va fikrlar.

    Faqat filmlar uchun. Xato bo'lsa jim o'tadi: kino allaqachon yuborilgan.
    Bot har bir yuborishdan keyin shuni chaqiradi, ko'rish tarixi ham shu yerda.
    """
    try:
        await record_watch(user_id, movie_id)
    except Exception:
        logger.exception("watch event failed movie=%s", movie_id)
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
        sent = await bot.send_message(
            user_id, text, reply_markup=_rating_kb(movie_id, n_comments),
            disable_notification=True,
        )
        await save_prompt(user_id, fk, movie_id, sent.message_id)
    except Exception:
        logger.exception("rating prompt failed movie=%s", movie_id)


_REFRESH_TASKS: set[asyncio.Task] = set()


def schedule_count_refresh(bot: Bot, film_key: str) -> None:
    """Fon vazifasi: admin yoki API javobi kutib qolmasin."""
    task = asyncio.create_task(refresh_comment_count(bot, film_key))
    _REFRESH_TASKS.add(task)
    task.add_done_callback(_REFRESH_TASKS.discard)


async def refresh_comment_count(bot: Bot, film_key: str) -> None:
    """Yuborilgan baho xabarlaridagi "💬 Izohlar (N)" sonini yangilaydi."""
    try:
        count = await comment_count(film_key)
        for p in await prompts_for_film(film_key):
            try:
                await _edit_count(bot, p, count)
            except TelegramForbiddenError:
                await forget_prompt(p["user_id"], p["message_id"])
            except TelegramBadRequest as e:
                if "not modified" not in str(e).lower():      # xabar o'chirilgan
                    await forget_prompt(p["user_id"], p["message_id"])
            except TelegramAPIError as e:
                logger.warning("comment count edit failed user=%s: %s", p["user_id"], e)
            await asyncio.sleep(0.05)
    except Exception:
        logger.exception("comment count refresh failed film=%s", film_key)


async def _edit_count(bot: Bot, prompt: dict, count: int) -> None:
    async def edit():
        await bot.edit_message_reply_markup(
            chat_id=prompt["user_id"], message_id=prompt["message_id"],
            reply_markup=_rating_kb(prompt["movie_id"], count))
    try:
        await edit()
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after + 1)
        await edit()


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
    try:
        # Yangilanishdan oldin yuborilgan xabarlar ham hisobga olinadi.
        await save_prompt(call.from_user.id, res["film_key"], movie_id,
                          call.message.message_id)
    except Exception:
        logger.exception("rating prompt not saved movie=%s", movie_id)


# -------------------------------------------------------------- comments

@router.callback_query(F.data.startswith(("cr:", "cw:")) | (F.data == "cx"))
async def moved_to_webapp(call: types.CallbackQuery):
    """Eski xabarlardagi "Fikr yozish" / "Fikrlar" tugmalari."""
    _, _, mid = call.data.partition(":")
    app = movie_webapp(int(mid)) if mid.isdigit() else None
    if app is None:
        await call.answer("💬 Izohlar endi Mini App'da.", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 Izohlarni ochish", web_app=app)
    await call.answer()
    await call.message.answer("💬 Izohlar endi Mini App'da yoziladi va o‘qiladi:",
                              reply_markup=kb.as_markup())


def _review_kb(c: dict) -> types.InlineKeyboardMarkup:
    # edits: admin shu matnni ko'rgan; keyin tahrirlansa tugma eskiradi.
    tail = f"{int(c['id'])}:{int(c.get('edits') or 0)}"
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Tasdiqlash", callback_data=f"cmok:{tail}")
    kb.button(text="❌ Rad etish", callback_data=f"cmno:{tail}")
    kb.adjust(2)
    return kb.as_markup()


def _review_text(c: dict, title: str | None) -> str:
    who = _esc(c.get("user_name") or "Obunachi")
    return (
        f"💬 <b>{'Tahrirlangan fikr' if c.get('edits') else 'Yangi fikr'}</b>\n"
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
                reply_markup=_review_kb(c), parse_mode="HTML",
            )
        except TelegramAPIError:
            logger.warning("comment notify failed admin=%s", admin_id)


@router.callback_query(F.data.startswith("cmok:") | F.data.startswith("cmno:"))
async def review_callback(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("⛔ Faqat admin uchun.", show_alert=True)
        return
    action, _, rest = call.data.partition(":")
    cid, _, edits = rest.partition(":")
    try:
        comment_id, edits = int(cid), int(edits or 0)
    except ValueError:
        await call.answer("Xatolik", show_alert=True)
        return

    approve = action == "cmok"
    res = await review_comment(comment_id, approve, call.from_user.id, edits)
    if res is None:
        await call.answer("Bu fikr ko‘rib chiqilgan yoki keyin o‘zgartirilgan.", show_alert=True)
        return

    if approve:
        schedule_count_refresh(call.bot, res["film_key"])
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
            reply_markup=_review_kb(c), parse_mode="HTML",
        )
