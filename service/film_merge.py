"""Bitta filmning har xil nomdagi postlarini topish (sof funksiyalar).

Birlashtirish uchun dalil kerak: bir xil TMDB id yoki tozalangan nom + yil.
Dalil bo'lsa ham shubhali holatlar avtomatik birlashmaydi, admin ko'radi:
  - raqamlari farq qiladi ("Qasoskorlar" / "Qasoskorlar 2") - davomi bo'lishi mumkin;
  - nomlari o'xshamaydi ("Yura davri" / "Yura davri dunyosi") - TMDB adashgan bo'lishi mumkin;
  - uzunligi 10+ daqiqa farq qiladi yoki oldin ataylab ajratilgan ("kalit#2").
"""

from __future__ import annotations

import re

from service.caption_meta import plausible_year
from service.quality import variant_key

DURATION_GAP_SEC = 600
NAME_SCORE = 80

_LEAD_NUM = re.compile(r"^(\d+) (.+)$")


_SMALLCAPS = re.compile(r"^ꜰɪʟᴍ\s+ɴᴏᴍɪ\s*[-–:]\s*")
_LANG_PARENS = re.compile(r"[(\[][^()\[\]]*\b(?:tilida|tarjima)\b[^()\[\]]*[)\]]", re.I)
_TAIL_SYMBOLS = re.compile(r"[^\w)\]!?.…'\"”»’‘ʻʼ+%]+$")
_QUOTES = "\"“”„«»"


def _unquote(s: str) -> str:
    """Butun nomni o'ragan yoki yolg'iz qolgan qo'shtirnoq; ichkidagisi qoladi."""
    n = sum(s.count(q) for q in _QUOTES)
    if n == 1 or (n == 2 and s[:1] in _QUOTES and s[-1:] in _QUOTES):
        return s.strip(_QUOTES).strip()
    return s


def clean_title(title: str | None) -> str:
    """Eski nomlardagi shovqin: emoji, "Nomi:", qo'shtirnoq, "(O'zbek tilida)".

    Yil va "N-qism" qoladi: ular filmni boshqasidan ajratadi.
    """
    from utils import post_parser as pp

    raw = (title or "").strip()
    s = pp._INVISIBLE.sub("", raw).replace("''", "")
    # «, " belgilari keyin juftligi bilan tekshiriladi
    lead = re.match(r"^[^\w(\[#+'’‘ʻʼ]+", s)
    if lead:
        s = "".join(c for c in lead[0] if c in _QUOTES) + s[lead.end():]
    s = _unquote(_SMALLCAPS.sub("", s))
    s = _unquote(pp._TITLE_PREFIX.sub("", s).strip())
    s = _LANG_PARENS.sub(" ", s)
    s = pp._FILM_META.sub("", s)
    s = pp._LANG_META.sub("", s)
    s = pp._EMPTY_BRACKETS.sub(" ", s)
    s = re.sub(r"\s*[(\[]\s*$", "", s)
    s = _unquote(_TAIL_SYMBOLS.sub("", pp._norm_spaces(s)))
    return s if variant_key(s) else raw


def base_key(key: str | None) -> str:
    """Yilsiz va "1" siz kalit: "temir odam 3 2013" -> "temir odam 3"."""
    words = (key or "").split("#")[0].split()
    rest = [w for i, w in enumerate(words)
            if not (i and len(w) == 4 and w.isdigit() and plausible_year(int(w)))
            and not (i and i == len(words) - 1 and w == "1")]
    return " ".join(rest)


def _numbers(key: str) -> tuple:
    return tuple(sorted(w for w in base_key(key).split() if w.isdigit()))


def _why_not(a: dict, b: dict) -> str:
    """Ikki kalitni birlashtirishga to'siq (bo'sh satr - to'siq yo'q)."""
    from rapidfuzz import fuzz

    if "#" in a["key"] or "#" in b["key"]:
        return "oldin ajratilgan"
    if a["durations"] and b["durations"] and min(
            abs(x - y) for x in a["durations"] for y in b["durations"]) > DURATION_GAP_SEC:
        return "uzunligi har xil"
    if a["years"] and b["years"] and min(
            abs(x - y) for x in a["years"] for y in b["years"]) > 1:
        return "yili har xil"
    ka, kb = a["base"], b["base"]
    for x, y in ((ka, kb), (kb, ka)):
        m = _LEAD_NUM.match(x)
        if m and m[2] == y:
            return ""                      # "777 charli..." / "charli..."
    if _numbers(ka) != _numbers(kb):
        return "raqami har xil"
    if fuzz.ratio(ka, kb) < NAME_SCORE:
        return "nomi o'xshamaydi"
    return ""


def plan_merges(rows: list[dict], include: set[str] = frozenset()) -> tuple[list[dict], list[dict]]:
    """rows: id, title, variant_key, message_id, year, tmdb, duration.

    Natija: (merges, review). merge: from_key, to_key, reason, strip_number.
    include: admin ko'rib chiqib ruxsat bergan TMDB id'lar ("tmdb:123").
    """
    films: dict[str, dict] = {}
    for r in rows:
        if not r["variant_key"]:
            continue
        f = films.setdefault(r["variant_key"], {
            "key": r["variant_key"], "titles": [], "years": set(), "tmdb": set(),
            "durations": set(), "posts": 0, "newest": 0})
        f["titles"].append(r["title"])
        f["posts"] += 1
        f["newest"] = max(f["newest"], int(r["message_id"]))
        for src, dst in (("year", "years"), ("tmdb", "tmdb"), ("duration", "durations")):
            if r.get(src):
                f[dst].add(r[src])
    for f in films.values():
        # Kalit nomdan olinmagan bo'lsa (oldin birlashgan, "N qism"), kalitning o'zi.
        own = [t for t in f["titles"] if variant_key(t) == f["key"]]
        f["clean"] = (variant_key(clean_title(own[-1])) if own else None) or f["key"]
        f["base"] = base_key(f["clean"])

    buckets: dict[tuple, list[dict]] = {}
    for f in films.values():
        for t in f["tmdb"]:
            buckets.setdefault(("tmdb", t), []).append(f)
    for f in films.values():
        buckets.setdefault(("name", f["base"]), []).append(f)

    merged: dict[str, str] = {}            # from_key -> to_key
    merges, review = [], []
    for (kind, value), group in buckets.items():
        group = [f for f in group if f["key"] not in merged]
        if len(group) < 2:
            continue
        # Asosiy nom: toza yozilgan, ortiqcha raqamsiz, ko'p postli, eng yangi.
        keys = {f["base"] for f in group}

        def rank(f):
            m = _LEAD_NUM.match(f["base"])
            return ("#" not in f["key"], not (m and m[2] in keys),
                    f["key"] == f["clean"], f["posts"], f["newest"])

        group.sort(key=rank, reverse=True)
        # Mos kelmaganlar o'zaro yana solishtiriladi ("X", "X.", "X 2").
        while len(group) > 1:
            main, rest = group[0], []
            for f in group[1:]:
                why = _why_not(main, f)
                if kind == "name" and not why and not (main["years"] & f["years"]):
                    why = "yili / TMDB noma'lum"
                if why and value not in include:
                    rest.append(f)
                    # "#2" lar ataylab ajratilgan, yili boshqasi - boshqa film:
                    # bular har safar qayta so'ralmaydi.
                    if why != "oldin ajratilgan" and not (
                            kind == "name" and why != "yili / TMDB noma'lum"):
                        review.append({"a": main["titles"][-1], "b": f["titles"][-1],
                                       "from_key": f["key"], "to_key": main["key"],
                                       "tmdb": value if kind == "tmdb" else None, "why": why})
                    continue
                m = _LEAD_NUM.match(f["base"])
                merged[f["key"]] = main["key"]
                merges.append({"from_key": f["key"], "to_key": main["key"],
                               "reason": value if kind == "tmdb" else "nom + yil",
                               "strip_number": bool(m and m[2] == main["base"])})
                for k in ("years", "durations", "tmdb"):
                    main[k] |= f[k]
            group = rest
    review = [x for x in review if x["from_key"] not in merged and x["to_key"] not in merged]
    return merges, review
