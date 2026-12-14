# handlers/admin_kinds.py
"""/kinds: shubhali guruhlarni (R2-R4) admin bitta tugma bilan hal qiladi.

Har bir guruh: serial / film / junk. Tanlangan tur guruhning barcha
qatorlariga kind_source='manual' bilan yoziladi va avtomatik qoidalar
uni boshqa o'zgartirmaydi. Hech narsa o'chirilmaydi.

Callback'lar:
    kr:show:<idx>                       - idx-guruhni ko'rsatish
    kr:set:<s|f|j>:<anchor>:<n>:<idx>   - guruhga tur berish
    kr:peek:<anchor>:<idx>              - guruhdagi birinchi postni yuborish
    kr:close
anchor - guruhdagi eng kichik movies.id, n - qatorlar soni: ro'yxat
ko'rsatilgandan keyin o'zgargan bo'lsa (yangi post), qaror qo'llanmaydi.
"""

from __future__ import annotations

import html
import logging

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.kinds import get_review_groups, kind_counts, set_group_kind
from service.kinds import KIND_FILM, KIND_JUNK, KIND_SERIES
from utils.search_cache import SEARCH_CACHE

router = Router()
logger = logging.getLogger(__name__)

SHOW_ROWS = 15

_KIND_BY_CODE = {"s": KIND_SERIES, "f": KIND_FILM, "j": KIND_JUNK}
_KIND_LABEL = {KIND_SERIES: "📺 Serial", KIND_FILM: "🎬 Film", KIND_JUNK: "🗑 Junk"}
_REASON_LABEL = {
    "R2": "nomda «N-qism»",
    "R3": "ketma-ket postlarda raqamlar",
    "R4": "bir xil nom qo'shni postlarda",
}


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def summary_text(counts: dict[tuple[str, str], int], groups) -> str:
    def n(kind, source=None):
        return sum(v for (k, s), v in counts.items()
                   if k == kind and (source is None or s == source))

    rows = sum(len(g.rows) for g in groups)
    return (
        "🗂 Kino turlari\n\n"
        f"🎬 Film: {n(KIND_FILM)}\n"
        f"📺 Serial: {n(KIND_SERIES)} (qo'lda: {n(KIND_SERIES, 'manual')})\n"
        f"🗑 Junk (yashirin): {n(KIND_JUNK)}\n\n"
        f"🔎 Ko'rib chiqish kerak: {len(groups)} ta guruh, {rows} ta qator"
    )


def group_text(group, idx: int, total: int) -> str:
    reasons = ", ".join(_REASON_LABEL.get(r, r) for r in group.reasons)
    lines = [
        f"🔎 Guruh {idx + 1}/{total}: <b>{html.escape(group.key)}</b>",
        f"{len(group.rows)} ta qator · sabab: {reasons}",
        "",
    ]
    for r in group.rows[:SHOW_ROWS]:
        lines.append(
            f"• {r['message_id']}: {html.escape(r.get('title_raw') or '')}"
            f"  <i>({r.get('kind')})</i>"
        )
    if len(group.rows) > SHOW_ROWS:
        lines.append(f"… yana {len(group.rows) - SHOW_ROWS} ta")
    lines.append("")
    lines.append("Butun guruh uchun turni tanlang:")
    return "\n".join(lines)


def group_keyboard(group, idx: int) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, kind in _KIND_BY_CODE.items():
        kb.button(
            text=_KIND_LABEL[kind],
            callback_data=f"kr:set:{code}:{group.anchor_id}:{len(group.rows)}:{idx}",
        )
    kb.button(text="👁 Postni ko'rish", callback_data=f"kr:peek:{group.anchor_id}:{idx}")
    kb.button(text="⏭ Keyingisi", callback_data=f"kr:show:{idx + 1}")
    kb.button(text="✖️ Yopish", callback_data="kr:close")
    kb.adjust(3, 1, 2)
    return kb.as_markup()


def _start_keyboard(has_groups: bool) -> types.InlineKeyboardMarkup | None:
    if not has_groups:
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text="▶️ Ko'rib chiqish", callback_data="kr:show:0")
    return kb.as_markup()


@router.message(F.text == "/kinds")
async def kinds_cmd(message: types.Message):
    if not _is_admin(message.from_user.id):
        return
    groups = await get_review_groups()
    await message.answer(
        summary_text(await kind_counts(), groups),
        reply_markup=_start_keyboard(bool(groups)),
    )


async def _show(call: types.CallbackQuery, idx: int, note: str = "") -> None:
    groups = await get_review_groups()
    if not groups:
        text = (note + "\n\n" if note else "") + "✅ Ko'rib chiqiladigan guruh qolmadi."
        await _edit(call, text, None)
        return
    if idx >= len(groups):
        idx = 0
    text = group_text(groups[idx], idx, len(groups))
    if note:
        text = f"{note}\n\n{text}"
    await _edit(call, text, group_keyboard(groups[idx], idx))


async def _edit(call: types.CallbackQuery, text: str, markup) -> None:
    try:
        await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except TelegramBadRequest:
        pass


def _find(groups, anchor: int):
    for g in groups:
        if anchor in g.ids:
            return g
    return None


@router.callback_query(F.data.startswith("kr:"))
async def kinds_callback(call: types.CallbackQuery):
    if not _is_admin(call.from_user.id):
        await call.answer()
        return

    parts = call.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    try:
        if action == "close":
            await call.message.edit_reply_markup(reply_markup=None)
            await call.answer()
            return

        if action == "show":
            await _show(call, max(0, int(parts[2])))
            await call.answer()
            return

        if action == "peek":
            anchor, idx = int(parts[2]), int(parts[3])
            group = _find(await get_review_groups(), anchor)
            if not group:
                await call.answer("Guruh topilmadi", show_alert=True)
                return
            first = group.rows[0]
            try:
                await call.bot.copy_message(
                    chat_id=call.from_user.id,
                    from_chat_id=int(first["channel_id"]),
                    message_id=int(first["message_id"]),
                    disable_notification=True,
                )
            except TelegramAPIError:
                logger.exception("kinds peek failed msg=%s", first["message_id"])
                await call.answer("Postni yuborib bo'lmadi", show_alert=True)
                return
            await call.answer()
            return

        if action == "set":
            code, anchor, n, idx = parts[2], int(parts[3]), int(parts[4]), int(parts[5])
            kind = _KIND_BY_CODE.get(code)
            if kind is None:
                await call.answer("Xatolik", show_alert=True)
                return
            group = _find(await get_review_groups(), anchor)
            if group is None or len(group.rows) != n:
                await _show(call, idx, "⚠️ Guruh o'zgargan, qaytadan ko'ring.")
                await call.answer()
                return

            changed = await set_group_kind(group, kind, call.from_user.id)
            SEARCH_CACHE.clear()
            logger.info("kinds: admin=%s set %s for %r (%d rows)",
                        call.from_user.id, kind, group.key, changed)
            note = f"✅ «{html.escape(group.key)}»: {changed} ta qator → {_KIND_LABEL[kind]}"
            # Hal qilingan guruh ro'yxatdan chiqdi: shu indeksda keyingisi turadi
            await _show(call, idx, note)
            await call.answer()
            return
    except (ValueError, IndexError):
        await call.answer("Xatolik", show_alert=True)
        return

    await call.answer()
