import logging
import time
from typing import Annotated

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from fastapi import (
    APIRouter,
    Depends,
    Request,
    HTTPException,
    Query,
    Response,
)

from webapp.api.dependencies import get_current_user

from db.users import upsert_user_profile, is_user_banned
from db.access import get_access_info
from db.movies import delete_movie_by_message_id
from db.catalog import (
    get_catalog_movies,
    search_catalog_movies,
    get_catalog_movie,
    get_movie_source,
    get_movie_variants,
    get_catalog_facets,
)
from db.feedback import (
    CommentRejected,
    approved_comments,
    comment_film_key,
    film_key_of,
    delete_comment,
    my_comment,
    my_rating,
    pin_comment,
    rating_summary,
    ratings_for_movies,
    reply_comment,
    save_comment,
    set_rating,
)
from pydantic import BaseModel, Field

from service.subscription_request_service import (
    get_request_status,
    submit_request,
    format_duration,
    after_admin_notify_failed,
)

from service.subscription_request_notifications import (
    notify_request_admins,
)

from utils.copy import safe_copy_with_ttl
from config import ADMIN_IDS
from db.admin_delete import get_movie as get_movie_row
from db.movie_meta import poster_file_id, set_manual_poster
from db.catalog import CATEGORIES, get_new_movies, get_winter_movies
from db.recommend import random_films, recommend, record_watch, top_films
from db.alerts import get_alert_settings, save_alert_settings
from service.caption_meta import GENRES_UZ
from db.watch_later import ListFull, is_saved, remove_from_later, save_for_later, saved_movies
from service.movie_delete import ChannelDeleteError, remove_movie


logger = logging.getLogger(__name__)
router = APIRouter()

WATCH_COOLDOWN_SEC = 10
_LAST_WATCH: dict[int, float] = {}
_LAST_WATCH_MAX = 5000

_OPEN_BOT_HINT = (
    "Bot bilan shaxsiy chatni oching va "
    "/start buyrug‘ini yuboring."
)



@router.get("/api/me")
async def get_me(user: dict = Depends(get_current_user)):
    user_id = int(user["id"])

    await upsert_user_profile(
        user_id,
        user.get("username"),
        " ".join(
            part for part in [
                user.get("first_name"),
                user.get("last_name"),
            ]
            if part
        ) or None,
    )

    info = await get_access_info(user_id)
    request_status = await get_request_status(user_id)

    pending = request_status["pending"]

    return {
        "user": {
            "id": user_id,
            "first_name": user.get("first_name"),
            "username": user.get("username"),
            "is_admin": user_id in ADMIN_IDS,
        },
        "subscription": {
            "active": bool(info and info["is_active"]),
            "expires_at": (
                int(info["expires_at"]) if info else None
            ),
            "remaining_seconds": (
                int(info["remaining"]) if info else 0
            ),
        },
        "request": {
            "pending": bool(pending),
            "request_id": pending["id"] if pending else None,
            "request_type": (
                pending["request_type"] if pending else None
            ),
            "waiting": request_status["waiting"],
            "wait_remaining": request_status["wait_remaining"],
            "cooldown": request_status["cooldown"],
            "cooldown_remaining": request_status["cooldown_remaining"],
        },
    }

@router.post("/api/subscription/request")
async def request_subscription(
    request: Request,
    user: dict = Depends(get_current_user),
):
    user_id = int(user["id"])

    first_name = user.get("first_name") or ""
    last_name = user.get("last_name") or ""
    full_name = " ".join(
        part for part in (first_name, last_name) if part
    ) or "Obunachi"

    # Foydalanuvchi profilini yangilash
    await upsert_user_profile(
        user_id,
        user.get("username"),
        full_name,
    )

    if await is_user_banned(user_id):
        raise HTTPException(
            status_code=403,
            detail="Siz admin tomonidan bloklangansiz.",
        )

    # Mini App'dan faqat yangi obuna so'rovi yuboriladi.
    result = await submit_request(
        user_id=user_id,
        request_type="new",
    )

    status = result["status"]

    if status == "wrong_request_type":
        return {
            "status": "wrong_request_type",
            "expected": result["expected_request_type"],
            "message": result["message"],
        }

    if status == "cooldown":
        return {
            "status": "cooldown",
            "remaining": result["remaining"],
            "message": (
                "So‘rov yuborish vaqtincha cheklangan. "
                f"{format_duration(result['remaining'])} dan keyin urinib ko‘ring."
            ),
        }

    if status == "pending_wait":
        return {
            "status": "pending",
            "remaining": result["remaining"],
            "message": (
                "So‘rovingiz adminlar ko‘rib chiqishida. "
                f"Qayta eslatish uchun "
                f"{format_duration(result['remaining'])} kuting."
            ),
        }

    if status == "pending_other_type":
        return {
            "status": "pending",
            "message": "Sizda boshqa turdagi ochiq so‘rov mavjud.",
        }

    if status not in ("created", "retry_pending"):
        raise HTTPException(
            status_code=400,
            detail="So‘rovni yaratib bo‘lmadi.",
        )

    request_id = int(result["request_id"])

    sent_count = await notify_request_admins(
        request.app.state.bot,
        request_id=request_id,
        user_id=user_id,
        full_name=full_name,
        username=user.get("username"),
        request_type=result.get("request_type", "new"),
        is_retry=(status == "retry_pending"),
    )

    if sent_count == 0:
        try:
            await after_admin_notify_failed(user_id)
        except Exception:
            logger.exception("clear_request_wait failed: user=%s", user_id)
        return {
            "status": "notification_failed",
            "message": (
                "Adminlarga xabar yuborilmadi. "
                "Keyinroq qayta urinib ko‘ring."
            ),
        }

    return {
        "status": "submitted" if status == "created" else "reminded",
        "request_id": request_id,
        "message": (
            "✅ Ruxsat so‘rovingiz adminlarga yuborildi. "
            "Admin javobini kuting."
            if status == "created"
            else "🔔 So‘rovingiz adminlarga qayta eslatildi."
        ),
    }
async def require_active_subscription(user_id: int):
    info = await get_access_info(user_id)

    if not info or not info["is_active"]:
        raise HTTPException(
            status_code=403,
            detail="Kino katalogidan foydalanish uchun faol obuna kerak.",
        )


async def _with_ratings(items: list[dict]) -> list[dict]:
    ratings = await ratings_for_movies([int(i["id"]) for i in items])
    for item in items:
        r = ratings.get(int(item["id"])) or {}
        item["rating_avg"] = r.get("avg")
        item["rating_count"] = r.get("count", 0)
    return items


@router.get("/api/movies")
async def catalog_movies(
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=24, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=100000),
    genre: str | None = Query(default=None, max_length=40),
    decade: int | None = Query(default=None, ge=1880, le=2200),
    category: Annotated[str | None, Query(max_length=20)] = None,
    year: Annotated[int | None, Query(ge=1880, le=2200)] = None,
    user: dict = Depends(get_current_user),
):
    user_id = int(user["id"])

    await require_active_subscription(user_id)

    if category and category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Noma'lum bo'lim.")

    if q and q.strip():
        items = await search_catalog_movies(
            query=q.strip(),
            limit=limit,
            genre=genre,
            decade=decade,
            category=category,
            year=year,
        )
    else:
        items = await get_catalog_movies(
            limit=limit,
            offset=offset,
            genre=genre,
            decade=decade,
            category=category,
            year=year,
        )

    await _with_ratings(items)

    return {
        "items": items,
        "limit": limit,
        "offset": offset,
    }
@router.delete("/api/movies/{movie_id}")
async def admin_delete_movie(
    movie_id: int,
    request: Request,
    channel: bool = Query(default=False),
    user: dict = Depends(get_current_user),
):
    """Faqat admin: kinoni bot bazasidan (channel=true bo'lsa kanaldan ham) o'chiradi."""
    user_id = int(user["id"])
    if user_id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Faqat admin uchun.")
    movie = await get_movie_row(movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Kino topilmadi.")
    try:
        gone = await remove_movie(request.app.state.bot, movie, actor_id=user_id,
                                  from_channel=channel)
    except ChannelDeleteError as e:
        raise HTTPException(status_code=502,
                            detail=f"Kanaldan o'chmadi: {e}") from e
    return {"ok": True, "channel_already_gone": gone}


class MovieEditIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    release_year: int | None = Field(default=None, ge=1888, le=2100)
    genres: list[str] | None = Field(default=None, max_length=6)


@router.patch("/api/movies/{movie_id}")
async def admin_edit_movie(
    movie_id: int,
    payload: MovieEditIn,
    user: dict = Depends(get_current_user),
):
    """Faqat admin: nom, tavsif, yil, janr (kinoning hamma sifatlariga)."""
    from db.movie_meta import update_movie_info
    from utils.search_cache import SEARCH_CACHE

    user_id = int(user["id"])
    if user_id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Faqat admin uchun.")
    if not await get_movie_row(movie_id):
        raise HTTPException(status_code=404, detail="Kino topilmadi.")

    changes = {k: getattr(payload, k) for k in payload.model_fields_set}
    if "title" in changes and not (changes["title"] or "").strip():
        raise HTTPException(status_code=422, detail="Nom bo'sh bo'lmasin.")
    if any(len(g) > 40 for g in changes.get("genres") or []):
        raise HTTPException(status_code=422, detail="Janr nomi juda uzun.")
    try:
        ids = await update_movie_info(movie_id, actor_id=user_id, **changes)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    SEARCH_CACHE.clear()
    return {"ok": True, "ids": ids, "movie": await get_catalog_movie(movie_id)}


POSTER_MAX_BYTES = 5 * 1024 * 1024
_IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"RIFF")  # jpeg, png, webp


async def upload_poster_file_id(request: Request, user_id: int, title: str | None) -> str:
    """So'rov tanasidagi rasmni adminning bot chatiga yuborib, file_id qaytaradi."""
    from aiogram.types import BufferedInputFile

    data = await request.body()
    if not data or len(data) > POSTER_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Rasm 5 MB dan oshmasin.")
    if not data.startswith(_IMAGE_MAGIC):
        raise HTTPException(status_code=415, detail="Faqat JPG, PNG yoki WEBP rasm.")

    try:
        msg = await request.app.state.bot.send_photo(
            chat_id=user_id,
            photo=BufferedInputFile(data, filename="poster.jpg"),
            caption=f"🖼 Poster yangilandi: {(title or '')[:80]}",
            disable_notification=True,
        )
    except TelegramAPIError as e:
        logger.warning("poster upload failed: %s", e)
        raise HTTPException(status_code=502,
                            detail="Rasm Telegram'ga yuklanmadi. Botga /start bosilganmi?") from e
    return msg.photo[-1].file_id


@router.post("/api/movies/{movie_id}/poster")
async def admin_set_poster(
    movie_id: int,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Faqat admin: rasm (raw body) kino posteri bo'ladi, hamma sifatlariga.

    Rasm adminning bot chatiga ovozsiz yuboriladi: Telegram file_id olinadi
    va /api/posters/<id> orqali ko'rsatiladi.
    """
    user_id = int(user["id"])
    if user_id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Faqat admin uchun.")
    movie = await get_movie_row(movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Kino topilmadi.")

    file_id = await upload_poster_file_id(request, user_id, movie["title"])
    ids = await set_manual_poster(movie_id, file_id, user_id)
    for mid in ids:
        _POSTER_CACHE.pop(mid, None)
    meta = await get_catalog_movie(movie_id)
    return {"ok": True, "poster_url": (meta or {}).get("poster_url"), "ids": ids}


@router.get("/api/catalog/new")
async def catalog_new(user: dict = Depends(get_current_user)):
    await require_active_subscription(int(user["id"]))
    return {"items": await _with_ratings(await get_new_movies(10))}


@router.get("/api/catalog/winter")
async def catalog_winter(user: dict = Depends(get_current_user)):
    await require_active_subscription(int(user["id"]))
    return {"items": await _with_ratings(await get_winter_movies())}


TOP_PERIODS = {"day": 86400, "week": 7 * 86400, "month": 30 * 86400}


@router.get("/api/catalog/top")
async def catalog_top(period: str = "week", user: dict = Depends(get_current_user)):
    """Top-10: kun, hafta yoki oy ichida eng ko'p ko'rilgan filmlar."""
    await require_active_subscription(int(user["id"]))
    seconds = TOP_PERIODS.get(period)
    if seconds is None:
        raise HTTPException(status_code=400, detail="Noma'lum davr.")
    items = await top_films(int(time.time()) - seconds, 10)
    return {"items": await _with_ratings(items), "period": period}


@router.get("/api/catalog/random")
async def catalog_random(user: dict = Depends(get_current_user)):
    """Tasodifiy kino tugmasi uchun bitta film."""
    await require_active_subscription(int(user["id"]))
    return {"items": await _with_ratings(await random_films(1))}


@router.get("/api/catalog/recommended")
async def catalog_recommended(user: dict = Depends(get_current_user)):
    """Ko'rgan yoki baholagan kinolari bo'yicha; tarix yo'q bo'lsa bo'sh."""
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    items, basis = await recommend(user_id)
    return {"items": await _with_ratings(items), "basis": basis}


class AlertsIn(BaseModel):
    enabled: bool
    genres: list[str] = Field(max_length=40)


async def _known_genres() -> list[str]:
    """Katalogdagi janrlar (ko'pi birinchi), keyin hali kinosi yo'qlari."""
    used = [g["name"] for g in (await get_catalog_facets())["genres"]]
    return used + sorted(set(GENRES_UZ.values()) - set(used))


@router.get("/api/alerts")
async def alerts_get(user: dict = Depends(get_current_user)):
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    return {**await get_alert_settings(user_id), "available": await _known_genres()}


@router.put("/api/alerts")
async def alerts_save(body: AlertsIn, user: dict = Depends(get_current_user)):
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    current = await get_alert_settings(user_id)
    # Oldin tanlangan janr katalogdan yo'qolgan bo'lsa ham saqlanaveradi.
    allowed = {*await _known_genres(), *current["genres"]}
    genres = sorted(set(body.genres))
    if not allowed.issuperset(genres):
        raise HTTPException(status_code=422, detail="Noma’lum janr.")
    await save_alert_settings(user_id, body.enabled, genres)
    return await get_alert_settings(user_id)


@router.get("/api/watch-later")
async def watch_later_list(user: dict = Depends(get_current_user)):
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    return {"items": await _with_ratings(await saved_movies(user_id))}


async def _film_key_or_404(user_id: int, movie_id: int) -> str:
    await require_active_subscription(user_id)
    key = await film_key_of(movie_id)
    if not key:
        raise HTTPException(status_code=404, detail="Kino topilmadi.")
    return key


@router.put("/api/movies/{movie_id}/watch-later")
async def watch_later_add(movie_id: int, user: dict = Depends(get_current_user)):
    user_id = int(user["id"])
    try:
        await save_for_later(user_id, await _film_key_or_404(user_id, movie_id))
    except ListFull as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"in_watch_later": True}


@router.delete("/api/movies/{movie_id}/watch-later")
async def watch_later_remove(movie_id: int, user: dict = Depends(get_current_user)):
    user_id = int(user["id"])
    await remove_from_later(user_id, await _film_key_or_404(user_id, movie_id))
    return {"in_watch_later": False}


# Admin qo'lda yuklagan poster (Telegram'dagi rasm). <img> sarlavha
# yubora olmaydi, shuning uchun ochiq; bot tokeni tashqariga chiqmaydi.
_POSTER_CACHE: dict[object, tuple[str, bytes]] = {}
_POSTER_CACHE_MAX = 300


@router.get("/api/posters/{movie_id}")
async def manual_poster(movie_id: int, request: Request):
    return await poster_response(request, movie_id, await poster_file_id(movie_id))


async def poster_response(request: Request, key: object, file_id: str | None) -> Response:
    """Telegram'dagi rasmni (keshlab) qaytaradi."""
    if not file_id:
        raise HTTPException(status_code=404, detail="Poster yo'q.")
    cached = _POSTER_CACHE.get(key)
    if cached and cached[0] == file_id:
        data = cached[1]
    else:
        bot = request.app.state.bot
        try:
            f = await bot.get_file(file_id)
            buf = await bot.download_file(f.file_path)
        except TelegramAPIError as e:
            logger.warning("poster download failed %s: %s", key, e)
            raise HTTPException(status_code=502, detail="Poster olinmadi.") from e
        data = buf.read()
        if len(_POSTER_CACHE) >= _POSTER_CACHE_MAX:
            _POSTER_CACHE.pop(next(iter(_POSTER_CACHE)))
        _POSTER_CACHE[key] = (file_id, data)
    return Response(content=data, media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=604800"})


@router.get("/api/catalog/facets")
async def catalog_facets(
    category: Annotated[str | None, Query(max_length=20)] = None,
    user: dict = Depends(get_current_user),
):
    await require_active_subscription(int(user["id"]))
    if category is not None and category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Noma'lum bo'lim.")
    return await get_catalog_facets(category)


@router.post("/api/movies/{movie_id}/watch")
async def watch_movie(
    movie_id: int,
    request: Request,
    user: dict = Depends(get_current_user),
):
    user_id = int(user["id"])

    # Obunani avval tekshiramiz: aks holda obunasiz foydalanuvchi qayta
    # bossa, 403 o'rniga chalg'ituvchi 429 olardi.
    await require_active_subscription(user_id)

    # Oddiy cheklov: bitta foydalanuvchi 10 soniyada 1 ta kino.
    now = time.monotonic()
    if now - _LAST_WATCH.get(user_id, 0.0) < WATCH_COOLDOWN_SEC:
        raise HTTPException(
            status_code=429,
            detail="Biroz kuting va qayta urinib ko‘ring.",
        )
    _LAST_WATCH[user_id] = now
    if len(_LAST_WATCH) > _LAST_WATCH_MAX:
        # Eski yozuvlarni tozalaymiz, aks holda lug'at cheksiz o'sadi.
        for uid, ts in list(_LAST_WATCH.items()):
            if now - ts >= WATCH_COOLDOWN_SEC:
                _LAST_WATCH.pop(uid, None)

    # Kino manbasini bazadan olish
    source = await get_movie_source(movie_id)

    if not source:
        raise HTTPException(
            status_code=404,
            detail="Kino topilmadi.",
        )

    channel_id = int(source["channel_id"])
    message_id = int(source["message_id"])

    try:
        sent = await safe_copy_with_ttl(
            bot=request.app.state.bot,
            chat_id=user_id,
            from_chat_id=channel_id,
            message_id=message_id,
            ttl_sec=6 * 60 * 60,
            protect=True,
            disable_notification=True,
        )

    except TelegramForbiddenError:
        raise HTTPException(
            status_code=403,
            detail=_OPEN_BOT_HINT,
        )

    except TelegramBadRequest as exc:
        # Foydalanuvchi botni hali ochmagan: Telegram "chat not found" deydi.
        if "chat not found" not in str(exc).lower():
            logger.exception(
                "Failed to send movie: user=%s movie=%s",
                user_id,
                movie_id,
            )
            raise HTTPException(
                status_code=502,
                detail="Telegram orqali kino yuborilmadi.",
            )
        raise HTTPException(
            status_code=403,
            detail=_OPEN_BOT_HINT,
        )

    except TelegramAPIError:
        logger.exception(
            "Failed to send movie: user=%s movie=%s",
            user_id,
            movie_id,
        )
        raise HTTPException(
            status_code=502,
            detail="Telegram orqali kino yuborilmadi.",
        )

    if not sent:
        try:
            await delete_movie_by_message_id(
                message_id=message_id,
                channel_id=channel_id,
            )
        except Exception:
            logger.exception(
                "Failed to delete missing movie: %s",
                movie_id,
            )

        raise HTTPException(
            status_code=404,
            detail="Bu kino manba kanalda mavjud emas.",
        )

    try:
        await record_watch(user_id, movie_id)
    except Exception:
        logger.exception("watch event failed: user=%s movie=%s", user_id, movie_id)

    return {
        "status": "sent",
        "movie_id": movie_id,
        "message": (
            "✅ Kino Telegram shaxsiy chatiga yuborildi. "
            "6 soatdan keyin avtomatik o‘chiriladi."
        ),
        "ttl_seconds": 21600,
    }


@router.get("/api/movies/{movie_id}")
async def catalog_movie_detail(
    movie_id: int,
    user: dict = Depends(get_current_user),
):
    await require_active_subscription(int(user["id"]))

    movie = await get_catalog_movie(movie_id)

    if not movie:
        raise HTTPException(
            status_code=404,
            detail="Kino topilmadi.",
        )

    movie["variants"] = await get_movie_variants(movie_id)
    fk = await film_key_of(movie_id)
    if fk:
        summary = (await rating_summary([fk])).get(fk) or {}
        movie["rating_avg"] = summary.get("avg")
        movie["rating_count"] = summary.get("count", 0)
        movie["my_rating"] = await my_rating(int(user["id"]), fk)
        movie["in_watch_later"] = await is_saved(int(user["id"]), fk)
        mine = await my_comment(int(user["id"]), fk)
        movie["my_comment"] = mine and {"text": mine["text"], "status": mine["status"]}
        movie["comments"] = [_public_comment(c, int(user["id"]))
                             for c in await approved_comments(fk, limit=50)]
    else:
        movie.update(rating_avg=None, rating_count=0, my_rating=None,
                     in_watch_later=None, my_comment=None, comments=[])

    return movie


def _public_comment(c: dict, viewer_id: int) -> dict:
    """Boshqalarga faqat ism ko'rinadi: user_id va username chiqmaydi."""
    return {
        "id": c["id"], "name": c["user_name"] or "Obunachi", "text": c["text"],
        "created_at": c["created_at"], "edited": c["edits"] > 0, "pinned": c["pinned"],
        "admin_reply": c["admin_reply"], "mine": c["user_id"] == viewer_id,
    }


def _require_admin(user: dict) -> int:
    user_id = int(user["id"])
    if user_id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Faqat admin uchun.")
    return user_id


class RatingIn(BaseModel):
    score: int = Field(ge=1, le=10)


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@router.post("/api/movies/{movie_id}/rating")
async def rate_movie(
    movie_id: int,
    body: RatingIn,
    user: dict = Depends(get_current_user),
):
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    if await is_user_banned(user_id):
        raise HTTPException(status_code=403, detail="Sizga ruxsat yo‘q.")

    res = await set_rating(user_id, movie_id, body.score)
    if res is None:
        raise HTTPException(status_code=404, detail="Kino topilmadi.")
    return {"rating_avg": res["avg"], "rating_count": res["count"], "my_rating": res["mine"]}


@router.post("/api/movies/{movie_id}/comments")
async def comment_movie(
    movie_id: int,
    body: CommentIn,
    request: Request,
    user: dict = Depends(get_current_user),
):
    user_id = int(user["id"])
    await require_active_subscription(user_id)
    if await is_user_banned(user_id):
        raise HTTPException(status_code=403, detail="Sizga ruxsat yo‘q.")

    name = (user.get("first_name") or "").strip() or None
    try:
        c = await save_comment(user_id, name, movie_id, body.text)
    except CommentRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not c["changed"]:
        return {"status": c["status"], "message": "Izoh o‘zgarmadi.",
                "my_comment": {"text": c["text"], "status": c["status"]}}

    try:
        from handlers.feedback import notify_admins
        await notify_admins(request.app.state.bot, c)
    except Exception:
        logger.exception("comment admin notify failed")
    if c["edits"]:
        # E'lon qilingan izoh tahrirda yashirinadi: botdagi son ham kamayadi.
        _refresh_comment_count(request, c["film_key"])

    return {
        "status": "pending",
        "message": "✅ Rahmat! Izohingiz admin tekshirgandan keyin e’lon qilinadi.",
        "my_comment": {"text": c["text"], "status": c["status"]},
    }


# Admin izohni o'chiradi, qadaydi yoki javob yozadi. Bahoni o'zgartiradigan
# admin yo'li ataylab yo'q: reyting faqat foydalanuvchilar bahosidan chiqadi.
class PinIn(BaseModel):
    pinned: bool


class ReplyIn(BaseModel):
    text: str = Field(default="", max_length=500)


def _refresh_comment_count(request: Request, film_key: str | None) -> None:
    from handlers.feedback import schedule_count_refresh
    if film_key:
        schedule_count_refresh(request.app.state.bot, film_key)


def _found(done: bool) -> dict:
    if not done:
        raise HTTPException(status_code=404, detail="Izoh topilmadi.")
    return {"ok": True}


@router.delete("/api/comments/{comment_id}")
async def admin_delete_comment(comment_id: int, request: Request,
                               user: dict = Depends(get_current_user)):
    result = _found(await delete_comment(comment_id, _require_admin(user)))
    _refresh_comment_count(request, await comment_film_key(comment_id))
    return result


@router.post("/api/comments/{comment_id}/pin")
async def admin_pin_comment(comment_id: int, body: PinIn,
                            user: dict = Depends(get_current_user)):
    return _found(await pin_comment(comment_id, _require_admin(user), body.pinned))


@router.post("/api/comments/{comment_id}/reply")
async def admin_reply_comment(comment_id: int, body: ReplyIn,
                              user: dict = Depends(get_current_user)):
    return _found(await reply_comment(comment_id, _require_admin(user), body.text))
