# service/subscription_request_notifications.py

import logging

from aiogram import Bot, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS
from db.access import save_access_request_message

logger = logging.getLogger(__name__)

ALLOWED_DAYS = (1, 7, 10, 20, 30, 90)


def make_admin_approve_kb(
    request_id: int,
) -> types.InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()

    for days in ALLOWED_DAYS:
        kb.button(
            text=f"✅ Approve ({days} kun)",
            callback_data=f"access:approve:{request_id}:{days}",
        )

    kb.button(
        text="❌ Reject",
        callback_data=f"access:reject:{request_id}",
    )

    kb.adjust(1)
    return kb.as_markup()


async def notify_request_admins(
    bot: Bot,
    *,
    request_id: int,
    user_id: int,
    full_name: str,
    username: str | None,
    request_type: str,
    is_retry: bool = False,
) -> int:
    if request_type == "renewal":
        title = "🔁 OBUNANI UZAYTIRISH SO‘ROVI"
    else:
        title = "🔔 YANGI OBUNA SO‘ROVI"

    text = (
        f"{title}\n\n"
        f"👤 Ism: {full_name or 'Obunachi'}\n"
        + (f"🧾 Username: @{username}\n" if username else "")
        + f"🆔 User ID: {user_id}\n"
        f"🔢 Request ID: {request_id}"
    )

    if is_retry:
        text += "\n\n⏰ Foydalanuvchi qayta eslatmoqda."

    sent_count = 0

    for admin_id in ADMIN_IDS:
        message = None

        try:
            message = await bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=make_admin_approve_kb(request_id),
            )

            await save_access_request_message(
                request_id=request_id,
                admin_id=admin_id,
                chat_id=message.chat.id,
                message_id=message.message_id,
            )

            sent_count += 1

        except Exception:
            logger.exception(
                "Failed to notify admin: admin=%s request=%s",
                admin_id,
                request_id,
            )

            # Xabar yuborilgan, lekin DB'ga saqlanmagan bo'lsa,
            # eski xabar orqali qaror qilishning oldini olamiz.
            if message is not None:
                try:
                    await bot.edit_message_reply_markup(
                        chat_id=message.chat.id,
                        message_id=message.message_id,
                        reply_markup=None,
                    )
                except Exception:
                    logger.exception(
                        "Failed to remove unsaved request buttons: %s",
                        message.message_id,
                    )

    return sent_count
