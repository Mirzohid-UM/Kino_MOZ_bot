"""Bot: sifat tugmalari, baho (1-10), fikr yozish va admin tasdig'i."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import handlers.feedback as fb
from tests.pg_helpers import PgTestCase


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


def fake_call(data, uid=7):
    return SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=uid),
        bot=MagicMock(send_message=AsyncMock()),
        message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(),
                                html_text="💬 <b>Yangi fikr</b>"),
        answer=AsyncMock(),
    )


class FeedbackHandlersTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from db.movies import add_movie_with_aliases

        for mid, title in [(1, "Avatar 480p"), (2, "Avatar 1080p"), (3, "Dune")]:
            await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                         channel_id=-100)
        async with self.pool.acquire() as conn:
            self.ids = {r["message_id"]: r["id"] for r in await conn.fetch(
                "SELECT id, message_id FROM movies")}
        self.patches = [
            patch.object(fb, "has_access", AsyncMock(return_value=True)),
            patch.object(fb, "is_user_banned", AsyncMock(return_value=False)),
            patch.object(fb, "ADMIN_IDS", {1, 2}),
            patch("utils.webapp_link.WEBAPP_URL", ""),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        await super().asyncTearDown()

    async def test_offer_qualities_and_pick(self):
        msg = SimpleNamespace(answer=AsyncMock())
        shown = await fb.offer_qualities(msg, {"channel_id": -100, "message_id": 1,
                                               "title": "Avatar", "kind": "film"})
        self.assertTrue(shown)
        kb = buttons(msg.answer.call_args.kwargs["reply_markup"])
        self.assertEqual(kb, [("🎞 1080p", f"q:{self.ids[2]}"), ("🎞 480p", f"q:{self.ids[1]}")])
        self.assertFalse(await fb.offer_qualities(
            msg, {"channel_id": -100, "message_id": 3, "kind": "film"}))

        call = fake_call(kb[0][1])
        with patch.object(fb, "safe_copy_with_ttl", AsyncMock(return_value=True)) as copy, \
             patch.object(fb, "send_rating_prompt", AsyncMock()) as prompt:
            await fb.quality_callback(call)
        self.assertEqual(copy.await_args.kwargs["message_id"], 2)
        prompt.assert_awaited_once_with(call.bot, 7, self.ids[2])

    async def test_rating_prompt_and_callback(self):
        bot = MagicMock(send_message=AsyncMock())
        await fb.send_rating_prompt(bot, 7, self.ids[1])
        text = bot.send_message.call_args.args[1]
        kb = buttons(bot.send_message.call_args.kwargs["reply_markup"])
        self.assertIn("Hali baho yo‘q", text)
        self.assertEqual([t for t, _ in kb][:10], [str(n) for n in range(1, 11)])
        self.assertEqual(len(kb), 10)          # WEBAPP_URL yo'q: izoh tugmasi ham yo'q

        call = fake_call(f"rt:{self.ids[1]}:8")
        await fb.rating_callback(call)
        self.assertIn("8.0/10 · 1 ta baho", call.message.edit_text.call_args.args[0])

        # Boshqa sifatdagi post ham shu kino: baho umumiy
        await fb.send_rating_prompt(bot, 7, self.ids[2])
        self.assertIn("Sizning bahoyingiz: 8/10", bot.send_message.call_args.args[1])

        bad = fake_call(f"rt:{self.ids[1]}:11")
        await fb.rating_callback(bad)
        bad.answer.assert_awaited_with("Xatolik", show_alert=True)

    async def test_comments_live_in_webapp_and_admin_review(self):
        from db.feedback import save_comment
        import utils.webapp_link as link

        bot = MagicMock(send_message=AsyncMock())
        with patch.object(link, "WEBAPP_URL", "https://app.example"):
            await fb.send_rating_prompt(bot, 7, self.ids[3])
            last = bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[-1][0]
            self.assertEqual(last.text, "💬 Izohlar (0)")
            self.assertEqual(last.web_app.url, f"https://app.example/?movie={self.ids[3]}")
            old = fake_call(f"cw:{self.ids[3]}")              # eski xabardagi tugma
            await fb.moved_to_webapp(old)
            self.assertIn("Mini App", old.message.answer.call_args.args[0])

        bot.send_message.reset_mock()
        c = await save_comment(7, "Ali", self.ids[3], "Juda <b>zo'r</b> kino!")
        await fb.notify_admins(bot, c)
        # Ikkala adminga, HTML xavfsiz
        self.assertEqual({x.args[0] for x in bot.send_message.call_args_list}, {1, 2})
        sent = bot.send_message.call_args.args[1]
        self.assertIn("Juda &lt;b&gt;zo&#x27;r&lt;/b&gt; kino!", sent)
        ok = buttons(bot.send_message.call_args.kwargs["reply_markup"])[0][1]
        self.assertEqual(ok, f"cmok:{c['id']}:0")

        # Admin emas -> rad
        stranger = fake_call(ok, uid=99)
        await fb.review_callback(stranger)
        stranger.answer.assert_awaited_with("⛔ Faqat admin uchun.", show_alert=True)

        admin = fake_call(ok, uid=1)
        await fb.review_callback(admin)
        admin.bot.send_message.assert_awaited_once()
        self.assertEqual(admin.bot.send_message.call_args.args[0], 7)

        again = fake_call(f"cmno:{c['id']}", uid=2)           # eski formatdagi tugma
        await fb.review_callback(again)
        again.answer.assert_awaited_with(
            "Bu fikr ko‘rib chiqilgan yoki keyin o‘zgartirilgan.", show_alert=True)
