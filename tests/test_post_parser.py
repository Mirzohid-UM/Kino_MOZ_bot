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
            # Ilgari "Don 2 [] (" edi: kesilgan metadan qolgan qavslar.
            ("Don 2", ["Don 2"], "O'zbek tilida (TV TARJIMA)",
             "Jangari Triller Kriminal"),
        ),
        (
            # Ilgari "Qasoskorlar | Avengers" butunligicha nom edi.
            "Nomi: Qasoskorlar | Avengers\nTili: O'zbek\nJanri: Fantastika",
            ("Qasoskorlar", ["Qasoskorlar", "Avengers"], "O'zbek", "Fantastika"),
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
        (
            "Avengers / Qasoskorlar",
            ("Avengers / Qasoskorlar",
             ["Avengers / Qasoskorlar", "Avengers", "Qasoskorlar"], "", ""),
        ),
        (
            "Spider-Man: No Way Home (2021) 1080p",
            ("Spider-Man: No Way Home",
             ["Spider-Man: No Way Home", "No Way Home"], "", ""),
        ),
        ("1+1 (2011)", ("1+1", ["1+1", "1 plus 1"], "", "")),
    ]

    def test_same_as_before(self):
        for caption, expected in self.CASES:
            with self.subTest(caption=caption.splitlines()[0]):
                p = parse_movie_post(caption)
                self.assertEqual((p.title, p.aliases, p.tili, p.janri), expected)


class LeftoverBracketsTest(unittest.TestCase):
    """Meta (yil, sifat, tarjima, til) kesilgach bo'sh/ochiq qavs qolmasin."""

    def test_titles(self):
        cases = {
            "Ted (TV TARJIMA)": "Ted",
            "Titanic (1997) [720p]": "Titanic",
            "Dune (2021) (O'zbek tilida)": "Dune",
            "Matrix (rus tilida)": "Matrix",
            "Venom [2018] HD": "Venom [2018]",  # ichi bo'sh emas - tegilmaydi
        }
        for caption, title in cases.items():
            with self.subTest(caption=caption):
                self.assertEqual(parse_movie_post(caption).title, title)


class PipeSeparatedNamesTest(unittest.TestCase):
    """"A | B | C": birinchi qism nom, hammasi alias."""

    def test_three_names(self):
        p = parse_movie_post("Kino: Tezlik 10 | Fast X | Форсаж 10")
        self.assertEqual(p.title, "Tezlik 10")
        self.assertEqual(p.aliases, ["Tezlik 10", "Fast X", "Форсаж 10"])

    def test_bad_first_part_skipped(self):
        p = parse_movie_post("🔥 | Avengers")
        self.assertEqual(p.title, "Avengers")
        self.assertEqual(p.aliases, ["Avengers"])


class DeterministicAliasesTest(unittest.TestCase):
    """Alias tartibi PYTHONHASHSEED ga bog'liq bo'lmasin."""

    def test_same_order_for_any_hash_seed(self):
        import os
        import subprocess
        import sys

        code = (
            "from utils.post_parser import parse_movie_post as p;"
            "print(p('Qora pantera').aliases, p('Avengers / Qasoskorlar').aliases)"
        )
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        outputs = set()
        for seed in ("1", "2", "3", "4"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            out = subprocess.run(
                [sys.executable, "-c", code], cwd=root, env=env,
                capture_output=True, text=True, check=True,
            ).stdout
            outputs.add(out)
        self.assertEqual(len(outputs), 1, outputs)
        self.assertIn("['Qora pantera']", outputs.pop())


if __name__ == "__main__":
    unittest.main()
