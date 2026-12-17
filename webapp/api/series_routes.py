"""Seriallar bo'limi (Mini App). Seriallar bepul: obuna so'ralmaydi,
faqat Telegram initData va ban tekshiriladi."""

from __future__ import annotations

import logging
import time

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from db.series import (
    delete_episode_by_post,
    get_episode,
    get_series_detail,
    list_series,
    search_series,
    series_cards,
)
from db.users import is_user_banned
from utils.copy import safe_copy_with_ttl
from webapp.api.dependencies import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter()

EPISODE_COOLDOWN_SEC = 5
EPISODE_TTL_SEC = 6 * 60 * 60
_LAST_SEND: dict[int, float] = {}
_LAST_SEND_MAX = 5000

_OPEN_BOT_HINT = (
    "Bot bilan shaxsiy chatni oching va /start bosing, keyin qayta urinib ko‘ring."
)


async def require_not_banned(user: dict = Depends(get_current_user)) -> int:
    user_id = int(user["id"])
    if await is_user_banned(user_id):
        raise HTTPException(status_code=403, detail="Sizga kirish cheklangan.")
    return user_id


@router.get("/api/series")
async def series_list(
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=24, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: int = Depends(require_not_banned),
):
    query = (q or "").strip()
    if query:
        found = await search_series(query, limit=limit)
        items = await series_cards([f["id"] for f in found])
        return {"items": items, "total": len(items), "limit": limit, "offset": 0}
    items, total = await list_series(offset=offset, limit=limit)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/api/series/{series_id}")
async def series_detail(series_id: int, user_id: int = Depends(require_not_banned)):
    detail = await get_series_detail(series_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Serial topilmadi.")
    return detail


def _cooldown(user_id: int) -> None:
    now = time.monotonic()
    if now - _LAST_SEND.get(user_id, 0.0) < EPISODE_COOLDOWN_SEC:
        raise HTTPException(status_code=429, detail="Biroz kuting va qayta urinib ko‘ring.")
    _LAST_SEND[user_id] = now
    if len(_LAST_SEND) > _LAST_SEND_MAX:
        for uid, ts in list(_LAST_SEND.items()):
            if now - ts >= EPISODE_COOLDOWN_SEC:
                _LAST_SEND.pop(uid, None)


@router.post("/api/episodes/{episode_id}/watch")
async def watch_episode(episode_id: int, request: Request,
                        user_id: int = Depends(require_not_banned)):
    episode = await get_episode(episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Qism topilmadi.")
    _cooldown(user_id)

    channel_id = int(episode["channel_id"])
    message_id = int(episode["message_id"])
    try:
        sent = await safe_copy_with_ttl(
            bot=request.app.state.bot,
            chat_id=user_id,
            from_chat_id=channel_id,
            message_id=message_id,
            ttl_sec=EPISODE_TTL_SEC,
            protect=True,
            disable_notification=True,
        )
    except TelegramForbiddenError:
        raise HTTPException(status_code=403, detail=_OPEN_BOT_HINT)
    except TelegramBadRequest as exc:
        if "chat not found" in str(exc).lower():
            raise HTTPException(status_code=403, detail=_OPEN_BOT_HINT)
        logger.exception("Failed to send episode: user=%s episode=%s", user_id, episode_id)
        raise HTTPException(status_code=502, detail="Telegram orqali qism yuborilmadi.")
    except TelegramAPIError:
        logger.exception("Failed to send episode: user=%s episode=%s", user_id, episode_id)
        raise HTTPException(status_code=502, detail="Telegram orqali qism yuborilmadi.")

    if not sent:
        try:
            await delete_episode_by_post(channel_id=channel_id, message_id=message_id)
        except Exception:
            logger.exception("Failed to delete missing episode: %s", episode_id)
        raise HTTPException(status_code=404, detail="Bu qism kanalda mavjud emas.")

    return {
        "status": "sent",
        "episode_id": episode_id,
        "message": "✅ Qism Telegram shaxsiy chatiga yuborildi. "
                   "6 soatdan keyin avtomatik o‘chiriladi.",
        "ttl_seconds": EPISODE_TTL_SEC,
    }
