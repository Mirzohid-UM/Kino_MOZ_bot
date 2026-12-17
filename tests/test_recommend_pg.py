"""Ko'rish tarixi va "Sizga yoqishi mumkin" tavsiyalari."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.pg_helpers import PgTestCase


class FilmsCase(PgTestCase):
    """Oltita film: janrlari bilan, ikkitasi bitta filmning ikki sifati."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ids = {}
        for mid, (title, genres) in enumerate([
            ("Qasoskor 720p", ["Jangari"]), ("Qasoskor 1080p", ["Jangari"]),
            ("Jang maydoni", ["Jangari"]), ("Tez va kuchli", ["Jangari", "Drama"]),
            ("Yigi", ["Drama"]), ("Kulgu", ["Komediya"]),
        ], 1):
            self.ids[title] = await self.film(mid, title, genres)

    async def film(self, mid, title, genres, status="approved"):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[], message_id=mid, channel_id=-100)
        async with self.pool.acquire() as conn:
            movie_id = await conn.fetchval("SELECT id FROM movies WHERE message_id = $1", mid)
            await conn.execute(
                """INSERT INTO movie_metadata (movie_id, genres, review_status, updated_at)
                   VALUES ($1, $2, $3, 1)""", movie_id, genres, status)
        return movie_id


class RecommendTest(FilmsCase):

    async def titles(self, uid=7):
        from db.recommend import recommendations
        return [m["title"] for m in await recommendations(uid)]

    async def test_no_history_gives_nothing(self):
        self.assertEqual(await self.titles(), [])

    async def test_watched_genre_is_recommended_without_the_watched_film(self):
        from db.recommend import record_watch

        await record_watch(7, self.ids["Qasoskor 720p"])
        await record_watch(7, self.ids["Qasoskor 1080p"])
        # Boshqa sifati ham ko'rilgan hisoblanadi; sof jangari birinchi.
        self.assertEqual(await self.titles(), ["Jang maydoni", "Tez va kuchli"])
        self.assertEqual(await self.titles(8), [])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetch("SELECT times FROM watch_events"), [(2,)])

    async def test_ratings_raise_and_lower_genres(self):
        from db.feedback import set_rating
        from db.recommend import record_watch

        await record_watch(7, self.ids["Qasoskor 720p"])
        await set_rating(7, self.ids["Qasoskor 720p"], 1)
        self.assertEqual(await self.titles(), [])      # janr bo'yicha hech narsa yo'q
        await set_rating(7, self.ids["Yigi"], 10)
        # Drama +2.25, jangari -1.25: aralash film ijobiy qoladi.
        self.assertEqual(await self.titles(), ["Tez va kuchli"])

    async def test_hidden_metadata_and_series_are_not_used(self):
        from db.recommend import record_watch

        await self.film(20, "Tekshirilmagan", ["Jangari"], status="pending")
        other = await self.film(21, "Serial", ["Jangari"])
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE movies SET kind='series', kind_source='manual' WHERE id=$1", other)
        await record_watch(9, other)
        self.assertEqual(await self.titles(9), [])
        await record_watch(7, self.ids["Qasoskor 720p"])
        self.assertEqual(await self.titles(), ["Jang maydoni", "Tez va kuchli"])

    async def test_rating_alone_is_enough(self):
        from db.feedback import set_rating

        await set_rating(7, self.ids["Qasoskor 720p"], 8)        # hech narsa ko'rmagan
        self.assertEqual(await self.titles(), ["Jang maydoni", "Tez va kuchli"])

    async def test_films_without_genres_fall_back_to_popular(self):
        """Jonli testdagi holat: ikkita kino baholangan, ikkalasida ham janr yo'q."""
        from db.feedback import set_rating
        from db.recommend import recommend

        a, b = [await self.film(i, t, []) for i, t in ((30, "Patrul"), (31, "Jannat"))]
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE movie_metadata SET poster_url = 'p' WHERE movie_id <> $1",
                               self.ids["Yigi"])
        self.assertEqual(await recommend(7), ([], "popular"))    # tarix yo'q
        await set_rating(7, a, 10)
        await set_rating(7, b, 10)
        await set_rating(8, self.ids["Kulgu"], 9)
        await set_rating(8, self.ids["Jang maydoni"], 2)
        items, basis = await recommend(7)
        # Baholangani birinchi; past baholi, postersiz va o'zi baholaganlari yo'q.
        self.assertEqual(([m["title"] for m in items], basis),
                         (["Kulgu", "Tez va kuchli", "Qasoskor 1080p"], "popular"))
        await set_rating(7, self.ids["Qasoskor 720p"], 1)        # jangari yoqmadi
        self.assertEqual([m["title"] for m in (await recommend(7))[0]], ["Kulgu"])

    async def test_history_follows_merged_film(self):
        from db.film_groups import merge_keys
        from db.recommend import record_watch

        await record_watch(7, self.ids["Jang maydoni"])
        async with self.pool.acquire() as conn:
            key = {r["id"]: r["variant_key"] for r in await conn.fetch(
                "SELECT id, variant_key FROM movies")}
            async with conn.transaction():
                await merge_keys(conn, key[self.ids["Jang maydoni"]],
                                 key[self.ids["Qasoskor 720p"]], "test")
        self.assertEqual(await self.titles(), ["Tez va kuchli"])

    async def test_api_and_bot_record_the_watch(self):
        import handlers.feedback as fb
        import webapp.api.routes as routes

        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bot=MagicMock())))
        routes._LAST_WATCH.clear()
        with patch.object(routes, "require_active_subscription", AsyncMock()), \
             patch.object(routes, "safe_copy_with_ttl", AsyncMock(return_value=True)):
            await routes.watch_movie(self.ids["Qasoskor 720p"], request, user={"id": 7})
            res = await routes.catalog_recommended(user={"id": 7})
        items = res["items"]
        self.assertEqual(res["basis"], "genres")
        self.assertEqual([i["title"] for i in items], ["Jang maydoni", "Tez va kuchli"])
        self.assertEqual(items[0]["rating_count"], 0)

        await fb.send_rating_prompt(MagicMock(send_message=AsyncMock()), 8, self.ids["Yigi"])
        self.assertEqual(await self.titles(8), ["Tez va kuchli"])



class TopAndRandomTest(FilmsCase):
    """Top-10 (kun / hafta / oy) va tasodifiy kino."""

    async def watch_at(self, uid, movie_id, when):
        from db.recommend import record_watch

        await record_watch(uid, movie_id)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE watch_events SET last_at = $1 WHERE user_id = $2", when, uid)

    async def test_top_counts_people_in_the_period(self):
        from db.recommend import top_films

        now = int(time.time())
        await self.watch_at(1, self.ids["Kulgu"], now - 60)
        await self.watch_at(2, self.ids["Kulgu"], now - 120)
        await self.watch_at(3, self.ids["Yigi"], now - 50)
        for _ in range(5):                                                   # bitta odam 5 marta
            await self.watch_at(4, self.ids["Tez va kuchli"], now - 40)
        await self.watch_at(5, self.ids["Qasoskor 720p"], now - 30)
        await self.watch_at(6, self.ids["Qasoskor 1080p"], now - 30)         # o'sha film, boshqa sifat
        await self.watch_at(7, self.ids["Jang maydoni"], now - 10 * 86400)   # haftadan eski

        week = await top_films(now - 7 * 86400)
        # 2 kishi: Qasoskor (ikki sifati bitta film, yangiroq) va Kulgu; keyin 1 kishilik.
        self.assertEqual([(m["title"].split()[0], m["viewers"]) for m in week],
                         [("Qasoskor", 2), ("Kulgu", 2), ("Tez", 1), ("Yigi", 1)])
        month = [m["title"] for m in await top_films(now - 30 * 86400)]
        self.assertIn("Jang maydoni", month)
        self.assertEqual(await top_films(now + 1), [])

    async def test_random_needs_a_poster(self):
        from db.recommend import random_films

        self.assertEqual(await random_films(), [])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE movie_metadata SET poster_url = 'p' WHERE movie_id = $1",
                               self.ids["Kulgu"])
        self.assertEqual([m["title"] for m in await random_films(3)], ["Kulgu"])

    async def test_api_top_and_random(self):
        from fastapi import HTTPException
        import webapp.api.routes as routes

        await self.watch_at(1, self.ids["Kulgu"], int(time.time()))
        with patch.object(routes, "require_active_subscription", AsyncMock()):
            res = await routes.catalog_top("day", user={"id": 1})
            self.assertEqual([m["title"] for m in res["items"]], ["Kulgu"])
            self.assertEqual(res["items"][0]["rating_count"], 0)
            with self.assertRaises(HTTPException):
                await routes.catalog_top("year", user={"id": 1})
            self.assertEqual((await routes.catalog_random(user={"id": 1}))["items"], [])
