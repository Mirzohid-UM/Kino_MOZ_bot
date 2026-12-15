"""Yangi kino xabarlarini yuboradigan fon jarayoni (faqat bot ishga tushiradi)."""

from __future__ import annotations

import asyncio
import html
import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.alerts import claim_alerts, due_users, enqueue_new_films
from db.broadcast import set_user_blocked
from utils.webapp_link import movie_webapp

logger = logging.getLogger(__name__)

SEND_GAP_SEC = 0.05   # ~20 xabar/soniya, Telegram chegarasi 30
MAX_LISTED = 10
MAX_BUTTONS = 5


def alert_text(films: list[dict]) -> str:
    lines = [
        f"🎬 <b>{html.escape(f['title'] or '')}</b> — {html.escape(', '.join(f['genres'][:3]))}"
        for f in films[:MAX_LISTED]
    ]
    if len(films) > MAX_LISTED:
        lines.append(f"… va yana {len(films) - MAX_LISTED} ta")
    return "🆕 Siz kuzatayotgan janrlarda yangi kino:\n\n" + "\n".join(lines)


def alert_kb(films: list[dict]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for f in films[:MAX_BUTTONS]:
        if app := movie_webapp(f["id"]):
            kb.button(text=f"▶️ {(f['title'] or '')[:40]}", web_app=app)
    kb.button(text="🔕 Xabarlarni o‘chirish", callback_data="al:off")
    kb.adjust(1)
    return kb.as_markup()


async def _send(bot: Bot, user_id: int, films: list[dict]) -> bool:
    for attempt in range(3):
        try:
            await bot.send_message(user_id, alert_text(films), reply_markup=alert_kb(films),
                                   parse_mode="HTML")
            return True
        except TelegramRetryAfter as e:
            logger.warning("film alerts: rate limited, waiting %ss", e.retry_after)
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await set_user_blocked(user_id)
            return False
        except TelegramBadRequest as e:
            if "chat not found" in str(e).lower():
                await set_user_blocked(user_id)   # botni hali ochmagan; /start tiklaydi
            else:
                logger.warning("film alert rejected user=%s: %s", user_id, e)
            return False
        except TelegramAPIError as e:
            logger.warning("film alert failed user=%s: %s", user_id, e)
            return False
    return False


async def send_due_alerts(bot: Bot) -> int:
    """Bir aylanish: yangi filmlarni navbatga qo'yadi va xabarlarni yuboradi."""
    await enqueue_new_films()
    sent = 0
    for user_id in await due_users():
        films = await claim_alerts(user_id)
        if not films:
            continue
        sent += await _send(bot, user_id, films)
        await asyncio.sleep(SEND_GAP_SEC)
    return sent


async def run_film_alerts(bot: Bot, interval_sec: int = 120) -> None:
    while True:
        try:
            if sent := await send_due_alerts(bot):
                logger.info("film alerts sent: %s", sent)
        except Exception:
            logger.exception("film alerts loop error")
        await asyncio.sleep(interval_sec)
