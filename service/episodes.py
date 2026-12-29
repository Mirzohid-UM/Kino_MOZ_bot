"""Kanal postidan serial nomi, fasl va qism raqamini ajratish.

Kino MOZ parseri (utils/post_parser.py) va qoidalari (service/kinds.py)
ishlatiladi: fasl va qism raqami nom tozalanishidan OLDIN aniqlanadi.
Serial kanalidagi har bir post qism deb hisoblanadi, shuning uchun
"Jigar 3" dagi oxirgi raqam ham qism raqami bo'ladi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from db.utils import normalize
from service.kinds import KIND_JUNK, detect_kind
from utils.post_parser import parse_movie_post, strip_seo_tail

DEFAULT_SEASON = 1

_SXXEYY = re.compile(r"\bs\d{1,2}\s*[._\- ]?\s*e\d{1,4}\b", re.I)
_MARKERS = re.compile(
    r"\d{1,4}\s*[-–—]?\s*(?:qism(?:i|lar)?|fasl\w*|mavsum\w*|sezon\w*|season|"
    r"seriya|серия|серии|сезон\w*|episode|epizod)\b"
    r"|\b(?:qismi?|fasl\w*|mavsum\w*|sezon\w*|season|seriya|серия|сезон\w*|"
    r"episode|epizod)\s*[-:#№]?\s*\d{1,4}\b",
    re.I,
)
_TRAILING_NUM = re.compile(r"(?:^|\s)(\d{1,3})\s*$")
_EDGE_JUNK = " -–—|:;.,_/📂📁🎬🎥🎞"
# "Garri potter seriali" va "Garri potter" bitta serial
_SERIES_SUFFIX = re.compile(r"\s+(?:seriali?|сериал)$", re.I)
# Muqobil nom emas: "Nomi:" yorlig'i, bo'sh qavs/qo'shtirnoq, "Final" kabi so'zlar
_ALIAS_LABEL = re.compile(r"^\s*(?:nomi|name|название)\s*:\s*", re.I)
_ALIAS_WRAP = re.compile(r"[\"«»“”„()\[\]]+")
_NOT_ALIASES = {"final", "finali", "yakuniy", "yakuniy qism", "trailer", "treyler"}


def clean_alias(alias: str, name_norm: str) -> str | None:
    """Muqobil nomni tozalaydi; serial nomining bir qismi yoki shovqin bo'lsa None."""
    a = _ALIAS_WRAP.sub(" ", _ALIAS_LABEL.sub("", alias or ""))
    a = re.sub(r"\s+", " ", a).strip(_EDGE_JUNK + " ")
    key = normalize(a)
    if not key or len(key) < 3 or key.isdigit():
        return None
    words = key.split()
    if key in _NOT_ALIASES or (words[0].isdigit() and " ".join(words[1:]) in _NOT_ALIASES):
        return None
    # "Godzilla: maxluqlar merosi" ning "maxluqlar merosi" qismi - muqobil nom emas
    if key in name_norm or name_norm in key:
        return None
    return a


@dataclass(frozen=True)
class EpisodeInfo:
    name: str                       # ko'rsatiladigan serial nomi
    name_norm: str                  # qidiruv va guruhlash kaliti
    season: int                     # aniqlanmasa 1
    episode: Optional[int]          # aniqlanmasa None (post tartibi bo'yicha)
    title_raw: str                  # parser bergan to'liq nom
    aliases: list[str] = field(default_factory=list)


def series_name(title: str, episode: Optional[int] = None) -> tuple[str, Optional[int]]:
    """Nomdan fasl/qism belgilarini olib tashlaydi.

    Qism raqami berilmagan bo'lsa, oxiridagi raqam qism raqami deb olinadi:
        "Wonder Man - S01E03 - Pacoima.mkv" -> ("Wonder Man", None)
        "Jigar 3"                           -> ("Jigar", 3)
        "Biz barchamiz o'likmiz 1-fasl"     -> ("Biz barchamiz o'likmiz", None)
    """
    t = (title or "").strip()
    m = _SXXEYY.search(t)
    if m and t[: m.start()].strip(_EDGE_JUNK):
        t = t[: m.start()]
    t = _MARKERS.sub(" ", strip_seo_tail(t))
    t = re.sub(r"\s+", " ", t).strip(_EDGE_JUNK + " ")
    t = _SERIES_SUFFIX.sub("", t)

    m = _TRAILING_NUM.search(t)
    if m and t[: m.start()].strip(_EDGE_JUNK):
        n = int(m.group(1))
        # "Jigar 3" -> qism 3; "O'likmiz 8 📂 1-fasl 8-qism" -> takroriy 8 ham ketadi
        if episode is None or n == episode:
            episode = n
            t = t[: m.start()].strip(_EDGE_JUNK + " ")
            t = _SERIES_SUFFIX.sub("", t)

    return t, episode


def clean_series_name(name: str) -> str:
    """Saqlangan nomdan faqat reklama dumi va "seriali" so'zini kesadi
    (raqamlarga tegmaydi)."""
    t = strip_seo_tail((name or "").strip()).strip(_EDGE_JUNK + " ")
    return _SERIES_SUFFIX.sub("", t)


def parse_episode_post(caption: str | None) -> Optional[EpisodeInfo]:
    """Post caption'idan qism ma'lumoti. Nom topilmasa yoki reklama bo'lsa None."""
    p = parse_movie_post(caption or "")
    if not p.title or p.kind == KIND_JUNK:
        return None

    episode = p.episode
    if episode is None:
        # Kino parseri "S01E03" ni nomda qoldiradi
        info = detect_kind(p.title)
        episode = info.episode
        season = p.season if p.season is not None else info.season
    else:
        season = p.season

    name, episode = series_name(p.title, episode)
    name_norm = normalize(name)
    if not name_norm:
        return None

    aliases = []
    seen = {name_norm}
    for a in p.aliases:
        alias, alias_ep = series_name(a)
        if episode is None and alias_ep is not None:
            episode = alias_ep          # "Qasoskorlar | Avengers 2"
        alias = clean_alias(alias, name_norm)
        key = normalize(alias) if alias else ""
        if key and key not in seen:
            seen.add(key)
            aliases.append(alias)

    return EpisodeInfo(
        name=name,
        name_norm=name_norm,
        season=season if season is not None else DEFAULT_SEASON,
        episode=episode,
        title_raw=p.title,
        aliases=aliases,
    )
