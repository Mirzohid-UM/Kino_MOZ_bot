"""/kinodel va /serialdel: takrorlarni topish va faqat bazadan o'chirish."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import handlers.admin_dedup as dd
from service.dedup import plan_duplicates
from tests.pg_helpers import PgTestCase
from tests.test_series_pg import KINO, SERIAL, SeriesCase


def row(i, group="a", quality=1080, fid=None, duration=6000, year=None):
    return {"id": i, "group": group, "quality": quality, "file_unique_id": fid or f"f{i}",
            "duration": duration, "year": year, "rank": (i,)}


class PlanTest(PgTestCase):
    migrate = False

    def ids(self, rows, **kw):
        items, doubtful = plan_duplicates(rows, cross_group_files=True, **kw)
        return ([(x["keep"]["id"], [d["id"] for d in x["drops"]], x["reason"], x["sure"])
                 for x in items], len(doubtful))

    async def test_rules(self):
        self.assertEqual(self.ids([row(1, fid="x"), row(2, fid="x")]),
                         ([(2, [1], "file", True)], 0))
        self.assertEqual(self.ids([row(1, fid="x"), row(2, group="b", fid="x")]),
                         ([(2, [1], "file", False)], 0))
        self.assertEqual(self.ids([row(1), row(2, duration=6004)]),
                         ([(2, [1], "quality", False)], 0))
        # boshqa sifat, boshqa nom: takror emas
        self.assertEqual(self.ids([row(1), row(2, quality=720), row(3, group="b")]), ([], 0))
        # uzunligi, yili yoki noma'lum uzunlik: tegilmaydi
        for other in (row(2, duration=6100), row(2, duration=None)):
            self.assertEqual(self.ids([row(1), other]), ([], 1))
        self.assertEqual(self.ids([row(1, year=1990), row(2, year=2019)]), ([], 1))


def media(fid, duration=6000, size=100, width=1920, height=1080):
    return SimpleNamespace(
        message_id=999, animation=None, document=None,
        video=SimpleNamespace(file_unique_id=fid, file_size=size, width=width,
                              height=height, duration=duration))


class CommandTest(SeriesCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.files = {}
        self.patches += [patch.object(dd, "ADMIN_IDS", {1}), patch.object(dd, "PAUSE_SEC", 0)]
        for p in self.patches[-2:]:
            p.start()
        dd._SESSIONS.clear()
        self.sent = []

        async def forward(chat_id, from_chat_id, message_id, **_):
            info = self.files[(from_chat_id, message_id)]
            if info is None:
                from aiogram.exceptions import TelegramBadRequest
                raise TelegramBadRequest(MagicMock(), "message to forward not found")
            return media(*info)

        self.bot = MagicMock(forward_message=forward, delete_message=AsyncMock(),
                             copy_message=AsyncMock())

    def message(self):
        async def answer(text, **kw):
            self.sent.append((text, kw.get("reply_markup")))
        return SimpleNamespace(from_user=SimpleNamespace(id=1), bot=self.bot,
                               chat=SimpleNamespace(id=1), answer=answer,
                               edit_text=answer)

    async def press(self, label, uid=1):
        markup = next(m for _, m in reversed(self.sent) if m)
        data = next(b.callback_data for r in markup.inline_keyboard for b in r
                    if b.text.startswith(label))
        call = SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid), bot=self.bot,
                               message=self.message(), answer=AsyncMock())
        await dd.dedup_cb(call)
        return call

    async def film(self, mid, title, info):
        self.files[(KINO, mid)] = info
        await self.channel(title, mid, chat=KINO)

    async def movie_posts(self):
        async with self.pool.acquire() as conn:
            return [r[0] for r in await conn.fetch(
                "SELECT message_id FROM movies ORDER BY message_id")]

    async def test_films_listed_first_then_deleted_on_confirm(self):
        await self.film(1, "Dune 1080p", ("same",))
        await self.film(2, "Dune 1080p", ("same",))
        await self.film(3, "Dune 720p", ("low", 6000, 50, 1280, 720))
        await self.film(4, "Avatar 1080p", ("a1", 6000))
        await self.film(5, "Avatar 1080p", ("a2", 9000))          # uzunligi boshqa
        async with self.pool.acquire() as conn:
            drop = await conn.fetchrow("SELECT id, variant_key FROM movies WHERE message_id=1")
            await conn.execute(
                "INSERT INTO movie_ratings (user_id, film_key, movie_id, score, created_at,"
                " updated_at) VALUES (7, $1, $2, 9, 0, 0)", drop["variant_key"], drop["id"])

        await dd.start_session(self.message(), dd.FILM)
        self.assertEqual(await self.movie_posts(), [1, 2, 3, 4, 5])      # hali o'chmadi
        text = "\n".join(t for t, _ in self.sent)
        self.assertIn("aynan bir xil fayl", text)
        self.assertIn("tegmadim", text)

        await self.press("🗑 O'chirish", uid=99)                          # admin emas
        self.assertEqual(await self.movie_posts(), [1, 2, 3, 4, 5])
        await self.press("🗑 O'chirish")
        self.assertEqual(await self.movie_posts(), [2, 3, 4, 5])
        async with self.pool.acquire() as conn:
            rating = await conn.fetchval("SELECT movie_id FROM movie_ratings")
            kept = await conn.fetchval("SELECT id FROM movies WHERE message_id=2")
        self.assertEqual(rating, kept)
        self.bot.delete_message.assert_awaited()           # faqat adminga ketgan nusxa
        self.assertTrue(all(c.kwargs["chat_id"] == 1
                            for c in self.bot.delete_message.await_args_list))

    async def test_different_parts_are_not_duplicates(self):
        await self.film(1, "Ajdar 1-qism 1080p", ("p1",))
        await self.film(2, "Ajdar 2-qism 1080p", ("p2",))
        await dd.start_session(self.message(), dd.FILM)
        self.assertIn("topilmadi", self.sent[-1][0])

    async def test_keeper_missing_in_channel_blocks_delete(self):
        await self.film(1, "Dune 1080p", ("same",))
        await self.film(2, "Dune 1080p", ("same",))
        await dd.start_session(self.message(), dd.FILM)
        self.files[(KINO, 2)] = None                     # qoladigan post o'chirilgan
        await self.press("🗑 O'chirish")
        self.assertEqual(await self.movie_posts(), [1, 2])

    async def test_dead_post_is_never_kept(self):
        await self.film(1, "Dune 1080p", ("same",))
        await self.film(2, "Dune 1080p", ("same",))
        self.files[(KINO, 2)] = None
        await dd.start_session(self.message(), dd.FILM)
        self.assertIn("topilmadi", self.sent[-1][0])
        self.assertEqual(await self.movie_posts(), [1, 2])

    async def test_series_bulk_delete_keeps_one_per_episode(self):
        for mid, caption, fid in [(1, "Jigar 1-qism 1080p", "e1"), (2, "Jigar 1-qism 1080p", "e1"),
                                  (3, "Jigar 2-qism 1080p", "e2"), (4, "Jigar 2-qism 1080p", "e2"),
                                  (5, "Jigar 3-qism 1080p", "e1")]:
            self.files[(SERIAL, mid)] = (fid,)
            await self.channel(caption, mid)
        await dd.start_session(self.message(), dd.EPISODE)
        await self.press("✅")
        self.assertEqual(len(await self.episodes()), 5)          # tasdiq so'raladi
        await self.press("Ha,")
        left = [(e[2], e[4]) for e in await self.episodes()]
        self.assertEqual(left, [(1, 2), (2, 4), (3, 5)])
