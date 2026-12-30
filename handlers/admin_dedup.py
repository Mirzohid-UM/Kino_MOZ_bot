"""/kinodel va /serialdel: bir xil sifatdagi takror postlarni topib o'chirish.

Avval har bir nomzod post kanaldan tekshiriladi (adminga ovozsiz forward qilinib,
darhol o'chiriladi), keyin ro'yxat chiqadi va admin tasdiqlagandagina
bot bazasidan o'chadi. Kanaldagi postlarga tegilmaydi.

Callback: dd:<token>:<del|skip|peek|all|yes|no|x>:<tartib>
"""

from __future__ import annotations

import asyncio
import collections
import html
import logging
import secrets

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.dedup import (
    delete_episode_duplicates, delete_film_duplicates, episode_rows, film_rows,
    save_film_file,
)
from db.series import set_episode_file
from scripts.dedupe_posts import probe_post
from service.dedup import SAME_FILE, plan_duplicates
from service.quality import quality_from_size, variant_label
from utils.search_cache import SEARCH_CACHE

router = Router()
logger = logging.getLogger(__name__)

PAUSE_SEC = 1.0
_LOCK = asyncio.Lock()
_SESSIONS: dict[int, dict] = {}       # admin id -> joriy reja

FILM = "film"
EPISODE = "episode"


async def _probe(bot, chat_id: int, row: dict) -> dict:
    for _ in range(3):
        try:
            return await probe_post(bot, chat_id, row["channel_id"], row["message_id"])
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramAPIError as e:
            return {"status": "error", "error": str(e)[:200]}
    return {"status": "error"}


async def verify_candidates(bot, chat_id: int, kind: str, rows: list[dict]) -> tuple[list[dict], int]:
    """Guruhida ikki va undan ko'p post borlarini kanaldan tekshiradi.

    Qaytaradi: (tekshiruvdan o'tgan postlar, ochilmaganlar soni). Ochilmagan
    post rejaga kirmaydi: o'chirilmaydi ham, "qoladi" deb ham olinmaydi.
    """
    counts = collections.Counter(r["group"] for r in rows)
    files = collections.Counter(r["file_unique_id"] for r in rows if r["file_unique_id"])
    todo = [r for r in rows
            if counts[r["group"]] > 1
            or (kind == FILM and files.get(r["file_unique_id"], 0) > 1)]
    alive, failed = [], 0
    save = save_film_file if kind == FILM else set_episode_file
    for r in todo:
        info = await _probe(bot, chat_id, r)
        if info["status"] != "ok":
            failed += 1
        else:
            quality = r["quality"] or quality_from_size(info.get("width"), info.get("height"))
            fresh = {"quality": quality, "file_size": info.get("file_size") or r["file_size"],
                     "file_unique_id": info["file_unique_id"],
                     "duration": info.get("duration") or r["duration"]}
            await save(r["id"], **fresh)
            alive.append({**r, **fresh})
        await asyncio.sleep(PAUSE_SEC)
    return alive, failed


def _title(kind: str, row: dict) -> str:
    title = html.escape((row["title"] or "")[:60])
    ep = f" {row['episode']}-qism" if row["episode"] is not None else ""
    if kind == EPISODE:
        title += f" · {row['season']}-fasl{ep}"
    elif ep:
        title += f" ·{ep}"
    return title


def _desc(row: dict) -> str:
    parts = [variant_label(row["quality"], row["file_size"])]
    if row["duration"]:
        parts.append(f"{row['duration'] // 60}:{row['duration'] % 60:02d}")
    return f"post #{row['message_id']} · " + " · ".join(parts)


def _item_text(session: dict, n: int) -> str:
    kind, item = session["kind"], session["items"][n]
    keep = item["keep"]
    cross = len({r["group"] for r in [keep, *item["drops"]]}) > 1
    lines = [f"<b>{n + 1}/{len(session['items'])}</b> · <b>{_title(kind, keep)}</b>",
             f"✅ Qoladi: {_desc(keep)}"]
    for d in item["drops"][:8]:
        name = f"\n      nomi: {_title(kind, d)}" if cross else ""
        lines.append(f"🗑 O'chadi: {_desc(d)}{name}")
    if len(item["drops"]) > 8:
        lines.append(f"… yana {len(item['drops']) - 8} ta")
    if item["reason"] == SAME_FILE:
        lines.append("Sabab: aynan bir xil fayl" + (" (nomlari har xil!)" if cross else ""))
    else:
        lines.append("Sabab: nomi, sifati va uzunligi bir xil, lekin fayl har xil. "
                     "Ko'rib tekshiring (til yoki tarjima boshqa bo'lishi mumkin).")
    return "\n".join(lines)


def _sure_left(session: dict) -> list[int]:
    return [i for i, item in enumerate(session["items"])
            if item["sure"] and i not in session["done"]]


def _keyboard(session: dict, n: int):
    token = session["token"]
    kb = InlineKeyboardBuilder()
    kb.button(text="🗑 O'chirish", callback_data=f"dd:{token}:del:{n}")
    kb.button(text="⏭ Qoldirish", callback_data=f"dd:{token}:skip:{n}")
    kb.button(text="👁 Ko'rish", callback_data=f"dd:{token}:peek:{n}")
    sure = _sure_left(session)
    if len(sure) > 1:
        kb.button(text=f"✅ Aynan bir xil fayllarning hammasi ({len(sure)})",
                  callback_data=f"dd:{token}:all:{n}")
    kb.button(text="✖️ Yopish", callback_data=f"dd:{token}:x:{n}")
    kb.adjust(3, 1)
    return kb.as_markup()


async def _show_next(message, session: dict, start: int) -> None:
    for n in range(start, len(session["items"])):
        if n not in session["done"]:
            await message.answer(_item_text(session, n), parse_mode="HTML",
                                 reply_markup=_keyboard(session, n))
            return
    await message.answer(
        f"Tugadi. Botdan o'chirilgan takror postlar: {session['deleted']} ta. "
        "Kanaldagi postlar joyida.")


async def start_session(message: types.Message, kind: str) -> None:
    if _LOCK.locked():
        await message.answer("Tekshiruv allaqachon ketyapti, tugashini kuting.")
        return
    async with _LOCK:
        rows = await (film_rows() if kind == FILM else episode_rows())
        counts = collections.Counter(r["group"] for r in rows)
        candidates = sum(1 for r in rows if counts[r["group"]] > 1)
        if candidates:
            await message.answer(
                f"🔍 {candidates} ta post tekshirilmoqda (taxminan "
                f"{candidates // 45 + 1} daqiqa). Har biri bir zumga ko'rinib o'chadi.")
        alive, failed = await verify_candidates(message.bot, message.chat.id, kind, rows)
        items, doubtful = plan_duplicates(alive, cross_group_files=kind == FILM)
        session = {"token": secrets.token_hex(3), "kind": kind, "items": items,
                   "done": set(), "deleted": 0}
        _SESSIONS[message.from_user.id] = session

        summary = []
        if items:
            sure = len(_sure_left(session))
            summary.append(
                f"Takror topildi: {len(items)} ta ({sure} tasi aynan bir xil fayl). "
                "Hali hech narsa o'chmadi.")
        else:
            summary.append("Bir xil sifatdagi takror topilmadi.")
        if doubtful:
            names = "\n".join(f"• {_title(kind, g[0])} · {variant_label(g[0]['quality'], None)}"
                              for g in doubtful[:10])
            summary.append(
                f"⚠️ {len(doubtful)} ta joyda nomi va sifati bir xil, lekin uzunligi har xil "
                f"yoki noma'lum. Ularga tegmadim:\n{names}")
        if failed:
            summary.append(f"Kanaldan ochilmadi: {failed} ta post (tegilmadi).")
        await message.answer("\n\n".join(summary), parse_mode="HTML")
        if items:
            await _show_next(message, session, 0)


@router.message(Command("kinodel"), F.chat.type == "private")
async def film_command(message: types.Message):
    if message.from_user.id in ADMIN_IDS:
        await start_session(message, FILM)


@router.message(Command("serialdel", "seraildel"), F.chat.type == "private")
async def series_command(message: types.Message):
    if message.from_user.id in ADMIN_IDS:
        await start_session(message, EPISODE)


async def _delete_item(bot, chat_id: int, session: dict, n: int, actor_id: int) -> tuple[int, str]:
    """(o'chirilgan post soni, xato matni)."""
    item = session["items"][n]
    # "Qoladi" degan post hozir ham kanalda borligini tekshiramiz.
    info = await _probe(bot, chat_id, item["keep"])
    if info["status"] != "ok" or info["file_unique_id"] != item["keep"]["file_unique_id"]:
        return 0, "Qoladigan post kanalda ochilmadi yoki fayli o'zgargan, hech narsa o'chmadi."
    delete = delete_film_duplicates if session["kind"] == FILM else delete_episode_duplicates
    count = await delete(item, actor_id=actor_id)
    session["done"].add(n)
    session["deleted"] += count
    SEARCH_CACHE.clear()
    if not count:
        return 0, "Ma'lumot o'zgargan, buyruqni qaytadan yozing."
    return count, ""


async def _edit(call: types.CallbackQuery, text: str, markup=None) -> None:
    try:
        await call.message.edit_text(text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("dd:"))
async def dedup_cb(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer()
        return
    _, token, action, n = call.data.split(":")
    n = int(n)
    session = _SESSIONS.get(call.from_user.id)
    if not session or session["token"] != token:
        await call.answer("Ro'yxat eskirgan. Buyruqni qaytadan yozing.", show_alert=True)
        return
    kind, item = session["kind"], session["items"][n]

    if action == "x":
        _SESSIONS.pop(call.from_user.id, None)
        await _edit(call, f"Yopildi. Botdan o'chirilgan: {session['deleted']} ta.")
        await call.answer()
    elif action == "peek":
        await call.answer()
        for row in [item["keep"], *item["drops"]][:4]:
            try:
                await call.bot.copy_message(
                    chat_id=call.from_user.id, from_chat_id=row["channel_id"],
                    message_id=row["message_id"])
            except TelegramAPIError as e:
                await call.message.answer(f"Post #{row['message_id']} ochilmadi: {str(e)[:100]}",
                                          parse_mode=None)
        await call.message.answer(_item_text(session, n), parse_mode="HTML",
                                  reply_markup=_keyboard(session, n))
    elif action == "skip":
        session["done"].add(n)
        await _edit(call, f"⏭ Qoldirildi: {_title(kind, item['keep'])}")
        await call.answer()
        await _show_next(call.message, session, n + 1)
    elif action == "all":
        sure = _sure_left(session)
        total = sum(len(session["items"][i]["drops"]) for i in sure)
        kb = InlineKeyboardBuilder()
        kb.button(text=f"Ha, {total} ta postni o'chirish", callback_data=f"dd:{token}:yes:{n}")
        kb.button(text="Yo'q", callback_data=f"dd:{token}:no:{n}")
        kb.adjust(1)
        await _edit(call, f"Aynan bir xil fayli bor {len(sure)} ta guruh: {total} ta ortiqcha "
                          "post botdan o'chadi, har guruhda bittasi qoladi. "
                          "Kanaldagi postlar qoladi.", kb.as_markup())
        await call.answer()
    elif action == "no":
        await _edit(call, "Bekor qilindi.")
        await call.answer()
        await _show_next(call.message, session, n)
    elif action in ("del", "yes"):
        if _LOCK.locked():
            await call.answer("Oldingi amal tugashini kuting.", show_alert=True)
            return
        await call.answer()
        async with _LOCK:
            if action == "del":
                if n in session["done"]:
                    return
                count, error = await _delete_item(
                    call.bot, call.from_user.id, session, n, call.from_user.id)
                if error:
                    await call.message.answer(error)
                    return
                await _edit(call, f"✅ {_title(kind, item['keep'])}: {count} ta takror "
                                  "botdan o'chirildi.")
                await _show_next(call.message, session, n + 1)
                return
            sure = _sure_left(session)
            await _edit(call, f"O'chirilmoqda: {len(sure)} ta guruh...")
            done, problems = 0, 0
            for i in sure:
                count, error = await _delete_item(
                    call.bot, call.from_user.id, session, i, call.from_user.id)
                done += count
                if error:
                    problems += 1
                    session["done"].add(i)
                await asyncio.sleep(PAUSE_SEC)
            text = f"✅ {done} ta takror post botdan o'chirildi."
            if problems:
                text += f" {problems} ta guruh tekshiruvdan o'tmadi, tegilmadi."
            await call.message.answer(text)
            await _show_next(call.message, session, 0)
    else:
        await call.answer()
