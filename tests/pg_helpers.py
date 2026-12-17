"""Lokal PostgreSQL integratsion testlari uchun yordamchi.

TEST_DATABASE_URL berilmasa, testlar o'tkazib yuboriladi. Xavfsizlik uchun
faqat localhost dagi, nomi "_test" bilan tugaydigan baza qabul qilinadi:
testlar jadvallarni o'chirib qayta yaratadi.

    TEST_DATABASE_URL=postgresql://kino@127.0.0.1:55432/kino_test \
        python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import os
import unittest
from urllib.parse import urlsplit

TEST_DSN = os.getenv("TEST_DATABASE_URL", "").strip()


def _is_safe(dsn: str) -> bool:
    parts = urlsplit(dsn)
    host = parts.hostname or ""
    db = (parts.path or "").lstrip("/")
    return host in ("localhost", "127.0.0.1", "::1") and db.endswith("_test")


def skip_reason() -> str | None:
    if not TEST_DSN:
        return "TEST_DATABASE_URL berilmagan"
    if not _is_safe(TEST_DSN):
        return "TEST_DATABASE_URL localhost dagi *_test baza emas"
    return None


_TABLES = (
    "movie_metadata", "movie_aliases", "movies", "users", "user_access",
    "subscription_request_limits", "access_notifs", "access_request_messages",
    "access_requests", "audit_log", "search_logs", "pending_deletes",
    "movie_ratings", "movie_comments", "film_key_aliases",
    "watch_events", "watch_later", "genre_follows", "alert_prefs", "film_alerts",
    "rating_prompts", "episodes", "seasons", "series_aliases", "series",
)


class PgTestCase(unittest.IsolatedAsyncioTestCase):
    """Har bir test toza sxemada: jadvallar o'chiriladi va init_db() ishlaydi."""

    migrate = True

    async def asyncSetUp(self):
        reason = skip_reason()
        if reason:
            self.skipTest(reason)

        import db.core as core
        from db.migrations import init_db

        core._pool = None
        self.pool = await core.init_pool(dsn=TEST_DSN, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "DROP TABLE IF EXISTS " + ", ".join(_TABLES) + " CASCADE"
            )
        if self.migrate:
            await init_db()

    async def asyncTearDown(self):
        import db.core as core

        if core._pool is not None:
            await core._pool.close()
            core._pool = None

    async def add(self, conn, mid, title, *, channel=-100, kind=None,
                  kind_source=None, created_at=None):
        """Test uchun to'g'ridan-to'g'ri qator qo'shadi (aliassiz)."""
        from db.utils import normalize

        await conn.execute(
            """
            INSERT INTO movies (channel_id, message_id, title, title_raw,
                                title_norm, created_at)
            VALUES ($1, $2, $3, $3, $4, $5)
            """,
            channel, mid, title, normalize(title), created_at or mid,
        )
        if kind or kind_source:
            await conn.execute(
                """
                UPDATE movies
                SET kind = COALESCE($3, kind),
                    kind_source = COALESCE($4, kind_source)
                WHERE channel_id = $1 AND message_id = $2
                """,
                channel, mid, kind, kind_source,
            )
