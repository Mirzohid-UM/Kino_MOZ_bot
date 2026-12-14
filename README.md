# 🎬 Kino MOZ Bot

Telegram bot for searching and watching movies inside Telegram channels.

## 🚀 Features
- Movie search with fuzzy matching
- PostgreSQL database storage
- Subscription / access control
- Auto-delete service messages (TTL)
- Inline navigation and pagination
- Admin tools for managing content

## 🛠 Tech stack
- Python 3.11+
- aiogram
- PostgreSQL (asyncpg, pg_trgm)
- RapidFuzz
- FastAPI + React/Vite Mini App (`Dockerfile.api`)

## ⚙️ Setup

Set `CHANNEL_ID` to the primary movie channel. To accept posts from additional
channels, set `ALLOWED_CHANNEL_IDS` to a comma-separated list of their numeric
Telegram channel IDs. The primary `CHANNEL_ID` is always allowed; if
`ALLOWED_CHANNEL_IDS` is unset, only that channel is accepted.

```bash
git clone https://github.com/Mirzohid-UM/Kino_MOZ_bot.git
cd Kino_MOZ_bot
pip install -r requirements.txt
