
import asyncio
import logging

from aiogram import Router, F, types
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from config import ADMIN_IDS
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

    sent = 0
    failed = 0

    status = await message.answer(
        f"📣 Yuborilyapti... 0/{len(user_ids)}"
    )

    for i, uid in enumerate(user_ids, start=1):
        try:
            try:
                await message.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=src.chat.id,
                    message_id=src.message_id,
                )
            except TelegramRetryAfter as e:
                # Telegram "sekinroq" desa, kutib, xuddi shu userga qayta yuboramiz.
                log.warning("Broadcast flood wait %ss", e.retry_after)
                await asyncio.sleep(e.retry_after + 1)
                await message.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=src.chat.id,
                    message_id=src.message_id,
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


@router.message(F.text == "/post")
async def post_all(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not message.reply_to_message:
        await message.answer("Post yuborish uchun reply qiling.")
        return

    user_ids = await list_all_users()

    if not user_ids:
        await message.answer("Userlar topilmadi.")
        return

    await run_broadcast(message, user_ids)


@router.message(F.text == "/postobuna")
async def post_subs(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not message.reply_to_message:
        await message.answer("Reply qiling.")
        return

    user_ids = await list_active_user_ids()

    if not user_ids:
        await message.answer("Obunachilar topilmadi.")
        return

    await run_broadcast(message, user_ids)


@router.message(F.text == "/postbezobuna")
async def post_no_subs(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not message.reply_to_message:
        await message.answer("Reply qiling.")
        return

    user_ids = await list_unsubscribed_users()

    if not user_ids:
        await message.answer("Mos user topilmadi.")
        return

    await run_broadcast(message, user_ids)
