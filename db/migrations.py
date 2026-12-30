# db/migrations.py
from __future__ import annotations

import time
import logging

from db.core import get_pool

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL_ID = -1002297106905


async def _column_exists(conn, table: str, column: str) -> bool:
    return bool(await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = $1
              AND column_name = $2
        )
        """,
        table, column,
    ))


async def _require_columns(conn, table: str, columns: list[str]) -> None:
    missing = []
    for column in columns:
        if not await _column_exists(conn, table, column):
            missing.append(column)

    if missing:
        raise RuntimeError(
            f"Table '{table}' is missing required columns: {missing}"
        )

async def _unique_index_exists(
    conn,
    table: str,
    columns: list[str],
) -> bool:
    """
    Jadvalda aynan shu ustunlar uchun yaroqli,
    partial bo'lmagan UNIQUE indeks mavjudligini tekshiradi.
    Indeks nomiga bog'liq emas.
    """
    return bool(await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM pg_index ix
            JOIN pg_class t ON t.oid = ix.indrelid
            JOIN pg_namespace ns ON ns.oid = t.relnamespace
            WHERE ns.nspname = 'public'
              AND t.relname = $1
              AND ix.indisunique
              AND ix.indisvalid
              AND ix.indisready
              AND ix.indimmediate
              AND ix.indpred IS NULL
              AND ix.indexprs IS NULL
              AND ix.indnkeyatts = cardinality($2::text[])
              AND (
                  SELECT array_agg(a.attname::text ORDER BY a.attname::text)
                  FROM generate_series(
                      0, ix.indnkeyatts - 1
                  ) AS s(i)
                  JOIN pg_attribute a
                    ON a.attrelid = ix.indrelid
                   AND a.attnum = ix.indkey[s.i]
              ) = (
                  SELECT array_agg(col ORDER BY col)
                  FROM unnest($2::text[]) AS requested(col)
              )
        )
        """,
        table,
        columns,
    ))


async def migrate_movies_table(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS movies (
            id BIGSERIAL PRIMARY KEY,
            channel_id BIGINT NOT NULL,
            title TEXT NOT NULL,
            title_raw TEXT,
            title_norm TEXT,
            message_id BIGINT NOT NULL,
            created_at BIGINT NOT NULL
        )
        """
    )

    await conn.execute(
        """
        ALTER TABLE movies
        ADD COLUMN IF NOT EXISTS title_raw TEXT,
        ADD COLUMN IF NOT EXISTS title_norm TEXT
        """
    )

    if not await _column_exists(conn, "movies", "channel_id"):
        await conn.execute(
            "ALTER TABLE movies ADD COLUMN channel_id BIGINT"
        )
        await conn.execute(
            "UPDATE movies SET channel_id = $1 WHERE channel_id IS NULL",
            DEFAULT_CHANNEL_ID,
        )

    if not await _column_exists(conn, "movies", "created_at"):
        await conn.execute(
            "ALTER TABLE movies ADD COLUMN created_at BIGINT"
        )
        await conn.execute(
            "UPDATE movies SET created_at = $1 WHERE created_at IS NULL",
            int(time.time()),
        )

    await _require_columns(
        conn,
        "movies",
        ["id", "channel_id", "message_id", "title", "created_at"],
    )

    duplicates = await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM movies
            GROUP BY channel_id, message_id
            HAVING COUNT(*) > 1
        )
        """
    )

    if duplicates:
        raise RuntimeError(
            "movies jadvalida takroriy (channel_id, message_id) mavjud. "
            "Unique index yaratilmadi. Ma'lumotlarni tekshirish kerak."
        )

    if not await _unique_index_exists(
        conn, "movies", ["channel_id", "message_id"]
    ):
        await conn.execute(
            """
            CREATE UNIQUE INDEX uq_movies_channel_msg
            ON movies(channel_id, message_id)
            """
        )

    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_movies_title_norm ON movies(title_norm)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_movies_title_raw ON movies(title_raw)"
    )


MOVIE_KINDS = ("film", "series", "junk")
KIND_SOURCES = ("auto", "manual")


async def _constraint_exists(conn, table: str, name: str) -> bool:
    return bool(await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace ns ON ns.oid = t.relnamespace
            WHERE ns.nspname = 'public'
              AND t.relname = $1
              AND c.conname = $2
        )
        """,
        table, name,
    ))


async def migrate_movie_kind(conn) -> None:
    """
    Kino turi: film / series / junk. Hech narsa o'chirilmaydi, faqat belgilanadi.

    - kind: standart 'film' (mavjud qatorlar ham film bo'lib qoladi);
    - kind_source: 'auto' (qoida yoki parser) yoki 'manual' (admin tanlagan);
      manual qiymatni avtomatik qoidalar hech qachon o'zgartirmaydi;
    - series_key: guruhlash kaliti (qism/fasl raqamlarisiz nom);
    - season, episode: aniqlangan bo'lsa fasl va qism raqami.

    Doimiy DEFAULT bilan ADD COLUMN PostgreSQL 11+ da jadvalni qayta
    yozmaydi, shuning uchun katta jadvalda ham tez.
    """
    await conn.execute(
        """
        ALTER TABLE movies
        ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'film',
        ADD COLUMN IF NOT EXISTS kind_source TEXT NOT NULL DEFAULT 'auto',
        ADD COLUMN IF NOT EXISTS series_key TEXT,
        ADD COLUMN IF NOT EXISTS season INTEGER,
        ADD COLUMN IF NOT EXISTS episode INTEGER
        """
    )

    if not await _constraint_exists(conn, "movies", "movies_kind_check"):
        await conn.execute(
            """
            ALTER TABLE movies ADD CONSTRAINT movies_kind_check
            CHECK (kind IN ('film', 'series', 'junk'))
            """
        )

    if not await _constraint_exists(conn, "movies", "movies_kind_source_check"):
        await conn.execute(
            """
            ALTER TABLE movies ADD CONSTRAINT movies_kind_source_check
            CHECK (kind_source IN ('auto', 'manual'))
            """
        )

    # Mini App katalogi: WHERE kind = 'film' ORDER BY created_at DESC, id DESC
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movies_kind_created
        ON movies(kind, created_at DESC, id DESC)
        """
    )
    # Serial qismlarini guruhlash va "Seriallar (N)" uchun
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movies_series_key
        ON movies(channel_id, series_key)
        WHERE series_key IS NOT NULL
        """
    )


async def migrate_original_language(conn) -> None:
    """TMDB'dagi asl til (ISO 639-1: 'ja', 'ko', 'hi'...): kategoriyalar uchun."""
    await conn.execute(
        "ALTER TABLE movie_metadata ADD COLUMN IF NOT EXISTS original_language TEXT"
    )


async def migrate_manual_posters(conn) -> None:
    """Admin qo'lda yuklagan poster: Telegram file_id (rasm /api/posters/<id> orqali)."""
    await conn.execute(
        "ALTER TABLE movie_metadata ADD COLUMN IF NOT EXISTS poster_file_id TEXT"
    )
    # Post matnidagi yil va janrlar. Alohida saqlanadi: TMDB taklifi hali
    # tasdiqlanmagan yoki rad etilgan bo'lsa, katalogda shular ko'rinadi.
    await conn.execute(
        """
        ALTER TABLE movie_metadata
            ADD COLUMN IF NOT EXISTS caption_year SMALLINT,
            ADD COLUMN IF NOT EXISTS caption_genres TEXT[]
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_movies_created_at ON movies(created_at DESC)"
    )


async def migrate_quality_and_feedback(conn) -> None:
    """
    Sifat variantlari, baholar va fikrlar.

    - movies.quality: 480/720/1080... (caption yoki video o'lchamidan);
    - movies.file_size / file_unique_id / duration: postdagi fayl (bir xil
      fayl qayta joylanganini va hajm bo'yicha variantni bilish uchun);
    - movies.variant_key: sifat belgilarisiz nom; bitta kinoning har xil
      sifatdagi postlari bir xil kalit oladi. Bo'sh qatorlar shu yerda
      to'ldiriladi (birinchi marta ~2000 qator, keyin hech narsa).
    - movie_ratings: foydalanuvchi kinoga 1-10 baho beradi; kalit
      film_key (variant_key), har bir foydalanuvchidan bitta baho;
    - movie_comments: fikrlar, admin tasdiqlagandan keyin ko'rinadi.
    """
    from service.quality import parse_quality, variant_key

    await conn.execute(
        """
        ALTER TABLE movies
        ADD COLUMN IF NOT EXISTS quality SMALLINT,
        ADD COLUMN IF NOT EXISTS variant_key TEXT,
        ADD COLUMN IF NOT EXISTS file_size BIGINT,
        ADD COLUMN IF NOT EXISTS file_unique_id TEXT,
        ADD COLUMN IF NOT EXISTS duration INTEGER
        """
    )
    if not await _constraint_exists(conn, "movies", "movies_quality_check"):
        await conn.execute(
            """
            ALTER TABLE movies ADD CONSTRAINT movies_quality_check
            CHECK (quality IS NULL OR quality BETWEEN 100 AND 4320)
            """
        )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movies_variant_key
        ON movies(variant_key)
        WHERE variant_key IS NOT NULL
        """
    )

    rows = await conn.fetch(
        """
        SELECT id, COALESCE(title_raw, title) AS t, quality
        FROM movies
        WHERE variant_key IS NULL
        """
    )
    fill = []
    for r in rows:
        key = variant_key(r["t"])
        if key:
            fill.append((r["id"], key, r["quality"] or parse_quality(r["t"])))
    if fill:
        await conn.executemany(
            """
            UPDATE movies SET variant_key = $2, quality = COALESCE(quality, $3)
            WHERE id = $1 AND variant_key IS NULL
            """,
            fill,
        )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS movie_ratings (
            user_id BIGINT NOT NULL,
            film_key TEXT NOT NULL,
            movie_id BIGINT NOT NULL,
            score SMALLINT NOT NULL CHECK (score BETWEEN 1 AND 10),
            created_at BIGINT NOT NULL,
            updated_at BIGINT NOT NULL,
            PRIMARY KEY (user_id, film_key)
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_movie_ratings_film ON movie_ratings(film_key)"
    )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS movie_comments (
            id BIGSERIAL PRIMARY KEY,
            film_key TEXT NOT NULL,
            movie_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            user_name TEXT,
            text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 1000),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at BIGINT NOT NULL,
            reviewed_by BIGINT,
            reviewed_at BIGINT
        )
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movie_comments_film
        ON movie_comments(film_key, status, created_at DESC)
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movie_comments_pending
        ON movie_comments(created_at)
        WHERE status = 'pending'
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movie_comments_user
        ON movie_comments(user_id, created_at DESC)
        """
    )


async def migrate_film_groups(conn) -> None:
    """Birlashtirilgan filmlar: from_key nomi bilan kelgan post to_key filmiga tushadi."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS film_key_aliases (
            from_key TEXT PRIMARY KEY,
            to_key TEXT NOT NULL,
            reason TEXT,
            created_at BIGINT NOT NULL
        )
        """
    )


async def migrate_single_comment(conn) -> None:
    """Bitta kinoga bitta izoh: tahrir, admin javobi, qadash, o'chirish (belgi bilan).

    Eski takror izohlar o'chirilmaydi: eng yangisidan boshqasiga deleted_at
    qo'yiladi, shundan keyin yagona indeks yaratiladi.
    """
    await conn.execute(
        """
        ALTER TABLE movie_comments
            ADD COLUMN IF NOT EXISTS updated_at BIGINT,
            ADD COLUMN IF NOT EXISTS edits INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS deleted_at BIGINT,
            ADD COLUMN IF NOT EXISTS deleted_by BIGINT,
            ADD COLUMN IF NOT EXISTS pinned_at BIGINT,
            ADD COLUMN IF NOT EXISTS admin_reply TEXT,
            ADD COLUMN IF NOT EXISTS admin_reply_at BIGINT,
            ADD COLUMN IF NOT EXISTS admin_reply_by BIGINT
        """
    )
    if await conn.fetchval("SELECT to_regclass('uq_movie_comments_user_film') IS NULL"):
        # Eski versiyadagi bot shu paytda takror izoh qo'shib qo'ymasin.
        await conn.execute("LOCK TABLE movie_comments IN SHARE ROW EXCLUSIVE MODE")
        await conn.execute(
            """
            UPDATE movie_comments c SET deleted_at = $1, deleted_by = 0
            WHERE c.deleted_at IS NULL AND EXISTS (
                SELECT 1 FROM movie_comments n
                WHERE n.user_id = c.user_id AND n.film_key = c.film_key
                  AND n.deleted_at IS NULL
                  -- tasdiqlangani ustun, keyin eng yangisi
                  AND (n.status = 'approved', n.id) > (c.status = 'approved', c.id))
            """,
            int(time.time()),
        )
        await conn.execute(
            """
            CREATE UNIQUE INDEX uq_movie_comments_user_film
            ON movie_comments(user_id, film_key) WHERE deleted_at IS NULL
            """
        )


async def migrate_aliases_table(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS movie_aliases (
            id BIGSERIAL PRIMARY KEY,
            channel_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            alias_raw TEXT NOT NULL,
            alias_norm TEXT NOT NULL,
            created_at BIGINT NOT NULL DEFAULT 0
        )
        """
    )

    if not await _column_exists(conn, "movie_aliases", "created_at"):
        await conn.execute(
            "ALTER TABLE movie_aliases ADD COLUMN created_at BIGINT DEFAULT 0"
        )

    await _require_columns(
        conn,
        "movie_aliases",
        ["id", "channel_id", "message_id", "alias_raw", "alias_norm"],
    )

    duplicates = await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM movie_aliases
            GROUP BY channel_id, message_id, alias_norm
            HAVING COUNT(*) > 1
        )
        """
    )

    if duplicates:
        raise RuntimeError(
            "movie_aliases jadvalida takroriy aliaslar bor. "
            "Unique index yaratilmadi."
        )

    if not await _unique_index_exists(
        conn,
        "movie_aliases",
        ["channel_id", "message_id", "alias_norm"],
    ):
        await conn.execute(
            """
            CREATE UNIQUE INDEX uq_movie_aliases
            ON movie_aliases(channel_id, message_id, alias_norm)
            """
        )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_aliases_norm
        ON movie_aliases(alias_norm)
        """
    )
async def migrate_movie_metadata_table(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS movie_metadata (
            movie_id BIGINT PRIMARY KEY
                REFERENCES movies(id) ON DELETE CASCADE,

            poster_url TEXT,
            trailer_url TEXT,
            description TEXT,

            release_year SMALLINT
                CHECK (
                    release_year IS NULL
                    OR release_year BETWEEN 1888 AND 2200
                ),

            genres TEXT[] NOT NULL DEFAULT '{}'::TEXT[],

            duration_minutes SMALLINT
                CHECK (
                    duration_minutes IS NULL
                    OR duration_minutes > 0
                ),

            metadata_source TEXT,

            review_status TEXT NOT NULL DEFAULT 'pending'
                CHECK (
                    review_status IN (
                        'pending',
                        'approved',
                        'rejected'
                    )
                ),

            reviewed_by BIGINT,
            reviewed_at BIGINT,

            created_at BIGINT NOT NULL DEFAULT 0,
            updated_at BIGINT NOT NULL DEFAULT 0
        )
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movie_metadata_release_year
        ON movie_metadata(release_year)
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_movie_metadata_genres
        ON movie_metadata USING GIN(genres)
        """
    )

async def migrate_watch_events(conn) -> None:
    """Kim qaysi filmni oldi: tavsiyalar uchun (har bir filmga bitta qator)."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_events (
            user_id BIGINT NOT NULL,
            film_key TEXT NOT NULL,
            first_at BIGINT NOT NULL,
            last_at BIGINT NOT NULL,
            times INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (user_id, film_key)
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watch_events_film ON watch_events(film_key)")


async def migrate_watch_later(conn) -> None:
    """Keyin ko'raman ro'yxati."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_later (
            user_id BIGINT NOT NULL,
            film_key TEXT NOT NULL,
            created_at BIGINT NOT NULL,
            PRIMARY KEY (user_id, film_key)
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watch_later_film ON watch_later(film_key)")


async def migrate_rating_prompts(conn) -> None:
    """Botdagi baho xabarlari: "Izohlar (N)" tugmasidagi sonni yangilash uchun."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rating_prompts (
            user_id BIGINT NOT NULL,
            film_key TEXT NOT NULL,
            movie_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            sent_at BIGINT NOT NULL,
            PRIMARY KEY (user_id, film_key)
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rating_prompts_film ON rating_prompts(film_key)")


async def migrate_film_alerts(conn) -> None:
    """Yangi kino xabarlari: kuzatiladigan janrlar, sozlama va navbat."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS genre_follows (
            user_id BIGINT NOT NULL,
            genre TEXT NOT NULL,
            created_at BIGINT NOT NULL,
            PRIMARY KEY (user_id, genre)
        );
        CREATE TABLE IF NOT EXISTS alert_prefs (
            user_id BIGINT PRIMARY KEY,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            cursor BIGINT NOT NULL DEFAULT 0,       -- oxirgi yuborilgan film_alerts.id
            last_alert_at BIGINT NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS film_alerts (
            id BIGSERIAL PRIMARY KEY,
            film_key TEXT NOT NULL UNIQUE,
            movie_id INTEGER NOT NULL,
            genres TEXT[] NOT NULL,
            created_at BIGINT NOT NULL
        )
        """
    )


async def migrate_users_table(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            joined_at BIGINT NOT NULL,
            last_seen BIGINT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            is_banned INTEGER NOT NULL DEFAULT 0,
            is_bot_blocked INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    await _require_columns(
        conn,
        "users",
        ["user_id", "username", "full_name", "joined_at", "last_seen"],
    )

    # Eski is_blocked ustunidan ma'lumotni faqat birinchi
    # marta yangi ustun yaratilganda ko'chiramiz.
    blocked_column_existed = await _column_exists(
        conn, "users", "is_bot_blocked"
    )

    await conn.execute(
        """
        ALTER TABLE users
        ADD COLUMN IF NOT EXISTS is_admin INTEGER NOT NULL DEFAULT 0,
        ADD COLUMN IF NOT EXISTS is_banned INTEGER NOT NULL DEFAULT 0,
        ADD COLUMN IF NOT EXISTS is_bot_blocked INTEGER NOT NULL DEFAULT 0
        """
    )

    if (
        not blocked_column_existed
        and await _column_exists(conn, "users", "is_blocked")
    ):
        await conn.execute(
            """
            UPDATE users
            SET is_bot_blocked = CASE
                WHEN is_blocked IS TRUE THEN 1
                ELSE 0
            END
            """
        )
        logger.info("Legacy users.is_blocked data migrated")


async def migrate_access_tables(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_access (
            user_id BIGINT PRIMARY KEY,
            expires_at BIGINT NOT NULL,
            granted_by BIGINT
        )
        """
    )

    await _require_columns(
        conn, "user_access", ["user_id", "expires_at"]
    )

    await conn.execute(
        """
        ALTER TABLE user_access
        ADD COLUMN IF NOT EXISTS granted_by BIGINT
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_user_access_expires
        ON user_access(expires_at)
        """
    )

    # Subscription request limits
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscription_request_limits (
            user_id BIGINT PRIMARY KEY,

            no_response_attempts INTEGER NOT NULL DEFAULT 0
                CHECK (no_response_attempts >= 0),

            reject_count INTEGER NOT NULL DEFAULT 0
                CHECK (reject_count >= 0),

            no_response_until BIGINT,
            cooldown_until BIGINT,

            last_attempt_at BIGINT,
            last_rejected_at BIGINT,

            updated_at BIGINT NOT NULL DEFAULT 0
        )
        """
    )


    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS access_notifs (
            user_id BIGINT NOT NULL,
            kind TEXT NOT NULL,
            expires_at BIGINT NOT NULL,
            sent_at BIGINT NOT NULL,
            PRIMARY KEY (user_id, kind, expires_at)
        )
        """
    )

    await conn.execute(
        """
        ALTER TABLE access_notifs
            ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'sent'
        """
    )
    # Admin access request decisions
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS access_requests (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at BIGINT NOT NULL,
            decided_at BIGINT,
            decided_by BIGINT,
            granted_days INTEGER
        )
        """
    )
    await conn.execute(
        """
        ALTER TABLE access_requests
        ADD COLUMN IF NOT EXISTS request_type TEXT NOT NULL DEFAULT 'new'
        CHECK (request_type IN ('new', 'renewal'))
        """
    )

    # Har bir foydalanuvchida faqat bitta pending so'rov
    await conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS
            uq_access_requests_pending_user
        ON access_requests(user_id)
        WHERE status = 'pending'
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_access_requests_user
        ON access_requests(user_id, created_at)
        """
    )

    # Har bir admin xabarining Telegram message_id si
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS access_request_messages (
            request_id BIGINT NOT NULL
                REFERENCES access_requests(id) ON DELETE CASCADE,
            admin_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            PRIMARY KEY (request_id, chat_id, message_id)
        )
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_access_request_messages_request
        ON access_request_messages(request_id)
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_access_notifs_sent
        ON access_notifs(sent_at)
        """
    )


async def migrate_audit_table(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id SERIAL PRIMARY KEY,
            actor_id BIGINT NOT NULL,
            action TEXT NOT NULL,
            target_id BIGINT,
            meta JSONB,
            created_at BIGINT NOT NULL
        )
        """
    )

    await _require_columns(
        conn,
        "audit_log",
        ["id", "actor_id", "action", "target_id", "meta", "created_at"],
    )


async def migrate_search_logs(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS search_logs (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            query TEXT NOT NULL,
            found INTEGER NOT NULL,
            created_at BIGINT NOT NULL
        )
        """
    )
    await _require_columns(
        conn,
        "search_logs",
        ["id", "user_id", "query", "found", "created_at"],
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_search_created
        ON search_logs(created_at)
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_search_user
        ON search_logs(user_id)
        """
    )


async def migrate_pending_deletes(conn) -> None:
    """Kechiktirilgan o'chirishlar navbati (restartdan keyin ham saqlanadi)."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_deletes (
            id BIGSERIAL PRIMARY KEY,
            chat_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            due_at BIGINT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at BIGINT NOT NULL,
            UNIQUE (chat_id, message_id)
        )
        """
    )

    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_pending_deletes_due
        ON pending_deletes(due_at)
        """
    )


async def migrate_search_indexes(conn) -> None:
    """
    pg_trgm va trigram GIN indekslar: LIKE '%...%' qidiruvini tezlashtiradi.
    Huquq yetmasa yoki xato bo'lsa, bot baribir ishga tushadi:
    qidiruv indekssiz, avvalgidek ishlaydi.
    """
    has_trgm = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')"
    )

    if not has_trgm:
        try:
            # Ichki tranzaksiya = SAVEPOINT: xato bo'lsa faqat shu qism bekor bo'ladi.
            async with conn.transaction():
                await conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            has_trgm = True
            logger.info("pg_trgm extension created")
        except Exception as e:
            logger.warning(
                "pg_trgm extension could not be created, search indexes skipped: %s", e
            )
            return

    try:
        async with conn.transaction():
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_movies_title_norm_trgm
                ON movies USING GIN (COALESCE(title_norm, '') gin_trgm_ops)
                """
            )
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_aliases_norm_trgm
                ON movie_aliases USING GIN (COALESCE(alias_norm, '') gin_trgm_ops)
                """
            )
    except Exception as e:
        logger.warning("Trigram search indexes could not be created: %s", e)


async def migrate_series_tables(conn) -> None:
    """Seriallar (Serial MOZ bot bilan bir xil tuzilish): serial -> fasl -> qism.

    Har bir qism - kanal posti (channel_id, message_id noyob). source:
    'channel' (seriallar kanali), 'kino_import' (Kino MOZ kanalidagi serial
    postlari), 'serial_import' (eski Serial MOZ bot bazasidan).
    """
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS series (
            id BIGSERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            name_norm TEXT NOT NULL UNIQUE,
            created_at BIGINT NOT NULL,
            updated_at BIGINT NOT NULL
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS series_aliases (
            id BIGSERIAL PRIMARY KEY,
            series_id BIGINT NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            alias TEXT NOT NULL,
            alias_norm TEXT NOT NULL,
            UNIQUE (series_id, alias_norm)
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS seasons (
            id BIGSERIAL PRIMARY KEY,
            series_id BIGINT NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            number INTEGER NOT NULL CHECK (number >= 0),
            UNIQUE (series_id, number)
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS episodes (
            id BIGSERIAL PRIMARY KEY,
            series_id BIGINT NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            season_id BIGINT NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
            episode INTEGER CHECK (episode IS NULL OR episode >= 0),
            title_raw TEXT NOT NULL,
            channel_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            source TEXT NOT NULL DEFAULT 'channel'
                CHECK (source IN ('channel', 'kino_import', 'serial_import')),
            created_at BIGINT NOT NULL,
            updated_at BIGINT NOT NULL,
            UNIQUE (channel_id, message_id)
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_episodes_season_order "
        "ON episodes (season_id, episode, message_id)")
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_episodes_series ON episodes (series_id)")
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_series_aliases_norm ON series_aliases (alias_norm)")
    # TMDB ma'lumoti: poster, tavsif, yil, janrlar. meta_status: auto (TMDB'dan
    # avtomatik), manual (admin tanlagan), none (topilmadi). meta_checked_at -
    # oxirgi qidiruv vaqti (NULL - hali qidirilmagan).
    await conn.execute(
        """
        ALTER TABLE series
            ADD COLUMN IF NOT EXISTS tmdb_id BIGINT,
            ADD COLUMN IF NOT EXISTS poster_url TEXT,
            ADD COLUMN IF NOT EXISTS overview TEXT,
            ADD COLUMN IF NOT EXISTS first_year INTEGER,
            ADD COLUMN IF NOT EXISTS genres TEXT[],
            ADD COLUMN IF NOT EXISTS meta_status TEXT,
            ADD COLUMN IF NOT EXISTS meta_checked_at BIGINT,
            ADD COLUMN IF NOT EXISTS poster_file_id TEXT
        """
    )
    # Admin nomni o'zgartirsa eski nom shu yerda qoladi: qidiruv va yangi
    # qismlar uchun kerak, lekin serial sahifasida ko'rsatilmaydi.
    await conn.execute(
        "ALTER TABLE series_aliases "
        "ADD COLUMN IF NOT EXISTS hidden BOOLEAN NOT NULL DEFAULT FALSE")
    # Bir qism bir necha sifatda joylanadi: sifat tugmalari uchun fayl ma'lumoti.
    await conn.execute(
        """
        ALTER TABLE episodes
            ADD COLUMN IF NOT EXISTS quality INTEGER,
            ADD COLUMN IF NOT EXISTS file_size BIGINT,
            ADD COLUMN IF NOT EXISTS file_unique_id TEXT,
            ADD COLUMN IF NOT EXISTS duration INTEGER
        """
    )
    await conn.execute(
        """
        UPDATE episodes e SET duration = m.duration
        FROM movies m
        WHERE m.channel_id = e.channel_id AND m.message_id = e.message_id
          AND e.duration IS NULL AND m.duration IS NOT NULL
        """
    )
    # Kino kanalidan ko'chgan qismlarniki movies jadvalida allaqachon bor.
    await conn.execute(
        """
        UPDATE episodes e
        SET quality = m.quality, file_size = m.file_size,
            file_unique_id = m.file_unique_id
        FROM movies m
        WHERE m.channel_id = e.channel_id AND m.message_id = e.message_id
          AND e.file_size IS NULL AND e.file_unique_id IS NULL AND e.quality IS NULL
          AND (m.file_size IS NOT NULL OR m.file_unique_id IS NOT NULL
               OR m.quality IS NOT NULL)
        """
    )
    has_trgm = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')")
    if has_trgm:
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_series_name_trgm "
            "ON series USING GIN (name_norm gin_trgm_ops)")
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_series_aliases_trgm "
            "ON series_aliases USING GIN (alias_norm gin_trgm_ops)")


# Bir vaqtda ikki nusxa (masalan, redeploy paytida) migratsiya qilmasligi uchun.
_MIGRATION_LOCK_KEY = 728_311_905


async def init_db(pool=None) -> None:
    """Idempotent migratsiyalar. Bot ham, API ham ishga tushganda chaqiradi.

    pg_advisory_xact_lock bir vaqtda faqat bitta jarayon migratsiya qilishini
    ta'minlaydi; qolganlari kutadi va keyin hech narsa o'zgartirmaydi.
    """
    pool = pool or get_pool()

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock($1)", _MIGRATION_LOCK_KEY
            )
            await migrate_movies_table(conn)
            await migrate_movie_kind(conn)
            await migrate_quality_and_feedback(conn)
            await migrate_film_groups(conn)
            await migrate_single_comment(conn)
            await migrate_watch_events(conn)
            await migrate_watch_later(conn)
            await migrate_film_alerts(conn)
            await migrate_rating_prompts(conn)
            await migrate_movie_metadata_table(conn)
            await migrate_manual_posters(conn)
            await migrate_original_language(conn)
            await migrate_series_tables(conn)
            await migrate_aliases_table(conn)
            await migrate_users_table(conn)
            await migrate_access_tables(conn)
            await migrate_audit_table(conn)
            await migrate_search_logs(conn)
            await migrate_pending_deletes(conn)
            await migrate_search_indexes(conn)

    logger.info("Database migrations completed successfully")
