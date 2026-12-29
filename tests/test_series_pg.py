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


class QualityDeleteTest(SeriesCase):

    async def _detail(self, sid):
        import webapp.api.series_routes as sr

        return await sr.series_detail(sid, user_id=7)

    async def _ids(self):
        async with self.pool.acquire() as conn:
            return [r["id"] for r in await conn.fetch("SELECT id FROM series ORDER BY id")]

    async def test_qualities_of_one_episode_become_variants(self):
        await self.channel("Jigar 1-qism 480p", 1)
        await self.channel("Jigar 1-qism 1080p", 2)
        await self.channel("Jigar 1-qism 1080p", 3)          # qayta yuklangan
        await self.channel("Jigar 2-qism", 4)
        [sid] = await self._ids()
        detail = await self._detail(sid)
        self.assertEqual(detail["episodes"], 2)
        first, second = detail["seasons"][0]["episodes"]
        self.assertEqual([v["label"].split()[0] for v in first["variants"]],
                         ["1080p", "480p"])
        self.assertEqual(first["id"], first["variants"][0]["id"])
        self.assertEqual(second["variants"], [])

    async def test_split_series_is_merged_by_name_cleanup(self):
        from db.series import clean_series_names

        await self.channel("Garri potter 1- qism", 1)
        async with self.pool.acquire() as conn:
            # eski parser yaratgan ikkinchi serial
            junk = "Garri potter seriali 2026 premyera serial onlayn ko'rish"
            sid = await conn.fetchval(
                "INSERT INTO series (name, name_norm, created_at, updated_at) "
                "VALUES ($1, lower($1), 0, 0) RETURNING id", junk)
            se = await conn.fetchval(
                "INSERT INTO seasons (series_id, number) VALUES ($1, 1) RETURNING id", sid)
            await conn.execute(
                "INSERT INTO episodes (series_id, season_id, episode, title_raw, channel_id,"
                " message_id, source, created_at, updated_at, quality, file_size,"
                " file_unique_id) VALUES ($1,$2,1,'x',$3,2,'channel',0,0,1080,5,'z')",
                sid, se, SERIAL)
        self.assertEqual(await clean_series_names(), [(junk, "Garri potter")])
        self.assertEqual(await clean_series_names(), [])
        [sid] = await self._ids()
        detail = await self._detail(sid)
        self.assertEqual(detail["name"], "Garri potter")
        self.assertEqual(detail["aliases"], [])
        self.assertEqual(len(detail["seasons"][0]["episodes"][0]["variants"]), 2)

    async def test_admin_deletes_series(self):
        import webapp.api.series_routes as sr

        await self.channel("Jigar 1", 1)
        await self.channel("Jigar 2", 2)
        await self.channel("Yurak 1", 3)
        jigar, yurak = await self._ids()
        with patch.object(sr, "ADMIN_IDS", {1}):
            with self.assertRaises(HTTPException) as ctx:
                await sr.admin_delete_series(jigar, user={"id": 7})
            self.assertEqual(ctx.exception.status_code, 403)
            await sr.admin_delete_series(jigar, user={"id": 1})
            with self.assertRaises(HTTPException) as ctx:
                await sr.admin_delete_series(jigar, user={"id": 1})
            self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(await self._ids(), [yurak])
        self.assertEqual([e[0] for e in await self.episodes()], ["Yurak"])

    async def test_sifat_reads_file_info_and_removes_copy(self):
        import handlers.admin_quality as aq

        await self.channel("Jigar 1", 1)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE episodes SET quality=NULL, file_size=NULL, file_unique_id=NULL")
        copy = SimpleNamespace(
            message_id=99, caption=None, document=None,
            video=SimpleNamespace(width=1920, height=1080, file_size=7,
                                  file_unique_id="q"))
        bot = SimpleNamespace(forward_message=AsyncMock(return_value=copy),
                              delete_message=AsyncMock())
        with patch.object(aq, "PAUSE_SEC", 0):
            todo = await aq.episodes_without_file_info()
            self.assertEqual(await aq.fill_episode_files(bot, 1, todo), (1, 0))
        bot.delete_message.assert_awaited_once_with(chat_id=1, message_id=99)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT quality, file_size FROM episodes")
        self.assertEqual(tuple(row), (1080, 7))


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


class FixesTest(SeriesCase):

    async def test_alias_cleaning(self):
        from service.episodes import clean_alias, parse_episode_post

        self.assertIsNone(clean_alias("Final", "gassol"))
        self.assertIsNone(clean_alias("12 Final", "biz barchamiz olikmiz"))
        self.assertIsNone(clean_alias("maxluqlar merosi", "godzilla maxluqlar merosi"))
        self.assertEqual(clean_alias('Nomi: "Wednesday" ( )', "venzday"), "Wednesday")
        info = parse_episode_post("Qizil gʻunchalar | Kizil goncalar\nMavsum: 2\nQism: 7")
        self.assertEqual((info.name, info.season, info.episode, info.aliases),
                         ("Qizil gʻunchalar", 2, 7, ["Kizil goncalar"]))

    async def test_name_matching_alias_joins_existing_series(self):
        await self.channel("Venzday | Wednesday 1-mavsum 1-qism", 1)
        await self.channel("Wednesday 1-mavsum 2-qism", 5, chat=KINO)   # serial deb aniqlanadi
        await self.channel("Wednesday | Venzday 1-mavsum 3-qism", 2)
        names = {r[0] for r in await self.episodes()}
        self.assertEqual(names, {"Venzday"})

    async def test_detail_hides_duplicate_episodes(self):
        import webapp.api.series_routes as sr

        await self.channel("🎬 Derryga xush kelibsiz\n📂 1-fasl 1-qism", 7, chat=KINO)
        await self.channel("Derryga xush kelibsiz 1-fasl 1-qism", 3)
        await self.channel("Derryga xush kelibsiz 1-fasl 2-qism", 4)
        await self.channel("Derryga xush kelibsiz 1-fasl 2-qism", 9)      # qayta joylangan
        item = (await sr.series_list(q=None, limit=24, offset=0, user_id=7))["items"][0]
        self.assertEqual(item["episodes"], 2)
        eps = (await sr.series_detail(item["id"], user_id=7))["seasons"][0]["episodes"]
        self.assertEqual([e["label"] for e in eps], [1, 2])
        async with self.pool.acquire() as conn:
            picked = await conn.fetch(
                "SELECT channel_id, message_id FROM episodes WHERE id = ANY($1::bigint[]) "
                "ORDER BY message_id", [e["id"] for e in eps])
        # seriallar kanalidagisi va eng oxirgisi tanlanadi
        self.assertEqual([tuple(r) for r in picked], [(SERIAL, 3), (SERIAL, 9)])

    async def test_fix_script_merges_and_drops_bad_aliases(self):
        from scripts.fix_series_data import apply_fixes, plan_fixes

        await self.channel("Venzday | Wednesday 1-mavsum 1-qism", 1)
        async with self.pool.acquire() as conn:
            # eski ma'lumot: alohida "Wednesday" serial va keraksiz muqobil nom
            sid = await conn.fetchval(
                "INSERT INTO series (name, name_norm, created_at, updated_at) "
                "VALUES ('Wednesday', 'wednesday', 0, 0) RETURNING id")
            se = await conn.fetchval(
                "INSERT INTO seasons (series_id, number) VALUES ($1, 1) RETURNING id", sid)
            await conn.execute(
                "INSERT INTO episodes (series_id, season_id, episode, title_raw, channel_id,"
                " message_id, source, created_at, updated_at)"
                " VALUES ($1, $2, 4, 'Wednesday', $3, 50, 'kino_import', 0, 0)", sid, se, KINO)
            await conn.execute(
                "INSERT INTO series_aliases (series_id, alias, alias_norm) "
                "VALUES ($1, 'Final', 'final')", sid)
            plan = await plan_fixes(conn)
            self.assertEqual([a["alias"] for a in plan["bad_aliases"]], ["Final"])
            self.assertEqual([(m["src_name"], m["dst_name"]) for m in plan["merges"]],
                             [("Wednesday", "Venzday")])
            await apply_fixes(conn, plan)
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM series"), 1)
        self.assertEqual(sorted(r[2] for r in await self.episodes()), [1, 4])


class AdminEditTest(SeriesCase):

    async def test_rename_keeps_old_name_for_new_episodes(self):
        import webapp.api.series_routes as sr

        await self.channel("Jigarr 1", 1)
        async with self.pool.acquire() as conn:
            sid = await conn.fetchval("SELECT id FROM series")
        payload = sr.MovieEditIn(title="Jigar", description="Tavsif",
                                 release_year=2020, genres=["Drama"])
        with patch.object(sr, "ADMIN_IDS", {1}):
            res = await sr.admin_edit_series(sid, payload, user={"id": 1})
        self.assertEqual(res["series"]["name"], "Jigar")
        self.assertEqual(res["series"]["overview"], "Tavsif")
        self.assertEqual(res["series"]["aliases"], [])      # eski nom ko'rinmaydi
        await self.channel("Jigarr 2", 2)                    # eski nomli yangi qism
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM series"), 1)
            self.assertEqual(await conn.fetchval("SELECT meta_status FROM series"), "manual")

    async def test_taken_name_and_non_admin_are_refused(self):
        import webapp.api.series_routes as sr

        await self.channel("Jigar 1", 1)
        await self.channel("Yurak 1", 2)
        async with self.pool.acquire() as conn:
            sid = await conn.fetchval("SELECT id FROM series WHERE name = 'Jigar'")
        with patch.object(sr, "ADMIN_IDS", {1}):
            for payload, user, code in ((sr.MovieEditIn(title="Yurak"), 1, 409),
                                        (sr.MovieEditIn(title="Boshqa"), 7, 403)):
                with self.assertRaises(HTTPException) as ctx:
                    await sr.admin_edit_series(sid, payload, user={"id": user})
                self.assertEqual(ctx.exception.status_code, code)


class FakeTmdb:
    """TMDB o'rniga: qidiruv natijalari, fasllar va tarjimalar qo'lda berilgan."""

    def __init__(self):
        self.shows = {
            37854: {"name": "One Piece", "original_name": "ワンピース", "popularity": 300,
                    "first_air_date": "1999-10-20", "poster_path": "/anime.jpg",
                    "seasons": [{"season_number": 2, "episode_count": 16}],
                    "genres": [{"id": 16}], "names": []},
            111110: {"name": "ONE PIECE", "original_name": "ONE PIECE", "popularity": 100,
                     "first_air_date": "2023-08-31", "poster_path": "/live.jpg",
                     "seasons": [{"season_number": 2, "episode_count": 8}],
                     "genres": [{"id": 10759}], "names": []},
            220000: {"name": "Red Roses", "original_name": "Kızıl Goncalar", "popularity": 50,
                     "first_air_date": "2023-06-05", "poster_path": "/red.jpg",
                     "seasons": [], "genres": [{"id": 18}], "names": []},
            34524: {"name": "Teen Wolf", "original_name": "Teen Wolf", "popularity": 80,
                    "first_air_date": "2011-06-05", "poster_path": "/wolf.jpg",
                    "seasons": [], "genres": [{"id": 18}], "names": ["Tungi boʻrilar"]},
        }

    async def search_tv(self, query, lang="en-US"):
        from db.utils import normalize
        q = normalize(query)
        return [{"id": i, **v} for i, v in self.shows.items()
                if q and (q in normalize(v["name"]) or q in normalize(v["original_name"])
                          or q in normalize(v["original_name"].replace("ı", "i"))
                          or any(q in normalize(n) for n in v["names"]) or q == "tungi")]

    async def tv(self, tmdb_id, lang="en-US"):
        v = self.shows[int(tmdb_id)]
        return {**v, "overview": "" if lang == "uz-UZ" else f"About {v['name']}"}

    async def tv_names(self, tmdb_id):
        return self.shows[int(tmdb_id)]["names"]


class SeriesMetaTest(SeriesCase):

    async def test_matching_rules(self):
        from service.series_meta import match_series

        api = FakeTmdb()
        # bir xil nom: fasl/qism soni mos kelgani (film-serial, anime emas)
        found = await match_series(api, "Van Pis", ["One Piece"], {2: 8})
        self.assertEqual(found["tmdb_id"], 111110)
        # turkcha harflar
        found = await match_series(api, "Qizil gʻunchalar", ["Kizil goncalar"], {1: 19})
        self.assertEqual(found["tmdb_id"], 220000)
        # o'zbekcha nom faqat tarjimada
        found = await match_series(api, "Tungi boʻrilar", [], {1: 12})
        self.assertEqual((found["tmdb_id"], found["via"]), (34524, "tarjima"))
        # o'xshash, lekin ishonchsiz - olinmaydi
        self.assertIsNone(await match_series(api, "Ajal oʻyini", [], {1: 22}))

    async def test_lookup_saves_and_api_shows_poster(self):
        import webapp.api.series_routes as sr
        from service.series_meta import lookup_and_save

        await self.channel("Van Pis | One Piece 2-mavsum 1-qism", 1)
        await self.channel("Ajal oʻyini 1-qism", 2)
        async with self.pool.acquire() as conn:
            ids = {r["name"]: r["id"] for r in await conn.fetch("SELECT id, name FROM series")}
            await lookup_and_save(conn, FakeTmdb(), ids["Van Pis"])
            await lookup_and_save(conn, FakeTmdb(), ids["Ajal oʻyini"])
            status = dict(await conn.fetch("SELECT name, meta_status FROM series"))
        self.assertEqual(status, {"Van Pis": "auto", "Ajal oʻyini": "none"})

        items = {i["name"]: i for i in
                 (await sr.series_list(q=None, limit=24, offset=0, user_id=7))["items"]}
        self.assertEqual(items["Van Pis"]["poster_url"], "https://image.tmdb.org/t/p/w500/live.jpg")
        self.assertEqual(items["Van Pis"]["year"], 2023)
        self.assertIsNone(items["Ajal oʻyini"]["poster_url"])
        detail = await sr.series_detail(ids["Van Pis"], user_id=7)
        self.assertEqual((detail["overview"], detail["genres"]), ("About ONE PIECE", ["Jangari"]))
