"""Kino turi (film / series / junk) qoidalari.

Bitta joyda: parser (yangi postlar), klassifikatsiya skripti (eski
qatorlar) va admin ko'rib chiqish buyrug'i shu funksiyalardan foydalanadi.

Qoidalar:
    R1  aniq serial belgisi (S01E03, "1-fasl", "2-mavsum", "сезон",
        "5-seriya", "serial") -> series, avtomatik
    R5  chiqindi (bo'sh nom, "random", "premyera", reklama) -> junk, avtomatik
    R2  "N-qism" (film davomi ham bo'lishi mumkin)  -> ko'rib chiqishga
    R3  bir xil nom, ketma-ket postlarda 4+ xil raqam -> ko'rib chiqishga
    R4  aynan bir xil nom 3+ qo'shni postda          -> ko'rib chiqishga

R2-R4 hech narsani o'zgartirmaydi: guruhlar admin'ga ko'rsatiladi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from db.utils import normalize

KIND_FILM = "film"
KIND_SERIES = "series"
KIND_JUNK = "junk"
KINDS = (KIND_FILM, KIND_SERIES, KIND_JUNK)

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"

# ------------------------------------------------------------------
# Aniqlash (R1 va R2)
# ------------------------------------------------------------------
_SXXEYY = re.compile(r"\bs(\d{1,2})\s*[._\- ]?\s*e(\d{1,4})\b", re.I)

_SEASON_WORDS = r"(?:fasl|mavsum|sezon|сезон|season)"
_SEASON = re.compile(
    rf"(\d{{1,2}})\s*[-–—]?\s*{_SEASON_WORDS}"
    rf"|\b{_SEASON_WORDS}\w*\s*[-:#№]?\s*(\d{{1,2}})\b",
    re.I,
)

_EPISODE_WORDS = r"(?:seriya|серия|серии|серий|episode|epizod)"
# Ikki shakl alohida: "сезон 2 серия 5" da "2 серия" fasl raqamini
# qism deb olmasligi uchun ustma-ust tushganlari tashlab yuboriladi.
_EPISODE_FORMS = (
    re.compile(rf"(\d{{1,4}})\s*[-–—]?\s*{_EPISODE_WORDS}", re.I),
    re.compile(rf"\b{_EPISODE_WORDS}\s*[-:#№]?\s*(\d{{1,4}})\b", re.I),
)

# "serial" / "сериал" alohida so'z sifatida ("seriallar" kanali emas)
_SERIES_WORD = re.compile(r"\b(?:serial|сериал)\b", re.I)

# "5-qism", "5 qism", "qism 5", "1-10 qism"
_QISM_FORMS = (
    re.compile(r"(\d{1,4})\s*[-–—]?\s*qism(?:i|lar)?\b", re.I),
    re.compile(r"\bqismi?\s*[-:#№]?\s*(\d{1,4})\b", re.I),
)


def _first_int(m: re.Match) -> Optional[int]:
    for g in m.groups():
        if g is not None:
            return int(g)
    return None


def _number_span(m: re.Match) -> tuple[int, int]:
    for i, g in enumerate(m.groups(), start=1):
        if g is not None:
            return m.span(i)
    return m.span()


def _find_number(forms, t: str, taken: Optional[tuple[int, int]]) -> Optional[int]:
    """Eng birinchi "N-so'z" / "so'z N"; fasl raqamini qayta olmaydi."""
    best: Optional[tuple[int, int]] = None   # (pozitsiya, raqam)
    for rx in forms:
        for m in rx.finditer(t):
            a, b = _number_span(m)
            if taken and a < taken[1] and taken[0] < b:
                continue
            if best is None or a < best[0]:
                best = (a, int(t[a:b]))
            break
    return best[1] if best else None


@dataclass(frozen=True)
class KindInfo:
    kind: str = KIND_FILM
    season: Optional[int] = None
    episode: Optional[int] = None
    sure: bool = False          # R1: avtomatik qo'llanadi
    reason: str = ""            # "SxxEyy", "fasl", "seriya", "serial", "qism"


def detect_kind(text: str | None, *, series_word: bool = True) -> KindInfo:
    """Matndan (nom yoki caption) serial belgilarini topadi.

    "N-qism" yolg'iz kelsa serial deb hisoblanmaydi ("Qora Telefon 2 qism"
    filmning davomi), lekin qism raqami saqlanadi va guruh ko'rib
    chiqishga tushadi (R2).

    series_word=False: "serial" so'zi hisobga olinmaydi (caption tavsifida
    "serial qotil" kabi iboralar bo'lishi mumkin).
    """
    t = text or ""
    if not t.strip():
        return KindInfo()

    m = _SXXEYY.search(t)
    if m:
        return KindInfo(KIND_SERIES, int(m.group(1)), int(m.group(2)), True, "SxxEyy")

    s = _SEASON.search(t)
    taken = _number_span(s) if s else None
    ep_n = _find_number(_EPISODE_FORMS, t, taken)
    qism_n = _find_number(_QISM_FORMS, t, taken)

    if s:
        return KindInfo(KIND_SERIES, _first_int(s), ep_n or qism_n, True, "fasl")

    if ep_n is not None:
        return KindInfo(KIND_SERIES, None, ep_n, True, "seriya")

    if series_word and _SERIES_WORD.search(t):
        return KindInfo(KIND_SERIES, None, qism_n, True, "serial")

    if qism_n is not None:
        return KindInfo(KIND_FILM, None, qism_n, False, "qism")

    return KindInfo()


# ------------------------------------------------------------------
# Chiqindi (R5)
# ------------------------------------------------------------------
_JUNK_TITLES = {"random", "premyera", "premiera", "premiere", "super premyera"}
# "Kazino" yakka o'zi film nomi bo'lishi mumkin (Casino, 1995), shuning
# uchun faqat reklama iborasi sifatida.
_JUNK_WORDS = re.compile(
    r"\b(?:apk|1xbet|1win|mostbet|melbet|stavka|tikaman|"
    r"tikmoqchimsiz|promokod|bukmeker|kazino arena\w*|casino bonus)\b"
)


def is_junk_title(title: str | None) -> bool:
    """Kino emas: bo'sh normalize, "random", "premyera", reklama."""
    n = normalize(title or "")
    if not n:
        return True
    if n in _JUNK_TITLES:
        return True
    return bool(_JUNK_WORDS.search(n))


# ------------------------------------------------------------------
# Guruhlash kaliti
# ------------------------------------------------------------------
_KEY_STRIP = re.compile(
    r"\b(?:\d{1,4}\s*)?(?:qism(?:i|lar)?|fasl\w*|mavsum\w*|sezon\w*|season|"
    r"seriya|seriyasi|serii|seriy|episode|epizod)(?:\s*\d{1,4})?\b"
)
# Eski parser qoldirgan "Nomi: ..." / "Kino: ..." prefiksi
_KEY_PREFIX = re.compile(r"^(?:film nomi|kino nomi|nomi|kino|film|serial|multfilm) ")
_KEY_FILE_EXT = re.compile(r"\b(?:mkv|mp4|avi|mov)\b")
_KEY_NUMBERS = re.compile(r"\b\d{1,4}\b")


def series_key_for(title: str | None) -> str:
    """Qism/fasl raqamlarisiz nom: bitta serial qismlari bir xil kalit oladi.

    "Derryga xush kelibsiz 3"        -> "derryga xush kelibsiz"
    "Wonder Man - S01E03 - Pacoima"  -> "wonder man"
    "Ivan va Bo'ri 6-qism"           -> "ivan va bori"
    """
    n = normalize(title or "")
    if not n:
        return ""
    n = _KEY_PREFIX.sub("", n)
    m = _SXXEYY.search(n)
    if m and n[: m.start()].strip():
        n = n[: m.start()]
    n = _KEY_STRIP.sub(" ", n)
    n = _KEY_FILE_EXT.sub(" ", n)
    n = _KEY_NUMBERS.sub(" ", n)
    return re.sub(r"\s+", " ", n).strip()


_TRAILING_NUM = re.compile(r"(?:^|\s)(\d{1,3})$")


def number_in_title(title: str | None) -> Optional[int]:
    """Qism raqami: SxxEyy, "N-qism", "N-seriya" yoki oxiridagi raqam."""
    info = detect_kind(title)
    if info.episode is not None:
        return info.episode
    m = _TRAILING_NUM.search(normalize(title or ""))
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------
# Avtomatik qoida (R1 / R5) bitta qator uchun
# ------------------------------------------------------------------
@dataclass(frozen=True)
class AutoDecision:
    kind: str
    season: Optional[int]
    episode: Optional[int]
    rule: str               # "R1:SxxEyy", "R5", ""


def auto_decision(title: str | None) -> Optional[AutoDecision]:
    """R1 (aniq serial) yoki R5 (chiqindi) bo'lsa qaror, aks holda None."""
    if is_junk_title(title):
        return AutoDecision(KIND_JUNK, None, None, "R5")
    info = detect_kind(title)
    if info.sure:
        return AutoDecision(KIND_SERIES, info.season, info.episode, f"R1:{info.reason}")
    return None


# ------------------------------------------------------------------
# Ko'rib chiqish guruhlari (R2-R4)
# ------------------------------------------------------------------
@dataclass
class ReviewGroup:
    channel_id: int
    key: str
    reasons: list[str]
    rows: list[dict] = field(default_factory=list)

    @property
    def anchor_id(self) -> int:
        """Guruhni callback'da aniqlash uchun eng kichik id."""
        return min(int(r["id"]) for r in self.rows)

    @property
    def ids(self) -> list[int]:
        return sorted(int(r["id"]) for r in self.rows)


R3_MIN_NUMBERS = 4
R3_MAX_GAP = 3
R4_MIN_RUN = 3
R4_MAX_GAP = 2


def _longest_run(rows: list[dict], max_gap: int) -> list[dict]:
    best: list[dict] = []
    cur: list[dict] = []
    for r in rows:
        if cur and int(r["message_id"]) - int(cur[-1]["message_id"]) > max_gap:
            cur = []
        cur.append(r)
        if len(cur) > len(best):
            best = list(cur)
    return best


def _group_reasons(rows: list[dict]) -> list[str]:
    rows = sorted(rows, key=lambda r: int(r["message_id"]))
    reasons = []

    # R2: "N-qism" nomda yoki parser saqlagan qism raqami
    if any(
        detect_kind(r.get("title_raw")).reason == "qism" or r.get("episode") is not None
        for r in rows
    ):
        reasons.append("R2")

    # R3: ketma-ket postlarda 4+ xil raqam
    run = _longest_run(rows, R3_MAX_GAP)
    nums = {number_in_title(r.get("title_raw")) for r in run} - {None}
    if len(nums) >= R3_MIN_NUMBERS:
        reasons.append("R3")

    # R4: aynan bir xil nom 3+ qo'shni postda
    by_norm: dict[str, list[dict]] = {}
    for r in rows:
        by_norm.setdefault(r.get("title_norm") or "", []).append(r)
    if any(len(_longest_run(v, R4_MAX_GAP)) >= R4_MIN_RUN for v in by_norm.values()):
        reasons.append("R4")

    return reasons


def review_groups(rows: Iterable[dict]) -> list[ReviewGroup]:
    """Admin ko'rib chiqishi kerak bo'lgan guruhlar.

    Qatorda kerak: id, channel_id, message_id, title_raw, title_norm,
    kind_source, episode. Manual qatorlar va R1/R5 ga tushadiganlar
    (ular avtomatik hal qilinadi) hisobga olinmaydi.
    """
    groups: dict[tuple[int, str], list[dict]] = {}
    for r in rows:
        if r.get("kind_source") == SOURCE_MANUAL:
            continue
        if auto_decision(r.get("title_raw")) is not None:
            continue
        key = series_key_for(r.get("title_raw"))
        if not key:
            continue
        groups.setdefault((int(r["channel_id"]), key), []).append(r)

    out = []
    for (channel_id, key), members in groups.items():
        reasons = _group_reasons(members)
        if reasons:
            members.sort(key=lambda r: int(r["message_id"]))
            out.append(ReviewGroup(channel_id, key, reasons, members))

    # Katta guruhlar oldin: bitta tugma ko'proq qatorni hal qiladi
    out.sort(key=lambda g: (-len(g.rows), g.key))
    return out
