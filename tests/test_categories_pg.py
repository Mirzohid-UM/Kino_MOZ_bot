"""Bo'limlar: multfilm, anime, K-drama, hind va turk kinolari (janr + TMDB tili)."""

from unittest.mock import AsyncMock, patch

from tests.pg_helpers import PgTestCase


class CategoriesTest(PgTestCase):

    async def film(self, conn, mid, title, genres, lang, status="approved", tmdb=None):
        await self.add(conn, mid, title, kind="film", kind_source="manual")
        movie_id = await conn.fetchval("SELECT id FROM movies WHERE message_id = $1", mid)
        await conn.execute(
            """INSERT INTO movie_metadata (movie_id, genres, original_language,
                   metadata_source, review_status, caption_genres, updated_at)
               VALUES ($1, $2, $3, $4, $5, $6, 1)""",
            movie_id, genres, lang, f"tmdb:{tmdb or mid}", status,
            ["Multfilm"] if status != "approved" and "Multfilm" in genres else None)
        return movie_id

    async def asyncSetUp(self):
        await super().asyncSetUp()
        async with self.pool.acquire() as conn:
            await self.film(conn, 1, "Avatar", ["Ilmiy-fantastik"], "en")
            await self.film(conn, 2, "Boshqotirma", ["Multfilm", "Komediya"], "en")
            await self.film(conn, 3, "Ruhlar olami", ["Multfilm", "Fentezi"], "ja")
            await self.film(conn, 4, "Parazit", ["Triller"], "ko")
            await self.film(conn, 5, "Pathaan", ["Jangari"], "hi")
            await self.film(conn, 6, "Bahubali", ["Jangari"], "te")
            await self.film(conn, 7, "Ayla", ["Drama"], "tr")
            # TMDB taklifi hali tasdiqlanmagan: tili hisobga olinmaydi, lekin
            # post matnidagi "Multfilm" janri bo'yicha multfilm bo'ladi.
            await self.film(conn, 8, "Tasdiqlanmagan anime", ["Multfilm"], "ja", status="pending")
            await self.film(conn, 9, "Tasdiqlanmagan koreys", ["Drama"], "ko", status="pending")
            await self.add(conn, 10, "Metadatasiz kino", kind="film", kind_source="manual")

    async def titles(self, category):
        from db.catalog import get_catalog_movies
        return sorted(m["title"] for m in await get_catalog_movies(limit=50, category=category))

    async def test_each_category_gets_its_films(self):
        self.assertEqual(await self.titles("multfilm"),
                         ["Boshqotirma", "Tasdiqlanmagan anime"])
        self.assertEqual(await self.titles("anime"), ["Ruhlar olami"])
        self.assertEqual(await self.titles("kdrama"), ["Parazit"])
        self.assertEqual(await self.titles("hind"), ["Bahubali", "Pathaan"])
        self.assertEqual(await self.titles("turk"), ["Ayla"])
        self.assertEqual(await self.titles("kino"),
                         ["Avatar", "Metadatasiz kino", "Tasdiqlanmagan koreys"])
        self.assertEqual(len(await self.titles(None)), 10)

    async def test_facets_count_every_category_in_order(self):
        from db.catalog import get_catalog_facets

        cats = (await get_catalog_facets())["categories"]
        self.assertEqual([(c["key"], c["count"]) for c in cats], [
            ("kino", 3), ("multfilm", 2), ("anime", 1), ("kdrama", 1),
            ("hind", 2), ("turk", 1),
        ])
        self.assertEqual(cats[2]["name"], "Anime")

    async def test_facets_scoped_to_category(self):
        from db.catalog import get_catalog_facets

        everything = await get_catalog_facets()
        anime = await get_catalog_facets("anime")
        hind = await get_catalog_facets("hind")
        self.assertEqual(anime["genres"], [{"name": "Fentezi", "count": 1},
                                           {"name": "Multfilm", "count": 1}])
        self.assertEqual(hind["genres"], [{"name": "Jangari", "count": 2}])
        self.assertIn("Drama", [g["name"] for g in everything["genres"]])
        # Bo'lim tanlansa ham bo'limlar sonlari butun katalog bo'yicha qoladi.
        self.assertEqual(anime["categories"], everything["categories"])

    async def test_search_respects_category(self):
        from db.catalog import search_catalog_movies

        found = await search_catalog_movies("Pathaan", category="hind")
        self.assertEqual([m["title"] for m in found], ["Pathaan"])
        self.assertEqual(await search_catalog_movies("Pathaan", category="anime"), [])

    async def test_api_filters_and_rejects_unknown(self):
        from fastapi import HTTPException
        import webapp.api.routes as routes

        with patch.object(routes, "require_active_subscription", AsyncMock()):
            res = await routes.catalog_movies(q=None, limit=24, offset=0, genre=None,
                                              decade=None, category="anime", user={"id": 1})
            self.assertEqual([m["title"] for m in res["items"]], ["Ruhlar olami"])
            with self.assertRaises(HTTPException) as err:
                await routes.catalog_movies(q=None, limit=24, offset=0, genre=None,
                                            decade=None, category="serial", user={"id": 1})
            self.assertEqual(err.exception.status_code, 400)


class LanguageStorageTest(PgTestCase):

    async def test_tmdb_row_saves_language_and_later_rows_keep_it(self):
        from scripts.fetch_tmdb_posters import Match, metadata_row, write_rows

        async with self.pool.acquire() as conn:
            await self.add(conn, 1, "Ruhlar olami", kind="film", kind_source="manual")
            mid = await conn.fetchval("SELECT id FROM movies WHERE message_id = 1")
            m = Match(movie_id=mid, title="Ruhlar olami")
            m.status = "approved"
            m.tmdb = {"id": 129, "poster_path": "/p.jpg", "genre_ids": [16, 14],
                      "release_date": "2001-07-20", "original_language": "JA"}
            row = metadata_row(m, "")
            self.assertEqual(row["original_language"], "ja")
            await write_rows(conn, [row])
            # Keyingi yozuvda til kelmasa (eski chaqiruvlar), saqlangani qoladi.
            await write_rows(conn, [{**row, "original_language": None}])
            self.assertEqual(await conn.fetchval(
                "SELECT original_language FROM movie_metadata WHERE movie_id = $1", mid), "ja")

        from db.catalog import get_catalog_movies
        self.assertEqual([m["title"] for m in await get_catalog_movies(category="anime")],
                         ["Ruhlar olami"])

    async def test_backfill_fills_only_missing_languages(self):
        from scripts.backfill_tmdb_language import backfill_languages

        async with self.pool.acquire() as conn:
            ids = []
            for mid, title in enumerate(["A", "B", "C", "D"], 1):
                await self.add(conn, mid, title, kind="film", kind_source="manual")
                ids.append(await conn.fetchval("SELECT id FROM movies WHERE message_id=$1", mid))
            await conn.execute(
                """INSERT INTO movie_metadata (movie_id, metadata_source, review_status,
                       original_language, updated_at) VALUES
                   ($1, 'tmdb:10', 'approved', NULL, 1),
                   ($2, 'tmdb:10', 'approved', NULL, 1),
                   ($3, 'tmdb:20', 'approved', 'en', 1),
                   ($4, 'manual', 'approved', NULL, 1)""", *ids)
            api = AsyncMock()
            api.movie.side_effect = lambda i: {"original_language": "ko"} if i == 10 else None

            dry = await backfill_languages(conn, api, apply=False)
            self.assertEqual(dry, {"todo": 1, "found": 1, "missing": 0, "langs": {"ko": 1}})
            self.assertIsNone(await conn.fetchval(
                "SELECT original_language FROM movie_metadata WHERE movie_id=$1", ids[0]))

            await backfill_languages(conn, api, apply=True)
            got = dict(await conn.fetch(
                "SELECT movie_id, original_language FROM movie_metadata ORDER BY movie_id"))
            self.assertEqual(got, {ids[0]: "ko", ids[1]: "ko", ids[2]: "en", ids[3]: None})
            api.movie.assert_called_with(10)          # 20 ning tili bor, manual tegilmaydi
            self.assertEqual(api.movie.call_count, 2)  # dry + apply, har birida bitta
