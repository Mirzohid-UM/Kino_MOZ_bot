"""Broadcast tasdig'i: "Katalog tugmasi bilan" postga Mini App tugmasini qo'shadi."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import types

import handlers.admin_broadcast as ab

ADMIN = 42


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


def catalog():
    return types.InlineKeyboardMarkup(inline_keyboard=[[types.InlineKeyboardButton(
        text="🎬 Kino katalogi", web_app=types.WebAppInfo(url="https://x.example"))]])


class BroadcastConfirmTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        ab._PENDING_CONFIRMS.clear()
        self.p = [
            patch.object(ab, "ADMIN_IDS", {ADMIN}),
            patch.object(ab, "list_all_users", AsyncMock(return_value=[1, 2])),
            patch.object(ab.asyncio, "sleep", AsyncMock()),
        ]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    async def ask(self):
        msg = SimpleNamespace(
            reply_to_message=SimpleNamespace(chat=SimpleNamespace(id=ADMIN), message_id=7),
            from_user=SimpleNamespace(id=ADMIN),
            answer=AsyncMock(),
        )
        await ab.ask_broadcast_confirm(msg, "all")
        return buttons(msg.answer.call_args.kwargs["reply_markup"])

    def call(self, data):
        status = SimpleNamespace(edit_text=AsyncMock())
        return SimpleNamespace(
            data=data,
            from_user=SimpleNamespace(id=ADMIN),
            message=SimpleNamespace(chat=SimpleNamespace(id=ADMIN), edit_text=AsyncMock(),
                                    edit_reply_markup=AsyncMock(), answer=AsyncMock()),
            bot=SimpleNamespace(copy_message=AsyncMock(), send_message=AsyncMock(return_value=status)),
            answer=AsyncMock(),
        )

    async def test_app_button_attaches_catalog(self):
        with patch.object(ab, "catalog_kb", catalog):
            btns = await self.ask()
            self.assertEqual([t for t, _ in btns],
                             ["✅ Katalog tugmasi bilan", "✅ Tugmasiz", "❌ Bekor qilish"])
            call = self.call(btns[0][1])
            await ab.broadcast_confirm_cb(call)
        self.assertEqual(call.bot.copy_message.await_count, 2)
        markup = call.bot.copy_message.call_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].web_app.url, "https://x.example")

    async def test_plain_sends_without_button(self):
        with patch.object(ab, "catalog_kb", catalog):
            btns = await self.ask()
            call = self.call(btns[1][1])
            await ab.broadcast_confirm_cb(call)
        self.assertEqual(call.bot.copy_message.await_count, 2)
        self.assertIsNone(call.bot.copy_message.call_args.kwargs["reply_markup"])

    async def test_no_webapp_keeps_old_buttons(self):
        with patch.object(ab, "catalog_kb", lambda: None):
            btns = await self.ask()
        self.assertEqual([t for t, _ in btns], ["✅ Ha, yuborish", "❌ Bekor qilish"])

    async def test_cancel_sends_nothing(self):
        with patch.object(ab, "catalog_kb", catalog):
            btns = await self.ask()
            call = self.call(btns[2][1])
            await ab.broadcast_confirm_cb(call)
        call.bot.copy_message.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
