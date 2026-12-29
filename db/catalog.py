# db/catalog.py

from db.core import get_pool


def _safe_limit(limit: int) -> int:
    return max(1, min(int(limit), 50))


# Bo'limlar: janr va TMDB'dagi asl tildan hisoblanadi (alohida saqlanmaydi).
# Animatsiya + yapon tili = anime, boshqa animatsiya = multfilm; koreys = K-drama;
# hind tillari = hind kinolari; turk = turk kinolari; qolgani oddiy kino.
# Til faqat tasdiqlangan TMDB moslikdan olinadi, multfilm esa post matnidagi
# janrdan ham aniqlanadi.
INDIAN_LANGUAGES = ("hi", "ta", "te", "ml", "kn", "bn", "mr", "pa")
CATEGORIES = {
    "kino": "Kinolar",
    "multfilm": "Multfilmlar",
    "anime": "Anime",
    "kdrama": "K-drama",
    "hind": "Hind kinolari",
    "turk": "Turk kinolari",
}

# Katalogda ko'rinadigan ma'lumot. Tasdiqlanmagan (pending / rejected) yozuvda
# TMDB taklifi yashirin, faqat post matnidagi yil va janrlar ko'rinadi.
META_SQL = """(
                SELECT movie_id,
                       CASE WHEN ok THEN poster_url END AS poster_url,
                       CASE WHEN ok THEN trailer_url END AS trailer_url,
                       CASE WHEN ok THEN description END AS description,
                       CASE WHEN ok THEN release_year ELSE caption_year END AS release_year,
                       CASE WHEN ok THEN genres ELSE caption_genres END AS genres,
                       CASE WHEN ok THEN duration_minutes END AS duration_minutes,
                       CASE WHEN ok THEN original_language END AS original_language,
                       CASE
                           WHEN (CASE WHEN ok THEN genres ELSE caption_genres END)
                                @> ARRAY['Multfilm']
                           THEN CASE WHEN ok AND original_language = 'ja'
                                     THEN 'anime' ELSE 'multfilm' END
                           WHEN ok AND original_language = 'ko' THEN 'kdrama'
                           WHEN ok AND original_language IN (%s) THEN 'hind'
                           WHEN ok AND original_language = 'tr' THEN 'turk'
                           ELSE 'kino'
                       END AS category
                FROM (SELECT *, review_status = 'approved' AS ok FROM movie_metadata) x
            )""" % ", ".join(f"'{c}'" for c in INDIAN_LANGUAGES)


# Janr / yil filtri: katalogda ko'rinadigan metadata (META_SQL) bo'yicha.
# $G - janr (NULL = hammasi), $Y - o'n yillik boshi, masalan 2010 (NULL = hammasi),
# $C - bo'lim (CATEGORIES kaliti, NULL = hammasi).
def _filter_sql(g: str, y: str, c: str, yr: str) -> str:
    return f"""
              AND ({g}::text IS NULL OR md.genres @> ARRAY[{g}::text])
              AND ({c}::text IS NULL OR COALESCE(md.category, 'kino') = {c}::text)
              AND ({y}::int IS NULL
                   OR md.release_year BETWEEN {y}::int AND {y}::int + 9)
              AND ({yr}::int IS NULL OR md.release_year = {yr}::int)
    """


_SORT_KEY = (
    "COALESCE(NULLIF(split_part(m.variant_key, '#', 1), ''), "
    "NULLIF(m.title_norm, ''), lower(COALESCE(m.title_raw, m.title)))"
)


def _decade(year: int | None) -> int | None:
    if year is None:
        return None
    return (int(year) // 10) * 10


async def get_catalog_movies(
    limit: int = 24,
    offset: int = 0,
    genre: str | None = None,
    decade: int | None = None,
    category: str | None = None,
    year: int | None = None,
) -> list[dict]:
    """Mini App uchun kinolar katalogini qaytaradi (faqat filmlar).

    genre / decade / category berilsa, faqat shu janr / o'n yillik / bo'limdagi kinolar
    (tasdiqlangan ma'lumot yoki post matni bo'yicha).
    """

    limit = _safe_limit(limit)
    offset = max(0, min(int(offset), 100000))

    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM movies m
            LEFT JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE m.kind = 'film'
              {_filter_sql("$3", "$4", "$5", "$6")}
              -- bitta kinoning boshqa sifatdagi postlari bitta kartochka
              -- (sifat kino oynasida tanlanadi)
              -- (guruhda kamida ikki xil sifat bo'lsa, eng yangi post qoladi)
              AND NOT EXISTS (
                  SELECT 1 FROM movies m2
                  WHERE m2.variant_key = m.variant_key
                    AND m2.kind = 'film'
                    AND m2.id > m.id
                    AND EXISTS (
                        SELECT 1 FROM movies m3
                        WHERE m3.variant_key = m.variant_key
                          AND m3.kind = 'film'
                          AND (m3.quality IS DISTINCT FROM m2.quality
                               OR (m3.file_size IS NOT NULL
                                   AND m2.file_size IS NOT NULL
                                   AND m3.file_unique_id IS DISTINCT FROM
                                       m2.file_unique_id))
                        -- yoki nomi va yili bir xil: bu aniq bitta film
                        UNION ALL
                        SELECT 1 FROM {META_SQL} b
                        WHERE b.movie_id = m2.id
                          AND m2.episode IS NOT DISTINCT FROM m.episode
                          AND abs(b.release_year - md.release_year) <= 1
                    )
              )
            -- A-Z: sifat belgilari va emojisiz nom bo'yicha
            -- raqam bilan boshlanadigan nomlar ("12 jahldor erkak") oxirida
            -- ([[:alpha:]] emas: C locale'da kirill harflarini ham oxirga tushirardi)
            ORDER BY ({_SORT_KEY} ~ '^[0-9]'), {_SORT_KEY}, m.id DESC
            LIMIT $1 OFFSET $2
            """,
            limit,
            offset,
            genre or None,
            _decade(decade),
            category or None,
            year,
        )

    return [dict(row) for row in rows]


async def search_catalog_movies(
    query: str,
    limit: int = 24,
    genre: str | None = None,
    decade: int | None = None,
    category: str | None = None,
    year: int | None = None,
) -> list[dict]:
    """Bot bilan bir xil qidiruv orqali Mini App kinolarini topadi.

    Avval faqat get_movies_like ishlatilardi: imlo xatosi bo'lsa
    ("avatr") bot topardi, Mini App esa "Kino topilmadi" derdi.

    Mini App faqat filmlarni ko'rsatadi: seriallar va junk chiqarib
    tashlanadi. Shuning uchun nomzodlar ko'proq olinib, keyin kesiladi.
    """
    from service.search import find_top_movies

    limit = _safe_limit(limit)
    matches = await find_top_movies(query, limit=min(limit * 3, 90))
    matches = [m for m in matches if m.get("kind", "film") == "film"]
    from db.feedback import collapse_variants
    matches = await collapse_variants(matches)
    if not (genre or decade or category or year):
        matches = matches[:limit]

    if not matches:
        return []

    channel_ids = [int(item["channel_id"]) for item in matches]
    message_ids = [int(item["message_id"]) for item in matches]

    pool = get_pool()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM UNNEST(
                $1::BIGINT[],
                $2::BIGINT[]
            ) WITH ORDINALITY AS requested(
                channel_id,
                message_id,
                position
            )
            JOIN movies m
                ON m.channel_id = requested.channel_id
                AND m.message_id = requested.message_id
                AND m.kind = 'film'
            LEFT JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE TRUE
              {_filter_sql("$3", "$4", "$5", "$6")}
            ORDER BY requested.position
            """,
            channel_ids,
            message_ids,
            genre or None,
            _decade(decade),
            category or None,
            year,
        )

    return [dict(row) for row in rows][:limit]


async def get_catalog_movie(movie_id: int) -> dict | None:
    """Bitta kino tafsilotlarini qaytaradi."""

    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT
                m.id,
                COALESCE(m.title_raw, m.title) AS title,
                md.poster_url,
                md.trailer_url,
                md.description,
                md.release_year,
                md.genres,
                md.duration_minutes
            FROM movies m
            LEFT JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE m.id = $1
              AND m.kind <> 'junk'
            """,
            int(movie_id),
        )

    return dict(row) if row else None


async def get_movie_source(movie_id: int) -> dict | None:
    """Kinoni Telegram orqali yuborish uchun manba ma'lumotlari."""

    pool = get_pool()

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT channel_id, message_id
            FROM movies
            WHERE id = $1
              AND kind <> 'junk'
            """,
            int(movie_id),
        )

    return dict(row) if row else None


async def get_movie_variants(movie_id: int) -> list[dict]:
    """Kino oynasi uchun sifat variantlari: [{id, quality, label}]."""
    from db.feedback import has_choice, variants_for_post
    from service.quality import variant_label

    src = await get_movie_source(movie_id)
    if not src:
        return []
    variants = await variants_for_post(int(src["channel_id"]), int(src["message_id"]))
    if not has_choice(variants):
        return []
    return [
        {"id": int(v["id"]), "quality": v["quality"], "file_size": v["file_size"],
         "label": variant_label(v["quality"], v["file_size"])}
        for v in variants
    ]


async def get_catalog_facets(category: str | None = None) -> dict:
    """Filtr tugmalari: janrlar, yangi yillar, o'n yilliklar va bo'limlar (kinolar soni bilan).

    Bo'lim berilsa, janr va yil sonlari faqat shu bo'lim ichida sanaladi;
    bo'limlar sonlari doim butun katalog bo'yicha.
    """
    in_category = "($1::text IS NULL OR COALESCE(md.category, 'kino') = $1::text)"
    pool = get_pool()
    async with pool.acquire() as conn:
        genres = await conn.fetch(
            f"""
            SELECT g AS name, COUNT(*) AS n
            FROM movies m
            JOIN {META_SQL} md ON md.movie_id = m.id
            CROSS JOIN LATERAL unnest(md.genres) AS g
            WHERE m.kind = 'film' AND {in_category}
            GROUP BY g
            ORDER BY n DESC, g
            """,
            category,
        )
        decades = await conn.fetch(
            f"""
            SELECT (md.release_year / 10) * 10 AS decade, COUNT(*) AS n
            FROM movies m
            JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE m.kind = 'film' AND md.release_year IS NOT NULL AND {in_category}
            GROUP BY 1
            ORDER BY 1 DESC
            """,
            category,
        )
        # Yangi kinolar uchun alohida yil tugmalari (o'tgan yildan boshlab)
        years = await conn.fetch(
            f"""
            SELECT md.release_year AS year, COUNT(*) AS n
            FROM movies m
            JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE m.kind = 'film'
              AND md.release_year >= EXTRACT(YEAR FROM now())::int - 1
              AND {in_category}
            GROUP BY 1
            ORDER BY 1 DESC
            """,
            category,
        )
        categories = await conn.fetch(
            f"""
            SELECT COALESCE(md.category, 'kino') AS key, COUNT(*) AS n
            FROM movies m
            LEFT JOIN {META_SQL} md ON md.movie_id = m.id
            WHERE m.kind = 'film'
            GROUP BY 1
            """
        )
    counts = {r["key"]: int(r["n"]) for r in categories}
    return {
        "genres": [{"name": r["name"], "count": int(r["n"])} for r in genres],
        "years": [{"year": int(r["year"]), "count": int(r["n"])} for r in years],
        "decades": [{"decade": int(r["decade"]), "count": int(r["n"])} for r in decades],
        # Bo'limlar doim bir xil tartibda; bo'shlari (0) ham qaytadi.
        "categories": [{"key": k, "name": v, "count": counts.get(k, 0)}
                       for k, v in CATEGORIES.items()],
    }


# Yangi yil qatori: normalize qilingan nomdagi so'zlar (tartib = ko'rsatish tartibi).
# Ro'yxat katalogdagi haqiqiy kinolardan olingan; yangi qo'shilganlari o'zi tushadi.
WINTER_TITLES = (
    "uyda yolgiz", "qorbobo", "klaus", "grinch", "muzdek yurak",
    "rojdestvo", "yangi yil[a-z]*",
)


async def get_winter_movies(limit: int = 20) -> list[dict]:
    """Qishki / Yangi yil kinolari, har bir nom bir marta (posterlisi ustun)."""
    limit = max(1, min(int(limit), 30))
    patterns = [f"(^| ){w}( |$)" for w in WINTER_TITLES]
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, title, poster_url, release_year, genres, duration_minutes
            FROM (
                SELECT DISTINCT ON (m.title_norm)
                    m.id,
                    m.title_norm,
                    COALESCE(m.title_raw, m.title) AS title,
                    md.poster_url,
                    md.release_year,
                    md.genres,
                    md.duration_minutes,
                    (SELECT min(p.n) FROM unnest($2::text[]) WITH ORDINALITY AS p(rx, n)
                     WHERE m.title_norm ~ p.rx) AS rank
                FROM movies m
                LEFT JOIN {META_SQL} md ON md.movie_id = m.id
                WHERE m.kind = 'film' AND m.title_norm ~ ANY($2::text[])
                ORDER BY m.title_norm, (md.poster_url IS NULL), m.id DESC
            ) found
            ORDER BY rank, title_norm
            LIMIT $1
            """,
            limit, patterns,
        )
    return [dict(r) for r in rows]


async def get_new_movies(limit: int = 10) -> list[dict]:
    """Oxirgi qo'shilgan kinolar (har bir kino bir marta, sifatlaridan qat'i nazar)."""
    limit = max(1, min(int(limit), 20))
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, title, poster_url, release_year, genres, duration_minutes
            FROM (
                SELECT DISTINCT ON (COALESCE(m.variant_key, 'id:' || m.id))
                    m.id,
                    COALESCE(m.title_raw, m.title) AS title,
                    md.poster_url,
                    md.release_year,
                    md.genres,
                    md.duration_minutes,
                    m.created_at
                FROM movies m
                LEFT JOIN {META_SQL} md ON md.movie_id = m.id
                WHERE m.kind = 'film'
                ORDER BY COALESCE(m.variant_key, 'id:' || m.id),
                         m.created_at DESC, m.id DESC
            ) latest
            ORDER BY created_at DESC, id DESC
            LIMIT $1
            """,
            limit,
        )
    return [dict(r) for r in rows]
