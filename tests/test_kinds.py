"""service.kinds: serial / chiqindi qoidalari va ko'rib chiqish guruhlari.

Misollar Railway bazasidagi haqiqiy nomlardan olingan.
"""

import unittest

from db.utils import normalize
from service.kinds import (
    KIND_FILM, KIND_JUNK, KIND_SERIES,
    auto_decision, detect_kind, is_junk_title, number_in_title,
    review_groups, series_key_for,
)


class DetectKindTest(unittest.TestCase):

    def check(self, text, kind, season, episode, sure):
        info = detect_kind(text)
        self.assertEqual(
            (info.kind, info.season, info.episode, info.sure),
            (kind, season, episode, sure),
            text,
        )

    def test_sure_series(self):
        self.check("Wonder Man - S01E03 - Pacoima.mkv", KIND_SERIES, 1, 3, True)
        self.check("Wonder Man s1 e12", KIND_SERIES, 1, 12, True)
        self.check("🎬 Biz Barchamiz O'likmiz 8 📂 1-fasl 8-qism", KIND_SERIES, 1, 8, True)
        self.check("Uyin 2-mavsum 3-qism", KIND_SERIES, 2, 3, True)
        self.check("Mavsum 3", KIND_SERIES, 3, None, True)
        self.check("Игра престолов сезон 2 серия 5", KIND_SERIES, 2, 5, True)
        self.check("Kulgu 12-seriya", KIND_SERIES, None, 12, True)
        self.check("Тайна 4 серия", KIND_SERIES, None, 4, True)
        self.check("Serial: Wednesday", KIND_SERIES, None, None, True)
        self.check("Сериал Отель", KIND_SERIES, None, None, True)

    def test_qism_is_not_sure(self):
        # Film davomi ham "N-qism" deb yoziladi: faqat ko'rib chiqishga.
        self.check("Qora Telefon 2 qism", KIND_FILM, None, 2, False)
        self.check("Ivan va Bo'ri 5- qism", KIND_FILM, None, 5, False)
        self.check('Nomi: "Wednesday" (4-qism)', KIND_FILM, None, 4, False)
        self.check("Qism 7", KIND_FILM, None, 7, False)

    def test_false_positives_stay_film(self):
        for t in (
            "Akula mavsumi",            # film: "akula mavsumi" (raqamsiz)
            "Qismat Yulduzlari 1",      # "qism" so'z ichida
            "Qismat 2",
            "Godzilla 2",
            "Forsaj seriyasi",          # franshiza, raqamsiz
            "2067",
            "Barcha seriallar kanalimizda",
            "Season of the Witch",
        ):
            self.check(t, KIND_FILM, None, None, False)

    def test_empty(self):
        self.check("", KIND_FILM, None, None, False)
        self.check(None, KIND_FILM, None, None, False)


class JunkTest(unittest.TestCase):

    def test_junk(self):
        for t in ("🔥", "✅👇🏻", "•", "random", "PREMYERA🔥",
                  "#‼️Men 37 ga faqat shu apk dan tikaman siz xam #Men bilan "
                  "tikmoqchimsiz unda xoziroq",
                  "🐸 Shaxsiy tikish va kazino arenangiz — endi telefoningizda!",
                  "1️⃣1XBET ● APK1️⃣", "🤟🤘🤌 VIZLOM APK"):
            self.assertTrue(is_junk_title(t), t)

    def test_not_junk(self):
        for t in ("2067", "Random Hearts 1999", "Premyera kechasi 2",
                  "Avatar", "Bot", "Тайна Коко", "Kazino"):
            self.assertFalse(is_junk_title(t), t)


class SeriesKeyTest(unittest.TestCase):

    def test_keys(self):
        cases = {
            "Derryga xush kelibsiz 3": "derryga xush kelibsiz",
            "Wonder Man - S01E03 - Pacoima.mkv": "wonder man",
            "Ivan va Bo'ri 6-qism": normalize("Ivan va Bo'ri"),
            "🎬 Biz Barchamiz O'likmiz 8 📂 1-fasl 8-qism": "biz barchamiz olikmiz",
            "«Adolat Ligasi Zak Snayder versiyasi 2-qism»":
                "adolat ligasi zak snayder versiyasi",
            "Сезон 2 серия 5 Отель": "otel",
            "Qismat Yulduzlari 1": "qismat yulduzlari",
            "2067": "",
            'Nomi: "Wednesday" (4-qism)': "wednesday",
            "Kino: Tezlik 10": "tezlik",
        }
        for title, key in cases.items():
            self.assertEqual(series_key_for(title), key, title)

    def test_number(self):
        self.assertEqual(number_in_title("Forsaj 10"), 10)
        self.assertEqual(number_in_title("Wonder Man - S01E07 - X.mkv"), 7)
        self.assertEqual(number_in_title("Ivan va Bo'ri 6-qism"), 6)
        self.assertIsNone(number_in_title("G'assol"))


class AutoDecisionTest(unittest.TestCase):

    def test_rules(self):
        d = auto_decision("Wonder Man - S01E05 - Found Footage.mkv")
        self.assertEqual((d.kind, d.season, d.episode, d.rule),
                         (KIND_SERIES, 1, 5, "R1:SxxEyy"))
        self.assertEqual(auto_decision("random").kind, KIND_JUNK)
        self.assertEqual(auto_decision("random").rule, "R5")
        self.assertIsNone(auto_decision("Qora Telefon 2 qism"))
        self.assertIsNone(auto_decision("Forsaj 3"))


def row(i, mid, title, *, channel=-1, source="auto", episode=None):
    return {
        "id": i, "channel_id": channel, "message_id": mid,
        "title_raw": title, "title_norm": normalize(title),
        "kind_source": source, "episode": episode,
    }


class ReviewGroupsTest(unittest.TestCase):

    def test_rules(self):
        rows = [
            # R3: 8 ta ketma-ket raqamli post
            *[row(10 + n, 2381 + n, f"Derryga xush kelibsiz {n}") for n in range(1, 9)],
            # R4: bir xil nom 10 ta qo'shni postda
            *[row(100 + n, 2338 + n, "G'assol") for n in range(10)],
            # R2: "N-qism", tarqoq postlar
            row(200, 2364, "Ivan va Bo'ri 6-qism"),
            row(201, 2406, "Ivan va Bo'ri 5- qism"),
            # R2: parser saqlagan qism raqami (nomdan kesilgan)
            row(210, 5000, "Qora Telefon", episode=2),
            # Guruh emas: tarqoq film davomlari
            row(300, 100, "Tor 1"), row(301, 900, "Tor 2"), row(302, 1500, "Tor 3"),
            # Avtomatik qoidalar (guruhga kirmaydi)
            *[row(400 + n, 3 + n, f"Wonder Man - S01E0{n + 3} - X.mkv") for n in range(4)],
            *[row(500 + n, 3005 + n, "random") for n in range(5)],
            # Manual hal qilingan guruh qayta chiqmaydi
            *[row(600 + n, 7000 + n, f"Garri Potter {n + 1}", source="manual")
              for n in range(8)],
        ]
        groups = {g.key: g for g in review_groups(rows)}

        self.assertEqual(set(groups), {
            "derryga xush kelibsiz", "gassol", normalize("Ivan va Bo'ri"),
            "qora telefon",
        })
        self.assertEqual(groups["derryga xush kelibsiz"].reasons, ["R3"])
        self.assertEqual(len(groups["derryga xush kelibsiz"].rows), 8)
        self.assertEqual(groups["gassol"].reasons, ["R4"])
        self.assertEqual(groups[normalize("Ivan va Bo'ri")].reasons, ["R2"])
        self.assertEqual(groups["qora telefon"].reasons, ["R2"])
        self.assertEqual(groups["gassol"].anchor_id, 100)

        # Katta guruh birinchi
        self.assertEqual(review_groups(rows)[0].key, "gassol")

    def test_channels_are_separate(self):
        rows = [row(n, n, f"Jigar {n}", channel=-1 if n % 2 else -2)
                for n in range(1, 9)]
        # Har kanalda 4 ta raqam bor, lekin postlar orasi 2: R3
        groups = review_groups(rows)
        self.assertEqual(len(groups), 2)
        self.assertEqual({g.channel_id for g in groups}, {-1, -2})


if __name__ == "__main__":
    unittest.main()
