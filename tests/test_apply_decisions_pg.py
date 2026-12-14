"""scripts/apply_kind_decisions: qarorlarni o'qish, guruhga bog'lash, yozish."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts.apply_kind_decisions import DEFAULT_FILE, load_decisions, match
from tests.pg_helpers import PgTestCase


def _write(data) -> Path:
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(data, f)
    f.close()
    return Path(f.name)


class LoadDecisionsTest(unittest.TestCase):

    def test_repo_file_is_valid(self):
        d = load_decisions(DEFAULT_FILE)
        self.assertEqual(len(d), 30)
        self.assertEqual(d[(-1002297106905, "garri potter")], "film")
        self.assertEqual(d[(-1002297106905, "gassol")], "series")

    def test_conflict_rejected(self):
        p = _write({"channel_id": -100, "film": ["x"], "series": ["x"]})
        try:
            with self.assertRaises(ValueError):
                load_decisions(p)
        finally:
            p.unlink()


class ApplyDecisionsTest(PgTestCase):

    async def test_match_and_apply(self):
        from db.kinds import get_review_groups, set_group_kind

        async with self.pool.acquire() as conn:
            for i in range(1, 6):
                await self.add(conn, i, f"Forsaj {i}")
            for i in range(1, 5):
                await self.add(conn, 10 + i, f"Oy ritsari {i}")
            for i in range(1, 5):
                await self.add(conn, 20 + i, f"Taksi {i}")

        p = _write({"channel_id": -100, "film": ["forsaj"],
                    "series": ["oy ritsari"], "_izoh": "test"})
        try:
            decisions = load_decisions(p)
        finally:
            p.unlink()
        decisions[(-100, "yoq narsa")] = "film"

        found, missing, undecided = match(await get_review_groups(), decisions)
        self.assertEqual({(g.key, k) for g, k in found},
                         {("forsaj", "film"), ("oy ritsari", "series")})
        self.assertEqual(missing, [(-100, "yoq narsa")])
        self.assertEqual([g.key for g in undecided], ["taksi"])

        for g, kind in found:
            await set_group_kind(g, kind, 0)

        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT message_id, kind, kind_source, episode FROM movies "
                "ORDER BY message_id"
            )
            self.assertEqual(await conn.fetchval(
                "SELECT count(*) FROM audit_log WHERE action = 'set_kind'"), 2)
        by = {r["message_id"]: r for r in rows}
        self.assertEqual((by[3]["kind"], by[3]["kind_source"]), ("film", "manual"))
        self.assertEqual((by[12]["kind"], by[12]["episode"]), ("series", 2))
        self.assertEqual(by[22]["kind_source"], "auto")   # qarorsiz guruhga tegilmaydi

        # Qayta: manual qatorlar guruhga kirmaydi -> hech narsa topilmaydi.
        found2, _, undecided2 = match(await get_review_groups(), decisions)
        self.assertEqual(found2, [])
        self.assertEqual([g.key for g in undecided2], ["taksi"])


if __name__ == "__main__":
    unittest.main()
