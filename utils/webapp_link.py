"""Mini App havolalari: bot xabarlaridan aynan bitta kino oynasini ochish."""

from __future__ import annotations

from aiogram.types import WebAppInfo

from config import WEBAPP_URL


def movie_webapp(movie_id: int) -> WebAppInfo | None:
    """web_app tugmasi uchun; WEBAPP_URL berilmagan bo'lsa None (tugma chiqmaydi)."""
    if not WEBAPP_URL:
        return None
    return WebAppInfo(url=f"{WEBAPP_URL}/?movie={int(movie_id)}")
