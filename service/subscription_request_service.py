
# service/subscription_request_service.py

from db.subscription_requests import (
    get_user_request_status,
    get_pending_request,
    get_request_info,
    create_or_retry_request,
    record_request_rejection,
    reset_request_limits,
)

ALLOWED_REQUEST_TYPES = {"new", "renewal"}


def format_duration(seconds: int) -> str:
    """Sekundni odamga tushunarli vaqt ko'rinishiga o'tkazadi."""
    seconds = max(0, int(seconds))

    hours, remainder = divmod(seconds, 3600)
    minutes, _ = divmod(remainder, 60)

    parts = []

    if hours:
        parts.append(f"{hours} soat")

    if minutes:
        parts.append(f"{minutes} daqiqa")

    if not parts:
        return "1 daqiqadan kam"

    return " ".join(parts)


async def get_request_status(user_id: int) -> dict:
    """Foydalanuvchining so'rov va cheklovlar holatini qaytaradi."""
    return await get_user_request_status(user_id)


async def submit_request(
    user_id: int,
    request_type: str = "new",
) -> dict:
    """
    Yangi obuna yoki uzaytirish so'rovini yaratadi.
    Agar pending so'rov mavjud bo'lsa, belgilangan
    muddatdan keyin uni qayta yuborishga ruxsat beradi.
    """
    if request_type not in ALLOWED_REQUEST_TYPES:
        raise ValueError("request_type 'new' yoki 'renewal' bo'lishi kerak")

    # Boshqa turdagi pending so'rovni qayta yubormaslik.
    pending = await get_pending_request(user_id)

    if pending and pending["request_type"] != request_type:
        return {
            "status": "pending_other_type",
            "request_id": pending["id"],
            "request_type": pending["request_type"],
        }

    result = await create_or_retry_request(
        user_id=user_id,
        request_type=request_type,
    )

    if result["status"] == "pending_wait":
        result["message"] = (
            "So'rovingiz adminlar ko'rib chiqishida. "
            "Qayta murojaat qilishdan oldin kutish muddati tugashini kuting."
        )

    elif result["status"] == "cooldown":
        result["message"] = (
            "Yangi so'rov yuborish vaqtincha cheklangan. "
            f"Qayta urinishingizga {format_duration(result['remaining'])} qoldi."
        )
    elif result["status"] == "wrong_request_type":
        if result["expected_request_type"] == "renewal":
            result["message"] = (
                "Sizda faol obuna mavjud. "
                "Obunani uzaytirish so‘rovini yuboring."
            )
        else:
            result["message"] = (
                "Sizda faol obuna yo‘q. "
                "Yangi obuna olish so‘rovini yuboring."
            )

    elif result["status"] == "pending_other_type":
        result["message"] = "Sizda boshqa turdagi ochiq so'rov mavjud."

    elif result["status"] == "created":
        result["message"] = (
            "So'rovingiz adminlarga yuborish uchun yaratildi."
        )

    elif result["status"] == "retry_pending":
        result["message"] = (
            "Mavjud so'rovingizni adminlarga qayta eslatish mumkin."
        )

    else:
        result["message"] = "So'rovni qayta ishlashda xatolik yuz berdi."

    return result


async def get_pending_request_details(user_id: int) -> dict | None:
    """Foydalanuvchining ochiq so'rovi tafsilotlarini qaytaradi."""
    return await get_pending_request(user_id)


async def get_request_details(request_id: int) -> dict | None:
    """ID orqali so'rov tafsilotlarini qaytaradi."""
    return await get_request_info(request_id)


async def after_request_rejected(user_id: int) -> dict:
    """
    Admin rad javobini DB'da muvaffaqiyatli saqlagandan keyin chaqiriladi.
    24 soatlik rad hisoblagichi va 2 soatlik blokni boshqaradi.
    """
    result = await record_request_rejection(user_id)

    if result["blocked"]:
        result["message"] = (
            "Ikkinchi rad javobidan so'ng so'rov yuborish "
            "2 soatga cheklangan."
        )
    else:
        result["message"] = (
            "So'rovingiz rad etildi. Yana bir marta murojaat "
            "qilish imkoniyatingiz mavjud."
        )

    return result


async def after_request_approved(user_id: int) -> None:
    """
    Admin tasdiqlashi DB'da muvaffaqiyatli yakunlangandan keyin chaqiriladi.
    Barcha so'rov cheklovlarini tozalaydi.
    """
    await reset_request_limits(user_id)
