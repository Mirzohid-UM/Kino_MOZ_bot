"""init_db(): qayta ishga tushirish va bot + API bir vaqtda migratsiya qilishi."""

import asyncio
import unittest
from unittest import mock

import asyncpg

from tests.pg_helpers import PgTestCase, TEST_DSN


async def _schema(conn):
    """Sxemaning izi: ustunlar, indekslar, cheklovlar."""
    cols = await conn.fetch(
        """
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY 1, 2
        """
    )
    idx = await conn.fetch(
        "SELECT indexname, indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' ORDER BY 1"
    )
    cons = await conn.fetch(
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE connamespace = 'public'::regnamespace ORDER BY 1"
    )
    return [tuple(r) for r in cols], [tuple(r) for r in idx], [tuple(r) for r in cons]


class ConcurrentMigrationTest(PgTestCase):
    # Toza (bo'sh) bazadan boshlaymiz: init_db() ni testning o'zi chaqiradi.
    migrate = False

    async def test_twice_is_noop(self):
        from db.migrations import init_db

        await init_db()
        async with self.pool.acquire() as conn:
            await self.add(conn, 1, "Avatar")
            first = await _schema(conn)

        await init_db()
        async with self.pool.acquire() as conn:
            self.assertEqual(await _schema(conn), first)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM movies"), 1)

    async def test_two_connections_at_once_on_empty_db(self):
        from db.migrations import init_db

        # Pool max_size=4: ikki chaqiruv ikki xil ulanish oladi.
        await asyncio.gather(init_db(), init_db())
        async with self.pool.acquire() as conn:
            once = await _schema(conn)
        await init_db()
        async with self.pool.acquire() as conn:
            self.assertEqual(await _schema(conn), once)
            names = {i[0] for i in once[1]}
            self.assertIn("idx_movies_kind_created", names)

    async def test_two_processes_separate_pools(self):
        """Bot va API alohida jarayon: har birining o'z pool'i bor."""
        from db.migrations import init_db

        other = await asyncpg.create_pool(TEST_DSN, min_size=1, max_size=2)
        try:
            await asyncio.gather(
                init_db(), init_db(other), init_db(), init_db(other)
            )
        finally:
            await other.close()

        async with self.pool.acquire() as conn:
            cols = {r[1] for r in (await _schema(conn))[0] if r[0] == "movies"}
            self.assertTrue({"kind", "kind_source", "series_key"} <= cols)

    async def test_waits_for_advisory_lock(self):
        """Lock boshqa ulanishda turganda init_db() kutadi, bo'shagach tugaydi."""
        from db.migrations import _MIGRATION_LOCK_KEY, init_db

        holder = await asyncpg.connect(TEST_DSN)
        try:
            tx = holder.transaction()
            await tx.start()
            await holder.execute("SELECT pg_advisory_xact_lock($1)", _MIGRATION_LOCK_KEY)

            task = asyncio.create_task(init_db())
            await asyncio.sleep(0.5)
            self.assertFalse(task.done(), "init_db lockni kutmadi")

            await tx.commit()
            await asyncio.wait_for(task, timeout=20)
        finally:
            await holder.close()

        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM movies"), 0)


class ApiLifespanMigratesTest(unittest.IsolatedAsyncioTestCase):
    """API ishga tushganda init_db() chaqiriladi (bazasiz, mock bilan)."""

    async def test_lifespan_calls_init_db(self):
        import webapp.main as main

        pool = mock.AsyncMock()
        bot = mock.MagicMock()
        bot.session.close = mock.AsyncMock()
        with mock.patch.object(main, "init_pool", mock.AsyncMock(return_value=pool)), \
             mock.patch.object(main, "init_db", mock.AsyncMock()) as init_db, \
             mock.patch.object(main, "Bot", return_value=bot):
            async with main.lifespan(main.app):
                init_db.assert_awaited_once()
        pool.close.assert_awaited_once()

    async def test_lifespan_closes_pool_if_migration_fails(self):
        import webapp.main as main

        pool = mock.AsyncMock()
        with mock.patch.object(main, "init_pool", mock.AsyncMock(return_value=pool)), \
             mock.patch.object(main, "init_db", mock.AsyncMock(side_effect=RuntimeError("x"))), \
             mock.patch.object(main, "Bot") as bot_cls:
            with self.assertRaises(RuntimeError):
                async with main.lifespan(main.app):
                    pass
            bot_cls.assert_not_called()
        pool.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
