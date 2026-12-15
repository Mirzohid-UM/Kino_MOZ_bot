"""scripts/fetch_tmdb_posters: so'rovni tozalash, moslik, yozish."""

import unittest
from unittest.mock import patch

import scripts.fetch_tmdb_posters as tmdb_mod
from scripts.fetch_tmdb_posters import (
    FILMS_SQL, Match, Tmdb, choose, clean_query, match_movie, metadata_row,
    write_rows, year_in,
)
from tests.pg_helpers import PgTestCase


def res(i, title, year="2010", poster="/p.jpg", original=None, genres=(28,),
        votes=5000):
    return {"id": i, "title": title, "original_title": original or title,
            "release_date": f"{year}-01-01", "poster_path": poster,
            "genre_ids": list(genres), "vote_count": votes}


class FakeTmdb:
    def __init__(self, by_query=None, by_id=None, by_multi=None, alt_names=None):
        self.by_multi = by_multi or {}
        self.alt_names = alt_names or {}
        self.by_query = by_query or {}
        self.by_id = by_id or {}
        self.queries = []

    async def search(self, query, year=None, lang="en-US"):
        self.queries.append((query, year))
        self.langs = getattr(self, "langs", []) + [lang]
        rs = self.by_query.get(query.casefold(), [])
        return [r for r in rs if not year or r["release_date"][:4] == str(year)]

    async def multi(self, query):
        self.queries.append((query, "multi"))
        return self.by_multi.get(query.casefold(), [])

    async def names(self, tmdb_id):
        return self.alt_names.get(tmdb_id, [])

    async def movie(self, tmdb_id, lang="en-US"):
        return self.by_id.get(tmdb_id)


class CleanQueryTest(unittest.TestCase):

    def test_clean(self):
        self.assertEqual(clean_query("🎬 Nomi : Morbius"), "Morbius")
        self.assertEqual(clean_query("🎞️Gorizont Chizig'i"), "Gorizont Chizig'i")
        self.assertEqual(clean_query("Qotilning Xotiralari."), "Qotilning Xotiralari")
        self.assertEqual(clean_query("Taksi 2"), "Taksi 2")
        self.assertEqual(clean_query("Dune (2021)"), "Dune")
        self.assertEqual(clean_query("🔥🔥"), "")
        self.assertEqual(year_in("Dune (2021)"), 2021)
        self.assertIsNone(year_in("Taksi 2"))


class ChooseTest(unittest.TestCase):

    def test_exact_title_approved(self):
        best, s, st = choose([res(1, "The Batman", "2022")], "The Batman", None, 90)
        self.assertEqual((best["id"], st), (1, "approved"))

    def test_unrelated_title_rejected(self):
        _, _, st = choose([res(1, "Ghostbusters")], "Arvoh ovchilari", None, 90)
        self.assertEqual(st, "none")

    def test_year_breaks_tie_and_no_poster_skipped(self):
        rs = [res(1, "Dune", "1984"), res(2, "Dune", "2021"),
              res(3, "Dune", "2021", poster=None)]
        best, _, st = choose(rs, "Dune", 2021, 90)
        self.assertEqual((best["id"], st), (2, "approved"))


class MatchMovieTest(unittest.IsolatedAsyncioTestCase):

    async def test_english_hint_used_first(self):
        api = FakeTmdb({"ghostbusters": [res(620, "Ghostbusters", "1984")]})
        m = await match_movie(api, {"id": 1, "title_raw": "Arvoh ovchilari",
                                    "title_norm": "arvoh ovchilari", "aliases": []},
                              {"arvoh ovchilari": {"en": "Ghostbusters", "year": 1984}})
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("approved", "en", 620))
        self.assertEqual(api.queries[0], ("Ghostbusters", 1984))

    async def test_alias_and_skip_and_tmdb_id(self):
        api = FakeTmdb({"taxi 2": [res(9, "Taxi 2", "2000")]},
                       {77: res(77, "Light Shop", "2024")})
        m = await match_movie(api, {"id": 2, "title_raw": "Taksi 2", "title_norm": "taksi 2",
                                    "aliases": ["Taksi 2", "Taxi 2"]}, {})
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("approved", "alias", 9))

        m = await match_movie(api, {"id": 3, "title_raw": "IOS uchun maxsus",
                                    "title_norm": "ios uchun maxsus", "aliases": []},
                              {"ios uchun maxsus": {"skip": True}})
        self.assertEqual((m.status, m.via), ("none", "skip"))

        m = await match_movie(api, {"id": 4, "title_raw": "X", "title_norm": "x",
                                    "aliases": []}, {"x": {"tmdb_id": 77}})
        self.assertEqual((m.status, m.tmdb["id"]), ("approved", 77))

    async def test_check_hint_goes_to_pending(self):
        api = FakeTmdb({"brother 2": [res(20992, "Brother 2", "2000")]},
                       {20992: res(20992, "Brother 2", "2000")})
        m = await match_movie(api, {"id": 7, "title_raw": "Aka 2", "title_norm": "aka 2",
                                    "aliases": []},
                              {"aka 2": {"en": "Brother 2", "year": 2000, "check": True}})
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("pending", "en", 20992))

        m = await match_movie(api, {"id": 8, "title_raw": "Aka 2", "title_norm": "aka 2",
                                    "aliases": []},
                              {"aka 2": {"tmdb_id": 20992, "check": True}})
        self.assertEqual((m.status, m.via), ("pending", "tmdb_id"))

    async def test_ru_hint_searches_russian(self):
        """Ruscha nom ru-RU da qidiriladi; "check" bo'lsa /pending ga tushadi."""
        film = res(4520, "Власть огня", "2002", original="Reign of Fire", votes=2000)
        api = FakeTmdb({"власть огня": [film]}, {4520: film})
        hints = {"olov saltanati": {"ru": "Власть огня", "year": 2002}}
        m = await match_movie(api, {"id": 9, "title_raw": "🎬 Nomi: Olov saltanati",
                                    "title_norm": "nomi olov saltanati", "aliases": []},
                              hints)
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("approved", "ru", 4520))
        self.assertEqual(api.langs[0], "ru-RU")

        hints["olov saltanati"]["check"] = True
        m = await match_movie(api, {"id": 9, "title_raw": "Olov saltanati",
                                    "title_norm": "olov saltanati", "aliases": []}, hints)
        self.assertEqual((m.status, m.via), ("pending", "ru"))

    def test_hint_key_cleans_title(self):
        from scripts.fetch_tmdb_posters import find_hint, hint_key

        self.assertEqual(hint_key("🎬Kino nomi:Qo'rquv xonasi"), "qorquv xonasi")
        self.assertEqual(hint_key("Katta O'yin (2017) O'zbek Tilida"),
                         hint_key("Katta O'yin O'zbek Tilida"))
        titles = {"qorquv xonasi": {"en": "Panic Room"}}
        self.assertEqual(find_hint({"title_norm": "x", "title_raw": "Qo'rquv xonasi"},
                                   titles), {"en": "Panic Room"})
        self.assertEqual(find_hint({"title_norm": "x", "title_raw": "Boshqa"}, titles), {})

    async def test_obscure_title_match_is_pending(self):
        api = FakeTmdb({"tor 2": [res(751149, "Tor 2", "1979", votes=3)]})
        m = await match_movie(api, {"id": 6, "title_raw": "Tor 2", "title_norm": "tor 2",
                                    "aliases": []}, {})
        self.assertEqual((m.status, m.tmdb["id"]), ("pending", 751149))

    async def test_not_found(self):
        m = await match_movie(FakeTmdb(), {"id": 5, "title_raw": "Yovuz ayol",
                                           "title_norm": "yovuz ayol", "aliases": []}, {})
        self.assertEqual((m.status, m.tmdb), ("none", None))

    async def _match(self, api, title, year=None, titles=None):
        return await match_movie(api, {"id": 1, "title_raw": title, "year": year,
                                       "title_norm": title.lower(), "aliases": []},
                                 titles or {})

    async def test_renfild_2023(self):
        """O'zbekcha "Renfild" TMDB'da faqat ruscha tarjima nomi bilan topiladi."""
        ru = res(649609, "Ренфилд", "2023", original="Renfield", genres=(35, 27), votes=1900)
        full = {"id": 649609, "title": "Renfield", "release_date": "2023-04-07",
                "poster_path": "/r.jpg", "runtime": 93, "vote_count": 1900}
        api = FakeTmdb({"ренфилд": [ru]}, {649609: full})
        m = await self._match(api, "Renfild", 2023)
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("approved", "translit", 649609))
        self.assertEqual(api.queries[0], ("Renfild", 2023))
        row = metadata_row(m, "Drakulaning xizmatkori")
        self.assertEqual((row["release_year"], row["genres"], row["duration_minutes"]),
                         (2023, ["Komediya", "Qo'rqinchli"], 93))

        # eski postlar (yil saqlanmagan): asl nomi o'xshash, baribir topiladi
        self.assertEqual((await self._match(api, "Renfild")).status, "approved")

    async def test_best_year_wins_and_wrong_year_not_approved(self):
        dunes = [res(1, "Dune", "1984"), res(2, "Dune", "2021")]
        m = await self._match(FakeTmdb({"dune": dunes}), "Dune", 2021)
        self.assertEqual((m.status, m.tmdb["id"]), ("approved", 2))
        m = await self._match(FakeTmdb({"dune": dunes[:1]}), "Dune", 2021)
        self.assertEqual((m.status, m.tmdb["id"]), ("pending", 1))

    async def test_translit_coincidence_is_pending(self):
        api = FakeTmdb({"она": [res(152601, "Она", "2013", original="Her")]})
        self.assertEqual((await self._match(api, "Ona")).status, "pending")
        self.assertEqual((await self._match(api, "Ona", 2019)).status, "none")

    async def test_alternative_title(self):
        api = FakeTmdb({"qasoskorlar": [res(24428, "The Avengers", "2012")]},
                       alt_names={24428: ["Qasoskorlar", "Мстители"]})
        m = await self._match(api, "Qasoskorlar", 2012)
        self.assertEqual((m.status, m.via, m.tmdb["id"]), ("approved", "alt", 24428))
        self.assertEqual((await self._match(api, "Qasoskorlar")).status, "pending")

    async def test_multi_search_is_last_resort(self):
        api = FakeTmdb(by_multi={"morbius": [res(5, "Morbius", "2022")]})
        m = await self._match(api, "Morbius", 2022)
        self.assertEqual((m.status, m.tmdb["id"]), ("approved", 5))
        self.assertEqual(api.queries[-1], ("Morbius", "multi"))

    async def test_hint_for_another_year_is_ignored(self):
        api = FakeTmdb({"dune": [res(1, "Dune", "1984"), res(2, "Dune", "2021")]})
        m = await self._match(api, "Dune", 1984, {"dune": {"en": "Dune", "year": 2021}})
        self.assertEqual((m.status, m.tmdb["id"]), ("approved", 1))

    def test_metadata_row(self):
        m = Match(movie_id=1, title="t", tmdb=res(620, "Ghostbusters", "1984",
                                                   genres=(35, 14, 999)),
                  status="approved")
        row = metadata_row(m, "Uch olim...")
        self.assertEqual(row["poster_url"], "https://image.tmdb.org/t/p/w500/p.jpg")
        self.assertEqual(row["genres"], ["Komediya", "Fentezi"])
        self.assertEqual((row["release_year"], row["metadata_source"]), (1984, "tmdb:620"))


class TmdbSecretTest(unittest.IsolatedAsyncioTestCase):

    async def test_errors_never_contain_key(self):
        """Server xatosi va ulanish xatosi matnida (traceback bilan) kalit yo'q."""
        import traceback

        import aiohttp
        from aiohttp import web

        async def boom(request):
            return web.Response(status=int(request.query["query"]), text="x")

        app = web.Application()
        app.router.add_get("/search/movie", boom)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with aiohttp.ClientSession() as s:
                api = Tmdb(s, api_key="SECRETKEY")
                # 200 + noto'g'ri content-type ham URL'li xato beradi
                with patch.object(tmdb_mod, "API_BASE", f"http://127.0.0.1:{port}"):
                    for q in ("500", "403", "200"):
                        with self.assertRaises(RuntimeError) as cm:
                            await api.search(q)
                        text = "".join(traceback.format_exception(cm.exception))
                        self.assertNotIn("SECRETKEY", text)
                await runner.cleanup()
                with patch.object(tmdb_mod, "API_BASE", f"http://127.0.0.1:{port}"):
                    with self.assertRaises(RuntimeError) as cm:
                        await api.search("down")
                self.assertNotIn("SECRETKEY",
                                 "".join(traceback.format_exception(cm.exception)))
        finally:
            await runner.cleanup()


class WriteRowsTest(PgTestCase):

    async def test_upsert_respects_manual_and_rejected(self):
        from db.catalog import get_catalog_movies

        async with self.pool.acquire() as conn:
            for i, t in enumerate(["Avatar", "Dune", "Titanik", "Serial 1"], 1):
                await self.add(conn, i, t)
            await conn.execute("UPDATE movies SET kind='series' WHERE message_id=4")
            ids = {r["message_id"]: r["id"] for r in await conn.fetch(
                "SELECT id, message_id FROM movies")}
            await conn.execute(
                "INSERT INTO movie_metadata (movie_id, poster_url, metadata_source,"
                " review_status) VALUES ($1, 'manual.jpg', 'admin', 'approved'),"
                " ($2, 'old.jpg', 'tmdb:1', 'rejected')", ids[2], ids[3])

            todo = {r["id"] for r in await conn.fetch(FILMS_SQL, True)}
            self.assertEqual(todo, {ids[1]})          # manual/rejected/serial emas

            def row(mid, status):
                return {"movie_id": mid, "poster_url": "https://x/p.jpg",
                        "description": None, "release_year": 2009, "genres": ["Drama"],
                        "duration_minutes": 160, "metadata_source": "tmdb:19995",
                        "review_status": status}

            await write_rows(conn, [row(ids[1], "approved"), row(ids[2], "approved"),
                                    row(ids[3], "approved")])
            got = {r["movie_id"]: (r["poster_url"], r["review_status"]) for r in await conn.fetch(
                "SELECT movie_id, poster_url, review_status FROM movie_metadata")}
            self.assertEqual(got[ids[1]], ("https://x/p.jpg", "approved"))
            self.assertEqual(got[ids[2]], ("manual.jpg", "approved"))
            self.assertEqual(got[ids[3]], ("old.jpg", "rejected"))

            # Qayta: tmdb yozuvi pending bo'lsa yangilanadi, redo=False da olinmaydi.
            await write_rows(conn, [row(ids[1], "pending")])
            self.assertEqual(await conn.fetchval(
                "SELECT review_status FROM movie_metadata WHERE movie_id=$1", ids[1]), "pending")
            self.assertEqual(await conn.fetch(FILMS_SQL, False), [])

        cat = {m["id"]: m["poster_url"] for m in await get_catalog_movies(10)}
        self.assertIsNone(cat[ids[1]])                # pending ko'rinmaydi
        self.assertEqual(cat[ids[2]], "manual.jpg")


    async def test_backfill_covers_caption_and_manual_without_poster(self):
        from db.movie_meta import save_caption_meta

        async with self.pool.acquire() as conn:
            for i, t in enumerate(["Renfild", "Morbius", "Dune"], 1):
                await self.add(conn, i, t)
            a, b, c = [r["id"] for r in await conn.fetch("SELECT id FROM movies ORDER BY id")]
        await save_caption_meta(a, 2023, ["Komediya"])
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO movie_metadata (movie_id, description, release_year, genres,"
                " metadata_source, review_status) VALUES"
                " ($1, 'Admin matni', 2022, '{Drama}', 'manual', 'approved')", b)
            todo = {r["id"]: r["year"] for r in await conn.fetch(FILMS_SQL, False)}
            self.assertEqual(todo, {a: 2023, b: 2022, c: None})

            def row(mid, status):
                return {"movie_id": mid, "poster_url": "p.jpg", "description": "TMDB",
                        "release_year": 2000, "genres": [], "duration_minutes": 93,
                        "metadata_source": "tmdb:1", "review_status": status}

            # ishonchsiz moslik admin yozuviga tegmaydi
            await write_rows(conn, [row(b, "pending")])
            self.assertIsNone(await conn.fetchval(
                "SELECT poster_url FROM movie_metadata WHERE movie_id=$1", b))
            await write_rows(conn, [row(a, "approved"), row(b, "approved")])
            got = {r["movie_id"]: tuple(r)[1:] for r in await conn.fetch(
                "SELECT movie_id, poster_url, description, release_year, genres,"
                " duration_minutes, metadata_source FROM movie_metadata")}
        self.assertEqual(got[a], ("p.jpg", "TMDB", 2000, ["Komediya"], 93, "tmdb:1"))
        self.assertEqual(got[b], ("p.jpg", "Admin matni", 2022, ["Drama"], 93, "manual"))


if __name__ == "__main__":
    unittest.main()
