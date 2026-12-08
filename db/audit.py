
# db/audit.py
from __future__ import annotations

import time
import json
from typing import Any, Dict, List, Optional, Union

from db.core import get_pool


MetaType = Optional[Union[str, Dict[str, Any], List[Any], int, float, bool]]


def _normalize_meta(meta: MetaType) -> Any:
    if meta is None:
        return None

    if isinstance(meta, (dict, list, int, float, bool)):
        return meta

    if isinstance(meta, str):
        s = meta.strip()

        if not s:
            return None

        if (
            (s.startswith("{") and s.endswith("}"))
            or (s.startswith("[") and s.endswith("]"))
        ):
            try:
                return json.loads(s)
            except (json.JSONDecodeError, TypeError):
                pass

        return {"text": meta}

    try:
        json.dumps(meta, ensure_ascii=False)
        return meta
    except (TypeError, ValueError, OverflowError):
        return {"text": str(meta)}


async def last_audit(limit: int = 20) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 200))

    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, actor_id, action, target_id, meta, created_at
            FROM audit_log
            ORDER BY id DESC
            LIMIT $1
            """,
            limit,
        )

    return [dict(row) for row in rows]


async def auditj(
    *,
    actor_id: int,
    action: str,
    target_id: Optional[int] = None,
    meta: MetaType = None,
) -> None:
    action = str(action).strip()

    if not action:
        return

    now = int(time.time())
    meta_obj = _normalize_meta(meta)

    try:
        meta_json = (
            None
            if meta_obj is None
            else json.dumps(meta_obj, ensure_ascii=False)
        )
    except (TypeError, ValueError, OverflowError):
        meta_json = json.dumps(
            {"text": str(meta_obj)},
            ensure_ascii=False,
        )

    pool = get_pool()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO audit_log (
                actor_id, action, target_id, meta, created_at
            )
            VALUES ($1, $2, $3, $4::jsonb, $5)
            """,
            int(actor_id),
            action,
            int(target_id) if target_id is not None else None,
            meta_json,
            now,
        )
