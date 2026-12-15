"""/pending: tasdiq kutayotgan TMDB takliflarini bittadan ko'rib chiqish."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.pg_helpers import PgTestCase


class PendingReviewPgTest(PgTestCase):

    async def _post(self, mid, title):
        from db.movies import add_movie_with_aliases

        await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                     channel_id=-100, kind="film")
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT id FROM movies WHERE channel_id=-100 AND message_id=$1", mid)

    async def _pending(self, movie_id, tmdb=1, status="pending", desc="Tavsif"):
        from service import auto_meta

        await auto_meta.write_tmdb_row({
            "movie_id": movie_id, "poster_url": f"https://img/{movie_id}.jpg",
            "description": desc, "release_year": 2012, "genres": ["Drama"],
            "duration_minutes": 100, "metadata_source": f"tmdb:{tmdb}",
            "review_status": status})

    async def _status(self, movie_id):
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT review_status FROM movie_metadata WHERE movie_id=$1", movie_id)

    def _call(self, data, bot, uid=1):
        msg = SimpleNamespace(
            chat=SimpleNamespace(id=uid), photo=[object()], html_text="karta",
            edit_caption=AsyncMock(), edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock())
        return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid),
                               message=msg, bot=bot, answer=AsyncMock())

    async def test_queue_order_and_count(self):
        from db.movie_meta import next_pending_meta

        a = await self._post(1, "Patrul")
        b = await self._post(2, "Amneziya [2020]")
        c = await self._post(3, "Xobbit")
        await self._pending(a, 10)
        await self._pending(b, 20)
        await self._pending(c, 30, status="approved")

        item, total = await next_pending_meta()
        self.assertEqual((item["movie_id"], total), (a, 2))
        self.assertEqual(item["title"], "Patrul")
        item, _ = await next_pending_meta(a)
        self.assertEqual(item["movie_id"], b)
        item, total = await next_pending_meta(b)
        self.assertEqual((item, total), (None, 2))

    async def test_card_text_fits_caption(self):
        from handlers.admin_pending import CAPTION_LIMIT, card_text

        text = card_text({"movie_id": 1, "title": "<Patrul>", "message_id": 7,
                          "release_year": 2012, "genres": ["Drama"], "caption_year": 2020,
                          "metadata_source": "tmdb:77", "description": "x" * 3000}, 5)
        self.assertLessEqual(len(text), CAPTION_LIMIT)
        self.assertIn("&lt;Patrul&gt;", text)
        self.assertIn("themoviedb.org/movie/77", text)
        self.assertIn("Postdagi yil: 2020", text)

    async def test_review_flow(self):
        import handlers.admin_pending as ap

        a = await self._post(1, "Patrul")
        b = await self._post(2, "Amneziya")
        c = await self._post(3, "Renfild")
        for mid in (a, b, c):
            await self._pending(mid, mid)
        bot = MagicMock(send_message=AsyncMock(), send_photo=AsyncMock())

        with (patch.object(ap, "ADMIN_IDS", {1}),
              patch.object(ap, "merge_same_tmdb", AsyncMock()) as merge):
            # /pending: birinchi karta posteri bilan
            msg = SimpleNamespace(from_user=SimpleNamespace(id=1), bot=bot,
                                  chat=SimpleNamespace(id=1))
            await ap.pending_command(msg)
            self.assertEqual(bot.send_photo.call_args.args[1], f"https://img/{a}.jpg")
            kb = bot.send_photo.call_args.kwargs["reply_markup"]
            datas = [x.callback_data for r in kb.inline_keyboard for x in r]
            self.assertIn(f"pq:ok:{a}", datas)
            self.assertIn(f"pm:up:{a}", datas)

            # admin emas: hech narsa o'zgarmaydi
            await ap.pending_cb(self._call(f"pq:ok:{a}", bot, uid=99))
            self.assertEqual(await self._status(a), "pending")

            # to'g'ri: tasdiqlanadi, birlashtiriladi, keyingisi chiqadi
            await ap.pending_cb(self._call(f"pq:ok:{a}", bot))
            self.assertEqual(await self._status(a), "approved")
            merge.assert_awaited_once_with(a)
            self.assertEqual(bot.send_photo.call_args.args[1], f"https://img/{b}.jpg")

            # noto'g'ri: rad etiladi, kartada faqat rasm yuklash tugmasi qoladi
            call = self._call(f"pq:no:{b}", bot)
            await ap.pending_cb(call)
            self.assertEqual(await self._status(b), "rejected")
            left = call.message.edit_caption.call_args.kwargs["reply_markup"]
            self.assertEqual([x.callback_data for r in left.inline_keyboard for x in r],
                             [f"pm:up:{b}"])
            self.assertEqual(bot.send_photo.call_args.args[1], f"https://img/{c}.jpg")

            # eski tugma qayta bosilsa: qaror almashmaydi
            await ap.pending_cb(self._call(f"pq:ok:{b}", bot))
            self.assertEqual(await self._status(b), "rejected")

            # keyinroq: o'zgarmaydi, ro'yxat oxiri haqida xabar
            await ap.pending_cb(self._call(f"pq:skip:{c}", bot))
            self.assertEqual(await self._status(c), "pending")
            self.assertIn("Keyinroqqa qoldirilgan: 1 ta",
                          bot.send_message.call_args.args[1])

            await ap.pending_cb(self._call(f"pq:ok:{c}", bot))
            self.assertIn("qolmadi", bot.send_message.call_args.args[1])

        async with self.pool.acquire() as conn:
            n = await conn.fetchval(
                "SELECT count(*) FROM audit_log WHERE action='meta_review'")
        self.assertEqual(n, 3)

    async def test_photo_failure_falls_back_to_text(self):
        import handlers.admin_pending as ap

        a = await self._post(1, "Patrul")
        await self._pending(a)
        bot = MagicMock(send_message=AsyncMock(),
                        send_photo=AsyncMock(side_effect=RuntimeError("bad url")))
        await ap.send_next(bot, 1)
        self.assertIn("poster ochilmadi", bot.send_message.call_args.args[1])
