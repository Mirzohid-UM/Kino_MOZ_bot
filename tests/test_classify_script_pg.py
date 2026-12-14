"""scripts.classify_kinds_pg: dry-run, --apply, manual himoyasi (lokal PostgreSQL)."""

import asyncio
import os
import subprocess
import sys

from tests.pg_helpers import TEST_DSN, PgTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_script(*args, dsn=TEST_DSN):
    env = dict(os.environ, DATABASE_URL=dsn)
    return subprocess.run(
        [sys.executable, "-m", "scripts.classify_kinds_pg", *args],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )


class ClassifyScriptTest(PgTestCase):

    async def seed(self):
        async with self.pool.acquire() as conn:
            for n in range(3, 7):
                await self.add(conn, n, f"Wonder Man - S01E0{n} - X.mkv")
            await self.add(conn, 20, "random")
            await self.add(conn, 21, "🔥")
            for n in range(1, 9):
                await self.add(conn, 2381 + n, f"Derryga xush kelibsiz {n}")
            await self.add(conn, 50, "Avatar")
            # Admin "film" deb belgilagan, nomida S01E bo'lsa ham tegilmaydi
            await self.add(conn, 60, "Kino S01E01", kind_source="manual")

    async def snapshot(self):
        async with self.pool.acquire() as conn:
            return [
                tuple(r) for r in await conn.fetch(
                    "SELECT message_id, kind, kind_source, season, episode, "
                    "series_key FROM movies ORDER BY message_id"
                )
            ]

    async def test_dry_run_writes_nothing(self):
        await self.seed()
        before = await self.snapshot()
        res = await asyncio.to_thread(run_script)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("DRY-RUN: hech narsa yozilmadi", res.stdout)
        self.assertIn("Avtomatik o'zgarish: 6 ta qator", res.stdout)
        self.assertIn("Ko'rib chiqish (R2-R4, o'zgarmaydi): 1 ta guruh, 8 ta qator",
                      res.stdout)
        self.assertNotIn(TEST_DSN, res.stdout + res.stderr)
        self.assertEqual(await self.snapshot(), before)

    async def test_apply_and_idempotent(self):
        await self.seed()
        res = await asyncio.to_thread(run_script, "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)

        rows = {r[0]: r[1:] for r in await self.snapshot()}
        self.assertEqual(rows[3], ("series", "auto", 1, 3, "wonder man"))
        self.assertEqual(rows[20][:2], ("junk", "auto"))
        self.assertEqual(rows[21][:2], ("junk", "auto"))
        # R3 guruhi o'zgarmaydi, faqat series_key yoziladi
        self.assertEqual(rows[2382], ("film", "auto", None, None,
                                      "derryga xush kelibsiz"))
        self.assertEqual(rows[50], ("film", "auto", None, None, "avatar"))
        self.assertEqual(rows[60][:4], ("film", "manual", None, None))

        again = await asyncio.to_thread(run_script, "--apply")
        self.assertIn("Avtomatik o'zgarish: 0 ta qator", again.stdout)
        self.assertIn("series_key yoziladi: 0 ta qator", again.stdout)

    async def test_prod_guard(self):
        res = await asyncio.to_thread(run_script, "--apply", dsn="postgresql://u:p@db.example.invalid/x")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--i-know-this-is-prod", res.stderr)
        self.assertNotIn("u:p@", res.stdout + res.stderr)


class ClassifyBeforeMigrationTest(PgTestCase):
    """Railway holati: ustunlar hali yo'q. Dry-run ishlaydi, --apply rad etiladi."""

    migrate = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE movies (
                    id BIGSERIAL PRIMARY KEY, channel_id BIGINT NOT NULL,
                    message_id BIGINT NOT NULL, title TEXT, title_raw TEXT,
                    title_norm TEXT, created_at BIGINT
                )
                """
            )
            await conn.execute(
                "INSERT INTO movies (channel_id, message_id, title, title_raw, "
                "title_norm, created_at) VALUES (-1, 1, 'random', 'random', "
                "'random', 1)"
            )

    async def test_dry_run_and_refused_apply(self):
        res = await asyncio.to_thread(run_script)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("migratsiya bajarilmagan", res.stdout)
        self.assertIn("R5", res.stdout)

        res = await asyncio.to_thread(run_script, "--apply")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("avval migratsiya kerak", res.stdout + res.stderr)
