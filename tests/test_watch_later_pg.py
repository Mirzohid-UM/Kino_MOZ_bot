"""Keyin ko'raman ro'yxati."""

import asyncio
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import webapp.api.routes as routes
from tests.pg_helpers import PgTestCase


class WatchLaterTest(PgTestCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from db.movies import add_movie_with_aliases

        for mid, title in [(1, "Avatar 480p"), (2, "Avatar 1080p"), (3, "Dune")]:
            await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                         channel_id=-100)
        async with self.pool.acquire() as conn:
            self.ids = {r["message_id"]: r["id"] for r in await conn.fetch(
                "SELECT id, message_id FROM movies")}
        p = patch.object(routes, "require_active_subscription", AsyncMock())
        p.start()
        self.addCleanup(p.stop)

    async def listed(self, uid=7):
        return [m["id"] for m in (await routes.watch_later_list(user={"id": uid}))["items"]]

    async def test_save_and_remove_any_quality(self):
        user = {"id": 7}
        self.assertEqual(await self.listed(), [])
        await routes.watch_later_add(self.ids[1], user=user)
        await routes.watch_later_add(self.ids[2], user=user)   # o'sha film
        await routes.watch_later_add(self.ids[3], user=user)
        self.assertCountEqual(await self.listed(), [self.ids[2], self.ids[3]])
        self.assertEqual(await self.listed(8), [])
        detail = await routes.catalog_movie_detail(self.ids[1], user=user)
        self.assertTrue(detail["in_watch_later"])

        r = await routes.watch_later_remove(self.ids[1], user=user)
        self.assertEqual(r, {"in_watch_later": False})
        self.assertEqual(await self.listed(), [self.ids[3]])

    async def test_missing_film_and_full_list(self):
        with self.assertRaises(HTTPException) as e:
            await routes.watch_later_add(99999, user={"id": 7})
        self.assertEqual(e.exception.status_code, 404)

        with patch("db.watch_later.MAX_SAVED", 1):
            results = await asyncio.gather(
                *(routes.watch_later_add(self.ids[i], user={"id": 7}) for i in (2, 3)),
                return_exceptions=True)
            errors = [r for r in results if isinstance(r, HTTPException)]
            self.assertEqual([e.status_code for e in errors], [409])
            self.assertEqual(len(await self.listed()), 1)

    async def test_deleted_film_is_hidden_and_merge_keeps_one(self):
        from db.film_groups import merge_keys

        for mid in (1, 3):
            await routes.watch_later_add(self.ids[mid], user={"id": 7})
        async with self.pool.acquire() as conn:
            key = {r["message_id"]: r["variant_key"] for r in await conn.fetch(
                "SELECT message_id, variant_key FROM movies")}
            async with conn.transaction():
                await merge_keys(conn, key[3], key[1], "test")
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM watch_later"), 1)
            self.assertEqual(len(await self.listed()), 1)
            await conn.execute("DELETE FROM movies")
        self.assertEqual(await self.listed(), [])
