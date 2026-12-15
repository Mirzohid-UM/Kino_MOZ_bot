"""Post matnidan (caption) yil va janrlarni ajratish. Faqat sof funksiyalar.

Janrlar katalog filtri bilan bir xil nomga keltiriladi (GENRES_UZ): "#Ujas",
"Qo'rqinchli", "ужасы" -> "Qo'rqinchli". Notanish so'zlar tashlab yuboriladi.
"""

from __future__ import annotations

import re
import time

from db.utils import normalize

# TMDB janr id -> katalogdagi nom
GENRES_UZ = {
    28: "Jangari", 12: "Sarguzasht", 16: "Multfilm", 35: "Komediya",
    80: "Kriminal", 99: "Hujjatli", 18: "Drama", 10751: "Oilaviy",
    14: "Fentezi", 36: "Tarixiy", 27: "Qo'rqinchli", 10402: "Musiqiy",
    9648: "Sirli", 10749: "Romantik", 878: "Ilmiy-fantastik",
    10770: "TV film", 53: "Triller", 10752: "Urush", 37: "Vestern",
}

_GENRE_WORDS = {
    "Jangari": "jangari, jangovar, boyevik, boevik, ekshn, ekshen, action, боевик, экшен",
    "Sarguzasht": "sarguzasht, sarguzashtli, adventure, приключения",
    "Multfilm": "multfilm, multik, animatsiya, animatsion, animation, мультфильм, анимация",
    "Komediya": "komediya, kamediya, kulgili, comedy, комедия",
    "Kriminal": "kriminal, jinoyat, jinoiy, crime, криминал",
    "Hujjatli": "hujjatli, documentary, документальный",
    "Drama": "drama, dramma, драма",
    "Oilaviy": "oilaviy, family, семейный",
    "Fentezi": "fentezi, fentazi, fantezi, fantaziya, fantasy, фэнтези, фентези",
    "Tarixiy": "tarixiy, history, исторический, история",
    "Qo'rqinchli": "qo'rqinchli, qorqinchli, qo'rqinch, ujas, ujos, ujasy, dahshat, "
                   "dahshatli, xorror, horror, ужасы, ужас",
    "Musiqiy": "musiqiy, myuzikl, musical, music, мюзикл",
    "Sirli": "sirli, detektiv, mistika, mystery, детектив, мистика",
    "Romantik": "romantik, romantika, melodrama, sevgi, romance, мелодрама, романтика",
    "Ilmiy-fantastik": "ilmiy fantastik, ilmiy fantastika, fantastika, fantastik, "
                       "sci fi, фантастика",
    "TV film": "tv film",
    "Triller": "triller, thriller, триллер",
    "Urush": "urush, harbiy, war, военный",
    "Vestern": "vestern, western, вестерн",
}
_GENRE_BY_NORM = {
    normalize(w): name for name, words in _GENRE_WORDS.items() for w in words.split(",")
}

_HASHTAG = re.compile(r"#([\w'’‘ʻʼ`]+)")
_GENRE_LINE = re.compile(r"^[\W_]*(?:janr|жанр)\w*\s*[:：\-–—]?\s*(.+)$", re.I)
_LINK = re.compile(r"https?://|t\.me/|telegram\.me/|@\w", re.I)

_Y = r"((?:19|20)\d{2})"
_YEAR_FIELD = re.compile(rf"\b(?:yil|yili|год|йил|йили|year)\s*[:：\-–—]?\s*{_Y}\b", re.I)
_YEAR_PARENS = re.compile(rf"[(\[]\s*{_Y}\s*(?:[-–—]?\s*(?:yil|йил|год|г\.?))?\s*[)\]]", re.I)
_YEAR_WORD = re.compile(rf"\b{_Y}\s*[-–—]?\s*(?:yil|йил|год)\b", re.I)
_YEAR_BARE = re.compile(rf"(?<!\w){_Y}(?!\w)")
_SHORT_LINE = 40      # bundan uzun satr tavsif bo'lishi mumkin ("1945 yil bahorida...")


def plausible_year(year: int) -> bool:
    """Chiqish yili bo'la oladimi ("Blade Runner 2049" dagi 2049 - yo'q)."""
    return 1900 <= year <= time.gmtime().tm_year + 1


def _genres_in(text: str) -> list[str]:
    """Matndagi tanish janrlar, yozilish tartibida ("ilmiy fantastik" - bitta janr)."""
    words = normalize(text.replace("_", " ")).split()
    out: list[str] = []
    i = 0
    while i < len(words):
        for n in (2, 1):
            name = _GENRE_BY_NORM.get(" ".join(words[i:i + n]))
            if name:
                if name not in out:
                    out.append(name)
                i += n
                break
        else:
            i += 1
    return out


def extract_genres(caption: str | None) -> list[str]:
    """Avval "Janri: ..." satri, bo'lmasa "#Ujas #Komediya" hashtaglari."""
    lines = [ln.strip() for ln in (caption or "").splitlines()]
    for ln in lines:
        m = _GENRE_LINE.match(ln)
        if m and (found := _genres_in(m.group(1))):
            return found[:6]
    out: list[str] = []
    for ln in lines:
        if _LINK.search(ln):
            continue
        for tag in _HASHTAG.findall(ln):
            name = _GENRE_BY_NORM.get(normalize(tag.replace("_", " ")))
            if name and name not in out:
                out.append(name)
    return out[:6]


def extract_year(caption: str | None, title_line: str = "") -> int | None:
    """Chiqish yili: "Yili: 2023" > "(2023)" > "2023-yil" > qisqa satrdagi yagona yil.

    Nom satridagi qavssiz son olinmaydi: u nomning o'zi bo'lishi mumkin
    ("1917", "Wonder Woman 1984").
    """
    lines = [ln.strip() for ln in (caption or "").splitlines()
             if ln.strip() and not _LINK.search(ln)]

    def first(rx, where):
        for ln in where:
            for m in rx.finditer(ln):
                if plausible_year(int(m.group(1))):
                    return int(m.group(1))
        return None

    short = [ln for ln in lines if len(ln) <= _SHORT_LINE]
    year = (first(_YEAR_FIELD, short) or first(_YEAR_PARENS, [title_line])
            or first(_YEAR_PARENS, short) or first(_YEAR_WORD, short))
    if year:
        return year
    bare = {int(y) for ln in short if ln != title_line.strip()
            for y in _YEAR_BARE.findall(ln)}
    bare = {y for y in bare if plausible_year(y)}
    return bare.pop() if len(bare) == 1 else None


# ------------------------------
# Transliteratsiya: TMDB tarjima nomlar bo'yicha ham qidiradi, ruscha nom esa
# o'zbekcha yozilishga eng yaqini: "Renfild" -> "Ренфилд" (Renfield).
# ------------------------------
_DIGRAPHS = (("shch", "щ"), ("sh", "ш"), ("ch", "ч"), ("yo", "ё"), ("yu", "ю"),
             ("ya", "я"), ("ye", "е"), ("ts", "ц"))
_LETTERS = dict(zip("abvgdezijklmnoprstufxhyqwc", "абвгдезижклмнопрстуфххйквк"))


def cyrillic_variants(text: str) -> list[str]:
    """Lotincha nomning ruscha yozilishlari ("Jon" -> "Джон", "Жон")."""
    s = re.sub(r"['’‘ʻʼ`´]", "", text or "").lower()
    if not re.search(r"[a-z]", s) or re.search(r"[а-яё]", s):
        return []
    for a, b in _DIGRAPHS:
        s = s.replace(a, b)
    s = re.sub(r"\be", "э", s)
    variants = [s.replace("j", "дж"), s] if "j" in s else [s]
    return ["".join(_LETTERS.get(c, c) for c in v).title() for v in variants]
