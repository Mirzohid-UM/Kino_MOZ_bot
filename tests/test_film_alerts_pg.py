"""Yangi kino xabarlari: navbat, kimga yuborish, cheklov va o'chirish."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from fastapi import HTTPException

import db.alerts as alerts
import utils.film_alerts as worker
import webapp.api.routes as routes
from tests.pg_helpers import PgTestCase


class FilmAlertsTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.now = int(time.time())
        self.mid = 0
        self.bot = MagicMock(send_message=AsyncMock())
        for p in (patch.object(worker, "SEND_GAP_SEC", 0),
                  patch("utils.webapp_link.WEBAPP_URL", "https://x.test")):
            p.start()
            self.addCleanup(p.stop)

    async def user(self, uid, genres=("Drama",), *, banned=0, blocked=0, days=5):
        async with self.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO users (user_id, joined_at, last_seen, is_banned, is_bot_blocked)
                   VALUES ($1, 1, 1, $2, $3)""", uid, banned, blocked)
            await conn.execute("INSERT INTO user_access (user_id, expires_at) VALUES ($1, $2)",
                               uid, self.now + days * 86400)
        await alerts.save_alert_settings(uid, True, list(genres))

    async def film(self, title, genres=("Drama",), age=600, status="approved"):
        from db.movies import add_movie_with_aliases

        self.mid += 1
        await add_movie_with_aliases(title=title, aliases=[], message_id=self.mid,
                                     channel_id=-100)
        async with self.pool.acquire() as conn:
            movie_id = await conn.fetchval(
                "UPDATE movies SET created_at = $2 WHERE message_id = $1 RETURNING id",
                self.mid, self.now - age)
            await conn.execute(
                """INSERT INTO movie_metadata (movie_id, genres, review_status, updated_at)
                   VALUES ($1, $2, $3, 1)""", movie_id, list(genres), status)
        return movie_id

    async def cooldown_over(self):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE alert_prefs SET last_alert_at = 0")

    def sent(self):
        return [(c.args[0], c.args[1]) for c in self.bot.send_message.await_args_list]

    async def test_only_followers_of_the_genre_get_one_digest(self):
        await self.user(1)
        await self.user(2, ["Komediya"])
        a = await self.film("Yigi & kuz")
        await self.film("Sukunat", ["Drama", "Urush"])
        self.assertEqual(await worker.send_due_alerts(self.bot), 1)
        [(uid, text)] = self.sent()
        self.assertEqual(uid, 1)
        self.assertIn("Yigi &amp; kuz", text)
        self.assertIn("Sukunat", text)
        kb = self.bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertIn(f"https://x.test/?movie={a}", [r[0].web_app.url for r in kb[:-1]])
        self.assertEqual(kb[-1][0].callback_data, "al:off")
        # Takror yuborilmaydi.
        await self.cooldown_over()
        self.assertEqual(await worker.send_due_alerts(self.bot), 0)

    async def test_per_user_gap(self):
        await self.user(1)
        await self.film("Birinchi")
        await worker.send_due_alerts(self.bot)
        await self.film("Ikkinchi")
        self.assertEqual(await worker.send_due_alerts(self.bot), 0)
        await self.cooldown_over()
        self.assertEqual(await worker.send_due_alerts(self.bot), 1)
        self.assertNotIn("Birinchi", self.sent()[-1][1])

    async def test_skips_banned_blocked_expired_and_disabled(self):
        await self.user(1, banned=1)
        await self.user(2, blocked=1)
        await self.user(3, days=-1)
        await self.user(4)
        await alerts.set_alerts_enabled(4, False)
        await self.film("Drama kino")
        self.assertEqual(await worker.send_due_alerts(self.bot), 0)
        # Qayta yoqilsa, o'chiq paytdagi kino kelmaydi, keyingisi keladi.
        await alerts.set_alerts_enabled(4, True)
        self.assertEqual(await worker.send_due_alerts(self.bot), 0)
        await self.film("Yangi drama")
        self.assertEqual(await worker.send_due_alerts(self.bot), 1)
        self.assertNotIn("Drama kino", self.sent()[-1][1])

    async def test_what_counts_as_new(self):
        await self.film("Eski kino 480p", age=40 * 86400)
        await self.film("Eski kino 1080p")                       # eski filmning yangi sifati
        await self.film("Hozirgina", age=5)                      # hali aniqlanmoqda
        await self.film("Tekshirilmagan", status="pending")      # janri yashirin
        self.assertEqual(await alerts.enqueue_new_films(), 0)
        await self.film("Toza 480p")
        await self.film("Toza 1080p")
        self.assertEqual(await alerts.enqueue_new_films(), 1)
        self.assertEqual(await alerts.enqueue_new_films(), 0)

    async def test_follow_does_not_bring_older_alerts(self):
        await self.film("Oldingi")
        await alerts.enqueue_new_films(self.now - 100)
        await self.user(1)
        self.assertEqual(await worker.send_due_alerts(self.bot), 0)

    async def test_blocked_user_is_marked_and_rate_limit_is_retried(self):
        await self.user(1)
        await self.user(2)
        await self.film("Kino")
        calls = []

        async def send(uid, *a, **k):
            calls.append(uid)
            if uid == 1:
                raise TelegramForbiddenError(method=MagicMock(), message="blocked")
            if calls.count(2) == 1:
                raise TelegramRetryAfter(method=MagicMock(), message="slow", retry_after=3)

        self.bot.send_message.side_effect = send
        with patch.object(worker.asyncio, "sleep", AsyncMock()) as sleep:
            self.assertEqual(await worker.send_due_alerts(self.bot), 1)
        self.assertEqual(calls, [1, 2, 2])
        sleep.assert_any_await(4)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetch(
                "SELECT user_id FROM users WHERE is_bot_blocked = 1"), [(1,)])

    async def test_button_turns_off_and_on(self):
        import handlers.alerts as h

        await self.user(1)
        call = SimpleNamespace(
            data="al:off", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
            message=SimpleNamespace(
                edit_reply_markup=AsyncMock(),
                reply_markup=worker.alert_kb([{"id": 5, "title": "Kino", "genres": []}])))
        await h.toggle_alerts(call)
        self.assertFalse((await alerts.get_alert_settings(1))["enabled"])
        kb = call.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([len(r) for r in kb], [1, 1])
        self.assertEqual(kb[1][0].callback_data, "al:on")
        call.data = "al:on"
        await h.toggle_alerts(call)
        self.assertEqual(await alerts.get_alert_settings(1),
                         {"enabled": True, "genres": ["Drama"]})

    async def test_api(self):
        user = {"id": 7}
        await self.film("Kino", ["Maxsus janr"])
        with patch.object(routes, "require_active_subscription", AsyncMock()):
            r = await routes.alerts_get(user=user)
            self.assertEqual((r["genres"], r["available"][0]), ([], "Maxsus janr"))
            self.assertIn("Drama", r["available"])
            r = await routes.alerts_save(
                routes.AlertsIn(enabled=True, genres=["Drama", "Maxsus janr", "Drama"]), user=user)
            self.assertEqual(r, {"enabled": True, "genres": ["Drama", "Maxsus janr"]})
            with self.assertRaises(HTTPException) as e:
                await routes.alerts_save(routes.AlertsIn(enabled=True, genres=["x"]), user=user)
            self.assertEqual(e.exception.status_code, 422)
            r = await routes.alerts_save(routes.AlertsIn(enabled=False, genres=["Drama"]), user=user)
            self.assertEqual(r, {"enabled": False, "genres": ["Drama"]})
