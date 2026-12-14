from contextlib import asynccontextmanager
import logging
from webapp.api.routes import router as api_router
from fastapi import FastAPI, HTTPException
from aiogram import Bot
from config import TOKEN
from db.core import init_pool, get_pool

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await init_pool(
        min_size=1,
        max_size=5,
    )

    bot = Bot(token=TOKEN)
    app.state.bot = bot

    logger.info("Kino MOZ API started")

    try:
        yield
    finally:
        await bot.session.close()
        await pool.close()
        logger.info("Kino MOZ API stopped")


app = FastAPI(
    title="Kino MOZ API",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(api_router)

@app.get("/health")
async def health_check():
    try:
        pool = get_pool()

        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")

        return {
            "status": "ok",
            "database": "connected",
        }

    except Exception:
        logger.exception("Database health check failed")
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        )
