# handlers/admin_quality.py
"""/sifat: eski serial qismlarining sifati va hajmini Telegram'dan aniqlaydi,
oldin reklama so'zli nom tufayli bo'linib qolgan seriallarni birlashtiradi.

Bot kanal postini o'qiy olmaydi, shuning uchun har birini adminga ovozsiz
forward qiladi, fayl ma'lumotini oladi va nusxani darhol o'chiradi.
Yangi postlarda bu ma'lumot o'zi saqlanadi.
"""

from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command

from config import ADMIN_IDS
from db.series import (
    clean_series_names, episodes_without_file_info, set_episode_file,
)
from service.quality import quality_from_size

router = Router()
logger = logging.getLogger(__name__)

PAUSE_SEC = 1.0
_LOCK = asyncio.Lock()


async def _file_of(bot, chat_id: int, episode: dict) -> dict | None:
    for _ in range(3):
        try:
            copy = await bot.forward_message(
                chat_id=chat_id, from_chat_id=episode["channel_id"],
                message_id=episode["message_id"], disable_notification=True)
            break
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except TelegramAPIError as e:
            logger.warning("quality probe failed episode=%s: %s", episode["id"], e)
            return None
    else:
        return None
    try:
        await bot.delete_message(chat_id=chat_id, message_id=copy.message_id)
    except TelegramAPIError:
        logger.warning("could not delete probe copy episode=%s", episode["id"])
    f = copy.video or copy.document
    if f is None:
        return None
    from service.quality import parse_quality

    quality = parse_quality(copy.caption)
    if not quality and copy.video is not None:
        quality = quality_from_size(copy.video.width, copy.video.height)
    return {"quality": quality, "file_size": f.file_size,
            "file_unique_id": f.file_unique_id, "duration": getattr(f, "duration", None)}


async def fill_episode_files(bot, chat_id: int, episodes: list[dict]) -> tuple[int, int]:
    """(aniqlandi, aniqlanmadi)."""
    done = failed = 0
    for episode in episodes:
        info = await _file_of(bot, chat_id, episode)
        if info:
            await set_episode_file(episode["id"], **info)
            done += 1
        else:
            failed += 1
        await asyncio.sleep(PAUSE_SEC)
    return done, failed


@router.message(Command("sifat"), F.chat.type == "private")
async def quality_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    if _LOCK.locked():
        await message.answer("Sifatlar allaqachon aniqlanyapti.")
        return
    async with _LOCK:
        renamed = await clean_series_names()
        if renamed:
            lines = [f"• {old[:60]} → {new[:60]}" for old, new in renamed[:20]]
            await message.answer(
                "🧹 Serial nomlari tozalandi:\n" + "\n".join(lines), parse_mode=None)
        episodes = await episodes_without_file_info()
        if not episodes:
            await message.answer("Hamma qismlarning sifati ma'lum.")
            return
        await message.answer(
            f"🔍 {len(episodes)} ta post tekshirilmoqda. Har biri bir zumga ko'rinib "
            "o'chadi. Tugagach yozaman.")
        done, failed = await fill_episode_files(message.bot, message.chat.id, episodes)
        await message.answer(
            f"✅ Aniqlandi: {done}" + (f", ochilmadi: {failed}" if failed else ""))
