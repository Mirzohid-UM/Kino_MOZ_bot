"""Yangi kino: avtomatik poster, admin qo'lda poster, A-Z katalog, yangi 10 kino."""

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.pg_helpers import PgTestCase


class PostersPgTest(PgTestCase):

    async def _post(self, mid, title, created=None):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                     channel_id=-100, kind="film")
        async with self.pool.acquire() as conn:
            if created is not None:
                await conn.execute(
                    "UPDATE movies SET created_at=$2 WHERE channel_id=-100 AND message_id=$1",
                    mid, created)
            return await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)

    async def _meta(self, movie_id):
        async with self.pool.acquire() as conn:
            r = await conn.fetchrow("SELECT * FROM movie_metadata WHERE movie_id=$1", movie_id)
        return dict(r) if r else None

    async def test_catalog_is_alphabetical_and_new_is_latest(self):
        from db.catalog import get_catalog_movies, get_new_movies

        z = await self._post(1, "🎬 Zorro", created=100)
        a = await self._post(2, "Avatar 480p", created=200)
        a2 = await self._post(3, "Avatar 1080p", created=300)
        m = await self._post(4, "''Matrix''", created=150)
        cat = [x["id"] for x in await get_catalog_movies(10)]
        self.assertEqual(cat, [a2, m, z])          # Avatar (eng yangi varianti), Matrix, Zorro
        new = [x["id"] for x in await get_new_movies(10)]
        self.assertEqual(new, [a2, m, z])          # Avatar bir marta, yangisi birinchi
        self.assertNotIn(a, new)

    async def test_auto_meta_paths(self):
        from service import auto_meta

        bot = MagicMock(send_message=AsyncMock(), send_photo=AsyncMock())
        row = lambda mid, status: {  # noqa: E731
            "movie_id": mid, "poster_url": "https://image.tmdb.org/t/p/w500/x.jpg",
            "description": "d", "release_year": 2009, "genres": ["Fentezi"],
            "duration_minutes": 160, "metadata_source": "tmdb:1", "review_status": status}

        with patch.object(auto_meta, "ADMIN_IDS", {1}):
            # 1) TMDB ishonchli topdi
            a = await self._post(1, "Avatar 480p")
            with patch.object(auto_meta, "_tmdb_match",
                              AsyncMock(return_value=(SimpleNamespace(tmdb={}), row(a, "approved")))):
                await auto_meta.run(bot, -100, 1)
            self.assertEqual((await self._meta(a))["review_status"], "approved")
            bot.send_photo.assert_awaited_once()

            # 2) shu kinoning boshqa sifati: TMDB chaqirilmaydi, nusxa olinadi
            a2 = await self._post(2, "Avatar 1080p")
            tm = AsyncMock()
            with patch.object(auto_meta, "_tmdb_match", tm):
                await auto_meta.run(bot, -100, 2)
            tm.assert_not_called()
            self.assertEqual((await self._meta(a2))["release_year"], 2009)

            # 3) shubhali: pending, admin "To'g'ri" tugmasini ko'radi
            d = await self._post(3, "Dune")
            with patch.object(auto_meta, "_tmdb_match",
                              AsyncMock(return_value=(SimpleNamespace(tmdb={"title": "Dune"}),
                                                      row(d, "pending")))):
                await auto_meta.run(bot, -100, 3)
            self.assertEqual((await self._meta(d))["review_status"], "pending")
            kb = bot.send_photo.call_args.kwargs["reply_markup"]
            self.assertIn(f"pm:ok:{d}", [b.callback_data for r in kb.inline_keyboard for b in r])

            # 4) topilmadi: rasm so'raladi, xato bo'lsa ham yiqilmaydi
            x = await self._post(4, "Noma'lum kino")
            with patch.object(auto_meta, "_tmdb_match", AsyncMock(side_effect=SystemExit("401"))):
                await auto_meta.run(bot, -100, 4)
            self.assertIsNone(await self._meta(x))
            self.assertIn("Poster topilmadi", bot.send_message.call_args.args[1])

    async def test_admin_review_and_manual_poster(self):
        import handlers.admin_posters as ap
        from db.movie_meta import poster_file_id
        from service import auto_meta

        a = await self._post(1, "Avatar 480p")
        a2 = await self._post(2, "Avatar 1080p")
        d = await self._post(3, "Dune")
        await auto_meta.write_tmdb_row({
            "movie_id": d, "poster_url": "u", "description": None, "release_year": 2021,
            "genres": [], "duration_minutes": None, "metadata_source": "tmdb:2",
            "review_status": "pending"})

        class State:
            def __init__(self):
                self.s, self.d = None, {}

            async def set_state(self, s):
                self.s = s

            async def update_data(self, **kw):
                self.d.update(kw)

            async def get_data(self):
                return dict(self.d)

            async def clear(self):
                self.s, self.d = None, {}

        def call(data, uid=1):
            return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid),
                                   message=SimpleNamespace(answer=AsyncMock(),
                                                           edit_reply_markup=AsyncMock()),
                                   answer=AsyncMock())

        with patch.object(ap, "ADMIN_IDS", {1}):
            st = State()
            await ap.poster_cb(call(f"pm:ok:{d}", uid=99), st)      # admin emas
            self.assertEqual((await self._meta(d))["review_status"], "pending")
            await ap.poster_cb(call(f"pm:ok:{d}"), st)
            self.assertEqual((await self._meta(d))["review_status"], "approved")

            await ap.poster_cb(call(f"pm:up:{a}"), st)
            self.assertEqual(st.d["movie_id"], a)
            msg = SimpleNamespace(from_user=SimpleNamespace(id=1), text=None,
                                  photo=[SimpleNamespace(file_id="small"),
                                         SimpleNamespace(file_id="BIG")],
                                  answer=AsyncMock())
            await ap.poster_photo(msg, st)
            self.assertIsNone(st.s)
            self.assertIn("2 ta sifatiga", msg.answer.call_args.args[0])
            for mid in (a, a2):
                meta = await self._meta(mid)
                self.assertEqual((meta["poster_file_id"], meta["metadata_source"]),
                                 ("BIG", "manual"))
                self.assertTrue(meta["poster_url"].startswith(f"/api/posters/{mid}?v="))
            self.assertEqual(await poster_file_id(a), "BIG")

            # TMDB skripti qo'lda qo'yilgan posterni ustidan yozmaydi
            await auto_meta.write_tmdb_row({
                "movie_id": a, "poster_url": "tmdb", "description": None,
                "release_year": None, "genres": [], "duration_minutes": None,
                "metadata_source": "tmdb:9", "review_status": "approved"})
            self.assertEqual((await self._meta(a))["poster_file_id"], "BIG")

    async def test_poster_endpoint(self):
        import webapp.api.routes as r
        from db.movie_meta import set_manual_poster
        from fastapi import HTTPException

        a = await self._post(1, "Avatar")
        bot = MagicMock(get_file=AsyncMock(return_value=SimpleNamespace(file_path="p/1.jpg")),
                        download_file=AsyncMock(side_effect=lambda p: io.BytesIO(b"JPEG")))
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bot=bot)))
        with self.assertRaises(HTTPException):
            await r.manual_poster(a, req)
        await set_manual_poster(a, "FID", 1)
        r._POSTER_CACHE.clear()
        resp = await r.manual_poster(a, req)
        self.assertEqual(resp.body, b"JPEG")
        await r.manual_poster(a, req)                       # keshdan
        bot.get_file.assert_awaited_once_with("FID")


class PosterUploadAndSortPgTest(PostersPgTest):

    async def test_digits_sort_last(self):
        from db.catalog import get_catalog_movies

        n = await self._post(1, "12 Jahldor erkak")
        b = await self._post(2, "Betman")
        a = await self._post(3, "Avatar")
        k = await self._post(4, "Шрек")
        n2 = await self._post(5, "1+1")
        self.assertEqual([x["id"] for x in await get_catalog_movies(10)],
                         [a, b, k, n2, n])

    async def test_api_upload_poster(self):
        import webapp.api.routes as r
        from fastapi import HTTPException

        a = await self._post(1, "Avatar 480p")
        a2 = await self._post(2, "Avatar 1080p")
        sent = SimpleNamespace(photo=[SimpleNamespace(file_id="s"),
                                      SimpleNamespace(file_id="BIG")])
        bot = MagicMock(send_photo=AsyncMock(return_value=sent))

        def req(body):
            return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bot=bot)),
                                   body=AsyncMock(return_value=body))

        jpeg = b"\xff\xd8\xff" + b"0" * 100
        with patch.object(r, "ADMIN_IDS", {1}):
            with self.assertRaises(HTTPException) as cm:
                await r.admin_set_poster(a, req(jpeg), user={"id": 99})
            self.assertEqual(cm.exception.status_code, 403)
            with self.assertRaises(HTTPException) as cm:
                await r.admin_set_poster(a, req(b"<html>"), user={"id": 1})
            self.assertEqual(cm.exception.status_code, 415)

            out = await r.admin_set_poster(a, req(jpeg), user={"id": 1})
        self.assertEqual(sorted(out["ids"]), sorted([a, a2]))
        self.assertTrue(out["poster_url"].startswith(f"/api/posters/{a}?v="))
        self.assertTrue(bot.send_photo.call_args.kwargs["disable_notification"])
        self.assertEqual((await self._meta(a2))["poster_file_id"], "BIG")


class AdminEditPgTest(PgTestCase):

    async def _post(self, mid, title):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[title], message_id=mid,
                                     channel_id=-100, kind="film")
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)

    async def test_edit_movie_api(self):
        import webapp.api.routes as r
        from db.movie_meta import set_manual_poster
        from fastapi import HTTPException
        from service.search import find_top_movies

        a = await self._post(1, "Avatr 480p")
        a2 = await self._post(2, "Avatr 1080p")
        await set_manual_poster(a, "FID", 1)

        with patch.object(r, "ADMIN_IDS", {1}):
            with self.assertRaises(HTTPException) as cm:
                await r.admin_edit_movie(a, r.MovieEditIn(title="X"), user={"id": 9})
            self.assertEqual(cm.exception.status_code, 403)

            out = await r.admin_edit_movie(
                a, r.MovieEditIn(title="Avatar", description="Pandora",
                                 release_year=2009, genres=["Fentezi", "Jangari"]),
                user={"id": 1})
        self.assertEqual(sorted(out["ids"]), sorted([a, a2]))
        m = out["movie"]
        self.assertEqual((m["title"], m["description"], m["release_year"], m["genres"]),
                         ("Avatar", "Pandora", 2009, ["Fentezi", "Jangari"]))
        self.assertTrue(m["poster_url"].startswith(f"/api/posters/{a}"))   # poster qoldi

        async with self.pool.acquire() as conn:
            keys = await conn.fetch("SELECT DISTINCT variant_key FROM movies")
        self.assertEqual([k["variant_key"] for k in keys], ["avatar"])
        # eski va yangi nom bilan ham topiladi
        for q in ("avatr", "avatar"):
            self.assertTrue(await find_top_movies(q, limit=5), q)

        # faqat yil o'zgarsa, qolgani o'zgarmaydi
        with patch.object(r, "ADMIN_IDS", {1}):
            out = await r.admin_edit_movie(a2, r.MovieEditIn(release_year=None),
                                           user={"id": 1})
        self.assertEqual((out["movie"]["description"], out["movie"]["release_year"]),
                         ("Pandora", None))
