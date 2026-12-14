from __future__ import annotations

import re
import logging
import asyncio
from typing import Any

from rapidfuzz import process, fuzz

from db.movies import (  # ✅ aniq moduldan
    get_movies_like,
    get_movies_limit,
    get_movies_fuzzy_candidates,
)
from db.utils import normalize

logger = logging.getLogger(__name__)

EP_PATTERNS = [
    re.compile(r"\b(?:qism|q|ep|episode|seriya|серия)\s*[-:#]?\s*(\d{1,4})\b", re.I),
    re.compile(r"\bS(\d{1,2})\s*E(\d{1,4})\b", re.I),
    re.compile(r"\b(\d{1,4})\s*[- ]?\s*(?:qism|q)\b", re.I),
    re.compile(r"(?:^|\s)(\d{1,3})\s*$"),
]


def extract_episode(title: str | None) -> tuple[int | None, int | None]:
    t = (title or "").strip()
    if not t:
        return None, None

    m = EP_PATTERNS[1].search(t)  # SxxExx
    if m:
        return int(m.group(1)), int(m.group(2))

    for rx in (EP_PATTERNS[0], EP_PATTERNS[2], EP_PATTERNS[3]):
        m = rx.search(t)
        if m:
            return None, int(m.group(1))

    return None, None


def series_key(title: str | None) -> str:
    if not title:
        return ""
    tn = normalize(title).strip()
    tn = re.sub(r"\b(s\d{1,2}e?\d{1,4}|e\d{1,4}|qism|q|ep|episode|seriya|серия|[sS]\d{1,2})\b", " ", tn, flags=re.I)
    tn = re.sub(r"\b\d{1,4}\b", " ", tn)
    tn = re.sub(r"[-:#×*.,!]+", " ", tn)
    tn = re.sub(r"\s+", " ", tn).strip()
    return tn


def _row_title(row: Any) -> str:
    if hasattr(row, "keys"):
        return (row.get("title") or "")
    if isinstance(row, (list, tuple)) and row:
        return row[0] or ""
    return ""


def _row_mid(row: Any) -> int:
    if hasattr(row, "keys"):
        return int(row.get("message_id") or 0)
    if isinstance(row, (list, tuple)) and len(row) > 1:
        return int(row[1] or 0)
    return 0


def _row_cid(row: Any) -> int:
    if hasattr(row, "keys"):
        return int(row.get("channel_id") or 0)
    if isinstance(row, (list, tuple)) and len(row) > 2:
        return int(row[2] or 0)
    return 0


def _row_kind(row: Any) -> dict:
    """Tur va fasl/qism: qidiruv natijasida filmlarni seriallardan ajratish uchun."""
    if hasattr(row, "get"):
        return {
            "kind": row.get("kind") or "film",
            "season": row.get("season"),
            "episode": row.get("episode"),
        }
    return {"kind": "film", "season": None, "episode": None}


async def find_top_movies(query: str, limit: int = 30, score_cutoff: int = 70) -> list[dict]:
    """Film va seriallar (junk hech qachon). Har bir natijada kind,
    season, episode bor: chaqiruvchi filmlarni seriallardan ajratadi."""
    qn = normalize(query).strip()
    if not qn:
        return []

    tokens = qn.split()

    # 1) DB qidiruvi (aniq so'z / so'z boshi / substring).
    # Bu yerda topilganlar allaqachon mos keladi: ularni fuzzy bilan
    # qayta FILTRLAMAYMIZ, faqat tartiblaymiz.
    db_rows = await get_movies_like(qn, limit=120)
    logger.info("SEARCH query=%r qn=%r db_rows=%d", query, qn, len(db_rows))

    if db_rows:
        candidates = db_rows
        cutoff = 0
    else:
        # 2) DB hech narsa topmadi -> imlo xatolari uchun fuzzy fallback.
        if len(qn) < 4:
            return []
        # Butun bazadan trigram bo'yicha nomzodlar; pg_trgm bo'lmasa yoki
        # hech narsa topmasa, eski usul: oxirgi 1000 ta kino.
        try:
            candidates = await get_movies_fuzzy_candidates(qn, limit=300)
        except Exception:
            logger.exception("SEARCH trigram candidates failed, using recent movies")
            candidates = []
        if not candidates:
            candidates = await get_movies_limit(1000)
        cutoff = score_cutoff
        logger.info("SEARCH fuzzy fallback rows=%d", len(candidates))

    if not candidates:
        return []

    # --- SHORT QUERY GUARD ---
    if len(tokens) == 1 and len(tokens[0]) < 4:
        needle = tokens[0]
        exact, word_prefix = [], []

        for row in candidates:
            # DB alias orqali topgan bo'lsa, o'sha alias bilan solishtiramiz.
            # Avval faqat nom tekshirilardi va "It" aliasi bilan topilgan
            # "Ono" kabi kinolar tashlab yuborilardi.
            matched = row.get("match_norm") if hasattr(row, "get") else None
            tn = (matched or normalize(_row_title(row))).strip()
            words = tn.split()

            if tn == needle:
                exact.append(row)
            elif any(w == needle or w.startswith(needle) for w in words):
                word_prefix.append(row)

        ordered = exact + word_prefix
        if not ordered:
            return []

        return [
            {
                "title": _row_title(row),
                "message_id": _row_mid(row),
                "channel_id": _row_cid(row),
                "score": 100,
                **_row_kind(row),
            }
            for row in ordered[:limit]
        ]

    # Sarlavhalarni ham so'rov kabi normalize qilamiz: rapidfuzz 3.x
    # process.extract matnni o'zi kichik harfga o'tkazmaydi.
    # Trigram nomzodlarida mos kelgan nom yoki alias (fuzzy_norm) bilan
    # solishtiramiz: alias orqali topilgan kino ham to'g'ri baholanadi.
    titles_norm = [
        (r.get("fuzzy_norm") if hasattr(r, "get") else None)
        or normalize(_row_title(r))
        for r in candidates
    ]

    # WRatio qisqa so'rov ("avatar") bilan uzun nom
    # ("avatar suv yoli") ni ham yaxshi baholaydi; QRatio esa yo'q.
    results = await asyncio.to_thread(
        process.extract,
        qn,
        titles_norm,
        scorer=fuzz.WRatio,
        limit=limit,
        score_cutoff=cutoff,
    )

    out: list[dict] = []
    for _norm_title, score, idx in results:
        row = candidates[idx]
        out.append(
            {
                "title": _row_title(row),  # ko'rsatish uchun asl nom
                "message_id": _row_mid(row),
                "channel_id": _row_cid(row),
                "score": int(score),
                **_row_kind(row),
            }
        )

    # serial sort
    if out:
        qkey = series_key(query)
        if qkey:
            same_series = [x for x in out if series_key(x["title"]) == qkey]
            if len(same_series) >= 3:
                def sort_key(x: dict):
                    s, e = extract_episode(x["title"])
                    return (s or 0, e if e is not None else 10**9, len(x["title"]))

                out.sort(key=sort_key)

    return out
