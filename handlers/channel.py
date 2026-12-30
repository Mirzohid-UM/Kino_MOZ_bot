# handlers/channel.py
# handlers/channel.py
from aiogram import Router, types
import logging
import re
from config import ALLOWED_CHANNEL_IDS, SERIES_CHANNEL_IDS
from utils.post_parser import parse_movie_post
from db.movies import add_movie_with_aliases
from db.audit import auditj
from utils.search_cache import SEARCH_CACHE
from service.quality import parse_quality, quality_from_size
router = Router()


def _file_info(message: types.Message) -> dict:
    """Postdagi fayl: hajmi, Telegram'dagi doimiy ID si va davomiyligi."""
    f = message.video or message.document
    if f is None:
        return {}
    return {
        "file_size": getattr(f, "file_size", None),
        "file_unique_id": getattr(f, "file_unique_id", None),
        "duration": getattr(f, "duration", None),
    }


def _post_quality(message: types.Message) -> int | None:
    """Sifat: avval caption'dagi belgi ("720p", "4K"), bo'lmasa video o'lchami."""
    q = parse_quality(message.caption)
    if q:
        return q
    v = message.video
    if v is not None:
        return quality_from_size(v.width, v.height)
    return None
logger = logging.getLogger(__name__)

_HASHTAG = re.compile(r"#\w+", re.UNICODE)
_NOISE_LINE = re.compile(r"^(?:[-–—•·\s]+|➖+|$)$")
_BAD_TITLE  = re.compile(r"^\s*(\d+)\s*(mkv|mp4|avi|mov)\s*$", re.I)

def extract_title_and_aliases(caption: str) -> tuple[str, list[str]]:
    caption = (caption or "").strip()
    if not caption:
        return "", []

    for line in caption.splitlines():
        line = line.strip()
        if not line or _NOISE_LINE.match(line):
            continue

        line = _HASHTAG.sub("", line).strip()
        line = re.sub(r"\s+", " ", line).strip()

        if _BAD_TITLE.match(line):
            continue

        parts = [p.strip() for p in line.split("|")]
        parts = [p for p in parts if p and not _BAD_TITLE.match(p)]
        if not parts:
            return "", []

        seen = set()
        uniq = []
        for p in parts:
            k = p.lower()
            if k not in seen:
                seen.add(k)
                uniq.append(p[:150])

        main_title = uniq[0][:150]
        aliases = uniq
        return main_title, aliases

    return "", []

async def _save_series_episode(message: types.Message, *, edited: bool,
                               source: str = "channel", caption: str | None = None) -> int | None:
    """Postni serial qismi qilib saqlaydi (Seriallar bo'limi). Saqlanmasa None."""
    from db.series import upsert_episode
    from service.episodes import parse_episode_post

    info = parse_episode_post(caption if caption is not None else message.caption)
    if info is None:
        if edited:
            logger.info("Edited series post has no title, kept as is (channel=%s msg=%s)",
                        message.chat.id, message.message_id)
        return None
    file = _file_info(message)
    episode_id = await upsert_episode(
        info, channel_id=message.chat.id, message_id=message.message_id, source=source,
        quality=_post_quality(message), file_size=file.get("file_size"),
        file_unique_id=file.get("file_unique_id"), duration=file.get("duration"))
    from service import series_meta
    series_meta.schedule_for_episode(episode_id)
    logger.info("%s episode id=%s: %r s=%s e=%s (channel=%s msg=%s)",
                "Updated" if edited else "Added", episode_id, info.name, info.season,
                info.episode, message.chat.id, message.message_id)
    return episode_id


async def _mirror_kino_series(message: types.Message) -> None:
    """Kino kanalidagi post serial deb saqlansa, Seriallar bo'limiga ham qo'shiladi."""
    from db.core import get_pool

    async with get_pool().acquire() as conn:
        kind = await conn.fetchval(
            "SELECT kind FROM movies WHERE channel_id = $1 AND message_id = $2",
            message.chat.id, message.message_id)
    if kind == "series":
        await _save_series_episode(message, edited=False, source="kino_import")
    else:
        # Tahrirdan keyin endi serial emas: Seriallar bo'limidan olib tashlanadi.
        from db.series import delete_episode_by_post
        await delete_episode_by_post(channel_id=message.chat.id,
                                     message_id=message.message_id)


async def _save_channel_movie(message: types.Message, *, edited: bool) -> None:
    if message.chat.id in SERIES_CHANNEL_IDS:
        if message.video or message.document:
            try:
                await _save_series_episode(message, edited=edited)
            except Exception:
                logger.exception("series episode save failed (channel=%s msg=%s)",
                                 message.chat.id, message.message_id)
        return

    if message.chat.id not in ALLOWED_CHANNEL_IDS:
        logger.debug(
            "Ignoring channel post from unapproved channel_id=%s",
            message.chat.id,
        )
        return

    if not (message.video or message.document):
        return
    if not message.caption:
        return

    parsed = parse_movie_post(message.caption)

    if not parsed.title:
        if edited:
            # Tahrirdan keyin nom ajratilmadi: bazadagi eski yozuvga tegmaymiz.
            logger.info(
                "Edited post has no parsable title, kept as is (channel=%s msg=%s)",
                message.chat.id, message.message_id,
            )
        return

    await add_movie_with_aliases(
        title=parsed.title,
        aliases=parsed.aliases,
        message_id=message.message_id,
        channel_id=message.chat.id,
        replace_aliases=edited,
        kind=parsed.kind,
        season=parsed.season,
        episode=parsed.episode,
        series_key=parsed.series_key,
        quality=_post_quality(message),
        **_file_info(message),
    )
    SEARCH_CACHE.clear()

    try:
        await _mirror_kino_series(message)
    except Exception:
        logger.exception("series mirror failed (channel=%s msg=%s)",
                         message.chat.id, message.message_id)

    # Yangi kino: poster va ma'lumotni fonda topish (TMDB yoki admin).
    if not edited and parsed.kind == "film":
        from service import auto_meta

        auto_meta.schedule(message.bot, message.chat.id, message.message_id,
                           year=parsed.year, genres=parsed.genres)

    action = "edit_movie" if edited else "add_movie"
    try:
        await auditj(
            actor_id=0,
            action=action,
            target_id=message.message_id,
            meta={
                "channel_id": message.chat.id,
                "message_id": message.message_id,
                "title": parsed.title,
                "aliases": parsed.aliases[:10],
                "clean_text": parsed.clean_text[:300],
                "kind": parsed.kind,
                "season": parsed.season,
                "episode": parsed.episode,
                "year": parsed.year,
                "genres": parsed.genres,
            },
        )
    except Exception:
        logger.exception("audit %s failed", action)

    logger.info(
        "%s movie: %r kind=%s s=%s e=%s aliases=%r (channel=%s msg=%s)",
        "Updated" if edited else "Added",
        parsed.title, parsed.kind, parsed.season, parsed.episode,
        parsed.aliases, message.chat.id, message.message_id
    )


@router.channel_post()
async def channel_post_handler(message: types.Message):
    await _save_channel_movie(message, edited=False)


# Kanalda post tahrirlansa (nomi yoki aliaslari o'zgarsa), bazani yangilaymiz.
# Avval tahrirlar botga umuman yetmasdi va eski nom/aliaslar qolib ketardi.
@router.edited_channel_post()
async def edited_channel_post_handler(message: types.Message):
    await _save_channel_movie(message, edited=True)
