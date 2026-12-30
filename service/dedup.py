"""Takror postlar rejasi (sof funksiya).

Takror deb faqat shular olinadi:
  1) aynan bir xil fayl (Telegram file_unique_id bir xil);
  2) bir xil film / qism, bir xil sifat, uzunligi deyarli bir xil (5 soniya
     ichida) va yili zid emas. Fayl har xil, shuning uchun admin ko'rib tasdiqlaydi.
Nomi bir xil, lekin uzunligi har xil yoki noma'lum postlarga tegilmaydi.

row: id, group (film kaliti yoki (serial, fasl, qism)), quality, file_unique_id,
duration, year, rank (qaysi biri qolishi: kattasi), title.
"""

from __future__ import annotations

DURATION_TOLERANCE_SEC = 5

SAME_FILE = "file"
SAME_QUALITY = "quality"


def _years_clash(a: list[dict], row: dict) -> bool:
    return any(x.get("year") and row.get("year") and abs(x["year"] - row["year"]) > 1
               for x in a)


def plan_duplicates(rows: list[dict], *, cross_group_files: bool) -> tuple[list[dict], list[list[dict]]]:
    """(items, doubtful).

    item: {keep, drops, reason, sure}; sure - ko'rmasdan o'chirsa bo'ladigan
    (bir xil nom va aynan bir xil fayl).
    cross_group_files: boshqa nomdagi aynan bir xil fayl ham takror (filmlar).
    doubtful: nomi va sifati bir xil, lekin tasdiqlab bo'lmagan guruhlar.
    """
    items: list[dict] = []
    dropped: set[int] = set()

    by_file: dict = {}
    for r in rows:
        if r.get("file_unique_id"):
            key = r["file_unique_id"] if cross_group_files else (r["group"], r["file_unique_id"])
            by_file.setdefault(key, []).append(r)
    for same in by_file.values():
        if len(same) < 2:
            continue
        same = sorted(same, key=lambda r: r["rank"], reverse=True)
        items.append({"keep": same[0], "drops": same[1:], "reason": SAME_FILE,
                      "sure": len({r["group"] for r in same}) == 1})
        dropped.update(r["id"] for r in same[1:])

    by_quality: dict = {}
    for r in rows:
        if r["id"] not in dropped and r.get("quality"):
            by_quality.setdefault((r["group"], r["quality"]), []).append(r)

    doubtful: list[list[dict]] = []
    for same in by_quality.values():
        if len(same) < 2:
            continue
        clusters: list[list[dict]] = []
        for r in sorted(same, key=lambda r: r.get("duration") or 0):
            last = clusters[-1] if clusters else None
            if (last and r.get("duration") and last[0].get("duration")
                    and r["duration"] - last[0]["duration"] <= DURATION_TOLERANCE_SEC
                    and not _years_clash(last, r)):
                last.append(r)
            else:
                clusters.append([r])
        for c in clusters:
            if len(c) > 1:
                c = sorted(c, key=lambda r: r["rank"], reverse=True)
                items.append({"keep": c[0], "drops": c[1:], "reason": SAME_QUALITY,
                              "sure": False})
        if len(clusters) > 1:
            doubtful.append([c[0] for c in clusters])
    return items, doubtful
