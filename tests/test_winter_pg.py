"""Yangi yil qatori: faqat bayram kinolari, har nom bir marta."""

from db.catalog import get_winter_movies
from db.movies import add_movie_with_aliases
from tests.pg_helpers import PgTestCase


class WinterTest(PgTestCase):

    async def test_winter_titles(self):
        titles = ["Qorbobo 2", "Uyda yolg'iz", "Uyda Yolg'iz", "Klaus", "Qor odam",
                  "Yolg'iz qolganlar", "Yangi yilning g'amgin quvonchi", "Muz odam"]
        for mid, title in enumerate(titles, 1):
            await add_movie_with_aliases(title=title, aliases=[], message_id=mid,
                                         channel_id=-100)
        found = [m["title"] for m in await get_winter_movies()]
        self.assertEqual(found, ["Uyda Yolg'iz", "Qorbobo 2", "Klaus",
                                 "Yangi yilning g'amgin quvonchi"])
