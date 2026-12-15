"""Tavsif tili: o'zbekcha, keyin inglizcha, ruscha hech qachon."""

import unittest
from unittest.mock import AsyncMock, MagicMock

from scripts.fetch_tmdb_posters import Tmdb, fix_overviews
from tests.pg_helpers import PgTestCase


class OverviewLanguageTest(unittest.IsolatedAsyncioTestCase):

    async def overview(self, texts):
        api = Tmdb(MagicMock(), api_key="test")
        self.langs = []

        async def movie(tmdb_id, lang="en-US"):
            self.langs.append(lang)
            return {"overview": texts.get(lang, "")}

        api.movie = movie
        return await api.overview(49051)

    async def test_order(self):
        every = {"uz-UZ": "Bilbo", "en-US": "Bilbo Baggins", "ru-RU": "Бильбо"}
        self.assertEqual(await self.overview(every), "Bilbo")
        self.assertEqual(await self.overview({**every, "uz-UZ": " "}), "Bilbo Baggins")
        self.assertEqual(await self.overview({"ru-RU": "Бильбо"}), "")
        self.assertNotIn("ru-RU", self.langs)


class FixOverviewsTest(PgTestCase):

    async def test_only_russian_tmdb_rows_change(self):
        rows = [("tmdb:1", "Бильбо"), ("tmdb:2", "Нет перевода"), ("tmdb:3", "English"),
                ("manual", "Админ матни")]
        api = MagicMock(overview=AsyncMock(side_effect=lambda i: {1: "Bilbo"}.get(i, "")))
        async with self.pool.acquire() as conn:
            for i, (source, text) in enumerate(rows, 1):
                await self.add(conn, i, f"Kino {i}")
                await conn.execute(
                    """INSERT INTO movie_metadata (movie_id, description, metadata_source,
                                                   review_status, updated_at)
                       SELECT id, $2, $3, 'approved', 1 FROM movies WHERE message_id = $1""",
                    i, text, source)

            async def texts():
                return [r[0] for r in await conn.fetch(
                    "SELECT description FROM movie_metadata ORDER BY movie_id")]

            before = await texts()
            stats = await fix_overviews(conn, api, apply=False)
            self.assertEqual(stats, {"russian": 2, "replace": 1, "no_text": 1})
            self.assertEqual(await texts(), before)
            await fix_overviews(conn, api, apply=True)
            self.assertEqual(await texts(), ["Bilbo", *before[1:]])
