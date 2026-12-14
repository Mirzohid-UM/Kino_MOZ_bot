# handlers/admin.py
import logging
import time

from db.stats import get_today_stats

from aiogram import Router, F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from config import ADMIN_IDS
from handlers.admin_broadcast import run_broadcast

from utils.search_cache import SEARCH_CACHE
from db.access import (
    count_active_subs,
    list_active_user_ids,
)
from db.users import count_users
from db.broadcast import list_all_users, list_unsubscribed_users
# ----------------------------
# GLOBALS
# ----------------------------
router = Router()
logger = logging.getLogger(__name__)
# user_id -> (broadcast mode, tanlangan vaqt)
broadcast_mode: dict[int, tuple[str, float]] = {}
# Rejim tanlangandan keyin shuncha vaqt ichida reply qilinmasa, bekor bo'ladi.
# Aks holda admin keyinroq tasodifan reply qilsa, xabar hammaga ketib qolardi.
BROADCAST_MODE_TTL_SEC = 10 * 60


def _broadcast_active(uid: int) -> bool:
    item = broadcast_mode.get(uid)
    if not item:
        return False
    if time.monotonic() - item[1] > BROADCAST_MODE_TTL_SEC:
        broadcast_mode.pop(uid, None)
        return False
    return True


# ----------------------------

# INLINE KEYBOARDS
# ----------------------------
def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📡 Broadcast", callback_data="admin_bc")],
        [
            InlineKeyboardButton(text="📊 Statistika", callback_data="admin_stats"),
            InlineKeyboardButton(text="📈 Full Stat", callback_data="admin_stats_full"),
        ],
        [
            InlineKeyboardButton(text="👥 Users", callback_data="admin_users"),
        ],
        [InlineKeyboardButton(text="🧹 Cache clear", callback_data="admin_clear_cache")]
    ])

def bc_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌍 Hammasi", callback_data="bc_all")],
        [
            InlineKeyboardButton(text="💎 Obunachilar", callback_data="bc_subs"),
            InlineKeyboardButton(text="⚠️ Obunasizlar", callback_data="bc_nosubs"),
        ],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin_back")]
    ])

# ----------------------------
# ADMIN PANEL
# ----------------------------
@router.message(F.text == "/admin")
async def admin_panel(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    users = await count_users()
    active = await count_active_subs()
    no_expired = max(0, int(users) - int(active))

    await message.answer(
        "🛠 Admin panel\n\n"
        f"👥 Users: {users}\n"
        f"✅ Active: {active}\n"
        f"⏳ No sub: {no_expired}",
        reply_markup=admin_kb()
    )

# ----------------------------
# BROADCAST CALLBACKS
# ----------------------------
@router.callback_query(F.data == "admin_bc")
async def admin_bc(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    await callback.message.edit_text(
        "📡 Qaysi guruhga yuborasiz?",
        reply_markup=bc_kb()
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bc_"))
async def set_mode(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    broadcast_mode[callback.from_user.id] = (callback.data, time.monotonic())
    await callback.message.edit_text(
        "📨 Endi yubormoqchi bo‘lgan postingizga reply qiling.\n"
        "Bekor qilish uchun: /cancel (10 daqiqadan keyin o‘zi bekor bo‘ladi)."
    )
    await callback.answer()  # loadingni yopadi


@router.callback_query(F.data == "admin_back")
async def admin_back(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    users = await count_users()
    active = await count_active_subs()
    no_expired = max(0, int(users) - int(active))

    await callback.message.edit_text(
        "🛠 Admin panel\n\n"
        f"👥 Users: {users}\n"
        f"✅ Active: {active}\n"
        f"⏳ No sub: {no_expired}",
        reply_markup=admin_kb()
    )
    await callback.answer()


@router.message(
    F.text == "/cancel",
    F.from_user.id.in_(ADMIN_IDS),
    F.from_user.id.func(_broadcast_active),
)
async def cancel_broadcast(message: types.Message):
    broadcast_mode.pop(message.from_user.id, None)
    await message.answer("❎ Broadcast bekor qilindi.")


# ----------------------------
# BROADCAST REPLY HANDLER
# ----------------------------
# Filtr faqat broadcast rejimini tanlagan admin uchun ishlaydi.
# Avval bu handler HAR QANDAY reply xabarni "yutib" yuborardi va
# oddiy foydalanuvchining reply qilib yozgan qidiruvi ishlamasdi.
@router.message(
    F.reply_to_message,
    F.from_user.id.in_(ADMIN_IDS),
    F.from_user.id.func(_broadcast_active),
)
async def handle_broadcast(message: types.Message):
    item = broadcast_mode.pop(message.from_user.id, None)
    if not item:
        return
    mode = item[0]

    if mode == "bc_all":
        user_ids = await list_all_users()
    elif mode == "bc_subs":
        user_ids = await list_active_user_ids()
    elif mode == "bc_nosubs":
        user_ids = await list_unsubscribed_users()
    else:
        await message.answer("⚠️ Broadcast rejimi noto‘g‘ri.")
        return

    if not user_ids:
        await message.answer("⚠️ Foydalanuvchilar topilmadi.")
        return

    await run_broadcast(message, user_ids)

# ----------------------------
# USER GRANT / EXTEND
# ----------------------------

# ----------------------------
# CACHE COMMANDS
# ----------------------------
@router.message(F.text == "/clearcache")
async def clear_cache_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    SEARCH_CACHE.clear()
    await message.answer("✅ Search cache tozalandi.")


@router.message(F.text == "/cacheinfo")
async def cache_info_cmd(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await message.answer(f"📦 SEARCH_CACHE keys: {len(SEARCH_CACHE)}")


# ----------------------------
# STATS / USERS CALLBACKS
# ----------------------------
@router.callback_query(F.data == "admin_stats")
async def admin_stats(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    users = await count_users()
    active = await count_active_subs()

    await callback.message.edit_text(
        f"📊 Statistika\n\n"
        f"👥 Users: {users}\n"
        f"💎 Active: {active}\n"
        f"⚠️ No sub: {users - active}"
    )
    await callback.answer()


@router.callback_query(F.data == "admin_users")
async def admin_users(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    users = await count_users()
    await callback.answer(f"👥 {users} user", show_alert=True)


@router.callback_query(F.data == "admin_clear_cache")
async def clear_cache_cb(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    SEARCH_CACHE.clear()
    await callback.answer("Cache tozalandi ✅", show_alert=True)



@router.callback_query(F.data == "admin_stats_full")
async def full_stats(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer()
        return

    stats = await get_today_stats()

    await callback.message.edit_text(
        f"""📊 Bugungi statistika

👥 Yangi userlar: {stats['new_users']}

🚫 Botni bloklaganlar: {stats['bot_blocked']}
⛔ Admin ban qilganlar: {stats['banned']}

⏳ Bugun obunasi tugagan: {stats['expired']}

💎 Ruxsat berilgan: {stats['grants']} marta
📅 Jami kun: {stats['total_days']} kun
"""
    )
    await callback.answer()
