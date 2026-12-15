# handlers/admin_posters.py
"""Poster: TMDB taklifini tasdiqlash yoki admin o'zi rasm yuklaydi.

    pm:ok:<id>   - TMDB topgan poster to'g'ri (approved)
    pm:no:<id>   - noto'g'ri (rejected), keyin rasm so'raladi
    pm:up:<id>   - admin rasm yuboradi (keyingi rasm shu kinoga poster bo'ladi)
    /poster nom  - istalgan kinoga qo'lda poster qo'yish
"""

from __future__ import annotations

import html
import logging
import time

from aiogram import F, Router, types
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.admin_delete import find_movies, get_movie
from db.film_groups import merge_same_tmdb
from db.movie_meta import review_meta, set_manual_poster

router = Router()
logger = logging.getLogger(__name__)

PHOTO_WAIT_SEC = 600


class PosterForm(StatesGroup):
    photo = State()


async def _ask_photo(call: types.CallbackQuery, state: FSMContext, movie_id: int):
    m = await get_movie(movie_id)
    if not m:
        await call.answer("Kino topilmadi.", show_alert=True)
        return
    await state.set_state(PosterForm.photo)
    await state.update_data(movie_id=movie_id, since=int(time.time()))
    await call.message.answer(
        f"🖼 <b>{html.escape((m['title'] or '')[:80])}</b> uchun rasm yuboring "
        "(oddiy rasm, fayl emas).\nBekor qilish: /bekor",
        parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data.startswith("pm:"))
async def poster_cb(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer()
        return
    _, action, movie_id = call.data.split(":")
    movie_id = int(movie_id)

    if action == "up":
        await _ask_photo(call, state, movie_id)
        return

    status = "approved" if action == "ok" else "rejected"
    if not await review_meta(movie_id, status, call.from_user.id):
        await call.answer("Bu kinoda TMDB taklifi yo'q.", show_alert=True)
        return
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if status == "approved":
        await merge_same_tmdb(movie_id)
        await call.answer("✅ Poster tasdiqlandi")
        return
    await call.answer("Rad etildi")
    await _ask_photo(call, state, movie_id)


@router.message(StateFilter(PosterForm.photo), F.chat.type == "private")
async def poster_photo(message: types.Message, state: FSMContext):
    data = await state.get_data()
    if message.from_user.id not in ADMIN_IDS:
        raise SkipHandler()
    if message.text and message.text.startswith("/"):
        await state.clear()
        if message.text.split()[0] in ("/cancel", "/bekor"):
            await message.answer("Bekor qilindi.")
            return
        raise SkipHandler()
    if int(time.time()) - int(data.get("since", 0)) > PHOTO_WAIT_SEC:
        await state.clear()
        raise SkipHandler()  # eskirgan: oddiy xabar sifatida ishlansin
    if not message.photo:
        await message.answer("Rasm yuboring (oddiy rasm). Bekor qilish: /bekor")
        return

    file_id = message.photo[-1].file_id  # eng katta o'lcham
    ids = await set_manual_poster(int(data["movie_id"]), file_id, message.from_user.id)
    await state.clear()
    extra = f" ({len(ids)} ta sifatiga)" if len(ids) > 1 else ""
    await message.answer(f"✅ Poster qo'yildi{extra}. Mini App'da ko'rinadi.")


@router.message(Command("poster"), F.chat.type == "private")
async def poster_command(message: types.Message, command: CommandObject):
    if message.from_user.id not in ADMIN_IDS:
        return
    arg = (command.args or "").strip()
    if not arg:
        await message.answer("🖼 Qo'lda poster: <code>/poster kino nomi</code>",
                             parse_mode="HTML")
        return
    movies = [m for m in await find_movies(arg, limit=10) if m["kind"] == "film"]
    if not movies:
        await message.answer("Hech narsa topilmadi.")
        return
    kb = InlineKeyboardBuilder()
    lines = []
    for n, m in enumerate(movies, 1):
        lines.append(f"{n}. {html.escape((m['title'] or '')[:60])} · post #{m['message_id']}")
        kb.button(text=f"🖼 {n}", callback_data=f"pm:up:{m['id']}")
    kb.adjust(5)
    await message.answer("Qaysi kinoga poster qo'yamiz?\n\n" + "\n".join(lines),
                         reply_markup=kb.as_markup())
