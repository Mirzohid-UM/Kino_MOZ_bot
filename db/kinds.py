# db/kinds.py
"""Kino turi (film / series / junk): admin ko'rib chiqishi uchun so'rovlar."""

from __future__ import annotations

import json
import time

from db.core import get_pool
from service.kinds import (
    KIND_SERIES, KINDS, ReviewGroup, number_in_title, review_groups,
    series_key_for,
)


async def kind_counts() -> dict[tuple[str, str], int]:
    """(kind, kind_source) -> soni."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT kind, kind_source, COUNT(*) AS n FROM movies GROUP BY 1, 2"
        )
    return {(r["kind"], r["kind_source"]): int(r["n"]) for r in rows}


async def get_review_groups() -> list[ReviewGroup]:
    """R2-R4 guruhlari (manual qatorlarsiz), kattasi birinchi."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, channel_id, message_id,
                   COALESCE(title_raw, title) AS title_raw,
                   title_norm, kind, kind_source, season, episode, series_key
            FROM movies
            ORDER BY id
            """
        )
    return review_groups(dict(r) for r in rows)


async def set_group_kind(group: ReviewGroup, kind: str, admin_id: int) -> int:
    """Guruhdagi barcha qatorlarga turni qo'lda o'rnatadi (kind_source='manual').

    Serial bo'lsa, qism raqami bo'sh qatorlarga nomdagi raqam yoziladi.
    Hech narsa o'chirilmaydi. Yangilangan qatorlar sonini qaytaradi.
    """
    if kind not in KINDS:
        raise ValueError(f"noma'lum tur: {kind!r}")

    params = []
    for r in group.rows:
        episode = r.get("episode")
        if kind == KIND_SERIES and episode is None:
            episode = number_in_title(r.get("title_raw"))
        key = r.get("series_key") or series_key_for(r.get("title_raw")) or None
        params.append((int(r["id"]), kind, episode, key))

    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.executemany(
                """
                UPDATE movies
                SET kind = $2,
                    kind_source = 'manual',
                    episode = $3,
                    series_key = COALESCE(series_key, $4)
                WHERE id = $1
                """,
                params,
            )
            await conn.execute(
                """
                INSERT INTO audit_log (actor_id, action, target_id, meta, created_at)
                VALUES ($1, 'set_kind', $2, $3::jsonb, $4)
                """,
                int(admin_id),
                group.anchor_id,
                json.dumps({
                    "kind": kind,
                    "key": group.key,
                    "channel_id": group.channel_id,
                    "reasons": group.reasons,
                    "ids": group.ids,
                }, ensure_ascii=False),
                int(time.time()),
            )
    return len(params)
