"""Takror filmlar: nom tozalash, birlashtirish, ajratish va skript."""

import unittest

from scripts.merge_duplicates import apply_all, plan_rekeys, plan_titles
from service.film_merge import base_key, clean_title, plan_merges
from tests.pg_helpers import PgTestCase


def row(i, title, year=None, tmdb=None, duration=None, key=None):
    from service.quality import variant_key

    return {"id": i, "channel_id": -100, "message_id": i, "title": title,
            "variant_key": key or variant_key(title), "year": year,
            "tmdb": tmdb and f"tmdb:{tmdb}", "duration": duration}


class CleanTitleTest(unittest.TestCase):

    def test_noise_removed(self):
        for raw, clean in [
            ("🎬 Nomi : Morbius", "Morbius"), ("🎞 Kino Nomi: Joker", "Joker"),
            ("​​🎬 LOGAN (O'zbek tilida)", "LOGAN"), ("👌 Dune", "Dune"),
            ('✎ "Zombilar Makoni" b/f', "Zombilar Makoni"),
            ("🎬X-MEN QORA QAQNUS (AQSH FILM)", "X-MEN QORA QAQNUS"),
            ("Qiyofadosh (", "Qiyofadosh"), ("FLESH 2023🔥", "FLESH 2023"),
            ("Kino nomi:Qo'rquv xonasi", "Qo'rquv xonasi"),
            ("🎬 ꜰɪʟᴍ ɴᴏᴍɪ - Qora minora", "Qora minora"),
            ("🎬Kino Nomi: ''Kelajak Sayyorasi\"", "Kelajak Sayyorasi"),
        ]:
            self.assertEqual(clean_title(raw), clean)

    def test_real_numbers_kept(self):
        for t in ("12 Jahldor erkak", "47 metr pastga 1", "1+1", "1917", "13 minut",
                  "37-Hudud", "G'alati ishlar", "#Tirik", "(500) kun", "Avatar (2025)",
                  "Qora Telefon 2 qism", "Ivan va Bo'ri 6-qism",
                  'Hazratlari "Botmagan Quyosh"', '"Yovuz O\'liklar" qora kitob'):
            self.assertEqual(clean_title(t), t)
        self.assertEqual(base_key("temir odam 3 2013"), "temir odam 3")
        self.assertEqual(base_key("transformerlar 1"), "transformerlar")
        self.assertEqual(base_key("1917"), "1917")


class PlanMergesTest(unittest.TestCase):

    def merged(self, *rows, **kw):
        merges, review = plan_merges(list(rows), **kw)
        return [(m["from_key"], m["to_key"]) for m in merges], [x["why"] for x in review]

    def test_stray_number_same_tmdb(self):
        merges, review = plan_merges([
            row(1, "777 Charli laqabli it", 2022, 634120),
            row(2, "Charli laqabli it", 2022, 634120)])
        self.assertEqual([(m["from_key"], m["to_key"], m["strip_number"]) for m in merges],
                         [("777 charli laqabli it", "charli laqabli it", True)])
        self.assertEqual(review, [])

    def test_number_without_evidence_is_only_reviewed_or_ignored(self):
        self.assertEqual(self.merged(row(1, "12 maymun", 1995), row(2, "Maymun", 2025)), ([], []))

    def test_typo_year_suffix_and_noise(self):
        self.assertEqual(self.merged(row(1, "Nildagi qotilik", 2022, 5),
                                     row(2, "Nildagi qotillik", 2022, 5))[0],
                         [("nildagi qotilik", "nildagi qotillik")])
        self.assertEqual(self.merged(row(1, "Temir odam 3 (2013)", 2013),
                                     row(2, "Temir odam 3", 2013))[0],
                         [("temir odam 3 2013", "temir odam 3")])

    def test_doubtful_pairs_go_to_review(self):
        for a, b, why in [
            (row(1, "Qasoskorlar", 2015, 9), row(2, "Qasoskorlar 2", 2015, 9), "raqami har xil"),
            (row(1, "Adolat Ligasi 1-qism", 2021, 9), row(2, "Adolat Ligasi 5-qism", 2021, 9),
             "raqami har xil"),
            (row(1, "Yura davri", 2025, 9), row(2, "Yura davri dunyosi", 2025, 9),
             "nomi o'xshamaydi"),
            (row(1, "Boyqa", 2016, 9, 5000), row(2, "Boyka", 2016, 9, 6000),
             "uzunligi har xil"),
            (row(1, "🎬 Nomi: Begona"), row(2, "Begona"), "yili / TMDB noma'lum"),
        ]:
            self.assertEqual(self.merged(a, b), ([], [why]), why)
        # admin ruxsat bersa birlashadi; ataylab ajratilgan "#2" esa so'ralmaydi
        self.assertEqual(len(self.merged(row(1, "Hulk", 2008, 9), row(2, "Ajoyib Halk", 2008, 9),
                                         include={"tmdb:9"})[0]), 1)
        self.assertEqual(self.merged(row(1, "Avatar", 2009, 9),
                                     row(2, "Avatar", 2009, 9, key="avatar#2")), ([], []))


class MergePgTest(PgTestCase):

    async def _post(self, mid, title, *, year=None, tmdb=None, **kw):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[title], message_id=mid,
                                     channel_id=-100, kind="film", **kw)
        async with self.pool.acquire() as conn:
            i = await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)
            if year or tmdb:
                await conn.execute(
                    "INSERT INTO movie_metadata (movie_id, release_year, metadata_source,"
                    " review_status) VALUES ($1, $2, $3, 'approved')",
                    i, year, f"tmdb:{tmdb}" if tmdb else "manual")
            return i

    async def _key(self, i):
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT variant_key FROM movies WHERE id=$1", i)

    async def test_script_merges_and_keeps_ratings(self):
        from db.catalog import get_catalog_movies, get_movie_variants
        from db.feedback import film_key_of, rating_summary, set_rating
        from db.film_groups import GROUP_ROWS_SQL
        from service.search import find_top_movies

        a = await self._post(1, "777 Charli laqabli it", year=2022, tmdb=634120, quality=480)
        b = await self._post(2, "Charli laqabli it", year=2022, tmdb=634120, quality=1080)
        n = await self._post(3, "🎬 Nomi: Dune", year=2021)
        await set_rating(1, a, 10)
        await set_rating(1, b, 6)            # keyingi bahosi qoladi
        await set_rating(2, a, 8)
        await set_rating(3, n, 7)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE movie_ratings SET updated_at = score"
                               " WHERE user_id = 1")       # 10 - yangiroq
            rows = [dict(r) for r in await conn.fetch(GROUP_ROWS_SQL + " ORDER BY m.id")]
            merges, review = plan_merges(rows)
            self.assertEqual(review, [])
            rekeys = plan_rekeys(rows, merges)
            self.assertEqual([k["to_key"] for k in rekeys], ["dune"])
            await apply_all(conn, rows, plan_titles(rows), merges, rekeys)
            titles = {r["id"]: r["title_raw"] for r in await conn.fetch("SELECT * FROM movies")}
            again = [dict(r) for r in await conn.fetch(GROUP_ROWS_SQL)]
        self.assertEqual(titles, {a: "Charli laqabli it", b: "Charli laqabli it", n: "Dune"})
        self.assertEqual((plan_merges(again), plan_titles(again)), (([], []), []))

        self.assertEqual(sorted(m["id"] for m in await get_catalog_movies(10)), [b, n])
        self.assertEqual([v["label"] for v in await get_movie_variants(b)], ["1080p", "480p"])
        fk = await film_key_of(a)
        self.assertEqual((await rating_summary([fk]))[fk], {"avg": 9.0, "count": 2})
        self.assertEqual((await rating_summary(["dune"]))["dune"]["count"], 1)
        self.assertTrue(await find_top_movies("777 Charli", limit=5))      # eski nom alias

        # keyingi safar ham "777 ..." nomi shu filmga tushadi, tahrirda ajralmaydi
        c = await self._post(4, "777 Charli laqabli it 720p")
        self.assertEqual(await self._key(c), "charli laqabli it")
        await self._post(1, "777 Charli laqabli it", replace_aliases=True)
        self.assertEqual(await self._key(a), "charli laqabli it")

    async def test_new_post_merges_by_tmdb_id(self):
        from db.film_groups import merge_same_tmdb

        a = await self._post(1, "Nildagi qotillik", year=2022, tmdb=505026)
        b = await self._post(2, "Nildagi qotilik", year=2022, tmdb=505026)
        x = await self._post(3, "Nildagi qotillik 2", year=2022, tmdb=505026)
        self.assertEqual(len(await merge_same_tmdb(b)), 1)
        self.assertEqual(await self._key(a), await self._key(b))
        self.assertNotEqual(await self._key(x), await self._key(a))

    async def test_remake_gets_its_own_card(self):
        from db.catalog import get_catalog_movies
        from db.film_groups import separate_other_film

        old = await self._post(1, "Dune", year=1984)
        new = await self._post(2, "Dune")
        self.assertEqual(await separate_other_film(new, 2021), "dune#y2021")
        third = await self._post(3, "Dune 1080p")
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO movie_metadata (movie_id, caption_year,"
                               " review_status) VALUES ($1, 2021, 'pending')", new)
        self.assertEqual(await separate_other_film(third, 2020), "dune#y2021")
        self.assertEqual(await self._key(old), "dune")
        self.assertIn(old, [m["id"] for m in await get_catalog_movies(10)])

        s = await self._post(4, "Qasos", duration=5400)
        t = await self._post(5, "Qasos", duration=7800)       # yilsiz: uzunligi boshqa
        self.assertEqual(await separate_other_film(t, None), "qasos#2")
        self.assertEqual(await self._key(s), "qasos")

    async def test_same_title_and_year_is_one_card(self):
        from db.catalog import get_catalog_movies
        from db.feedback import collapse_variants

        await self._post(1, "Joker", year=2019)
        b = await self._post(2, "Joker", year=2019)
        self.assertEqual([m["id"] for m in await get_catalog_movies(10)], [b])
        items = [{"channel_id": -100, "message_id": m, "title": "Joker"} for m in (1, 2)]
        self.assertEqual(len(await collapse_variants(items)), 1)

    async def test_parts_of_a_film_stay_separate(self):
        from db.catalog import get_catalog_movies
        from db.film_groups import GROUP_ROWS_SQL

        a = await self._post(1, "Ivan va Bo'ri", year=2022, tmdb=7, episode=5)
        b = await self._post(2, "Ivan va Bo'ri", year=2022, tmdb=7, episode=6)
        self.assertEqual(await self._key(a), "ivan and bori 5 qism")
        self.assertEqual(sorted(m["id"] for m in await get_catalog_movies(10)), [a, b])
        async with self.pool.acquire() as conn:
            rows = [dict(r) for r in await conn.fetch(GROUP_ROWS_SQL)]
        self.assertEqual((plan_merges(rows)[0], plan_rekeys(rows, [])), ([], []))

    async def test_rename_keeps_ratings(self):
        from db.feedback import my_rating, set_rating
        from db.movie_meta import update_movie_info

        a = await self._post(1, "Avatr")
        await set_rating(5, a, 9)
        await update_movie_info(a, actor_id=1, title="Avatar")
        self.assertEqual(await my_rating(5, "avatar"), 9)
        await self._post(1, "Avatar suv yo'li", replace_aliases=True)     # kanaldagi tahrir
        self.assertEqual(await my_rating(5, "avatar suv yoli"), 9)


if __name__ == "__main__":
    unittest.main()
