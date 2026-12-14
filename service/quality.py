# service/quality.py
"""Video sifati (480p / 720p / 1080p ...) va bir kinoning sifat variantlari.

Bitta kino kanalga bir necha sifatda joylanishi mumkin. Bunday postlar
bir xil variant_key oladi: nomdan sifat belgilari ("720p", "4K", "HD",
"sifatda") olib tashlangan normalize qilingan nom. Foydalanuvchi kinoni
tanlaganda guruhda har xil sifatlar bo'lsa, sifat tugmalari chiqadi.

Sifat caption'dagi belgidan, bo'lmasa videoning o'lchamidan olinadi.
"""

from __future__ import annotations

import re

from db.utils import normalize

QUALITIES = (240, 360, 480, 720, 1080, 1440, 2160)

_Q_TOKEN = re.compile(r"(?<![\w])(2160|1440|1080|720|480|360|240)\s*[pр](?![\w])", re.I)
_Q_4K = re.compile(r"(?<![\w])(?:4k|uhd|ultra\s*hd)(?![\w])", re.I)
_Q_FHD = re.compile(r"(?<![\w])(?:full\s*hd|fhd)(?![\w])", re.I)

# variant_key uchun nomdan olib tashlanadigan sifat/format so'zlari
# (normalize qilingan matnda: kichik harf, lotin).
_STRIP = re.compile(
    r"\b(?:\d{3,4}\s?p|4k|uhd|ultra hd|full hd|fullhd|fhd|hd|hdrip|webrip|"
    r"web dl|bdrip|bluray|sifatda|sifatli|sifat|yuqori)\b"
)


def parse_quality(text: str | None) -> int | None:
    """Matndagi sifat belgisi: "720p" -> 720, "4K" -> 2160, "Full HD" -> 1080.

    Bir nechta bo'lsa, eng katta olinadi.
    """
    if not text:
        return None
    found = [int(m.group(1)) for m in _Q_TOKEN.finditer(text)]
    if _Q_4K.search(text):
        found.append(2160)
    if _Q_FHD.search(text):
        found.append(1080)
    return max(found) if found else None


def quality_from_size(width: int | None, height: int | None) -> int | None:
    """Video o'lchamidan sifat: kichik tomoni bo'yicha eng yaqin standart."""
    sides = [int(x) for x in (width, height) if x]
    if not sides:
        return None
    side = min(sides)
    if side >= 2000:
        return 2160
    if side >= 1300:
        return 1440
    if side >= 1000:
        return 1080
    if side >= 680:
        return 720
    if side >= 450:
        return 480
    if side >= 330:
        return 360
    return 240


def variant_key(title: str | None) -> str | None:
    """Sifat belgilarisiz nom: bitta kinoning har xil sifatdagi postlari uchun."""
    n = normalize(title or "")
    n = _STRIP.sub(" ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n or None


def quality_label(q: int | None) -> str:
    if not q:
        return "Oddiy"
    return "4K" if q >= 2160 else f"{int(q)}p"


def size_label(size: int | None) -> str:
    """Fayl hajmi: 734003200 -> "700 MB", 1503238553 -> "1.4 GB"."""
    if not size:
        return ""
    mb = size / (1024 * 1024)
    if mb >= 1000:
        return f"{mb / 1024:.1f} GB"
    return f"{max(1, round(mb))} MB"


def variant_label(quality: int | None, size: int | None) -> str:
    """Sifat tugmasi matni: "720p · 1.4 GB", "700 MB" yoki "Oddiy"."""
    parts = [quality_label(quality)] if quality else []
    if size:
        parts.append(size_label(size))
    return " · ".join(parts) or "Oddiy"
