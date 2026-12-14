"""/kinds admin oqimi: guruh tugma bilan hal qilinadi (lokal PostgreSQL)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import handlers.admin_kinds as ak
from tests.pg_helpers import PgTestCase

ADMIN = 42


def fake_call(data, uid=ADMIN):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=uid),
        message=SimpleNamespace(edit_text=AsyncMock(), edit_reply_markup=AsyncMock()),
        bot=SimpleNamespace(copy_message=AsyncMock()),
        answer=AsyncMock(),
    )


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


class AdminKindsTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admins = patch.object(ak, "ADMIN_IDS", {ADMIN})
        self.admins.start()
        async with self.pool.acquire() as conn:
            for n in range(1, 9):       # R3: 8 ta qism
                await self.add(conn, 2381 + n, f"Derryga xush kelibsiz {n}")
            for n in range(4):          # R4: bir xil nom
                await self.add(conn, 2407 + n, "Bardosh")
            await self.add(conn, 9000, "Avatar")

    async def asyncTearDown(self):
        self.admins.stop()
        await super().asyncTearDown()

    async def rows(self, title_like):
        async with self.pool.acquire() as conn:
            return [
                tuple(r) for r in await conn.fetch(
                    "SELECT kind, kind_source, episode FROM movies "
                    "WHERE title_raw LIKE $1 ORDER BY message_id",
                    title_like,
                )
            ]

    async def test_summary_and_decisions(self):
        msg = SimpleNamespace(text="/kinds", from_user=SimpleNamespace(id=ADMIN),
                              answer=AsyncMock())
        await ak.kinds_cmd(msg)
        text = msg.answer.call_args.args[0]
        self.assertIn("🎬 Film: 13", text)
        self.assertIn("2 ta guruh, 12 ta qator", text)

        call = fake_call("kr:show:0")
        await ak.kinds_callback(call)
        text = call.message.edit_text.call_args.args[0]
        kb = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        self.assertIn("Guruh 1/2", text)
        self.assertIn("derryga xush kelibsiz", text)
        serial_btn = next(d for t, d in kb if t == "📺 Serial")

        # Serial: 8 ta qator manual, qism raqamlari nomdan
        call = fake_call(serial_btn)
        await ak.kinds_callback(call)
        self.assertEqual(
            await self.rows("Derryga%"),
            [("series", "manual", n) for n in range(1, 9)],
        )
        text = call.message.edit_text.call_args.args[0]
        self.assertIn("8 ta qator → 📺 Serial", text)
        self.assertIn("Guruh 1/1", text)       # keyingi guruh shu joyda
        self.assertIn("bardosh", text)

        kb = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        junk_btn = next(d for t, d in kb if t == "🗑 Junk")
        call = fake_call(junk_btn)
        await ak.kinds_callback(call)
        self.assertEqual(await self.rows("Bardosh"), [("junk", "manual", None)] * 4)
        self.assertIn("guruh qolmadi", call.message.edit_text.call_args.args[0])

        # Audit log yozildi, Avatar o'zgarmadi
        async with self.pool.acquire() as conn:
            n = await conn.fetchval(
                "SELECT count(*) FROM audit_log WHERE action = 'set_kind'"
            )
        self.assertEqual(n, 2)
        self.assertEqual(await self.rows("Avatar"), [("film", "auto", None)])

    async def test_changed_group_is_not_applied(self):
        call = fake_call("kr:show:0")
        await ak.kinds_callback(call)
        kb = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        serial_btn = next(d for t, d in kb if t == "📺 Serial")

        # Ko'rsatilgandan keyin guruhga yangi qism qo'shildi
        async with self.pool.acquire() as conn:
            await self.add(conn, 2390, "Derryga xush kelibsiz 9")

        call = fake_call(serial_btn)
        await ak.kinds_callback(call)
        self.assertIn("Guruh o'zgargan", call.message.edit_text.call_args.args[0])
        self.assertEqual({r[0] for r in await self.rows("Derryga%")}, {"film"})

    async def test_non_admin_ignored(self):
        msg = SimpleNamespace(text="/kinds", from_user=SimpleNamespace(id=1),
                              answer=AsyncMock())
        await ak.kinds_cmd(msg)
        msg.answer.assert_not_called()

        call = fake_call("kr:set:j:1:8:0", uid=1)
        await ak.kinds_callback(call)
        call.message.edit_text.assert_not_called()
        self.assertEqual({r[0] for r in await self.rows("Derryga%")}, {"film"})

    async def test_peek_and_bad_data(self):
        call = fake_call("kr:show:0")
        await ak.kinds_callback(call)
        kb = buttons(call.message.edit_text.call_args.kwargs["reply_markup"])
        peek = next(d for t, d in kb if t.startswith("👁"))
        call = fake_call(peek)
        await ak.kinds_callback(call)
        call.bot.copy_message.assert_awaited_once()
        self.assertEqual(call.bot.copy_message.call_args.kwargs["message_id"], 2382)

        call = fake_call("kr:set:x")
        await ak.kinds_callback(call)
        self.assertEqual(call.answer.call_args.args[0], "Xatolik")
