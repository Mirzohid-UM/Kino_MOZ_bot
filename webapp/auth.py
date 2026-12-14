# webapp/auth.py

import hashlib
import hmac
import json
import re
import time

from urllib.parse import parse_qsl

from config import TOKEN


MAX_INIT_DATA_AGE = 12 * 60 * 60
MAX_CLOCK_SKEW = 30


def validate_init_data(init_data: str) -> dict:
    """Telegram Mini App initData imzosini tekshiradi."""

    if not init_data or len(init_data) > 16384:
        raise ValueError("initData bo'sh yoki noto'g'ri.")

    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
        )
    except ValueError as exc:
        raise ValueError("initData formati noto'g'ri.") from exc

    data = dict(pairs)

    # Takroriy parametrlarni qabul qilmaymiz.
    if len(data) != len(pairs):
        raise ValueError("initData parametrlarida takrorlanish bor.")

    received_hash = data.pop("hash", None)

    if not received_hash or not re.fullmatch(
        r"[0-9a-fA-F]{64}", received_hash
    ):
        raise ValueError("initData hash mavjud emas.")

    data_check_string = "\n".join(
        f"{key}={value}"
        for key, value in sorted(data.items())
    )

    secret_key = hmac.new(
        b"WebAppData",
        TOKEN.encode("utf-8"),
        hashlib.sha256,
    ).digest()

    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(
        calculated_hash,
        received_hash.lower(),
    ):
        raise ValueError("Telegram imzosi noto'g'ri.")

    try:
        auth_date = int(data.get("auth_date", "0"))
    except (TypeError, ValueError) as exc:
        raise ValueError("auth_date noto'g'ri.") from exc

    now = int(time.time())

    if auth_date <= 0 or auth_date > now + MAX_CLOCK_SKEW:
        raise ValueError("auth_date noto'g'ri.")

    if now - auth_date > MAX_INIT_DATA_AGE:
        raise ValueError("Telegram sessiyasi eskirgan.")

    try:
        user = json.loads(data.get("user", ""))
        user_id = int(user["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("Telegram foydalanuvchi ma'lumoti noto'g'ri.") from exc

    if user_id <= 0:
        raise ValueError("Telegram user ID noto'g'ri.")

    data["user"] = user
    data["auth_date"] = auth_date

    return data
