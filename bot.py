
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import ErrorEvent

from config import TOKEN, CHANNEL_ID, DATABASE_URL
from db import init_db
from db.core import init_pool, get_pool

from utils.sub_notifier import run_sub_expiry_notifier
from utils.film_alerts import run_film_alerts
from utils.ttl import run_pending_deletes_loop
from utils.bot_commands import setup_bot_menu
from handlers.subscription_requests import router as subscription_requests_router
from handlers import admin_broadcast
from handlers.admin_subs import router as admin_subs_router
from handlers.admin import router as admin_router
from handlers.admin_kinds import router as admin_kinds_router
from handlers.admin_delete import router as admin_delete_router
from handlers.admin_posters import router as admin_posters_router
from handlers.admin_pending import router as admin_pending_router
from handlers.admin_quality import router as admin_quality_router
from handlers.admin_dedup import router as admin_dedup_router
from handlers.start import router as start_router
from handlers.access import router as access_router
from handlers.alerts import router as alerts_router
from handlers.feedback import router as feedback_router
from handlers.search import router as search_router
from handlers.channel import router as channel_router


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[
        logging.FileHandler("bot.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

logger = logging.getLogger(__name__)


async def main():
    bot = Bot(token=TOKEN)
    dp = Dispatcher()

    try:
        # PostgreSQL ulanish havzasini ishga tushirish
        await init_pool(dsn=DATABASE_URL, min_size=1, max_size=10)

        # Jadvallar va migratsiyalar
        await init_db()

        # Routerlarni ulash
        dp.include_router(admin_broadcast.router)
        dp.include_router(admin_subs_router)
        dp.include_router(admin_router)
        dp.include_router(admin_kinds_router)
        dp.include_router(admin_delete_router)
        dp.include_router(admin_posters_router)
        dp.include_router(admin_pending_router)
        dp.include_router(admin_quality_router)
        dp.include_router(admin_dedup_router)
        dp.include_router(start_router)
        dp.include_router(access_router)
        dp.include_router(subscription_requests_router)
        dp.include_router(alerts_router)
        dp.include_router(feedback_router)
        dp.include_router(search_router)
        dp.include_router(channel_router)

        @dp.errors()
        async def global_error_handler(event: ErrorEvent):
            logger.error(
                "Unhandled update error",
                exc_info=event.exception,
            )
            return True

        # Kanalga kirish huquqini tekshirish
        chat = await bot.get_chat(CHANNEL_ID)
        logger.info("Bot started. Kanal: %s (%s)", chat.title, chat.id)

        # "/" menyusi (buyruqlar) va bot tavsifi
        await setup_bot_menu(bot)

        # Obuna muddati tugashini kuzatish
        notifier_task = asyncio.create_task(
            run_sub_expiry_notifier(
                bot,
                admin_url="https://t.me/Mozcyberr",
                interval_sec=600,
            )
        )

        # Bazadagi kechiktirilgan o'chirishlar: darhol va har daqiqada
        deletes_task = asyncio.create_task(
            run_pending_deletes_loop(bot, interval_sec=60)
        )

        # Kuzatilayotgan janrlardagi yangi kinolar haqida xabar
        alerts_task = asyncio.create_task(run_film_alerts(bot))

        try:
            await dp.start_polling(bot)
        finally:
            notifier_task.cancel()
            deletes_task.cancel()
            alerts_task.cancel()
            await asyncio.gather(
                notifier_task, deletes_task, alerts_task, return_exceptions=True
            )

    finally:
        # PostgreSQL poolni yopish
        try:
            pool = get_pool()
            await pool.close()
        except RuntimeError:
            pass

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
