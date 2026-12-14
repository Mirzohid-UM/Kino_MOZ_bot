"""/del: admin kinoni kanaldan va bot bazasidan o'chiradi."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.exceptions import TelegramBadRequest

import handlers.admin_delete as ad
from tests.pg_helpers import PgTestCase


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


def fake_message(uid=1):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock())


def fake_call(data, uid=1, delete_side_effect=None):
    bot = MagicMock(delete_message=AsyncMock(side_effect=delete_side_effect),
                    copy_message=AsyncMock())
    return SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=uid), bot=bot,
        message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(),
                                delete=AsyncMock()),
        answer=AsyncMock(),
    )


class AdminDeleteTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from db.movies import add_movie_with_aliases

        for mid, title, alias in [(10, "Batman", "betmen"), (11, "Betman", None),
                                  (12, "Dune", None), (13, "1917", None)]:
            await add_movie_with_aliases(title=title, aliases=[alias] if alias else [],
                                         message_id=mid, channel_id=-100)
        async with self.pool.acquire() as conn:
            self.ids = {r["message_id"]: r["id"] for r in await conn.fetch(
                "SELECT id, message_id FROM movies")}
        self.patches = [patch.object(ad, "ADMIN_IDS", {1}),
                        patch.object(ad, "ALLOWED_CHANNEL_IDS", {-100})]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        await super().asyncTearDown()

    async def _count(self, mid):
        async with self.pool.acquire() as conn:
            return (await conn.fetchval("SELECT COUNT(*) FROM movies WHERE message_id=$1", mid),
                    await conn.fetchval("SELECT COUNT(*) FROM movie_aliases WHERE message_id=$1",
                                        mid))

    async def test_search_by_name_alias_link_and_number(self):
        async def ask(arg):
            msg = fake_message()
            await ad.del_command(msg, SimpleNamespace(args=arg))
            kw = msg.answer.call_args.kwargs
            return msg.answer.call_args.args[0], kw.get("reply_markup")

        text, kb = await ask("batman")
        self.assertIn("Batman", text)
        self.assertIn(("🗑 1", f"dl:ask:{self.ids[10]}"), buttons(kb))
        text, _ = await ask("betmen")                     # alias orqali
        self.assertIn("Batman", text)
        text, kb = await ask("https://t.me/c/123/12")
        self.assertEqual(buttons(kb)[0], ("🗑 1", f"dl:ask:{self.ids[12]}"))
        text, kb = await ask("1917")                       # nom ham, raqam ham
        self.assertIn(("🗑 1", f"dl:ask:{self.ids[13]}"), buttons(kb))
        text, _ = await ask("yoq narsa")
        self.assertEqual(text, "Hech narsa topilmadi.")

    async def test_non_admin_ignored(self):
        msg = fake_message(uid=99)
        await ad.del_command(msg, SimpleNamespace(args="batman"))
        msg.answer.assert_not_called()
        call = fake_call(f"dl:do:c:{self.ids[10]}", uid=99)
        await ad.do_cb(call)
        call.bot.delete_message.assert_not_called()
        self.assertEqual(await self._count(10), (1, 1))

    async def test_delete_from_channel_and_db(self):
        call = fake_call(f"dl:do:c:{self.ids[10]}")
        await ad.do_cb(call)
        call.bot.delete_message.assert_awaited_once_with(chat_id=-100, message_id=10)
        self.assertEqual(await self._count(10), (0, 0))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval(
                "SELECT COUNT(*) FROM audit_log WHERE action='movie_delete'"), 1)
        self.assertIn("kanaldan va botdan", call.message.edit_text.call_args.args[0])

    async def test_db_only(self):
        call = fake_call(f"dl:do:b:{self.ids[11]}")
        await ad.do_cb(call)
        call.bot.delete_message.assert_not_called()
        self.assertEqual((await self._count(11))[0], 0)

    async def test_channel_error_keeps_db_row(self):
        err = TelegramBadRequest(method=None, message="Bad Request: message can't be deleted")
        call = fake_call(f"dl:do:c:{self.ids[12]}", delete_side_effect=err)
        await ad.do_cb(call)
        self.assertEqual((await self._count(12))[0], 1)
        self.assertTrue(call.answer.call_args.kwargs.get("show_alert"))

    async def test_already_gone_in_channel_still_deletes_db(self):
        err = TelegramBadRequest(method=None, message="Bad Request: message to delete not found")
        call = fake_call(f"dl:do:c:{self.ids[12]}", delete_side_effect=err)
        await ad.do_cb(call)
        self.assertEqual((await self._count(12))[0], 0)
        self.assertIn("allaqachon", call.message.edit_text.call_args.args[0])
        again = fake_call(f"dl:do:c:{self.ids[12]}")
        await ad.do_cb(again)
        again.bot.delete_message.assert_not_called()


class ApiDeleteTest(AdminDeleteTest):
    """Mini App: DELETE /api/movies/{id} (faqat admin)."""

    async def _call(self, movie_id, uid, channel, side_effect=None):
        import webapp.api.routes as r

        bot = MagicMock(delete_message=AsyncMock(side_effect=side_effect))
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bot=bot)))
        with patch.object(r, "ADMIN_IDS", {1}):
            return await r.admin_delete_movie(movie_id, req, channel=channel,
                                              user={"id": uid}), bot

    async def test_api_delete(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as cm:
            await self._call(self.ids[10], uid=99, channel=True)
        self.assertEqual(cm.exception.status_code, 403)
        self.assertEqual(await self._count(10), (1, 1))

        out, bot = await self._call(self.ids[10], uid=1, channel=True)
        self.assertEqual(out, {"ok": True, "channel_already_gone": False})
        bot.delete_message.assert_awaited_once_with(chat_id=-100, message_id=10)
        self.assertEqual(await self._count(10), (0, 0))

        out, bot = await self._call(self.ids[11], uid=1, channel=False)
        bot.delete_message.assert_not_called()
        self.assertEqual((await self._count(11))[0], 0)

        err = TelegramBadRequest(method=None, message="Bad Request: message can't be deleted")
        with self.assertRaises(HTTPException) as cm:
            await self._call(self.ids[12], uid=1, channel=True, side_effect=err)
        self.assertEqual(cm.exception.status_code, 502)
        self.assertEqual((await self._count(12))[0], 1)

        with self.assertRaises(HTTPException) as cm:
            await self._call(self.ids[10], uid=1, channel=False)
        self.assertEqual(cm.exception.status_code, 404)
