"""movies.kind migratsiyasi: idempotentlik va eski qatorlar."""

import asyncpg

from tests.pg_helpers import PgTestCase


class KindMigrationTest(PgTestCase):

    async def test_columns_constraints_indexes(self):
        async with self.pool.acquire() as conn:
            cols = {
                r["column_name"]: r
                for r in await conn.fetch(
                    """
                    SELECT column_name, data_type, is_nullable, column_default
                    FROM information_schema.columns
                    WHERE table_name = 'movies'
                    """
                )
            }
            for c in ("kind", "kind_source", "series_key", "season", "episode"):
                self.assertIn(c, cols)
            self.assertEqual(cols["kind"]["is_nullable"], "NO")
            self.assertIn("'film'", cols["kind"]["column_default"])
            self.assertIn("'auto'", cols["kind_source"]["column_default"])

            idx = {
                r["indexname"]
                for r in await conn.fetch(
                    "SELECT indexname FROM pg_indexes WHERE tablename = 'movies'"
                )
            }
            self.assertIn("idx_movies_kind_created", idx)
            self.assertIn("idx_movies_series_key", idx)

            await self.add(conn, 1, "Avatar")
            row = await conn.fetchrow("SELECT kind, kind_source FROM movies")
            self.assertEqual(tuple(row), ("film", "auto"))

            with self.assertRaises(asyncpg.CheckViolationError):
                await conn.execute("UPDATE movies SET kind = 'cartoon'")
            with self.assertRaises(asyncpg.CheckViolationError):
                await conn.execute("UPDATE movies SET kind_source = 'robot'")

    async def test_idempotent(self):
        from db.migrations import init_db

        await init_db()
        await init_db()
        async with self.pool.acquire() as conn:
            n = await conn.fetchval(
                """
                SELECT count(*) FROM pg_constraint
                WHERE conname IN ('movies_kind_check', 'movies_kind_source_check')
                """
            )
        self.assertEqual(n, 2)


class LegacyTableMigrationTest(PgTestCase):
    """Railway'dagidek: kind ustunlarisiz eski jadval, ichida qatorlar bor."""

    migrate = False

    async def test_existing_rows_become_film(self):
        from db.migrations import init_db

        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE movies (
                    id BIGSERIAL PRIMARY KEY,
                    channel_id BIGINT NOT NULL,
                    message_id BIGINT NOT NULL,
                    title TEXT, title_raw TEXT, title_norm TEXT,
                    created_at BIGINT
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO movies (channel_id, message_id, title, title_raw,
                                    title_norm, created_at)
                VALUES (-1, 1, 'Avatar', 'Avatar', 'avatar', 1),
                       (-1, 2, '🔥', '🔥', '', 2)
                """
            )

        await init_db()
        await init_db()

        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT kind, kind_source, series_key FROM movies ORDER BY id"
            )
        self.assertEqual(
            [tuple(r) for r in rows],
            [("film", "auto", None), ("film", "auto", None)],
        )
