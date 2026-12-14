"""Bot: sifat tugmalari, baho (1-10), fikr yozish va admin tasdig'i."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import handlers.feedback as fb
from tests.pg_helpers import PgTestCase


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


class FakeState:
    def __init__(self):
        self.state, self.data = None, {}

    async def set_state(self, s):
        self.state = s

    async def update_data(self, **kw):
        self.data.update(kw)

    async def get_data(self):
        return dict(self.data)

    async def clear(self):
        self.state, self.data = None, {}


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
        self.assertEqual(kb[10], ("💬 Fikr yozish", f"cw:{self.ids[1]}"))

        call = fake_call(f"rt:{self.ids[1]}:8")
        await fb.rating_callback(call)
        self.assertIn("8.0/10 · 1 ta baho", call.message.edit_text.call_args.args[0])

        # Boshqa sifatdagi post ham shu kino: baho umumiy
        await fb.send_rating_prompt(bot, 7, self.ids[2])
        self.assertIn("Sizning bahoyingiz: 8/10", bot.send_message.call_args.args[1])

        bad = fake_call(f"rt:{self.ids[1]}:11")
        await fb.rating_callback(bad)
        bad.answer.assert_awaited_with("Xatolik", show_alert=True)

    async def test_comment_flow_and_admin_review(self):
        state = FakeState()
        call = fake_call(f"cw:{self.ids[3]}")
        await fb.write_comment(call, state)
        self.assertEqual(state.state, fb.CommentForm.text)

        bot = MagicMock(send_message=AsyncMock())
        msg = SimpleNamespace(
            text="Juda <b>zo'r</b> kino!", bot=bot, answer=AsyncMock(),
            from_user=SimpleNamespace(id=7, first_name="Ali", username="ali"),
        )
        await fb.comment_text(msg, state)
        self.assertIsNone(state.state)
        self.assertIn("admin tekshirgandan keyin", msg.answer.call_args.args[0])
        # Ikkala adminga, HTML xavfsiz
        self.assertEqual({c.args[0] for c in bot.send_message.call_args_list}, {1, 2})
        sent = bot.send_message.call_args.args[1]
        self.assertIn("Juda &lt;b&gt;zo&#x27;r&lt;/b&gt; kino!", sent)
        cid = int(buttons(bot.send_message.call_args.kwargs["reply_markup"])[0][1].split(":")[1])

        # Admin emas -> rad
        stranger = fake_call(f"cmok:{cid}", uid=99)
        await fb.review_callback(stranger)
        stranger.answer.assert_awaited_with("⛔ Faqat admin uchun.", show_alert=True)

        admin = fake_call(f"cmok:{cid}", uid=1)
        await fb.review_callback(admin)
        admin.bot.send_message.assert_awaited_once()
        self.assertEqual(admin.bot.send_message.call_args.args[0], 7)

        again = fake_call(f"cmno:{cid}", uid=2)
        await fb.review_callback(again)
        again.answer.assert_awaited_with("Bu fikr allaqachon ko‘rib chiqilgan.", show_alert=True)

        read = fake_call(f"cr:{self.ids[3]}")
        await fb.read_comments(read)
        self.assertIn("<b>Ali</b>", read.message.answer.call_args.args[0])

    async def test_command_or_expired_wait_passes_through(self):
        from aiogram.dispatcher.event.bases import SkipHandler

        state = FakeState()
        await fb.write_comment(fake_call(f"cw:{self.ids[3]}"), state)
        msg = SimpleNamespace(text="/start", bot=MagicMock(), answer=AsyncMock(),
                              from_user=SimpleNamespace(id=7, first_name="Ali"))
        with self.assertRaises(SkipHandler):
            await fb.comment_text(msg, state)
        self.assertIsNone(state.state)

        await fb.write_comment(fake_call(f"cw:{self.ids[3]}"), state)
        state.data["since"] -= fb.COMMENT_WAIT_SEC + 1
        msg.text = "Avatar"
        with self.assertRaises(SkipHandler):
            await fb.comment_text(msg, state)
        msg.answer.assert_not_called()
