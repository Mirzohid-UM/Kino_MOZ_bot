"""Bot qidiruvi: filmlar standart, seriallar "Seriallar (N)" tugmasi ortida."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import handlers.search as hs
from utils.search_cache import SEARCH_CACHE


def item(mid, title, kind="film", season=None, episode=None):
    return {"title": title, "message_id": mid, "channel_id": -100,
            "score": 100, "kind": kind, "season": season, "episode": episode}


def fake_message(text="jigar", uid=7):
    return SimpleNamespace(
        text=text,
        from_user=SimpleNamespace(id=uid),
        bot=object(),
        answer=AsyncMock(),
    )


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


class SearchHandlerTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        SEARCH_CACHE.clear()
        self.patches = [
            patch.object(hs, "has_access", AsyncMock(return_value=True)),
            # Sifat variantlari va baho bazaga murojaat qiladi: bu yerda
            # variant yo'q, har bir film o'z movie_id si bilan.
            patch.object(hs, "collapse_variants", AsyncMock(side_effect=lambda items: [
                {**i, "movie_id": i["message_id"]} for i in items])),
            patch.object(hs, "offer_qualities", AsyncMock(return_value=False)),
            patch.object(hs, "send_rating_prompt", AsyncMock()),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        SEARCH_CACHE.clear()

    async def run_search(self, found):
        msg = fake_message()
        with patch.object(hs, "find_top_movies", AsyncMock(return_value=found)), \
             patch.object(hs, "safe_copy_with_ttl", AsyncMock(return_value=True)) as copy:
            await hs.search_movie(msg)
        return msg, copy

    async def test_films_listed_series_behind_button(self):
        msg, copy = await self.run_search([
            item(1, "Jigar"), item(2, "Jigar 2"),
            item(12, "Jigar", "series", 1, 2), item(11, "Jigar", "series", 1, 1),
        ])
        copy.assert_not_called()
        text = msg.answer.call_args.args[0]
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        self.assertIn("Topildi: 2 ta", text)
        self.assertEqual([t for t, _ in kb], ["Jigar", "Jigar 2", "📺 Seriallar (2)"])

        token = kb[-1][1].split(":")[1]
        data = SEARCH_CACHE[token]
        # Seriallar qism tartibida
        self.assertEqual([x["message_id"] for x in data["series"]], [11, 12])

        # Seriallarga o'tish va qaytish
        call = SimpleNamespace(
            data=kb[-1][1], from_user=SimpleNamespace(id=7),
            message=SimpleNamespace(edit_text=AsyncMock()), answer=AsyncMock(),
        )
        await hs.view_callback(call)
        text = call.message.edit_text.call_args.args[0]
        kb2 = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        self.assertIn("Seriallar: 2 ta", text)
        self.assertEqual([t for t, _ in kb2], [
            "Jigar (1-fasl 1-qism)", "Jigar (1-fasl 2-qism)", "🎬 Kinolar (2)",
        ])
        # Seriallar ro'yxatidagi 0-element - 1-qism
        self.assertEqual(data["items"][0]["message_id"], 11)

        call.data = kb2[-1][1]
        await hs.view_callback(call)
        kb3 = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        self.assertEqual(kb3[-1][0], "📺 Seriallar (2)")

    async def test_single_film_sent_directly(self):
        msg, copy = await self.run_search([item(1, "Avatar")])
        copy.assert_awaited_once()
        self.assertIn("soatdan keyin", msg.answer.call_args.args[0])
        hs.send_rating_prompt.assert_awaited_once_with(msg.bot, 7, 1)

    async def test_single_film_with_qualities_asks_first(self):
        hs.offer_qualities.return_value = True
        msg, copy = await self.run_search([item(1, "Avatar")])
        copy.assert_not_called()
        hs.send_rating_prompt.assert_not_called()

    async def test_list_pick_film_then_rating(self):
        msg, _ = await self.run_search([item(1, "Jigar"), item(2, "Jigar 2")])
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        call = SimpleNamespace(
            data=kb[1][1], from_user=SimpleNamespace(id=7),
            message=SimpleNamespace(bot=object(), edit_text=AsyncMock(), answer=AsyncMock()),
            answer=AsyncMock(),
        )
        with patch.object(hs, "safe_copy_with_ttl", AsyncMock(return_value=True)) as copy:
            await hs.movie_callback(call)
        self.assertEqual(copy.await_args.kwargs["message_id"], 2)
        hs.send_rating_prompt.assert_awaited_once_with(call.message.bot, 7, 2)

        hs.offer_qualities.return_value = True
        with patch.object(hs, "safe_copy_with_ttl", AsyncMock(return_value=True)) as copy:
            await hs.movie_callback(call)
        copy.assert_not_called()

    async def test_single_film_with_series_shows_list(self):
        msg, copy = await self.run_search([
            item(1, "Jigar"), item(11, "Jigar", "series", None, 1),
        ])
        copy.assert_not_called()
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        self.assertEqual([t for t, _ in kb], ["Jigar", "📺 Seriallar (1)"])

    async def test_only_series(self):
        msg, _ = await self.run_search([item(11, "Jigar", "series", None, 1)])
        text = msg.answer.call_args.args[0]
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        self.assertIn("kino topilmadi", text)
        self.assertEqual([t for t, _ in kb], ["📺 Seriallar (1)"])

    def test_item_text_does_not_repeat_number(self):
        cases = [
            (item(1, "Biz barchamiz o'likmiz 1", "series", None, 1), "Biz barchamiz o'likmiz 1"),
            (item(1, "Biz barchamiz o'likmiz", "series", 1, 8), "Biz barchamiz o'likmiz (1-fasl 8-qism)"),
            (item(1, "Wonder Man - S01E03 - X.mkv", "series", 1, 3), "Wonder Man - S01E03 - X.mkv"),
            (item(1, "Ivan va Bo'ri 6-qism", "series", None, 6), "Ivan va Bo'ri 6-qism"),
            (item(1, "Jigar", "series", None, 2), "Jigar (2-qism)"),
            (item(1, "Jigar 2", "film", None, 2), "Jigar 2"),
            ({**item(1, "Avatar"), "qualities": ["1080p", "480p"]}, "Avatar · 1080p/480p"),
        ]
        for it, text in cases:
            self.assertEqual(hs._item_text(it), text)

    async def test_nothing(self):
        msg, _ = await self.run_search([])
        self.assertIn("topilmadi", msg.answer.call_args.args[0])

    async def test_foreign_user_cannot_switch(self):
        msg, _ = await self.run_search([
            item(1, "Jigar"), item(2, "Jigar 2"), item(11, "Jigar", "series"),
        ])
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        call = SimpleNamespace(
            data=kb[-1][1], from_user=SimpleNamespace(id=999),
            message=SimpleNamespace(edit_text=AsyncMock()), answer=AsyncMock(),
        )
        await hs.view_callback(call)
        call.message.edit_text.assert_not_called()
        self.assertEqual(call.answer.call_args.args[0], "Eskirgan")


if __name__ == "__main__":
    unittest.main()
