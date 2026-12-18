"""Takror postlarni tozalash skripti va janr/yil filtrlari."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from scripts.dedupe_posts import media_info, plan, probe_post
from service.quality import size_label, variant_label
from tests.pg_helpers import PgTestCase


def row(i, mid, vkey="avatar", quality=None):
    return {"id": i, "channel_id": -100, "message_id": mid,
            "variant_key": vkey, "quality": quality, "title": vkey}


def ok(fid, size=None, w=None, h=None):
    return {"status": "ok", "file_unique_id": fid, "file_size": size,
            "width": w, "height": h, "duration": 100}


class PlanTest(unittest.TestCase):

    def test_labels(self):
        self.assertEqual(size_label(700 * 1024 * 1024), "700 MB")
        self.assertEqual(size_label(int(1.4 * 1024 ** 3)), "1.4 GB")
        self.assertEqual(variant_label(720, int(1.4 * 1024 ** 3)), "720p · 1.4 GB")
        self.assertEqual(variant_label(None, None), "Oddiy")

    def test_media_info(self):
        empty = SimpleNamespace(video=None, document=None, animation=None)
        self.assertEqual(media_info(empty), {"status": "empty"})
        vid = SimpleNamespace(file_unique_id="u1", file_size=5, width=1280,
                              height=720, duration=60)
        info = media_info(SimpleNamespace(video=vid, document=None, animation=None))
        self.assertEqual((info["status"], info["file_unique_id"], info["height"]),
                         ("ok", "u1", 720))

    def test_plan_keeps_different_sizes_and_drops_empty_and_same_file(self):
        rows = [row(1, 10), row(2, 11), row(3, 12), row(4, 13), row(5, 14),
                row(6, 20, "dune")]
        cache = {
            "-100:10": {"status": "empty"},
            "-100:11": {"status": "missing"},
            "-100:12": ok("A", 700, 1280, 720),
            "-100:13": ok("A", 700, 1280, 720),      # aynan shu fayl qayta
            "-100:14": ok("B", 1500, 1920, 1080),    # boshqa MB: qoladi
            # -100:20 tekshirilmagan
        }
        deletes, updates, unknown = plan(rows, cache)
        self.assertEqual(sorted((d["id"], d["reason"]) for d in deletes),
                         [(1, "empty"), (2, "missing"), (3, "same_file")])
        self.assertEqual(next(d for d in deletes if d["id"] == 3)["kept"], 4)
        self.assertEqual(sorted((u["id"], u["quality"]) for u in updates),
                         [(4, 720), (5, 1080)])
        self.assertEqual(unknown, ["-100:20"])

    def test_plan_never_deletes_on_error(self):
        deletes, updates, unknown = plan(
            [row(1, 10), row(2, 11)],
            {"-100:10": {"status": "error", "error": "x"}, "-100:11": ok("A")})
        self.assertEqual(deletes, [])
        self.assertEqual(unknown, ["-100:10"])

    def test_split_by_duration(self):
        from scripts.dedupe_posts import split_by_duration

        rows = [row(1, 10), row(2, 11), row(3, 12), row(4, 13)]
        cache = {"-100:10": {**ok("A"), "duration": 5400},
                 "-100:11": {**ok("B"), "duration": 5500},
                 "-100:12": {**ok("C"), "duration": 7800},   # boshqa kino
                 "-100:13": {"status": "missing"}}
        out = split_by_duration(rows, cache, [{"id": 4}])
        self.assertEqual([(x["id"], x["variant_key"]) for x in out], [(3, "avatar#2")])
        same = {k: {**v, "duration": 5400} for k, v in cache.items() if v["status"] == "ok"}
        self.assertEqual(split_by_duration(rows, same, []), [])


class ProbeTest(unittest.IsolatedAsyncioTestCase):

    async def test_probe_forwards_silently_and_cleans_up(self):
        vid = SimpleNamespace(file_unique_id="u1", file_size=5, width=640,
                              height=360, duration=60)
        fwd = SimpleNamespace(message_id=77, video=vid, document=None, animation=None)
        bot = SimpleNamespace(forward_message=AsyncMock(return_value=fwd),
                              delete_message=AsyncMock())
        info = await probe_post(bot, 1, -100, 5)
        self.assertEqual(info["file_unique_id"], "u1")
        self.assertTrue(bot.forward_message.call_args.kwargs["disable_notification"])
        bot.delete_message.assert_awaited_once_with(chat_id=1, message_id=77)

    async def test_probe_missing(self):
        from aiogram.exceptions import TelegramBadRequest

        err = TelegramBadRequest(method=None, message="Bad Request: message to forward not found")
        bot = SimpleNamespace(forward_message=AsyncMock(side_effect=err),
                              delete_message=AsyncMock())
        self.assertEqual(await probe_post(bot, 1, -100, 5), {"status": "missing"})


class DedupeApplyAndFiltersPgTest(PgTestCase):

    async def _post(self, mid, title, quality=None):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[title], message_id=mid,
                                     channel_id=-100, kind="film", quality=quality)
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)

    async def test_apply_plan(self):
        from scripts.dedupe_posts import TARGETS_SQL, apply_plan

        a = await self._post(1, "Avatar")
        b = await self._post(2, "Avatar")
        await self._post(3, "Dune")
        async with self.pool.acquire() as conn:
            rows = [dict(r) for r in await conn.fetch(TARGETS_SQL)]
            self.assertEqual([r["id"] for r in rows], [a, b])     # Dune yakka
            deletes, updates, _ = plan(rows, {"-100:1": {"status": "empty"},
                                              "-100:2": ok("F", 900, 1280, 720)})
            await apply_plan(conn, deletes, updates)
            left = await conn.fetch(
                "SELECT id, quality, file_size, file_unique_id FROM movies "
                "WHERE variant_key='avatar'")
            aliases = await conn.fetchval(
                "SELECT COUNT(*) FROM movie_aliases WHERE message_id = 1")
            audit = await conn.fetchval(
                "SELECT COUNT(*) FROM audit_log WHERE action='dedupe_posts'")
        self.assertEqual([tuple(r) for r in left], [(b, 720, 900, "F")])
        self.assertEqual((aliases, audit), (0, 1))

    async def test_genre_decade_filters_and_facets(self):
        from db.catalog import get_catalog_facets, get_catalog_movies, search_catalog_movies

        meta = {1: ("Avatar", 2009, ["Fentezi", "Jangari"]),
                2: ("Dune", 2021, ["Ilmiy-fantastik"]),
                3: ("Matrix", 1999, ["Jangari"]),
                4: ("Noma'lum", None, [])}
        ids = {}
        async with self.pool.acquire() as conn:
            for mid, (title, year, genres) in meta.items():
                ids[mid] = await self._post(mid, title)
                await conn.execute(
                    "INSERT INTO movie_metadata (movie_id, release_year, genres, review_status) "
                    "VALUES ($1, $2, $3, 'approved')", ids[mid], year, genres)

        async def cat(**kw):
            return sorted(m["id"] for m in await get_catalog_movies(24, 0, **kw))

        self.assertEqual(await cat(), sorted(ids.values()))
        self.assertEqual(await cat(genre="Jangari"), sorted([ids[1], ids[3]]))
        self.assertEqual(await cat(decade=2000), [ids[1]])
        self.assertEqual(await cat(genre="Jangari", decade=1990), [ids[3]])
        self.assertEqual(await cat(genre="Yo'q"), [])

        found = await search_catalog_movies("matrix", 10, genre="Jangari")
        self.assertEqual([m["id"] for m in found], [ids[3]])
        self.assertEqual(await search_catalog_movies("matrix", 10, decade=2020), [])

        facets = await get_catalog_facets()
        self.assertEqual(facets["genres"][0], {"name": "Jangari", "count": 2})
        self.assertEqual([d["decade"] for d in facets["decades"]], [2020, 2000, 1990])

    async def test_exact_year_filter_and_recent_year_facets(self):
        import datetime
        from db.catalog import get_catalog_facets, get_catalog_movies, search_catalog_movies

        now = datetime.date.today().year
        meta = {1: ("Yangi", now), 2: ("O'tgan", now - 1),
                3: ("Eski", now - 2), 4: ("Kelgusi", now + 1)}
        ids = {}
        async with self.pool.acquire() as conn:
            for mid, (title, year) in meta.items():
                ids[mid] = await self._post(mid, title)
                await conn.execute(
                    "INSERT INTO movie_metadata (movie_id, release_year, genres, review_status) "
                    "VALUES ($1, $2, '{}', 'approved')", ids[mid], year)

        async def cat(**kw):
            return sorted(m["id"] for m in await get_catalog_movies(24, 0, **kw))

        self.assertEqual(await cat(year=now), [ids[1]])
        self.assertEqual(await cat(year=now - 2), [ids[3]])
        self.assertEqual(await cat(year=1950), [])
        found = await search_catalog_movies("yangi", 10, year=now - 1)
        self.assertEqual(found, [])

        facets = await get_catalog_facets()
        # Faqat o'tgan yildan boshlab: 3 yil oldingi kino yil tugmasida yo'q
        self.assertEqual(facets["years"], [
            {"year": now + 1, "count": 1},
            {"year": now, "count": 1},
            {"year": now - 1, "count": 1},
        ])


if __name__ == "__main__":
    unittest.main()
