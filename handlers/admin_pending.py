# handlers/admin_pending.py
"""/pending: tasdiq kutayotgan TMDB takliflarini bittadan ko'rib chiqish.

Skript (scripts/fetch_tmdb_posters.py --apply) yozgan shubhali takliflar uchun
adminga tugmalar yuborilmaydi, ular katalogda ko'rinmaydi. Bu buyruq ularni
posteri bilan bittadan ko'rsatadi:

    pq:ok:<id>    - to'g'ri (approved), keyingisi chiqadi
    pq:no:<id>    - noto'g'ri (rejected), kartada "O'zim rasm yuklayman" qoladi
    pq:skip:<id>  - keyinroq, keyingisi chiqadi
    pq:stop:<id>  - to'xtatish
"""

from __future__ import annotations

import html
import logging

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.audit import auditj
from db.film_groups import merge_same_tmdb
from db.movie_meta import next_pending_meta, review_meta

router = Router()
logger = logging.getLogger(__name__)

CAPTION_LIMIT = 1024


def _tmdb_id(source: str | None) -> int | None:
    if source and source.startswith("tmdb:"):
        tail = source.split(":", 1)[1]
        if tail.isdigit():
            return int(tail)
    return None


def card_text(item: dict, total: int) -> str:
    title = html.escape((item.get("title") or "")[:80])
    year = item.get("release_year") or "?"
    genres = ", ".join(item.get("genres") or []) or "janr yo'q"
    lines = [
        f"🔎 Tasdiq kutmoqda: {total} ta",
        "",
        f"🎬 <b>{title}</b> · post #{item.get('message_id')}",
    ]
    if item.get("caption_year"):
        lines.append(f"Postdagi yil: {item['caption_year']}")
    lines.append(f"TMDB: {year} · {html.escape(genres)}")
    tid = _tmdb_id(item.get("metadata_source"))
    if tid:
        lines.append(f"https://www.themoviedb.org/movie/{tid}")
    head = "\n".join(lines) + "\n\n"
    tail = "\n\nTo'g'rimi?"
    desc = (item.get("description") or "").strip()
    room = CAPTION_LIMIT - len(head) - len(tail) - 10
    if desc and room > 40:
        if len(desc) > room:
            desc = desc[: room - 1].rstrip() + "…"
        head += f"<i>{html.escape(desc)}</i>"
    return head.rstrip() + tail


def card_keyboard(movie_id: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ To'g'ri", callback_data=f"pq:ok:{movie_id}")
    kb.button(text="✖️ Noto'g'ri", callback_data=f"pq:no:{movie_id}")
    kb.button(text="⏭ Keyinroq", callback_data=f"pq:skip:{movie_id}")
    kb.button(text="🖼 O'zim rasm yuklayman", callback_data=f"pm:up:{movie_id}")
    kb.button(text="⏹ To'xtatish", callback_data=f"pq:stop:{movie_id}")
    kb.adjust(2, 1, 1, 1)
    return kb.as_markup()


def _upload_only(movie_id: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🖼 O'zim rasm yuklayman", callback_data=f"pm:up:{movie_id}")
    return kb.as_markup()


async def send_next(bot: Bot, chat_id: int, after_id: int = 0) -> None:
    item, total = await next_pending_meta(after_id)
    if item is None:
        if total == 0:
            await bot.send_message(chat_id, "✅ Tasdiq kutayotgan kino qolmadi.")
        else:
            await bot.send_message(
                chat_id,
                f"Ro'yxat oxiriga yetdingiz. Keyinroqqa qoldirilgan: {total} ta.\n"
                "Qaytadan boshlash: /pending")
        return

    text = card_text(item, total)
    markup = card_keyboard(int(item["movie_id"]))
    photo = item.get("poster_file_id") or item.get("poster_url")
    if photo:
        try:
            await bot.send_photo(chat_id, photo, caption=text, parse_mode="HTML",
                                 reply_markup=markup)
            return
        except Exception:
            logger.warning("pending card photo failed movie=%s", item["movie_id"],
                           exc_info=True)
    await bot.send_message(chat_id, "🖼 (poster ochilmadi)\n\n" + text,
                           parse_mode="HTML", reply_markup=markup,
                           disable_web_page_preview=True)


async def _mark(message: types.Message | None, mark: str,
                markup: types.InlineKeyboardMarkup | None) -> None:
    """Ko'rib chiqilgan kartaga natijani yozadi va tugmalarni almashtiradi."""
    if message is None:
        return
    try:
        if getattr(message, "photo", None):
            await message.edit_caption(
                caption=f"{message.html_text}\n\n<b>{mark}</b>",
                parse_mode="HTML", reply_markup=markup)
        else:
            await message.edit_text(
                f"{message.html_text}\n\n<b>{mark}</b>",
                parse_mode="HTML", reply_markup=markup,
                disable_web_page_preview=True)
    except Exception:
        try:
            await message.edit_reply_markup(reply_markup=markup)
        except Exception:
            pass


@router.message(Command("pending"), F.chat.type == "private")
async def pending_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await send_next(message.bot, message.chat.id)


@router.callback_query(F.data.startswith("pq:"))
async def pending_cb(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("⛔ Faqat admin uchun.", show_alert=True)
        return
    try:
        _, action, mid = call.data.split(":")
        movie_id = int(mid)
    except ValueError:
        await call.answer("Xatolik", show_alert=True)
        return
    chat_id = call.message.chat.id if call.message else call.from_user.id

    if action == "stop":
        await _mark(call.message, "⏹ To'xtatildi", None)
        await call.answer("To'xtatildi. Davom etish: /pending")
        return

    if action == "skip":
        await _mark(call.message, "⏭ Keyinroq", None)
        await call.answer()
        await send_next(call.bot, chat_id, movie_id)
        return

    if action not in ("ok", "no"):
        await call.answer()
        return

    status = "approved" if action == "ok" else "rejected"
    if not await review_meta(movie_id, status, call.from_user.id, only_pending=True):
        await _mark(call.message, "Allaqachon ko'rib chiqilgan", None)
        await call.answer("Bu kino allaqachon ko'rib chiqilgan.", show_alert=True)
        await send_next(call.bot, chat_id, movie_id)
        return

    await auditj(actor_id=call.from_user.id, action="meta_review",
                 target_id=movie_id, meta={"status": status, "via": "pending"})
    if status == "approved":
        try:
            await merge_same_tmdb(movie_id)
        except Exception:
            logger.exception("merge_same_tmdb failed movie=%s", movie_id)
        await _mark(call.message, "✅ Tasdiqlandi", None)
        await call.answer("✅ Tasdiqlandi")
    else:
        await _mark(call.message, "✖️ Rad etildi", _upload_only(movie_id))
        await call.answer("Rad etildi")
    await send_next(call.bot, chat_id, movie_id)
