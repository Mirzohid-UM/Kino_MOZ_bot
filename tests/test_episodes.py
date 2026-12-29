"""service.episodes: postdan serial nomi, fasl va qism."""

import unittest

from service.episodes import clean_series_name, parse_episode_post, series_name
from utils.post_parser import parse_movie_post


class ParseEpisodeTest(unittest.TestCase):

    def check(self, caption, name, season, episode, aliases=()):
        info = parse_episode_post(caption)
        self.assertIsNotNone(info, caption)
        self.assertEqual(
            (info.name, info.season, info.episode, info.aliases),
            (name, season, episode, list(aliases)),
            caption,
        )

    def test_sxxeyy(self):
        self.check("Wonder Man - S01E03 - Pacoima.mkv", "Wonder Man", 1, 3)

    def test_trailing_number_is_episode(self):
        self.check("Jigar 3", "Jigar", 1, 3)
        self.check("Derryga xush kelibsiz 1\nTili: O'zbek", "Derryga xush kelibsiz", 1, 1)

    def test_season_and_episode_lines(self):
        self.check("🎬 Biz barchamiz o'likmiz\n📂 1-fasl 8-qism",
                   "Biz barchamiz o'likmiz", 1, 8)
        self.check("Squid Game 2-mavsum 3-qism", "Squid Game", 2, 3)
        self.check("Игра престолов\nСезон 2 серия 5", "Игра престолов", 2, 5)
        self.check("Ivan va Bo'ri 6-qism", "Ivan va Bo'ri", 1, 6)
        # Haqiqiy Kino MOZ nomi: raqam ham nomda, ham "8-qism" da
        self.check("🎬 Biz Barchamiz O'likmiz 8 📂 1-fasl 8-qism",
                   "Biz Barchamiz O'likmiz", 1, 8)

    def test_aliases(self):
        self.check("Qasoskorlar | Avengers 2", "Qasoskorlar", 1, 2, ["Avengers"])
        self.check("Uyin | Squid Game | Игра в кальмара 4",
                   "Uyin", 1, 4, ["Squid Game", "Игра в кальмара"])

    def test_no_number(self):
        self.check("Lyuter", "Lyuter", 1, None)
        self.check("2067", "2067", 1, None)       # yolg'iz raqam - nom

    def test_rejected(self):
        for c in ("", None, "random", "🔥", "✅👇🏻",
                  "#‼️Men 37 ga faqat shu apk dan tikaman"):
            self.assertIsNone(parse_episode_post(c), c)

    def test_seo_tail_removed(self):
        tail = "2026 premyera serial uzbek o‘zbek tilida onlayn ko‘rish"
        self.check(f"Nomi: Garri potter seriali {tail} (1-qism)\nSifati : 1080 p",
                   "Garri potter", 1, 1)
        self.check("Garri potter 1- qism", "Garri potter", 1, 1)
        self.check("Garri potter seriali (2-qism)", "Garri potter", 1, 2)
        film = parse_movie_post(
            "Nomi: Qotilning iqrori 2026 premyera kino uzbek o‘zbek tilida onlayn ko‘rish")
        self.assertEqual(film.title, "Qotilning iqrori")

    def test_series_name(self):
        self.assertEqual(series_name("Jigar 3"), ("Jigar", 3))
        self.assertEqual(series_name("Jigar 3", 7), ("Jigar 3", 7))
        self.assertEqual(series_name("Jigar 3", 3), ("Jigar", 3))
        self.assertEqual(series_name("Wonder Man - S01E03 - X"), ("Wonder Man", None))
        self.assertEqual(clean_series_name("Jigar 3"), "Jigar 3")
        self.assertEqual(clean_series_name("Jigar seriali"), "Jigar")


if __name__ == "__main__":
    unittest.main()
