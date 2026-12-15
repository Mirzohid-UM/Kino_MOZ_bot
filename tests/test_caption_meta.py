"""Post matnidan yil / janr ajratish va transliteratsiya."""

import unittest

from scripts.fetch_tmdb_posters import clean_query, year_in
from service.caption_meta import cyrillic_variants, extract_genres
from utils.post_parser import parse_movie_post


class YearTest(unittest.TestCase):

    def assertYear(self, caption, year):
        self.assertEqual(parse_movie_post(caption).year, year, caption)

    def test_formats(self):
        for line in ("Yili: 2023", "📅 Yil: 2023", "Ishlab chiqarilgan yili - 2023",
                     "2023-yil", "🗓 2023 yil", "Год: 2023", "Йили: 2023", "#2023",
                     "🇺🇸 AQSH, 2023"):
            self.assertYear(f"🎬 Renfild\n{line}\nJanri: Ujas", 2023)
        self.assertYear("🎬 Renfild (2023)\nTili: O'zbek", 2023)
        self.assertYear("Nomi: Renfild [2023 yil]", 2023)

    def test_not_a_release_year(self):
        self.assertYear("1917\nTili: O'zbek", None)
        self.assertYear("Blade Runner 2049", None)
        self.assertYear("Renfild\n1080p", None)
        self.assertYear("Renfild\nhttps://t.me/kino/2023", None)
        self.assertYear("Renfild\nVoqealar 1945 yil bahorida, urush tugagan paytda "
                        "Berlin yaqinida bo'lib o'tadi", None)
        self.assertYear("Renfild\n1999\n2005", None)          # qaysi biri - noma'lum

    def test_field_wins_over_other_years(self):
        self.assertYear("Titanik (1997)\nYili: 1998\n1912", 1998)


class GenresTest(unittest.TestCase):

    def test_field_hashtags_and_synonyms(self):
        self.assertEqual(
            extract_genres("Renfild\n🎭 Janri: #Ujas #Komediya, Fentezi | Jangari"),
            ["Qo'rqinchli", "Komediya", "Fentezi", "Jangari"])
        self.assertEqual(extract_genres("Janr: Ilmiy-fantastika, qo‘rqinchli"),
                         ["Ilmiy-fantastik", "Qo'rqinchli"])
        self.assertEqual(extract_genres("Жанр: ужасы, комедия"), ["Qo'rqinchli", "Komediya"])

    def test_real_renfild_caption(self):
        p = parse_movie_post("Renfild (2023)\n\nTili: Oʻzbek Tilida\n"
                             "Janri: #Fantaziya #Komediya #Jangari #Kriminal")
        self.assertEqual((p.title, p.year, p.genres), (
            "Renfild", 2023, ["Fentezi", "Komediya", "Jangari", "Kriminal"]))

    def test_hashtags_without_field(self):
        self.assertEqual(extract_genres("#Top_Film\nRenfild\n#Ujas #Ilmiy_fantastika #Premyera"),
                         ["Qo'rqinchli", "Ilmiy-fantastik"])

    def test_plain_text_is_not_genre(self):
        self.assertEqual(extract_genres("Urush va sevgi\nAjoyib drama haqida"), [])
        self.assertEqual(extract_genres(None), [])


class TranslitTest(unittest.TestCase):

    def test_variants(self):
        self.assertEqual(cyrillic_variants("Renfild"), ["Ренфилд"])
        self.assertEqual(cyrillic_variants("Jon Uik 4"), ["Джон Уик 4", "Жон Уик 4"])
        self.assertEqual(cyrillic_variants("Elvis"), ["Элвис"])
        self.assertEqual(cyrillic_variants("Шрек"), [])
        self.assertEqual(cyrillic_variants("300"), [])

    def test_year_that_is_part_of_the_name(self):
        self.assertEqual((clean_query("1917"), year_in("1917")), ("1917", None))
        self.assertEqual((clean_query("Blade Runner 2049"), year_in("Blade Runner 2049")),
                         ("Blade Runner 2049", None))


if __name__ == "__main__":
    unittest.main()
