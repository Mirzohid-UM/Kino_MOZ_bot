"""Kanalga yangi kino tushganda poster va ma'lumotni avtomatik topish.

0. Post matnidagi yil va janrlar saqlanadi (TMDB topilmasa ham katalogda chiqadi).
1. Shu kinoning boshqa sifatdagi postida ma'lumot bo'lsa - nusxa olinadi.
2. Aks holda TMDB'dan qidiriladi (scripts/fetch_tmdb_posters.py qoidalari):
   - ishonchli topilsa: darhol ulanadi, adminlarga posteri bilan xabar;
   - shubhali bo'lsa: "kutilmoqda", admin "✅ To'g'ri" yoki o'z rasmini yuboradi;
   - topilmasa: admin rasm yuboradi.
Hech qanday xato botni to'xtatmaydi.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os

from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.film_groups import merge_same_tmdb, separate_other_film
from db.movie_meta import (
    copy_from_sibling, film_for_meta, save_caption_meta, write_tmdb_row,
)

logger = logging.getLogger(__name__)

_TASKS: set[asyncio.Task] = set()


def _tmdb_credentials() -> tuple[str, str]:
    key = os.getenv("TMDB_API_KEY", "").strip()
    token = os.getenv("TMDB_READ_TOKEN", "").strip()
    if key and not token and (len(key) > 40 or key.startswith("eyJ")):
        key, token = "", key  # v4 token TMDB_API_KEY ga yozilgan
    return key, token


def schedule(bot, channel_id: int, message_id: int, *,
             year: int | None = None, genres: list[str] | None = None) -> None:
    """Fon vazifasi: kanal handlerini kutdirmaydi."""
    task = asyncio.create_task(
        run(bot, channel_id, message_id, year=year, genres=genres))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def admin_keyboard(movie_id: int, *, pending: bool):
    kb = InlineKeyboardBuilder()
    if pending:
        kb.button(text="✅ To'g'ri", callback_data=f"pm:ok:{movie_id}")
    kb.button(text="🖼 O'zim rasm yuklayman", callback_data=f"pm:up:{movie_id}")
    if pending:
        kb.button(text="✖️ Noto'g'ri", callback_data=f"pm:no:{movie_id}")
    kb.adjust(1)
    return kb.as_markup()


async def _notify(bot, text: str, movie_id: int, *, photo: str | None, pending: bool):
    markup = admin_keyboard(movie_id, pending=pending)
    for admin_id in ADMIN_IDS:
        try:
            if photo:
                await bot.send_photo(admin_id, photo, caption=text, parse_mode="HTML",
                                     reply_markup=markup)
            else:
                await bot.send_message(admin_id, text, parse_mode="HTML",
                                       reply_markup=markup)
        except Exception:
            logger.warning("poster notify failed admin=%s", admin_id, exc_info=True)


async def _tmdb_match(movie: dict):
    import aiohttp

    from scripts.fetch_tmdb_posters import TITLES_FILE, Tmdb, match_movie, metadata_row

    key, token = _tmdb_credentials()
    if not (key or token):
        raise RuntimeError("TMDB_API_KEY bot servisida berilmagan")
    titles = json.loads(TITLES_FILE.read_text(encoding="utf-8")) if TITLES_FILE.exists() else {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        api = Tmdb(s, api_key=key, token=token)
        m = await match_movie(api, movie, titles)
        if m.status == "none" or not (m.tmdb or {}).get("poster_path"):
            return m, None
        overview = await api.overview(int(m.tmdb["id"]))
        return m, metadata_row(m, overview)


async def run(bot, channel_id: int, message_id: int, *,
              year: int | None = None, genres: list[str] | None = None) -> None:
    try:
        movie = await film_for_meta(channel_id, message_id)
        if not movie or movie["kind"] != "film" or movie["has_meta"]:
            return
        # Nomi bir xil, lekin yili boshqa film (remeyk) alohida kartochka bo'ladi.
        await separate_other_film(movie["id"], year)
        if await copy_from_sibling(movie["id"], year):
            return
        await save_caption_meta(movie["id"], year, genres or [])
        movie["year"] = year

        title = html.escape((movie["title_raw"] or "")[:80])
        failed = False
        try:
            m, row = await _tmdb_match(movie)
        except (Exception, SystemExit):  # TMDB kaliti noto'g'ri bo'lsa SystemExit
            logger.warning("TMDB lookup failed for movie=%s", movie["id"], exc_info=True)
            m, row = None, None
            failed = True

        if row:
            await write_tmdb_row(row)
            found_year = row.get("release_year") or "?"
            if row["review_status"] == "approved":
                await merge_same_tmdb(movie["id"])
                text = (f"🖼 Poster ulandi: <b>{title}</b> ({found_year})\n"
                        "Noto'g'ri bo'lsa, o'zingiz rasm yuklang.")
                await _notify(bot, text, movie["id"], photo=row["poster_url"], pending=False)
            else:
                text = (f"🤔 Poster topildi, lekin ishonch past: <b>{title}</b>\n"
                        f"TMDB: {html.escape(str((m.tmdb or {}).get('title') or ''))} ({found_year})\n"
                        "To'g'rimi?")
                await _notify(bot, text, movie["id"], photo=row["poster_url"], pending=True)
            return

        # "Topilmadi" va "qidirib bo'lmadi" (kalit yo'q / TMDB xatosi) - boshqa narsa.
        reason = ("⚠️ TMDB ishlamadi (kalit yoki ulanish, logga qarang)" if failed
                  else "🖼 Poster topilmadi")
        text = (f"{reason}: <b>{title}</b>\n"
                "Rasm yuklash uchun tugmani bosing.")
        await _notify(bot, text, movie["id"], photo=None, pending=False)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("auto metadata failed channel=%s msg=%s", channel_id, message_id)
