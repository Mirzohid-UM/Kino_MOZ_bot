# handlers/search.py
import time, uuid, logging
from logging import Logger

from aiogram import Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from utils.search_cache import SEARCH_CACHE
from utils.copy import safe_copy_with_ttl
from db.movies import delete_movie_by_message_id
from db.access import has_access
from service.search import find_top_movies
from service.kinds import KIND_SERIES, detect_kind, number_in_title, series_key_for
from service.quality import quality_label
from db.feedback import collapse_variants
from handlers.feedback import offer_qualities, send_rating_prompt

router = Router()
logger: Logger = logging.getLogger(__name__)

PAGE_SIZE = 5
CACHE_TTL = 10 * 60
TTL = 6 * 60 * 60  # 6 soat
TTL_HOURS = TTL // 3600
SEND_FAILED_TEXT = "⚠️ Kinoni yuborib bo‘lmadi. Birozdan keyin qayta urinib ko‘ring."

def _cleanup_cache():
    now = time.time()
    for k in list(SEARCH_CACHE.keys()):
        if now - SEARCH_CACHE[k]["ts"] > CACHE_TTL:
            SEARCH_CACHE.pop(k, None)


def _btn_text(s: str) -> str:
    s = (s or "").replace("\n", " ").strip()
    if len(s) > 60:
        s = s[:57] + "..."
    return s or "🎬 Kino"


def _episode_label(it: dict) -> str:
    """Serial qismi uchun "(1-fasl 8-qism)": parser raqamni nomdan kesadi."""
    if it.get("kind") != KIND_SERIES:
        return ""
    parts = []
    if it.get("season") is not None:
        parts.append(f"{it['season']}-fasl")
    if it.get("episode") is not None:
        parts.append(f"{it['episode']}-qism")
    return f" ({' '.join(parts)})" if parts else ""


def _item_text(it: dict) -> str:
    title = (it.get("title") or "").replace("\n", " ").strip()
    label = _episode_label(it)
    if label:
        in_title = detect_kind(title)
        if it.get("season") is None:
            # "5-qism", "S01E05" yoki oxiridagi "5" nomda allaqachon bor
            if number_in_title(title) == it.get("episode"):
                label = ""
        elif (in_title.season, in_title.episode) == (it.get("season"), it.get("episode")):
            label = ""  # "S01E05" / "1-fasl 5-qism" nomda allaqachon bor
    qs = it.get("qualities")
    if qs:
        label += " · " + "/".join(quality_label(q) for q in qs if q)
    if not title:
        return _btn_text(title)
    # Uzun nom kesilganda ham qism raqami ko'rinib tursin
    if len(title) + len(label) > 60:
        title = title[: max(1, 57 - len(label))] + "..."
    return title + label


def split_by_kind(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """Filmlar (asosiy natija) va seriallar ("Seriallar (N)" tugmasi ortida).

    Seriallar bir serial qismlari ketma-ket turishi uchun tartiblanadi.
    """
    films = [it for it in items if it.get("kind") != KIND_SERIES]
    series = [it for it in items if it.get("kind") == KIND_SERIES]
    series.sort(key=lambda it: (
        series_key_for(it.get("title")),
        it.get("season") or 0,
        it.get("episode") if it.get("episode") is not None else 10**6,
        it.get("title") or "",
    ))
    return films, series


def _switch_button(token: str, data: dict) -> tuple[str, str] | None:
    """Filmlar <-> seriallar o'rtasida almashish tugmasi."""
    if data.get("view") == "series":
        n = len(data.get("films") or [])
        return (f"🎬 Kinolar ({n})", f"kview:{token}:films") if n else None
    n = len(data.get("series") or [])
    return (f"📺 Seriallar ({n})", f"kview:{token}:series") if n else None


def _header(data: dict, page: int, *, verb: str = "Topildi") -> str:
    items = data["items"]
    total_pages = max(1, (len(items) - 1) // PAGE_SIZE + 1)
    if data.get("view") == "series":
        return f"📺 Seriallar: {len(items)} ta ({page + 1}/{total_pages})"
    if not items:
        return ("❌ Bu nomli kino topilmadi.\n"
                "📺 Lekin seriallar bor: pastdagi tugmani bosing.")
    return f"🎬 {verb}: {len(items)} ta ({page + 1}/{total_pages})"


def build_keyboard(
    token: str,
    page: int,
    items: list[dict],
    switch: tuple[str, str] | None = None,
) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    start = page * PAGE_SIZE
    end = start + PAGE_SIZE

    for index, it in enumerate(items[start:end], start=start):
        builder.button(
            text=_item_text(it),
            callback_data=f"movie:{token}:{index}"
        )

    nav = InlineKeyboardBuilder()
    if page > 0:
        nav.button(text="⬅️ Prev", callback_data=f"nav:{token}:{page-1}")
    if end < len(items):
        nav.button(text="Next ➡️", callback_data=f"nav:{token}:{page+1}")

    if nav.buttons:
        builder.attach(nav)

    builder.adjust(1, 2)

    if switch:
        extra = InlineKeyboardBuilder()
        extra.button(text=switch[0], callback_data=switch[1])
        builder.attach(extra)

    return builder.as_markup()


@router.message(F.chat.type == "private", F.text & ~F.text.startswith("/"))
async def search_movie(message: types.Message):
    if not await has_access(message.from_user.id):
        await message.answer("⛔ Sizda ruxsat yo‘q. Admin bilan bog‘laning.")
        return

    # cache cleanup (light)
    if int(time.time()) % 10 == 0:
        _cleanup_cache()

    query = (message.text or "").strip()
    if len(query) > 80 or "\n" in query:
        await message.answer("🔎 Kino nomini qisqa yozing (masalan: Shazam)")
        return


    # episode parse
    # Kino nomi to'liq saqlanadi, oxiridagi raqam ham nomning bir qismi.
    found = await find_top_movies(query)
    # Standart holatda faqat filmlar; seriallar "Seriallar (N)" tugmasi ortida.
    items, series = split_by_kind(found)
    try:
        # Bitta kinoning har xil sifatdagi postlari bitta qator bo'ladi.
        items = await collapse_variants(items)
    except Exception:
        logger.exception("search: collapse_variants failed")

    if not items and not series:
        kb = InlineKeyboardBuilder()
        kb.button(text="🎬 Kanalga o‘tish", url="https://t.me/Trailer_kino_MOZ")
        kb.button(text="👤 Adminga yozish", url="https://t.me/Mozcyberr")
        kb.adjust(1)

        await message.answer(
            "❌ Afsuski, bu kino topilmadi.\n\n"
            "🎬 Lekin siz uchun qulay yechim bor!\n\n"
            "📺 Maxsus kanalimizda:\n"
            "• Barcha kinolar nomi\n"
            "• Eng yangi trailerlar\n"
            "• Oson va tez qidiruv\n\n"
            "🚀 Kerakli kinoni topish uchun pastdagi tugmani bosing:",
            reply_markup=kb.as_markup()
        )

        return
    # agar bitta film bo‘lsa (serial yo'q) darrov yuboramiz
    if len(items) == 1 and not series:
        it = items[0]
        if await offer_qualities(message, it):
            return
        try:
            ok = await safe_copy_with_ttl(
                bot=message.bot,
                chat_id=message.from_user.id,
                from_chat_id=int(it["channel_id"]),
                message_id=int(it["message_id"]),
                ttl_sec=TTL,
                protect=True,
                disable_notification=True,
            )
        except TelegramAPIError:
            # Avval xato foydalanuvchiga javobsiz yutilib ketardi.
            logger.exception("search: copy failed msg=%s", it["message_id"])
            await message.answer(SEND_FAILED_TEXT)
            return

        if ok:
            await message.answer(
                f"⏳ Bu kino {TTL_HOURS} soatdan keyin o‘chiriladi"
            )
            if it.get("movie_id"):
                await send_rating_prompt(message.bot, message.from_user.id, it["movie_id"])
        else:
            # o‘chgan bo‘lsa DBdan ham o‘chiramiz
            try:
                await delete_movie_by_message_id(
                    message_id=int(it["message_id"]),
                    channel_id=int(it["channel_id"])
                )
            except Exception:
                logger.exception("delete failed")

            await message.answer("❌ Bu kino o‘chirilgan.")

        return

    token = uuid.uuid4().hex[:10]
    data = {
        "user_id": message.from_user.id,
        "items": items,       # hozir ko'rsatilayotgan ro'yxat
        "films": items,
        "series": series,
        "view": "films",
        "ts": time.time()
    }
    SEARCH_CACHE[token] = data

    await message.answer(
        f"{_header(data, 0)}\n"
        f"⏳ Har bir kino {TTL_HOURS} soatdan keyin o‘chiriladi",
        reply_markup=build_keyboard(token, 0, items, _switch_button(token, data))
    )


@router.callback_query(F.data.startswith("kview:"))
async def view_callback(call: types.CallbackQuery):
    """Filmlar va seriallar ro'yxati o'rtasida almashish."""
    _cleanup_cache()
    if not await has_access(call.from_user.id):
        await call.answer(
            "⛔ Obunangiz tugagan. Qayta obuna olish uchun /start ni bosing.",
            show_alert=True
        )
        return

    try:
        _, token, view = call.data.split(":")
    except ValueError:
        await call.answer("Xatolik", show_alert=True)
        return

    data = SEARCH_CACHE.get(token)
    if not data or data["user_id"] != call.from_user.id or view not in ("films", "series"):
        await call.answer("Eskirgan", show_alert=True)
        return

    data["view"] = view
    data["items"] = data[view]

    try:
        await call.message.edit_text(
            _header(data, 0),
            reply_markup=build_keyboard(
                token, 0, data["items"], _switch_button(token, data)
            ),
        )
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data.startswith("nav:"))
async def nav_callback(call: types.CallbackQuery):
    _cleanup_cache()
    if not await has_access(call.from_user.id):
        await call.answer(
            "⛔ Obunangiz tugagan. Qayta obuna olish uchun /start ni bosing.",
            show_alert=True
        )
        return

    try:
        _, token, page_s = call.data.split(":")
        page = int(page_s)
    except Exception:
        await call.answer("Xatolik", show_alert=True)
        return

    data = SEARCH_CACHE.get(token)
    if not data or data["user_id"] != call.from_user.id:
        await call.answer("Eskirgan", show_alert=True)
        return

    items = data["items"]
    total_pages = (len(items) - 1) // PAGE_SIZE + 1

    if page < 0 or page >= total_pages:
        await call.answer("Noto‘g‘ri sahifa", show_alert=True)
        return

    try:
        await call.message.edit_text(
            _header(data, page),
            reply_markup=build_keyboard(
                token, page, items, _switch_button(token, data)
            )
        )
    except TelegramBadRequest:
        pass

    await call.answer()


@router.callback_query(F.data.startswith("movie:"))
async def movie_callback(call: types.CallbackQuery):
    _cleanup_cache()
    if not await has_access(call.from_user.id):
        await call.answer(
            "⛔ Obunangiz tugagan. Qayta obuna olish uchun /start ni bosing.",
            show_alert=True
        )
        return

    try:
        _, token, index_s = call.data.split(":")
        index = int(index_s)
    except Exception:
        await call.answer("Xatolik", show_alert=True)
        return

    data = SEARCH_CACHE.get(token)
    if not data or data["user_id"] != call.from_user.id:
        await call.answer("Eskirgan", show_alert=True)
        return

    if index < 0 or index >= len(data["items"]):
        await call.answer("Topilmadi", show_alert=True)
        return

    item = data["items"][index]
    msg_id = int(item["message_id"])

    if await offer_qualities(call.message, item):
        await call.answer()
        return

    try:
        ok = await safe_copy_with_ttl(
            bot=call.message.bot,
            chat_id=call.from_user.id,
            from_chat_id=int(item["channel_id"]),
            message_id=msg_id,
            ttl_sec=6 * 60 * 60,
            protect=True,
            disable_notification=True,
        )
    except TelegramAPIError:
        # Avval xato foydalanuvchiga javobsiz yutilib ketardi.
        logger.exception("movie_callback: copy failed msg=%s", msg_id)
        await call.answer(SEND_FAILED_TEXT, show_alert=True)
        return

    if ok:
        await call.answer()
        if item.get("movie_id"):
            await send_rating_prompt(call.message.bot, call.from_user.id, item["movie_id"])
        return

    # o‘chgan bo‘lsa DBdan ham o‘chiramiz
    try:
        await delete_movie_by_message_id(
            message_id=msg_id,
            channel_id=int(item["channel_id"])
        )
    except Exception:
        logger.exception("delete failed")

    # cache update
    ch_id = int(item["channel_id"])
    data["items"] = [
        it for it in data["items"]
        if (int(it["channel_id"]), int(it["message_id"])) != (ch_id, msg_id)
    ]
    view = data.get("view")
    if view in ("films", "series"):
        data[view] = data["items"]

    switch = _switch_button(token, data)
    if not data["items"] and not switch:
        await call.message.edit_text("❌ Kinolar qolmadi")
        await call.answer("O‘chirilgan", show_alert=True)
        return

    await call.message.edit_text(
        _header(data, 0, verb="Qoldi"),
        reply_markup=build_keyboard(token, 0, data["items"], switch)
    )

    await call.answer("❌ Kino o‘chirilgan", show_alert=True)