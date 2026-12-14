# handlers/admin_delete.py
"""/del: admin kinoni topib, kanaldan va bot bazasidan o'chiradi.

    /del batman                    - nom bo'yicha qidirish
    /del https://t.me/c/123/2976   - kanal posti havolasi (yoki faqat 2976)

Callback'lar:
    dl:ask:<id>         - tanlangan kino va tasdiqlash tugmalari
    dl:peek:<id>        - postni adminga yuborish (ko'rib olish uchun)
    dl:do:<c|b>:<id>    - c: kanal + baza, b: faqat baza
    dl:x                - bekor qilish
"""

from __future__ import annotations

import html
import logging
import re

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS, ALLOWED_CHANNEL_IDS
from db.admin_delete import delete_movie, find_by_message_id, find_movies, get_movie
from service.quality import variant_label
from utils.search_cache import SEARCH_CACHE

router = Router()
logger = logging.getLogger(__name__)

_LINK = re.compile(r"t\.me/(?:c/)?[\w_]+/(\d+)")
_GONE = ("message to delete not found", "message_id_invalid")


def _desc(m: dict) -> str:
    parts = [variant_label(m.get("quality"), m.get("file_size"))]
    if m.get("duration"):
        parts.append(f"{int(m['duration']) // 60} daq")
    if m.get("kind") and m["kind"] != "film":
        parts.append(m["kind"])
    return " · ".join(parts)


def _line(n: int, m: dict) -> str:
    return (f"{n}. <b>{html.escape((m['title'] or '')[:60])}</b>\n"
            f"    {html.escape(_desc(m))} · post #{m['message_id']}")


@router.message(Command("del"), F.chat.type == "private")
async def del_command(message: types.Message, command: CommandObject):
    if message.from_user.id not in ADMIN_IDS:
        return
    arg = (command.args or "").strip()
    if not arg:
        await message.answer(
            "🗑 Kino o'chirish:\n"
            "<code>/del kino nomi</code>\n"
            "<code>/del https://t.me/c/…/2976</code> (post havolasi yoki raqami)",
            parse_mode="HTML")
        return

    channels = sorted(ALLOWED_CHANNEL_IDS)
    link = _LINK.search(arg) if "t.me/" in arg else None
    if link:
        movies = await find_by_message_id(int(link.group(1)), channels)
    elif arg.isdigit():
        # "1917" kino nomi ham, post raqami ham bo'lishi mumkin.
        movies = await find_by_message_id(int(arg), channels)
        seen = {m["id"] for m in movies}
        movies += [m for m in await find_movies(arg) if m["id"] not in seen]
        movies = movies[:15]
    else:
        movies = await find_movies(arg)
    if not movies:
        await message.answer("Hech narsa topilmadi.")
        return

    kb = InlineKeyboardBuilder()
    for n, m in enumerate(movies, 1):
        kb.button(text=f"🗑 {n}", callback_data=f"dl:ask:{m['id']}")
    kb.button(text="✖️ Yopish", callback_data="dl:x")
    kb.adjust(5)
    text = "Qaysi birini o'chiramiz?\n\n" + "\n".join(
        _line(n, m) for n, m in enumerate(movies, 1))
    await message.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())


async def _admin_call(call: types.CallbackQuery) -> bool:
    if call.from_user.id not in ADMIN_IDS:
        await call.answer()
        return False
    return True


@router.callback_query(F.data.startswith("dl:ask:"))
async def ask_cb(call: types.CallbackQuery):
    if not await _admin_call(call):
        return
    m = await get_movie(int(call.data.split(":")[2]))
    if not m:
        await call.answer("Allaqachon o'chirilgan.", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="👁 Postni ko'rish", callback_data=f"dl:peek:{m['id']}")
    kb.button(text="🗑 Kanaldan ham o'chirish", callback_data=f"dl:do:c:{m['id']}")
    kb.button(text="🗂 Faqat botdan", callback_data=f"dl:do:b:{m['id']}")
    kb.button(text="✖️ Bekor", callback_data="dl:x")
    kb.adjust(1)
    await call.message.answer(
        "O'chirilsinmi?\n\n" + _line(1, m)[3:]
        + "\n\n<i>Kanaldan o'chirilgan postni qaytarib bo'lmaydi.</i>",
        parse_mode="HTML", reply_markup=kb.as_markup())
    await call.answer()


@router.callback_query(F.data.startswith("dl:peek:"))
async def peek_cb(call: types.CallbackQuery):
    if not await _admin_call(call):
        return
    m = await get_movie(int(call.data.split(":")[2]))
    if not m:
        await call.answer("Topilmadi.", show_alert=True)
        return
    try:
        await call.bot.copy_message(chat_id=call.from_user.id, from_chat_id=m["channel_id"],
                                    message_id=m["message_id"])
        await call.answer()
    except TelegramAPIError as e:
        await call.answer(f"Post ochilmadi: {str(e)[:150]}", show_alert=True)


@router.callback_query(F.data.startswith("dl:do:"))
async def do_cb(call: types.CallbackQuery):
    if not await _admin_call(call):
        return
    _, _, mode, movie_id = call.data.split(":")
    m = await get_movie(int(movie_id))
    if not m:
        await call.answer("Allaqachon o'chirilgan.", show_alert=True)
        return

    from_channel = mode == "c"
    note = ""
    if from_channel:
        try:
            await call.bot.delete_message(chat_id=m["channel_id"], message_id=m["message_id"])
        except TelegramBadRequest as e:
            if not any(s in str(e).lower() for s in _GONE):
                await call.answer(
                    f"Kanaldan o'chmadi: {str(e)[:120]}\n"
                    "Bot kanalda «xabarlarni o'chirish» huquqiga ega adminmi?",
                    show_alert=True)
                return
            note = " (kanalda allaqachon yo'q edi)"
        except TelegramAPIError as e:
            await call.answer(f"Kanaldan o'chmadi: {str(e)[:150]}", show_alert=True)
            return

    await delete_movie(m, actor_id=call.from_user.id, from_channel=from_channel)
    SEARCH_CACHE.clear()
    logger.info("movie deleted by admin=%s id=%s channel=%s", call.from_user.id,
                m["id"], from_channel)
    where = "kanaldan va botdan" if from_channel else "botdan"
    try:
        await call.message.edit_text(
            f"✅ {html.escape((m['title'] or '')[:60])} — {where} o'chirildi{note}.",
            parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await call.answer("O'chirildi")


@router.callback_query(F.data == "dl:x")
async def close_cb(call: types.CallbackQuery):
    if not await _admin_call(call):
        return
    try:
        await call.message.delete()
    except TelegramBadRequest:
        pass
    await call.answer()
