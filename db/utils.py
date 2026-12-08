
import re
import unicodedata


_WHITESPACE = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^\w\s]", re.UNICODE)

# O'zbek va rus kirill alifbosini lotinga o'tkazish.
_CYRILLIC_MAP = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "j",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "x",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",

    # O'zbek kirill harflari
    "ў": "o",
    "ғ": "g",
    "қ": "q",
    "ҳ": "h",
    "ң": "ng",
}

_APOSTROPHES = str.maketrans("", "", "'’‘ʻʼ`´")


def normalize(value: str) -> str:
    """
    Film nomini qidiruv uchun yagona standart ko'rinishga keltiradi.

    - Lotin va kirill harflarini birxillashtiradi.
    - O'zbek apostroflarini olib tashlaydi.
    - ё/e va boshqa yozilish variantlarini tenglashtiradi.
    - & / va / and variantlarini birxillashtiradi.
    - vs / versus variantlarini birxillashtiradi.
    - Punktuatsiya va ortiqcha bo'shliqlarni tozalaydi.
    - Raqamlarni saqlaydi.
    """

    if value is None:
        return ""

    text = str(value)

    # Unicode belgilarni standartlashtirish.
    text = unicodedata.normalize("NFKC", text)

    # Kichik harflarga o'tkazish.
    text = text.casefold()

    # Apostroflarni olib tashlash.
    text = text.translate(_APOSTROPHES)

    # Kirill harflarini lotinga o'tkazish.
    text = "".join(
        _CYRILLIC_MAP.get(char, char)
        for char in text
    )

    # & belgisi "and" ma'nosida ishlatiladi.
    text = text.replace("&", " and ")

    # Punktuatsiyani bo'sh joyga aylantirish.
    text = _NON_ALNUM.sub(" ", text)

    # Ortiqcha bo'shliqlarni tozalash.
    text = _WHITESPACE.sub(" ", text).strip()

    if not text:
        return ""

    # Bog'lovchilarni faqat alohida so'z bo'lganda birxillashtirish.
    tokens = []

    for word in text.split():
        if word == "va":
            word = "and"
        elif word == "versus":
            word = "vs"

        tokens.append(word)

    return " ".join(tokens)
