"""Seriallar bo'limi (Mini App). Seriallar bepul: obuna so'ralmaydi,
faqat Telegram initData va ban tekshiriladi."""

from __future__ import annotations

import logging
import time

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from config import ADMIN_IDS
from db.audit import auditj
from db.series import (
    SeriesNameTaken,
    delete_episode_by_post,
    delete_series,
    get_episode,
    get_series_detail,
    list_series,
    search_series,
    series_cards,
    series_poster_file_id,
    set_series_poster,
    update_series_info,
)
from db.users import is_user_banned
from utils.copy import safe_copy_with_ttl
from webapp.api.dependencies import get_current_user
from webapp.api.routes import MovieEditIn, poster_response, upload_poster_file_id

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


def require_admin(user: dict) -> int:
    user_id = int(user["id"])
    if user_id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Faqat admin uchun.")
    return user_id


@router.patch("/api/series/{series_id}")
async def admin_edit_series(
    series_id: int,
    payload: MovieEditIn,
    user: dict = Depends(get_current_user),
):
    """Faqat admin: serial nomi, tavsifi, yili, janrlari."""
    user_id = require_admin(user)
    changes = {k: getattr(payload, k) for k in payload.model_fields_set}
    if "title" in changes and not (changes["title"] or "").strip():
        raise HTTPException(status_code=422, detail="Nom bo'sh bo'lmasin.")
    if any(len(g) > 40 for g in changes.get("genres") or []):
        raise HTTPException(status_code=422, detail="Janr nomi juda uzun.")
    try:
        found = await update_series_info(series_id, **changes)
    except SeriesNameTaken as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not found:
        raise HTTPException(status_code=404, detail="Serial topilmadi.")
    await auditj(actor_id=user_id, action="series_edit", target_id=series_id, meta=changes)
    return {"ok": True, "series": await get_series_detail(series_id)}


@router.delete("/api/series/{series_id}")
async def admin_delete_series(
    series_id: int,
    user: dict = Depends(get_current_user),
):
    """Faqat admin: serialni botdan o'chiradi. Kanaldagi postlar qoladi."""
    user_id = require_admin(user)
    gone = await delete_series(series_id)
    if not gone:
        raise HTTPException(status_code=404, detail="Serial topilmadi.")
    await auditj(actor_id=user_id, action="series_delete", target_id=series_id, meta=gone)
    return {"ok": True}


@router.post("/api/series/{series_id}/poster")
async def admin_set_series_poster(
    series_id: int,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Faqat admin: rasm (raw body) serial posteri bo'ladi."""
    user_id = require_admin(user)
    detail = await get_series_detail(series_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Serial topilmadi.")
    file_id = await upload_poster_file_id(request, user_id, detail["name"])
    url = await set_series_poster(series_id, file_id)
    await auditj(actor_id=user_id, action="series_poster", target_id=series_id)
    return {"ok": True, "poster_url": url}


# <img> sarlavha yubora olmaydi, shuning uchun ochiq (kino posterlari kabi).
@router.get("/api/series-posters/{series_id}")
async def series_poster(series_id: int, request: Request):
    return await poster_response(request, ("series", series_id),
                                 await series_poster_file_id(series_id))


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
