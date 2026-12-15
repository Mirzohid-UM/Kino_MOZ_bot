
import asyncio
import logging
import secrets
import time

from aiogram import Bot, Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from config import ADMIN_IDS
from handlers.start import catalog_kb
from db.access import list_active_user_ids
from db.broadcast import (
    list_all_users,
    list_unsubscribed_users,
    set_user_blocked,
)

router = Router()
log = logging.getLogger(__name__)


async def run_broadcast(
    message: types.Message,
    user_ids: list[int],
) -> tuple[int, int]:
    src = message.reply_to_message

    if src is None:
        return 0, 0

    return await _run_copy_broadcast(
        message.bot,
        status_chat_id=message.chat.id,
        from_chat_id=src.chat.id,
        source_message_id=src.message_id,
        user_ids=user_ids,
    )


async def _run_copy_broadcast(
    bot: Bot,
    status_chat_id: int,
    from_chat_id: int,
    source_message_id: int,
    user_ids: list[int],
    reply_markup: types.InlineKeyboardMarkup | None = None,
) -> tuple[int, int]:
    sent = 0
    failed = 0

    status = await bot.send_message(
        status_chat_id,
        f"📣 Yuborilyapti... 0/{len(user_ids)}",
    )

    for i, uid in enumerate(user_ids, start=1):
        try:
            try:
                await bot.copy_message(
                    chat_id=uid,
                    from_chat_id=from_chat_id,
                    message_id=source_message_id,
                    reply_markup=reply_markup,
                )
            except TelegramRetryAfter as e:
                # Telegram "sekinroq" desa, kutib, xuddi shu userga qayta yuboramiz.
                log.warning("Broadcast flood wait %ss", e.retry_after)
                await asyncio.sleep(e.retry_after + 1)
                await bot.copy_message(
                    chat_id=uid,
                    from_chat_id=from_chat_id,
                    message_id=source_message_id,
                    reply_markup=reply_markup,
                )
            sent += 1

        except TelegramForbiddenError as e:
            failed += 1
            log.warning(
                "Broadcast forbidden uid=%s error=%s",
                uid,
                e,
            )
            await set_user_blocked(uid)

        except TelegramBadRequest as e:
            failed += 1
            log.warning(
                "Broadcast bad request uid=%s error=%s",
                uid,
                e,
            )

        except Exception:
            failed += 1
            log.exception("Broadcast error uid=%s", uid)

        # ~20 xabar/soniya: Telegram limiti (30/s) ostida qolamiz.
        await asyncio.sleep(0.05)

        if i % 50 == 0 or i == len(user_ids):
            try:
                await status.edit_text(
                    f"📣 Yuborilyapti... {i}/{len(user_ids)}"
                )
            except TelegramBadRequest:
                pass

    await status.edit_text(
        f"✅ Broadcast yakunlandi\n\n"
        f"📨 Yuborildi: {sent}\n"
        f"❌ Yetmadi: {failed}\n"
        f"👥 Jami: {len(user_ids)}"
    )

    return sent, failed


# ----------------------------
# TASDIQLASH ("Yuborilsinmi?")
# ----------------------------
# Broadcast endi darhol ketmaydi: admin avval "✅ Ha, yuborish" ni bosadi.
CONFIRM_TTL_SEC = 10 * 60

_AUDIENCE_LABELS = {
    "all": "hamma foydalanuvchilarga",
    "subs": "obunachilarga",
    "nosubs": "obunasizlarga",
}

# token -> so'rov ma'lumotlari
_PENDING_CONFIRMS: dict[str, dict] = {}


async def _list_audience(audience: str) -> list[int]:
    if audience == "all":
        return await list_all_users()
    if audience == "subs":
        return await list_active_user_ids()
    if audience == "nosubs":
        return await list_unsubscribed_users()
    return []


def _drop_expired_confirms() -> None:
    now = time.monotonic()
    for token, item in list(_PENDING_CONFIRMS.items()):
        if now - item["created"] > CONFIRM_TTL_SEC:
            _PENDING_CONFIRMS.pop(token, None)


async def ask_broadcast_confirm(message: types.Message, audience: str) -> None:
    """Reply qilingan postni yuborishdan oldin admindan tasdiq so'raydi."""
    src = message.reply_to_message
    if src is None:
        await message.answer("Post yuborish uchun reply qiling.")
        return

    user_ids = await _list_audience(audience)
    if not user_ids:
        await message.answer("⚠️ Foydalanuvchilar topilmadi.")
        return

    _drop_expired_confirms()
    token = secrets.token_hex(6)
    _PENDING_CONFIRMS[token] = {
        "admin_id": message.from_user.id,
        "audience": audience,
        "from_chat_id": src.chat.id,
        "message_id": src.message_id,
        "created": time.monotonic(),
    }

    kb = InlineKeyboardBuilder()
    if catalog_kb() is not None:
        # Post ostiga "🎬 Kino katalogi" (Mini App) tugmasini qo'shib yuborish.
        kb.button(text="✅ Katalog tugmasi bilan", callback_data=f"bcc:app:{token}")
        kb.button(text="✅ Tugmasiz", callback_data=f"bcc:yes:{token}")
    else:
        kb.button(text="✅ Ha, yuborish", callback_data=f"bcc:yes:{token}")
    kb.button(text="❌ Bekor qilish", callback_data=f"bcc:no:{token}")
    kb.adjust(1)

    await message.answer(
        "📣 Yuborilsinmi?\n\n"
        f"Reply qilingan post {_AUDIENCE_LABELS.get(audience, '')} "
        f"(~{len(user_ids)} ta) yuboriladi.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("bcc:"))
async def broadcast_confirm_cb(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer()
        return

    _, action, token = parts
    _drop_expired_confirms()
    item = _PENDING_CONFIRMS.get(token)

    if not item or item["admin_id"] != callback.from_user.id:
        await callback.answer("Bu so‘rov eskirgan.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    # Ikki marta bosilsa ham bir marta yuboriladi.
    _PENDING_CONFIRMS.pop(token, None)

    if action not in ("yes", "app"):
        await callback.answer("Bekor qilindi")
        await callback.message.edit_text("❎ Broadcast bekor qilindi.")
        return

    await callback.answer("Yuborish boshlandi")
    await callback.message.edit_text("📣 Tasdiqlandi, yuborish boshlandi.")

    user_ids = await _list_audience(item["audience"])
    if not user_ids:
        await callback.message.answer("⚠️ Foydalanuvchilar topilmadi.")
        return

    await _run_copy_broadcast(
        callback.bot,
        status_chat_id=callback.message.chat.id,
        from_chat_id=item["from_chat_id"],
        source_message_id=item["message_id"],
        user_ids=user_ids,
        reply_markup=catalog_kb() if action == "app" else None,
    )


@router.message(F.text == "/post")
async def post_all(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await ask_broadcast_confirm(message, "all")


@router.message(F.text == "/postobuna")
async def post_subs(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await ask_broadcast_confirm(message, "subs")


@router.message(F.text == "/postbezobuna")
async def post_no_subs(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await ask_broadcast_confirm(message, "nosubs")
