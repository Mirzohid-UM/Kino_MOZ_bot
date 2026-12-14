# webapp/api/dependencies.py

from fastapi import Header, HTTPException

from webapp.auth import validate_init_data


async def get_current_user(
    authorization: str | None = Header(default=None),
) -> dict:
    if not authorization or not authorization.startswith("tma "):
        raise HTTPException(
            status_code=401,
            detail="Telegram autentifikatsiyasi talab qilinadi.",
        )

    init_data = authorization[4:]

    try:
        data = validate_init_data(init_data)
    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Telegram sessiyasi noto'g'ri yoki eskirgan.",
        )

    return data["user"]
