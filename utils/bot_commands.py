"""Bot menyusi: "/" bosilganda chiqadigan buyruqlar va bot tavsifi.

Bot ishga tushganda bir marta chaqiriladi. Xato bo'lsa ham bot to'xtamaydi.
"""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
)

from config import ADMIN_IDS

logger = logging.getLogger(__name__)

USER_COMMANDS = [
    BotCommand(command="start", description="Botni ishga tushirish"),
    BotCommand(command="obuna", description="Obunam holati"),
    BotCommand(command="help", description="Yordam"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="admin", description="Admin panel"),
    BotCommand(command="kinds", description="Film / serial / junk ko'rib chiqish"),
    BotCommand(command="del", description="Kino o'chirish: /del nomi"),
    BotCommand(command="poster", description="Kinoga poster qo'yish: /poster nomi"),
    BotCommand(command="pending", description="Tasdiq kutayotgan posterlarni ko'rish"),
    BotCommand(command="comments", description="Tasdiq kutayotgan fikrlar"),
    BotCommand(command="kinodel", description="Takror kinolarni tekshirib o'chirish"),
    BotCommand(command="serialdel", description="Takror serial qismlarini o'chirish"),
    BotCommand(command="sifat", description="Serial nomlari va sifatlarini tartiblash"),
    BotCommand(command="subs", description="Faol obunachilar"),
    BotCommand(command="grant", description="Obuna berish: /grant ID kun"),
    BotCommand(command="extend", description="Obunani uzaytirish: /extend ID kun"),
    BotCommand(command="ban", description="Ban qilish: /ban ID"),
    BotCommand(command="unban", description="Bandan chiqarish: /unban ID"),
    BotCommand(command="post", description="Hammaga post (reply qilib)"),
    BotCommand(command="postobuna", description="Obunachilarga post (reply qilib)"),
    BotCommand(command="postbezobuna", description="Obunasizlarga post (reply qilib)"),
    BotCommand(command="cancel", description="Broadcast'ni bekor qilish"),
]

# Botni birinchi marta ochgan foydalanuvchi "Start" bosishdan oldin ko'radi.
BOT_DESCRIPTION = (
    "🎬 Kino MOZ — Telegram ichida kino topib beradigan bot.\n\n"
    "Kino nomini yozing, bot uni kanaldan topib yuboradi. "
    "Nomni biroz xato yozsangiz ham topishga harakat qiladi.\n\n"
    "Boshlash uchun «Start» tugmasini bosing."
)

# Bot profilida va ulashilganda ko'rinadigan qisqa matn (120 belgigacha).
BOT_SHORT_DESCRIPTION = "🎬 Kino nomini yozing, topib beraman."


async def setup_bot_menu(bot: Bot) -> None:
    try:
        await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
    except Exception:
        logger.exception("set_my_commands (default) failed")

    for admin_id in ADMIN_IDS:
        try:
            await bot.set_my_commands(
                ADMIN_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:
            # Admin botni hali ochmagan bo'lsa "chat not found" bo'ladi.
            logger.warning("set_my_commands for admin %s failed", admin_id)

    try:
        current = await bot.get_my_description()
        if (current.description or "") != BOT_DESCRIPTION:
            await bot.set_my_description(description=BOT_DESCRIPTION)
    except Exception:
        logger.exception("set_my_description failed")

    try:
        current = await bot.get_my_short_description()
        if (current.short_description or "") != BOT_SHORT_DESCRIPTION:
            await bot.set_my_short_description(
                short_description=BOT_SHORT_DESCRIPTION
            )
    except Exception:
        logger.exception("set_my_short_description failed")
