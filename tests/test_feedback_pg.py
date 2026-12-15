"""Sifat variantlari, baholar va fikrlar."""

import unittest
from unittest import mock

from service.quality import parse_quality, quality_from_size, quality_label, variant_key
from tests.pg_helpers import PgTestCase


class QualityParseTest(unittest.TestCase):

    def test_parse(self):
        self.assertEqual(parse_quality("Avatar 720p"), 720)
        self.assertEqual(parse_quality("Avatar 1080P | 480p"), 1080)
        self.assertEqual(parse_quality("Dune 4K"), 2160)
        self.assertEqual(parse_quality("Full HD sifatda"), 1080)
        self.assertEqual(parse_quality("Avatar 720р"), 720)        # kirill "р"
        self.assertIsNone(parse_quality("Taksi 2"))
        self.assertIsNone(parse_quality("1080 kun"))
        self.assertIsNone(parse_quality(None))

    def test_size(self):
        self.assertEqual(quality_from_size(1280, 720), 720)
        self.assertEqual(quality_from_size(1920, 1080), 1080)
        self.assertEqual(quality_from_size(1920, 800), 720)     # keng ekran
        self.assertEqual(quality_from_size(720, 1280), 720)     # vertikal
        self.assertEqual(quality_from_size(854, 480), 480)
        self.assertIsNone(quality_from_size(None, None))

    def test_variant_key_and_label(self):
        self.assertEqual(variant_key("Avatar 720p"), variant_key("🎬 Avatar (1080p) HD"))
        self.assertEqual(variant_key("Chaqmoq kabi tez 480p."), "chaqmoq kabi tez")
        self.assertNotEqual(variant_key("Forsaj 2"), variant_key("Forsaj 3"))
        self.assertEqual(quality_label(2160), "4K")
        self.assertEqual(quality_label(None), "Oddiy")


class FeedbackPgTest(PgTestCase):

    async def _post(self, mid, title, *, quality=None, kind="film"):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                     channel_id=-100, kind=kind, quality=quality)
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)

    async def test_migration_backfills_variant_key(self):
        from db.migrations import init_db

        async with self.pool.acquire() as conn:
            await self.add(conn, 1, "Avatar 720p")
            await self.add(conn, 2, "Avatar")
            await conn.execute("UPDATE movies SET variant_key = NULL, quality = NULL")
        await init_db()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT message_id, variant_key, quality FROM movies ORDER BY message_id")
        self.assertEqual([tuple(r) for r in rows],
                         [(1, "avatar", 720), (2, "avatar", None)])

    async def test_variants_and_collapse(self):
        from db.catalog import get_catalog_movies, get_movie_variants
        from db.feedback import collapse_variants, has_choice, variants_for_post

        a480 = await self._post(1, "Avatar 480p")
        a1080 = await self._post(2, "Avatar", quality=1080)
        a1080b = await self._post(3, "Avatar 1080p")        # takror: eng yangisi
        dune1 = await self._post(4, "Dune")
        dune2 = await self._post(5, "Dune")                  # sifatsiz takror
        ep = await self._post(6, "Avatar 720p", kind="series")

        v = await variants_for_post(-100, 1)
        self.assertEqual([(x["id"], x["quality"]) for x in v], [(a1080b, 1080), (a480, 480)])
        self.assertTrue(has_choice(v))
        self.assertFalse(has_choice(await variants_for_post(-100, 4)))
        self.assertEqual(await variants_for_post(-100, 6), [])          # serial

        items = [{"channel_id": -100, "message_id": m, "title": t, "kind": k}
                 for m, t, k in [(2, "Avatar", "film"), (1, "Avatar 480p", "film"),
                                 (4, "Dune", "film"), (5, "Dune", "film"),
                                 (6, "Avatar 720p", "series")]]
        out = await collapse_variants(items)
        self.assertEqual([i["message_id"] for i in out], [2, 4, 5, 6])
        self.assertEqual(out[0]["qualities"], ["1080p", "480p"])
        self.assertNotIn("qualities", out[1])
        self.assertEqual(out[0]["movie_id"], a1080)

        cat = [m["id"] for m in await get_catalog_movies(10)]
        self.assertEqual(sorted(cat), sorted([a1080b, dune1, dune2]))
        self.assertEqual([x["label"] for x in await get_movie_variants(a480)], ["1080p", "480p"])
        self.assertEqual(await get_movie_variants(dune1), [])
        self.assertIsNotNone(ep)

    async def test_ratings_shared_across_variants(self):
        from db.feedback import my_rating, ratings_for_movies, set_rating

        a = await self._post(1, "Avatar 480p")
        b = await self._post(2, "Avatar 1080p")
        s = await self._post(3, "Serial 1", kind="series")

        r = await set_rating(10, a, 8)
        self.assertEqual((r["avg"], r["count"], r["mine"]), (8.0, 1, 8))
        r = await set_rating(11, b, 5)
        self.assertEqual((r["avg"], r["count"]), (6.5, 2))
        r = await set_rating(10, b, 6)                     # o'sha kino: yangilanadi
        self.assertEqual((r["avg"], r["count"]), (5.5, 2))
        self.assertEqual(await my_rating(10, r["film_key"]), 6)
        self.assertEqual((await ratings_for_movies([a, b]))[a], {"avg": 5.5, "count": 2})
        self.assertIsNone(await set_rating(10, s, 9))      # serial
        with self.assertRaises(ValueError):
            await set_rating(10, a, 11)

    async def test_comments_flow_and_limits(self):
        from db.feedback import (
            PENDING_LIMIT, CommentRejected, approved_comments,
            comment_count, pending_comments, review_comment, save_comment as add_comment,
        )

        a = await self._post(1, "Avatar")
        with self.assertRaises(CommentRejected):
            await add_comment(10, "Ali", a, " x ")
        with self.assertRaises(CommentRejected):
            await add_comment(10, "Ali", a, "a" * 501)

        films = [a] + [await self._post(i, f"Kino {i}") for i in range(2, PENDING_LIMIT + 2)]
        cs = [await add_comment(10, "Ali", films[i], f"  Zo'r   kino {i} ")
              for i in range(PENDING_LIMIT)]
        self.assertEqual(cs[0]["text"], "Zo'r kino 0")
        with self.assertRaises(CommentRejected):
            await add_comment(10, "Ali", films[-1], "yana")
        self.assertEqual(len(await pending_comments()), PENDING_LIMIT)

        ok = await review_comment(cs[0]["id"], True, 1)
        self.assertEqual((ok["status"], ok["title"]), ("approved", "Avatar"))
        self.assertIsNone(await review_comment(cs[0]["id"], False, 2))   # ikkinchi marta
        await review_comment(cs[1]["id"], False, 1)

        fk = cs[0]["film_key"]
        self.assertEqual([c["text"] for c in await approved_comments(fk)], ["Zo'r kino 0"])
        self.assertEqual(await comment_count(fk), 1)
        await add_comment(10, "Ali", films[-1], "endi mumkin")   # pending kamaydi

    async def test_one_editable_comment_per_film(self):
        from db import feedback as f

        a = await self._post(1, "Avatar 480p")
        b = await self._post(2, "Avatar 1080p")
        c = await f.save_comment(10, "Ali", a, "Zo'r kino")
        self.assertFalse((await f.save_comment(10, "Ali", b, "Zo'r kino"))["changed"])
        e = await f.save_comment(10, "Ali", b, "Yomon kino")        # o'sha film: tahrir
        self.assertEqual((e["id"], e["edits"], e["status"]), (c["id"], 1, "pending"))
        with self.assertRaises(f.CommentRejected):
            await f.save_comment(10, "Ali", b, "Yana tahrir")        # 5 daqiqa o'tmagan
        # admin eski matnni ko'rgan edi: tasdiqlasa yangi matn chiqib ketmaydi
        self.assertIsNone(await f.review_comment(c["id"], True, 1, edits=0))
        self.assertIsNotNone(await f.review_comment(c["id"], True, 1, edits=1))
        self.assertEqual([x["text"] for x in await f.approved_comments("avatar")],
                         ["Yomon kino"])

    async def test_admin_tools_never_touch_ratings(self):
        from db import feedback as f

        a = await self._post(1, "Avatar")
        await f.set_rating(10, a, 3)
        await f.set_rating(11, a, 8)
        ids = []
        for uid, text in ((10, "birinchi"), (11, "ikkinchi")):
            c = await f.save_comment(uid, "U", a, text)
            await f.review_comment(c["id"], True, 1)
            ids.append(c["id"])
        async with self.pool.acquire() as conn:
            before = [tuple(r) for r in await conn.fetch("SELECT * FROM movie_ratings")]
        self.assertTrue(await f.pin_comment(ids[0], 1, True))
        self.assertTrue(await f.reply_comment(ids[0], 1, " Rahmat   sizga "))
        got = await f.approved_comments("avatar")
        self.assertEqual([(c["text"], c["pinned"], c["admin_reply"]) for c in got],
                         [("birinchi", True, "Rahmat sizga"), ("ikkinchi", False, None)])
        self.assertTrue(await f.delete_comment(ids[0], 1))
        self.assertFalse(await f.delete_comment(ids[0], 1))
        self.assertEqual(await f.comment_count("avatar"), 1)
        self.assertIsNone(await f.my_comment(10, "avatar"))
        async with self.pool.acquire() as conn:
            after = [tuple(r) for r in await conn.fetch("SELECT * FROM movie_ratings")]
        self.assertEqual(before, after)

    async def test_migration_keeps_newest_duplicate_comment(self):
        from db.migrations import init_db

        async with self.pool.acquire() as conn:
            await conn.execute("DROP INDEX uq_movie_comments_user_film")
            await conn.executemany(
                "INSERT INTO movie_comments (film_key, movie_id, user_id, text, status,"
                " created_at) VALUES ('avatar', 1, $1, $2, $3, 1)",
                [(10, "eski", "approved"), (10, "yangi", "pending"), (11, "bir", "pending"),
                 (11, "ikki", "pending")])
        await init_db()
        await init_db()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT text FROM movie_comments"
                                    " WHERE deleted_at IS NULL ORDER BY id")
            total = await conn.fetchval("SELECT COUNT(*) FROM movie_comments")
        self.assertEqual(([r["text"] for r in rows], total), (["eski", "ikki"], 4))


class ApiFeedbackTest(PgTestCase):
    """Mini App API funksiyalari: detail, baho, fikr (obuna tekshiruvi mock)."""

    async def test_endpoints(self):
        from fastapi import HTTPException

        import webapp.api.routes as routes

        async with self.pool.acquire() as conn:
            await self.add(conn, 1, "Avatar 480p")
            await self.add(conn, 2, "Avatar 1080p")
            await conn.execute(
                "UPDATE movies SET variant_key='avatar', quality=CASE message_id "
                "WHEN 1 THEN 480 ELSE 1080 END")
            mid = await conn.fetchval("SELECT id FROM movies WHERE message_id=1")

        user = {"id": 77, "first_name": "Vali"}
        request = mock.MagicMock()
        notify = mock.AsyncMock()
        with mock.patch.object(routes, "require_active_subscription", mock.AsyncMock()), \
             mock.patch("handlers.feedback.notify_admins", notify):
            r = await routes.rate_movie(mid, routes.RatingIn(score=9), user=user)
            self.assertEqual(r, {"rating_avg": 9.0, "rating_count": 1, "my_rating": 9})
            with self.assertRaises(Exception):
                routes.RatingIn(score=11)

            r = await routes.comment_movie(mid, routes.CommentIn(text="Ajoyib"),
                                           request, user=user)
            self.assertEqual(r["status"], "pending")
            notify.assert_awaited_once()
            self.assertEqual(notify.await_args.args[1]["user_name"], "Vali")
            with self.assertRaises(HTTPException) as e:
                await routes.comment_movie(mid, routes.CommentIn(text="x"), request, user=user)
            self.assertEqual(e.exception.status_code, 400)

            d = await routes.catalog_movie_detail(mid, user=user)
            self.assertEqual([v["label"] for v in d["variants"]], ["1080p", "480p"])
            self.assertEqual((d["rating_avg"], d["my_rating"], d["comments"]), (9.0, 9, []))
            self.assertEqual(d["my_comment"], {"text": "Ajoyib", "status": "pending"})

            async with self.pool.acquire() as conn:
                cid = await conn.fetchval("UPDATE movie_comments SET status='approved'"
                                          " RETURNING id")
            with self.assertRaises(HTTPException) as e:
                await routes.admin_delete_comment(cid, request, user=user)
            self.assertEqual(e.exception.status_code, 403)
            with mock.patch.object(routes, "ADMIN_IDS", {1}):
                admin = {"id": 1}
                await routes.admin_pin_comment(cid, routes.PinIn(pinned=True), user=admin)
                await routes.admin_reply_comment(cid, routes.ReplyIn(text="Rahmat"), user=admin)
                c = (await routes.catalog_movie_detail(mid, user=admin))["comments"][0]
                self.assertEqual((c["pinned"], c["admin_reply"], c["mine"], c["name"]),
                                 (True, "Rahmat", False, "Vali"))
                self.assertNotIn("user_id", c)
                await routes.admin_delete_comment(cid, request, user=admin)
                with self.assertRaises(HTTPException) as e:
                    await routes.admin_delete_comment(cid, request, user=admin)
                self.assertEqual(e.exception.status_code, 404)

            r = await routes.catalog_movies(q=None, limit=24, offset=0, genre=None, decade=None, user=user)
            self.assertEqual(len(r["items"]), 1)                 # variantlar bitta
            self.assertEqual(r["items"][0]["rating_count"], 1)


if __name__ == "__main__":
    unittest.main()
