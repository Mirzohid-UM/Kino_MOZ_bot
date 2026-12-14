"""scripts/fetch_tmdb_posters: so'rovni tozalash, moslik, yozish."""

import unittest

from scripts.fetch_tmdb_posters import (
    FILMS_SQL, Match, choose, clean_query, match_movie, metadata_row,
    write_rows, year_in,
)
from tests.pg_helpers import PgTestCase


def res(i, title, year="2010", poster="/p.jpg", original=None, genres=(28,),
        votes=5000):
    return {"id": i, "title": title, "original_title": original or title,
            "release_date": f"{year}-01-01", "poster_path": poster,
            "genre_ids": list(genres), "vote_count": votes}


class FakeTmdb:
    def __init__(self, by_query=None, by_id=None):
        self.by_query = by_query or {}
        self.by_id = by_id or {}
        self.queries = []

    async def search(self, query, year=None):
        self.queries.append((query, year))
        return self.by_query.get(query.casefold(), [])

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

    async def test_obscure_title_match_is_pending(self):
        api = FakeTmdb({"tor 2": [res(751149, "Tor 2", "1979", votes=3)]})
        m = await match_movie(api, {"id": 6, "title_raw": "Tor 2", "title_norm": "tor 2",
                                    "aliases": []}, {})
        self.assertEqual((m.status, m.tmdb["id"]), ("pending", 751149))

    async def test_not_found(self):
        m = await match_movie(FakeTmdb(), {"id": 5, "title_raw": "Yovuz ayol",
                                           "title_norm": "yovuz ayol", "aliases": []}, {})
        self.assertEqual((m.status, m.tmdb), ("none", None))

    def test_metadata_row(self):
        m = Match(movie_id=1, title="t", tmdb=res(620, "Ghostbusters", "1984",
                                                   genres=(35, 14, 999)),
                  status="approved")
        row = metadata_row(m, "Uch olim...")
        self.assertEqual(row["poster_url"], "https://image.tmdb.org/t/p/w500/p.jpg")
        self.assertEqual(row["genres"], ["Komediya", "Fentezi"])
        self.assertEqual((row["release_year"], row["metadata_source"]), (1984, "tmdb:620"))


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


if __name__ == "__main__":
    unittest.main()
