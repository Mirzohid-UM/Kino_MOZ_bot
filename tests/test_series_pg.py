"""Seriallar bo'limi: kanal postlari, API (bepul) va eski bazalardan ko'chirish."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from tests.pg_helpers import PgTestCase

KINO = -100
SERIAL = -200


def post(caption, mid, *, chat=SERIAL, video=True):
    return SimpleNamespace(chat=SimpleNamespace(id=chat), message_id=mid, caption=caption,
                           video=SimpleNamespace(file_size=1, file_unique_id=f"u{mid}",
                                                 duration=60, width=1280, height=720)
                           if video else None,
                           document=None, bot=SimpleNamespace())


class SeriesCase(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        import handlers.channel as ch

        self.patches = [patch.object(ch, "SERIES_CHANNEL_IDS", {SERIAL}),
                        patch.object(ch, "ALLOWED_CHANNEL_IDS", {KINO})]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        await super().asyncTearDown()

    async def channel(self, caption, mid, *, chat=SERIAL, edited=False, video=True):
        import handlers.channel as ch

        with patch("service.auto_meta.schedule"):
            await ch._save_channel_movie(post(caption, mid, chat=chat, video=video),
                                         edited=edited)

    async def episodes(self):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT s.name, se.number, e.episode, e.channel_id, e.message_id, e.source
                   FROM episodes e JOIN seasons se ON se.id = e.season_id
                   JOIN series s ON s.id = e.series_id ORDER BY e.channel_id, e.message_id""")
        return [tuple(r) for r in rows]


class ChannelTest(SeriesCase):

    async def test_series_channel_posts_become_episodes(self):
        await self.channel("Squid Game 2-mavsum 3-qism", 1)
        await self.channel("Jigar 3", 2)
        await self.channel("Jigar 4", 3, video=False)          # fayl yo'q
        await self.channel("random", 4)                         # reklama/nomsiz
        self.assertEqual(await self.episodes(), [
            ("Squid Game", 2, 3, SERIAL, 1, "channel"),
            ("Jigar", 1, 3, SERIAL, 2, "channel"),
        ])
        async with self.pool.acquire() as conn:
            # Seriallar kanali postlari kinolar ro'yxatiga tushmaydi
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM movies"), 0)

    async def test_edit_moves_episode_and_drops_empty_series(self):
        await self.channel("Jigar 3", 1)
        await self.channel("Yurak 3", 1, edited=True)
        self.assertEqual(await self.episodes(), [("Yurak", 1, 3, SERIAL, 1, "channel")])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM series"), 1)

    async def test_kino_channel_series_post_is_mirrored(self):
        await self.channel("🎬 Biz barchamiz o'likmiz\n📂 1-fasl 8-qism", 5, chat=KINO)
        await self.channel("Avatar 3 (2025)", 6, chat=KINO)
        self.assertEqual(await self.episodes(), [
            ("Biz barchamiz o'likmiz", 1, 8, KINO, 5, "kino_import")])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM movies"), 2)

    async def test_kino_post_no_longer_series_is_removed(self):
        await self.channel("🎬 Biz barchamiz o'likmiz\n📂 1-fasl 8-qism", 5, chat=KINO)
        await self.channel("Biz barchamiz o'likmiz (2022)", 5, chat=KINO, edited=True)
        self.assertEqual(await self.episodes(), [])


class ApiTest(SeriesCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.channel("Squid Game 1-mavsum 1-qism", 1)
        await self.channel("Squid Game 1-mavsum 2-qism", 2)
        await self.channel("Squid Game 2-mavsum 1-qism", 3)
        await self.channel("Jigar 1", 4)
        await self.channel("Jigar 2", 5)

    async def test_list_search_and_detail(self):
        import webapp.api.series_routes as sr

        res = await sr.series_list(q=None, limit=24, offset=0, user_id=7)
        self.assertEqual(res["total"], 2)
        # eng oxirgi qism qo'shilgan serial birinchi (created_at bir xil -> id)
        self.assertEqual({i["name"] for i in res["items"]}, {"Squid Game", "Jigar"})
        squid = next(i for i in res["items"] if i["name"] == "Squid Game")
        self.assertEqual((squid["episodes"], squid["seasons"]), (3, 2))

        found = await sr.series_list(q="skuid game", limit=24, offset=0, user_id=7)
        self.assertEqual([i["name"] for i in found["items"]], ["Squid Game"])

        detail = await sr.series_detail(squid["id"], user_id=7)
        self.assertEqual([(s["number"], [e["label"] for e in s["episodes"]])
                          for s in detail["seasons"]], [(1, [1, 2]), (2, [1])])
        with self.assertRaises(HTTPException) as err:
            await sr.series_detail(999999, user_id=7)
        self.assertEqual(err.exception.status_code, 404)

    async def test_free_but_banned_users_blocked(self):
        import webapp.api.series_routes as sr

        # Obuna yo'q foydalanuvchi ham o'tadi
        self.assertEqual(await sr.require_not_banned(user={"id": 7}), 7)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (user_id, joined_at, last_seen, is_banned) "
                "VALUES (8, 0, 0, 1)")
        with self.assertRaises(HTTPException) as err:
            await sr.require_not_banned(user={"id": 8})
        self.assertEqual(err.exception.status_code, 403)

    async def test_watch_sends_and_drops_missing(self):
        import webapp.api.series_routes as sr

        detail = (await sr.series_list(q="Jigar", limit=24, offset=0, user_id=7))["items"][0]
        eps = (await sr.series_detail(detail["id"], user_id=7))["seasons"][0]["episodes"]
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bot=object())))
        sr._LAST_SEND.clear()

        with patch.object(sr, "safe_copy_with_ttl", AsyncMock(return_value=True)) as copy:
            res = await sr.watch_episode(eps[0]["id"], request, user_id=7)
        self.assertEqual(res["status"], "sent")
        self.assertEqual(copy.await_args.kwargs["from_chat_id"], SERIAL)
        self.assertEqual(copy.await_args.kwargs["message_id"], 4)

        with self.assertRaises(HTTPException) as err:       # 5 soniyalik cheklov
            await sr.watch_episode(eps[1]["id"], request, user_id=7)
        self.assertEqual(err.exception.status_code, 429)

        sr._LAST_SEND.clear()
        with patch.object(sr, "safe_copy_with_ttl", AsyncMock(return_value=False)):
            with self.assertRaises(HTTPException) as err:
                await sr.watch_episode(eps[1]["id"], request, user_id=7)
        self.assertEqual(err.exception.status_code, 404)
        self.assertNotIn(("Jigar", 1, 2, SERIAL, 5, "channel"), await self.episodes())


class ImportTest(SeriesCase):

    async def test_plan_from_kino_and_serial_skips_existing(self):
        from scripts.import_series import apply_plan, plan_import, read_kino
        from service.episodes import EpisodeInfo

        await self.channel("🎬 Biz barchamiz o'likmiz\n📂 1-fasl 8-qism", 5, chat=KINO)
        await self.channel("Jigar 1", 1)            # seriallar kanalida allaqachon bor
        async with self.pool.acquire() as conn:
            # Kino'da serial deb belgilangan, lekin bo'limga hali tushmagan eski post
            await self.add(conn, 6, "Lyuter 2-fasl 3-qism", channel=KINO, kind="series")
            await conn.execute("UPDATE movies SET season = 2, episode = 3 WHERE message_id = 6")

            serial_rows = [
                ({"channel_id": SERIAL, "message_id": 1}, EpisodeInfo(
                    "Jigar", "jigar", 1, 1, "Jigar 1")),
                ({"channel_id": SERIAL, "message_id": 9}, EpisodeInfo(
                    "Jigar", "jigar", 1, 2, "Jigar 2", ["Heart"])),
                ({"channel_id": SERIAL, "message_id": 10}, None),
            ]
            res = await plan_import(conn, [("kino_import", await read_kino(conn)),
                                           ("serial_import", serial_rows)])
            self.assertEqual(res["already"], 2)
            self.assertEqual(len(res["skipped"]), 1)
            self.assertEqual([(s, r["message_id"]) for s, r, _ in res["plan"]],
                             [("kino_import", 6), ("serial_import", 9)])
            self.assertEqual(await apply_plan(conn, res["plan"]), 2)
            alias = await conn.fetchval("SELECT alias FROM series_aliases")

        self.assertIn(("Lyuter", 2, 3, KINO, 6, "kino_import"), await self.episodes())
        self.assertIn(("Jigar", 1, 2, SERIAL, 9, "serial_import"), await self.episodes())
        self.assertEqual(alias, "Heart")
