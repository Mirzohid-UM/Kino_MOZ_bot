"""utils.post_parser: nom ajratish testlari.

    python -m unittest tests.test_post_parser
"""

import unittest

from utils.post_parser import parse_movie_post


class EmojiOnlyFirstLineTest(unittest.TestCase):
    """Faqat emoji/belgidan iborat satr nom bo'lmasligi kerak."""

    def assertTitle(self, caption, title):
        p = parse_movie_post(caption)
        self.assertEqual(p.title, title)
        # Aliaslar xuddi shu nom yolg'iz yozilgandagidek bo'lishi kerak.
        expected = parse_movie_post(title).aliases if title else []
        self.assertEqual(p.aliases, expected)

    def test_check_and_pointing_hand_skipped(self):
        self.assertTitle("✅👇🏻\nMoana 2", "Moana 2")

    def test_fire_skipped(self):
        self.assertTitle("🔥\nGladiator 2 (2024)\nTili: O'zbek", "Gladiator 2")

    def test_symbols_only_skipped(self):
        self.assertTitle("🪙◀️🔼🔽🔽\nQora pantera", "Qora pantera")

    def test_bullet_skipped(self):
        self.assertTitle("•\nQora pantera", "Qora pantera")

    def test_emoji_only_caption_has_no_title(self):
        self.assertTitle("✅👇🏻", "")
        self.assertTitle("🔥🔥🔥", "")


class UnchangedCaptionsTest(unittest.TestCase):
    """Oddiy caption'lar tuzatishdan oldingi natijani beradi."""

    CASES = [
        (
            "#Top_Film\n\n🎬 Don 2 (2011) [HD] 720P (TV TARJIMA)\n"
            "🇺🇿 O'zbek tilida (TV TARJIMA)\n"
            "⚔ Janri: #Jangari #Triller #Kriminal\n"
            "🎥 GOLD KINOLAR 🍿 (https://telegram.me/+xxxx)",
            ("Don 2 [] (", ["Don 2 [] ("], "O'zbek tilida (TV TARJIMA)",
             "Jangari Triller Kriminal"),
        ),
        (
            "Nomi: Qasoskorlar | Avengers\nTili: O'zbek\nJanri: Fantastika",
            ("Qasoskorlar | Avengers", ["Qasoskorlar | Avengers"], "O'zbek",
             "Fantastika"),
        ),
        (
            "1chi kino Ip Man 1\nTili: o'zbek tilida",
            ("Ip Man 1", ["Ip Man 1"], "o'zbek tilida", ""),
        ),
        (
            "PREMYERA\nTezlik 2\nJanri: #Jangari",
            ("Tezlik 2", ["Tezlik 2"], "", "Jangari"),
        ),
        (
            "➖➖➖\nInterstellar (2014)\n🇺🇿 O'zbek tilida",
            ("Interstellar", ["Interstellar"], "O'zbek tilida", ""),
        ),
        ("Тайна Коко\nЖанр: мультфильм", ("Тайна Коко", ["Тайна Коко"], "", "")),
        ("Shrek 2", ("Shrek 2", ["Shrek 2"], "", "")),
    ]

    def test_same_as_before(self):
        for caption, expected in self.CASES:
            with self.subTest(caption=caption.splitlines()[0]):
                p = parse_movie_post(caption)
                self.assertEqual((p.title, p.aliases, p.tili, p.janri), expected)


if __name__ == "__main__":
    unittest.main()
