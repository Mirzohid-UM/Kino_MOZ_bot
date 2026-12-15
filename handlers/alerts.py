"""Yangi kino xabarini o'chirish / yoqish tugmasi (janrlar Mini App'da tanlanadi)."""

from __future__ import annotations

from aiogram import F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.alerts import set_alerts_enabled

router = Router()


@router.callback_query(F.data.in_({"al:off", "al:on"}))
async def toggle_alerts(call: types.CallbackQuery):
    enabled = call.data == "al:on"
    await set_alerts_enabled(call.from_user.id, enabled)
    await call.answer("🔔 Xabarlar yoqildi." if enabled else "🔕 Xabarlar o‘chirildi.")

    kb = InlineKeyboardBuilder()
    # Kino tugmalari joyida qoladi, faqat oxirgisi almashadi.
    markup = getattr(call.message, "reply_markup", None)
    for row in (markup.inline_keyboard if markup else []):
        kb.row(*(b for b in row if b.callback_data not in ("al:off", "al:on")))
    kb.row(types.InlineKeyboardButton(
        text="🔕 Xabarlarni o‘chirish" if enabled else "🔔 Xabarlarni yoqish",
        callback_data="al:off" if enabled else "al:on"))
    try:
        await call.message.edit_reply_markup(reply_markup=kb.as_markup())
    except (TelegramAPIError, AttributeError):
        pass   # juda eski xabar yoki tugma o'zgarmagan
