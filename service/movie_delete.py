"""Kinoni kanaldan (ixtiyoriy) va bot bazasidan o'chirish: bot va Mini App uchun umumiy."""

from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from db.admin_delete import delete_movie
from utils.search_cache import SEARCH_CACHE

logger = logging.getLogger(__name__)

_GONE = ("message to delete not found", "message_id_invalid")


class ChannelDeleteError(Exception):
    """Kanaldagi post o'chmadi: bazadagi yozuv saqlanib qoladi."""


async def remove_movie(bot, movie: dict, *, actor_id: int, from_channel: bool) -> bool:
    """O'chiradi. Qaytaradi: post kanalda allaqachon yo'q edimi."""
    already_gone = False
    if from_channel:
        try:
            await bot.delete_message(chat_id=movie["channel_id"],
                                     message_id=movie["message_id"])
        except TelegramBadRequest as e:
            if not any(s in str(e).lower() for s in _GONE):
                raise ChannelDeleteError(str(e)[:150]) from e
            already_gone = True
        except TelegramAPIError as e:
            raise ChannelDeleteError(str(e)[:150]) from e

    await delete_movie(movie, actor_id=actor_id, from_channel=from_channel)
    SEARCH_CACHE.clear()
    logger.info("movie deleted by admin=%s id=%s channel=%s", actor_id, movie["id"],
                from_channel)
    return already_gone
