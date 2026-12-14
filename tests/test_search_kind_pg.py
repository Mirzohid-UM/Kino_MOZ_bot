"""Qidiruv, Mini App katalogi va statistika: junk hech qayerda yo'q,
Mini App faqat filmlar (lokal PostgreSQL)."""

from tests.pg_helpers import PgTestCase


class SearchKindTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        async with self.pool.acquire() as conn:
            await self.add(conn, 1, "Jigar 1")
            await self.add(conn, 2, "Jigar 2", kind="series")
            await self.add(conn, 3, "Jigar reklama", kind="junk")
            await self.add(conn, 4, "Avatar")
            await self.add(conn, 5, "random", kind="junk")
            await conn.execute(
                "UPDATE movies SET season = 1, episode = 2 WHERE message_id = 2"
            )
            # alias orqali topiladigan junk ham chiqmasligi kerak
            await conn.execute(
                """
                INSERT INTO movie_aliases (channel_id, message_id, alias_raw,
                                           alias_norm, created_at)
                VALUES (-100, 5, 'Avatar random', 'avatar random', 0)
                """
            )

    async def test_find_top_movies(self):
        from service.search import find_top_movies

        res = await find_top_movies("jigar")
        got = {(r["message_id"], r["kind"], r["season"], r["episode"]) for r in res}
        self.assertEqual(got, {(1, "film", None, None), (2, "series", 1, 2)})

        res = await find_top_movies("avatar")
        self.assertEqual([r["message_id"] for r in res], [4])

        self.assertEqual(await find_top_movies("random"), [])

    async def test_fuzzy_and_recent_exclude_junk(self):
        from db.movies import get_movies_fuzzy_candidates, get_movies_limit

        fuzzy = await get_movies_fuzzy_candidates("jigarr")
        self.assertEqual({r["message_id"] for r in fuzzy}, {1, 2})
        self.assertTrue(all("kind" in r for r in fuzzy))

        recent = await get_movies_limit(100)
        self.assertEqual({r["message_id"] for r in recent}, {1, 2, 4})

    async def test_catalog_films_only(self):
        from db.catalog import (
            get_catalog_movie, get_catalog_movies, get_movie_source,
            search_catalog_movies,
        )

        lst = await get_catalog_movies(limit=50)
        self.assertEqual({r["title"] for r in lst}, {"Jigar 1", "Avatar"})

        found = await search_catalog_movies("jigar")
        self.assertEqual([r["title"] for r in found], ["Jigar 1"])
        self.assertEqual(await search_catalog_movies("random"), [])

        async with self.pool.acquire() as conn:
            ids = {
                r["message_id"]: r["id"]
                for r in await conn.fetch("SELECT id, message_id FROM movies")
            }
        # junk: tafsilot ham, yuborish ham yo'q; serial id orqali ochiladi
        self.assertIsNone(await get_catalog_movie(ids[5]))
        self.assertIsNone(await get_movie_source(ids[5]))
        self.assertIsNotNone(await get_catalog_movie(ids[2]))
        self.assertIsNotNone(await get_movie_source(ids[4]))

    async def test_stats_exclude_junk(self):
        from db.stats import get_today_stats

        st = await get_today_stats()
        self.assertEqual((st["films"], st["series"]), (2, 1))
