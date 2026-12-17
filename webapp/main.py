import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram import Bot
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import TOKEN
from db.core import init_pool, get_pool
from db.migrations import init_db
from webapp.api.routes import router as api_router
from webapp.api.series_routes import router as series_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

# React production build (npm run build natijasi).
DIST_DIR = Path(
    os.getenv(
        "MINIAPP_DIST",
        Path(__file__).resolve().parent.parent / "miniapp" / "dist",
    )
).resolve()


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await init_pool(min_size=1, max_size=5)

    # Bot ham, API ham bir xil idempotent migratsiyani bajaradi. init_db()
    # pg_advisory_xact_lock ostida ishlaydi: ikkalasi bir vaqtda tursa,
    # ikkinchisi kutadi va keyin hech narsa o'zgartirmaydi. Shuning uchun
    # deploy tartibi muhim emas.
    try:
        await init_db()
    except BaseException:
        await pool.close()
        raise

    bot = Bot(token=TOKEN)
    app.state.bot = bot

    if not (DIST_DIR / "index.html").is_file():
        logger.warning("Mini App build topilmadi: %s", DIST_DIR)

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
    docs_url=None,       # productionda /docs ochiq turmasin
    redoc_url=None,
    openapi_url=None,
)

# 1) API yo'llari
app.include_router(api_router)
app.include_router(series_router)


@app.get("/health")
async def health_check():
    try:
        pool = get_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "ok", "database": "connected"}
    except Exception:
        logger.exception("Database health check failed")
        raise HTTPException(status_code=503, detail="Database unavailable")


# 2) React build: /assets/* fayllari
if (DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=DIST_DIR / "assets"),
        name="assets",
    )


# 3) Qolgan barcha yo'llar -> index.html (SPA). API yo'llari yuqorida
#    ro'yxatdan o'tgani uchun ular bu yerga tushmaydi.
@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found")

    # public/ dagi fayllar (favicon.svg, icons.svg)
    if full_path:
        candidate = (DIST_DIR / full_path).resolve()
        if candidate.is_file() and DIST_DIR in candidate.parents:
            return FileResponse(candidate)

    index = DIST_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=503, detail="Mini App build topilmadi")

    # index.html keshlanmasin: yangi deploy darhol ko'rinadi.
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
