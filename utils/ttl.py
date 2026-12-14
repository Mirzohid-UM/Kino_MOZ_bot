import asyncio
import logging
import time
from aiogram.exceptions import TelegramBadRequest, TelegramAPIError
try:
    from aiogram.exceptions import TelegramRetryAfter
except Exception:  # ImportError yoki boshqa
    TelegramRetryAfter = None  # aiogram 3 da bor

logger = logging.getLogger(__name__)

# delete qilishga urinishda "normal" deb qabul qilinadigan xabarlar
_SOFT_BADREQUEST_MARKERS = (
    "message to delete not found",
    "message_id_invalid",
    "message can't be deleted",
    "message cant be deleted",
    "message is too old",
    "chat not found",
)

def _is_soft_badrequest(e: TelegramBadRequest) -> bool:
    s = str(e).lower()
    return any(m in s for m in _SOFT_BADREQUEST_MARKERS)

async def _sleep_chunked(total_seconds: int, *, chunk: int = 60) -> None:
    """
    total_seconds ni bo'laklab uxlaydi.
    Bu uzoq TTL'larda event loop cancel/restart signal'larini "yumshoq" qayta ishlashga yordam beradi.
    """
    remaining = int(total_seconds)
    while remaining > 0:
        step = min(chunk, remaining)
        await asyncio.sleep(step)
        remaining -= step

async def delete_later(
    bot,
    chat_id: int,
    message_id: int,
    seconds: int = 86400,
    *,
    max_delete_retries: int = 5,
    sleep_chunk: int = 60,
) -> bool:
    """
    TTL bo'yicha xabar o'chiradi.
    Return:
      True  -> delete success
      False -> delete qilinmadi (soft fail yoki retries tugadi)

    Eslatma: bu runtime ichida mustahkam. Restart bo'lsa TTL yo'qoladi.
    """
    if seconds < 0:
        seconds = 0

    due_at = time.time() + seconds
    logger.info("TTL scheduled: chat=%s msg=%s in %ss", chat_id, message_id, seconds)

    # 1) deadline'ga yetguncha bo'laklab kutamiz
    try:
        while True:
            now = time.time()
            remaining = int(due_at - now)
            if remaining <= 0:
                break
            await _sleep_chunked(remaining, chunk=sleep_chunk)
    except asyncio.CancelledError:
        logger.warning("TTL cancelled: chat=%s msg=%s", chat_id, message_id)
        return False

    # 2) delete qilish: retry + floodwait handling
    attempt = 0
    while attempt < max_delete_retries:
        attempt += 1
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
            logger.info("TTL deleted: chat=%s msg=%s (attempt=%s)", chat_id, message_id, attempt)
            return True




        except TelegramBadRequest as e:

            if _is_soft_badrequest(e):
                logger.info(

                    "TTL delete soft-fail: chat=%s msg=%s err=%s",

                    chat_id, message_id, str(e)

                )

                return False

            logger.warning(

                "TTL delete badrequest: chat=%s msg=%s err=%s (attempt=%s/%s)",

                chat_id, message_id, str(e), attempt, max_delete_retries

            )

            await asyncio.sleep(min(2 * attempt, 10))

            continue


        except TelegramAPIError as e:

            if TelegramRetryAfter is not None and isinstance(e, TelegramRetryAfter):
                wait_for = int(getattr(e, "retry_after", 1)) + 1

                logger.warning(

                    "TTL delete floodwait: chat=%s msg=%s retry_after=%ss (attempt=%s/%s)",

                    chat_id, message_id, wait_for, attempt, max_delete_retries

                )

                await asyncio.sleep(wait_for)

                continue

            logger.warning(

                "TTL delete apierror: chat=%s msg=%s err=%s (attempt=%s/%s)",

                chat_id, message_id, str(e), attempt, max_delete_retries

            )

            await asyncio.sleep(min(2 * attempt, 10))

            continue


        except asyncio.CancelledError:

            logger.warning(

                "TTL delete cancelled: chat=%s msg=%s", chat_id, message_id

            )

            return False


        except Exception:

            logger.exception(

                "TTL delete unexpected error: chat=%s msg=%s (attempt=%s/%s)",

                chat_id, message_id, attempt, max_delete_retries

            )

            await asyncio.sleep(min(2 * attempt, 10))

            continue

    logger.error("TTL delete failed after retries: chat=%s msg=%s", chat_id, message_id)
    return False


# ---------------------------------------------------------------------------
# Bazada saqlanadigan o'chirishlar (restartdan keyin ham ishlaydi)
# ---------------------------------------------------------------------------

# Telegram bot xabarini faqat 48 soat ichida o'chirishga ruxsat beradi.
TELEGRAM_DELETE_WINDOW_SEC = 48 * 60 * 60
MAX_PERSISTENT_ATTEMPTS = 5


async def _delete_once(bot, chat_id: int, message_id: int) -> str:
    """
    Bir marta o'chirishga urinadi.
    Return: "ok" | "soft" (endi urinish shart emas) | "retry:<sekund>"
    """
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return "ok"
    except TelegramBadRequest as e:
        if _is_soft_badrequest(e):
            logger.info(
                "TTL delete soft-fail: chat=%s msg=%s err=%s",
                chat_id, message_id, str(e),
            )
            return "soft"
        logger.warning(
            "TTL delete badrequest: chat=%s msg=%s err=%s",
            chat_id, message_id, str(e),
        )
        return "retry:60"
    except TelegramAPIError as e:
        if TelegramRetryAfter is not None and isinstance(e, TelegramRetryAfter):
            wait_for = int(getattr(e, "retry_after", 1)) + 1
            logger.warning(
                "TTL delete floodwait: chat=%s msg=%s retry_after=%ss",
                chat_id, message_id, wait_for,
            )
            return f"retry:{wait_for}"
        # Foydalanuvchi botni bloklagan bo'lsa ham o'chirib bo'lmaydi.
        if "forbidden" in str(e).lower() or "blocked" in str(e).lower():
            return "soft"
        logger.warning(
            "TTL delete apierror: chat=%s msg=%s err=%s",
            chat_id, message_id, str(e),
        )
        return "retry:60"
    except Exception:
        logger.exception(
            "TTL delete unexpected error: chat=%s msg=%s", chat_id, message_id
        )
        return "retry:60"


async def schedule_message_delete(bot, chat_id: int, message_id: int, seconds: int) -> None:
    """
    Xabarni `seconds` dan keyin o'chirishni rejalashtiradi.
    Avval bazaga yozadi; baza ishlamasa, eski usulda (xotirada) kutadi.
    """
    from db.pending_deletes import schedule_delete

    due_at = int(time.time()) + max(0, int(seconds))
    try:
        await schedule_delete(chat_id, message_id, due_at)
        logger.info(
            "TTL scheduled (db): chat=%s msg=%s in %ss", chat_id, message_id, seconds
        )
        return
    except Exception:
        logger.exception(
            "TTL db schedule failed, falling back to memory: chat=%s msg=%s",
            chat_id, message_id,
        )

    task = asyncio.create_task(delete_later(bot, chat_id, message_id, seconds=seconds))
    _FALLBACK_TASKS.add(task)
    task.add_done_callback(_FALLBACK_TASKS.discard)


_FALLBACK_TASKS: set = set()


async def process_due_deletes(bot, batch: int = 50) -> int:
    """Vaqti kelgan o'chirishlarni bajaradi. Bajarilganlar sonini qaytaradi."""
    from db.pending_deletes import (
        claim_due_deletes,
        remove_pending_delete,
        retry_pending_delete,
    )

    done = 0
    while True:
        rows = await claim_due_deletes(limit=batch)
        if not rows:
            return done

        now = int(time.time())
        for row in rows:
            row_id = row["id"]
            chat_id = row["chat_id"]
            message_id = row["message_id"]

            # 48 soatdan o'tgan xabarni Telegram baribir o'chirmaydi.
            if now - int(row["created_at"]) > TELEGRAM_DELETE_WINDOW_SEC:
                logger.warning(
                    "TTL delete skipped (older than 48h): chat=%s msg=%s",
                    chat_id, message_id,
                )
                await remove_pending_delete(row_id)
                continue

            result = await _delete_once(bot, chat_id, message_id)

            if result in ("ok", "soft"):
                if result == "ok":
                    logger.info("TTL deleted: chat=%s msg=%s", chat_id, message_id)
                    done += 1
                await remove_pending_delete(row_id)
            elif int(row["attempts"]) >= MAX_PERSISTENT_ATTEMPTS:
                logger.error(
                    "TTL delete failed after retries: chat=%s msg=%s",
                    chat_id, message_id,
                )
                await remove_pending_delete(row_id)
            else:
                delay = int(result.split(":", 1)[1])
                await retry_pending_delete(row_id, delay)

            # Telegram limitlariga tushmaslik uchun
            await asyncio.sleep(0.05)

        if len(rows) < batch:
            return done


async def run_pending_deletes_loop(bot, interval_sec: int = 60) -> None:
    """Bot ishga tushganda darhol, keyin har daqiqada o'chirishlarni bajaradi."""
    logger.info("Pending deletes loop started (every %ss)", interval_sec)
    while True:
        try:
            await process_due_deletes(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Pending deletes loop error")
        await asyncio.sleep(interval_sec)
