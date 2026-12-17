
import os
from dotenv import load_dotenv

load_dotenv(override=False)

TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))

_allowed_channel_ids_raw = os.getenv("ALLOWED_CHANNEL_IDS", "").strip()
try:
    ALLOWED_CHANNEL_IDS = {CHANNEL_ID}
    ALLOWED_CHANNEL_IDS.update(
        int(item.strip())
        for item in _allowed_channel_ids_raw.split(",")
        if item.strip()
    )
except ValueError as exc:
    raise RuntimeError(
        "ALLOWED_CHANNEL_IDS noto'g'ri. Kanal ID larni vergul bilan ajrating."
    ) from exc

# Seriallar kanallari: bu kanallardagi har bir video/fayl serial qismi
# sifatida saqlanadi (fasl va qism raqami caption'dan). Seriallar bepul.
_series_channel_ids_raw = os.getenv("SERIES_CHANNEL_IDS", "").strip()
try:
    SERIES_CHANNEL_IDS = {
        int(item.strip())
        for item in _series_channel_ids_raw.split(",")
        if item.strip()
    }
except ValueError as exc:
    raise RuntimeError(
        "SERIES_CHANNEL_IDS noto'g'ri. Kanal ID larni vergul bilan ajrating."
    ) from exc

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# Mini App manzili (masalan https://kino-moz-api.up.railway.app).
# Bo'sh bo'lsa /start da katalog tugmasi ko'rsatilmaydi.
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
if WEBAPP_URL and not WEBAPP_URL.startswith("https://"):
    raise RuntimeError("WEBAPP_URL https:// bilan boshlanishi kerak")

# Barcha admin ID lar bitta joyda boshqariladi
_admin_ids_raw = (
    os.getenv("ADMIN_IDS", "").strip()
    or "7040085454,8443292780"
)

try:
    ADMIN_IDS = {
        int(item.strip())
        for item in _admin_ids_raw.split(",")
        if item.strip()
    }
except ValueError as exc:
    raise RuntimeError(
        "ADMIN_IDS noto'g'ri. ID larni vergul bilan ajrating."
    ) from exc

if not ADMIN_IDS:
    raise RuntimeError("ADMIN_IDS bo'sh bo'lmasligi kerak")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN yoki TOKEN .env faylida ko'rsatilmagan")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL .env faylida ko'rsatilmagan")

if CHANNEL_ID == 0:
    raise RuntimeError("CHANNEL_ID .env faylida noto'g'ri yoki ko'rsatilmagan")
