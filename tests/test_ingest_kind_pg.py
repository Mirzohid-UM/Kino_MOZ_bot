"""Kanal postini saqlash: kind/season/episode/series_key (lokal PostgreSQL)."""

from tests.pg_helpers import PgTestCase


async def save(caption, mid, *, channel=-100, edited=False):
    from db.movies import add_movie_with_aliases
    from utils.post_parser import parse_movie_post

    p = parse_movie_post(caption)
    await add_movie_with_aliases(
        title=p.title, aliases=p.aliases, message_id=mid, channel_id=channel,
        replace_aliases=edited, kind=p.kind, season=p.season,
        episode=p.episode, series_key=p.series_key,
    )


class IngestKindTest(PgTestCase):

    async def fetch(self, mid, channel=-100):
        async with self.pool.acquire() as conn:
            r = await conn.fetchrow(
                """
                SELECT title_raw, kind, kind_source, season, episode, series_key
                FROM movies WHERE channel_id = $1 AND message_id = $2
                """,
                channel, mid,
            )
        return tuple(r) if r else None

    async def test_new_posts(self):
        await save("🎬 Biz barchamiz o'likmiz\n📂 1-fasl 8-qism", 1)
        await save("Qora Telefon 2 qism", 2)
        await save("Avatar 3 (2025)", 3)
        await save("random", 4)

        self.assertEqual(await self.fetch(1), (
            "Biz barchamiz o'likmiz", "series", "auto", 1, 8, "biz barchamiz olikmiz"))
        self.assertEqual(await self.fetch(2), (
            "Qora Telefon", "film", "auto", None, 2, "qora telefon"))
        self.assertEqual(await self.fetch(3), (
            "Avatar 3", "film", "auto", None, None, "avatar"))
        self.assertEqual(await self.fetch(4), (
            "random", "junk", "auto", None, None, "random"))

    async def test_edit_updates_auto_but_keeps_manual(self):
        await save("Derryga xush kelibsiz 1", 10)
        await save("Derryga xush kelibsiz 2", 11)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE movies SET kind='series', kind_source='manual', episode=2 "
                "WHERE message_id = 11"
            )

        # Tahrir: auto qator yangilanadi, manual qatorning turi saqlanadi.
        await save("Derryga xush kelibsiz 1\nJanri: Serial", 10, edited=True)
        await save("Derryga xush kelibsiz 2", 11, edited=True)

        self.assertEqual((await self.fetch(10))[1:3], ("series", "auto"))
        self.assertEqual((await self.fetch(11))[1:5], ("series", "manual", None, 2))

    async def test_new_episode_inherits_manual_series(self):
        await save("Chiroqlar do'koni 1", 20)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE movies SET kind='series', kind_source='manual' "
                "WHERE message_id = 20"
            )

        await save("Chiroqlar do'koni 2", 21)
        self.assertEqual((await self.fetch(21))[1:3], ("series", "auto"))

        # Boshqa kanalda meros olinmaydi
        await save("Chiroqlar do'koni 3", 22, channel=-200)
        self.assertEqual((await self.fetch(22, channel=-200))[1], "film")

    async def test_manual_film_is_not_inherited_as_series(self):
        await save("Garri Potter 1", 30)
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE movies SET kind_source='manual' WHERE message_id = 30"
            )
        await save("Garri Potter 2", 31)
        self.assertEqual((await self.fetch(31))[1], "film")
