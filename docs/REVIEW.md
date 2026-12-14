# Kino_MOZ_bot — kod tekshiruvi (2026-12-14)

Bu papkadagi `.py` fayllar asl fayllarning tuzatilgan nusxasi. Ularni loyihadagi
xuddi shu yo'lga almashtirib qo'yish mumkin. Hech narsa hech qayerga yuklanmagan.

## Jiddiy (darhol)

1. **Qidiruv topilgan kinoni "topilmadi" deydi** — `service/search.py:129-140`
   DB `avatar` uchun "Avatar: Suv yo‘li" ni topadi, lekin keyin `fuzz.QRatio`
   bilan cutoff=70 da qayta filtrlanadi. QRatio qisqa so'z va uzun nomni past
   baholaydi (~45-57), sarlavhalar normalize qilinmagan (rapidfuzz 3.x
   `process.extract` o'zi kichik harfga o'tkazmaydi). Natija: foydalanuvchiga
   "❌ topilmadi". Tuzatish: DB topganlarini filtrlamay faqat tartiblash,
   sarlavhalarni `normalize()` qilish, `fuzz.WRatio` ishlatish.
   → `service/search.py` (tuzatilgan).

2. **Obunasi tugagan user "Obunani uzaytirish" tugmasini bossa xato oladi** —
   `handlers/admin_subs.py:374`, `utils/sub_notifier.py:37`,
   `db/subscription_requests.py:279-287`, `handlers/subscription_requests.py:78`.
   Tugma `renewal` yuboradi, DB esa obunasiz user uchun `new` kutadi →
   `wrong_request_type` → "❌ So‘rov yaratilmadi". Tuzatish: turni tugmadan
   emas, DB'dagi haqiqiy obuna holatidan aniqlash.
   → `db/subscription_requests.py`, `service/subscription_request_service.py`,
   `handlers/subscription_requests.py` (tuzatilgan).

3. **Har qanday reply xabar "yutiladi"** — `handlers/admin.py:121`
   `@router.message(F.reply_to_message)` admin routerida, qidiruvdan oldin turadi.
   aiogram 3 da handler mos kelib `return` qilsa, xabar qayta ishlangan
   hisoblanadi → userlar reply qilib yozgan kino nomi umuman qidirilmaydi.
   Tuzatish: admin va broadcast rejimini filtrga ko'chirish.
   → `handlers/admin.py` (tuzatilgan).

## Muhim

4. **6 soatlik o'chirish restartda yo'qoladi** — `utils/copy.py:78`, `utils/ttl.py`.
   TTL faqat xotiradagi `asyncio` vazifada. Railway har deployda restart qiladi →
   yuborilgan kinolar chatda abadiy qoladi. Bundan tashqari `create_task`
   natijasiga havola saqlanmagan (GC bekor qilishi mumkin) — tuzatilgan
   `utils/copy.py`. To'liq yechim: `pending_deletes(chat_id, message_id,
   delete_at)` jadvali va har daqiqada o'chiradigan fon sikl (startda ham ishga
   tushadi). Eslatma: bot faqat 48 soatdan yosh xabarlarni o'chira oladi.

5. **Mini App API Railway'da ishlamaydi** — `requirements.txt`
   `fastapi` va `uvicorn` yo'q (`webapp/main.py` ularni import qiladi),
   `SQLAlchemy` esa umuman ishlatilmaydi. → `requirements.txt` (tuzatilgan).
   Bundan tashqari `miniapp/src/services/api.js` nisbiy `/api/...` yo'l ishlatadi,
   FastAPI esa `dist/` ni bermaydi va CORS yo'q. Ikkitadan birini tanlang:
   (a) `app.mount("/", StaticFiles(directory="miniapp/dist", html=True))` —
   bir domen; yoki (b) `VITE_API_URL` + `CORSMiddleware(allow_origins=[mini app
   domeni], allow_headers=["Authorization"])`.

6. **Broadcast flood limitga uchraydi** — `handlers/admin_broadcast.py:36-67`
   `TelegramRetryAfter` ushlanmaydi → xabar "yetmadi" deb sanaladi va yo'qoladi.
   → tuzatilgan (kutib qayta yuboradi, ~20 xabar/s).

7. **Qidiruv sekin va natija tartibi noto'g'ri** — `db/movies.py:280-468`
   `LIKE '%...%'` indekssiz → har so'rovda butun jadval skan. `DISTINCT ON`
   `channel_id, message_id` bo'yicha tartiblab keyin `LIMIT` qiladi → eng
   eski kinolar qaytadi, eng mosi emas. Fuzzy fallback faqat oxirgi 300 kinoni
   ko'radi (tuzatilganda 1000). Indekslar:
   ```sql
   CREATE EXTENSION IF NOT EXISTS pg_trgm;
   CREATE INDEX IF NOT EXISTS idx_movies_title_norm_trgm
       ON movies USING gin (title_norm gin_trgm_ops);
   CREATE INDEX IF NOT EXISTS idx_aliases_norm_trgm
       ON movie_aliases USING gin (alias_norm gin_trgm_ops);
   ```
   SQL'da `DISTINCT ON` ni ichki so'rovga olib, tashqarida
   `ORDER BY rank, created_at DESC LIMIT $n` qiling.

8. **Qidiruv guruhlarda ham ishlaydi** — `handlers/search.py:61`
   Bot guruhga qo'shilsa har xabarga javob beradi; anonim adminda
   `from_user` `None` → xato. Filtrga `F.chat.type == "private"` qo'shing.

9. **Mini App har 15 soniyada bazaga yozadi** — `miniapp/src/App.jsx:113`,
   `webapp/api/routes.py:46,59`. Har `/api/me` `upsert_user` +
   `INSERT/UPDATE ... FOR UPDATE` qiladi. Pollingni faqat `gate` holatida va
   30-60 s ga qiling; `get_user_request_status` ni faqat o'qiydigan qiling.
   `/api/movies/{id}/watch` da limit yo'q — bitta user botni ko'p xabarga
   majburlashi mumkin (masalan user boshiga 10 s da 1 ta).

## Kichik

- `config.py:28` — `ADMIN_IDS` env bo'lmasa kodga yozilgan 2 ta ID admin bo'ladi.
  Env bo'sh bo'lsa xato bergani xavfsizroq.
- `(channel_id, message_id);` — tasodifan yaratilgan fayl (psql chiqishi). U
  `movies` da 3 ta bir xil UNIQUE indeks borligini ko'rsatadi
  (`movies_channel_id_message_id_key`, `movies_channel_message_unique`,
  `uq_movies_channel_msg`) — ikkitasi ortiqcha, har yozuvni sekinlatadi.
  `idx_movies_search` (tsvector) hech qayerda ishlatilmaydi.
- Bo'sh/ishlatilmaydigan: `handlers/help.py`, `keyboards/*`, `utils/filters.py`,
  `utils/text.py`, `db_legacy_backup.py`, `tools/*` (SQLite uchun, eskirgan),
  `handlers/channel.py:18` `extract_title_and_aliases`,
  `handlers/access.py:27-61` (`_can_request`, `_LAST_REQ`, `create_access_request`,
  takroriy `make_admin_approve_kb`), `service/search.py:89-92` takroriy fallback,
  `utils/ttl.py:165` erishib bo'lmaydigan ikkinchi `except Exception`.
- `handlers/search.py:158,198,234` — yalang `except:`; `except Exception:` qiling.
- `handlers/admin.py` — admin bo'lmaganda callbacklar `call.answer()` siz qaytadi
  (tugma "aylanib" turadi); `admin_bc`, `admin_stats`, `admin_back` da ham yo'q.
- `handlers/channel.py` — `edited_channel_post` yo'q: kanalda caption tahrirlansa,
  bazadagi nom yangilanmaydi.
- `utils/post_parser.py:32-45` — `bot`, `kanal`, `kinolar`, `multik` so'zi bor
  har qanday satr "reklama" deb tashlanadi (masalan "Multik: Shrek").
- `db/migrations.py:533` — migratsiyada `pg_advisory_xact_lock` yo'q; deploy
  paytida ikki instance bir vaqtda ishlasa indeks yaratish to'qnashishi mumkin.
- `miniapp/src/components/MovieModal.jsx` — `trailer_url` havolasi `http(s)`
  ekanini tekshiring (`javascript:` ni rad eting).
- `webapp/main.py` — logging sozlanmagan; xatolar Railway logida ko'rinmasligi mumkin.

## Yaxshi tomonlari

- `webapp/auth.py` initData tekshiruvi to'g'ri: HMAC kaliti `WebAppData`,
  `hash` dan boshqa barcha maydonlar tartiblanadi, `compare_digest`, muddat va
  takroriy parametr tekshiruvi bor.
- Barcha SQL parametrlangan, `LIKE` escape qilingan — SQL injection topilmadi.
- Kodda token yoki parol yo'q, `.env` gitignore'da.
- Obuna tasdiqlash tranzaksiyada va `status = 'pending'` sharti bilan —
  ikki admin bir vaqtda bossa ham ikki marta berilmaydi.

## Eslatmadagi 7 ta ochiq xato (hammasi haqiqiy, hammasi tuzatildi)

1. **Katalogda takroriy kinolar** — qidiruv API `offset` ni e'tiborsiz qoldiradi,
   frontend esa 24 ta natija bo'lsa "Yana" ni ko'rsatib, xuddi shu sahifani
   qo'shadi. → `miniapp/src/App.jsx`: qidiruvda "Yana" yo'q, id bo'yicha takror
   olib tashlanadi.
2. **"Qayta urinish" ishlamaydi** — `setCatalogOffset(v => v)` qiymatni o'zgartirmaydi,
   effekt qayta ishlamaydi. → `catalogRetry` hisoblagichi.
3. **`/api/me` blok holatini buzadi** — `upsert_user` har chaqiruvda
   `is_bot_blocked = 0` qiladi. → `db/users.py:upsert_user_profile` (blokka
   tegmaydi), `webapp/api/routes.py`; polling faqat obuna kutilayotganda, 30 s.
4. **Cache'dan o'chirishda `channel_id` yo'q** — `handlers/search.py:238`. Ikki
   kanalda bir xil `message_id` bo'lsa, noto'g'ri kino ham o'chadi. → tuzatildi.
5. **Rad etish atomik emas** — `access_requests` va `subscription_request_limits`
   ikki tranzaksiyada. → `db/subscription_requests.py:reject_request_atomic`,
   `handlers/access.py`.
6. **Adminlarga xabar ketmasa ham 10 daqiqa kutish qoladi** → `clear_request_wait`,
   `handlers/subscription_requests.py`, `webapp/api/routes.py`.
7. **`wrong_request_type` ishlanmaydi** — yuqoridagi 2-band bilan tuzatilgan: tur
   endi DB'dagi obuna holatidan aniqlanadi, bu status umuman qaytmaydi.

Qo'shimcha: `/api/movies/{id}/watch` ga 10 soniyalik cheklov, qidiruv faqat
shaxsiy chatda. Deploy uchun: `DEPLOY.md`, `Dockerfile.api`, `.dockerignore`,
`webapp/main.py` (React build'ni beradi), `handlers/start.py` + `config.py`
(`WEBAPP_URL`).

## Keyin qo'shilgan tuzatishlar (bazaga oid)

- **6 soatlik o'chirish restartda yo'qolardi.** Endi har bir o'chirish `pending_deletes` jadvaliga yoziladi. Bot ishga tushganda va keyin har daqiqada vaqti kelganlarini o'chiradi. 48 soatdan eski xabarlar (Telegram baribir o'chirmaydi) navbatdan olib tashlanadi. Baza ishlamasa, eski usulda xotirada kutadi.
- **Qidiruv sekin va tartibsiz edi.** `pg_trgm` va `title_norm`/`alias_norm` uchun trigram GIN indekslari qo'shildi. Natijalar endi moslik bo'yicha tartiblanadi (avval aniqroq va qisqaroq nomlar, keyin yangilari), oldin esa `message_id` bo'yicha kesilardi.
- **Migratsiya:** faqat qo'shadi (`IF NOT EXISTS`), hech narsani o'chirmaydi. `pg_advisory_xact_lock` bilan ikki nusxa bir vaqtda migratsiya qilmaydi. `pg_trgm` yaratishga huquq bo'lmasa, bot baribir ishga tushadi, qidiruv indekssiz ishlaydi. Takroriy unique indekslarga tegilmadi.

## Ikkinchi tekshiruv (2026-12-14)

- **/grant yoki /extend ochiq so'rovni yopmasdi.** Admin qo'lda obuna bersa, so'rov "pending" qolardi; keyin eski xabardagi Approve bosilsa kunlar ikki marta qo'shilardi (7 + 7 = 14). Endi /grant va /extend ochiq so'rovni yopadi, cheklovlarni tozalaydi va adminlardagi tugmalarni olib tashlaydi.
- **Mini App qidiruvi imlo xatosini kechirmasdi.** Bot "avatr" ni topardi, Mini App esa "Kino topilmadi" derdi. Endi Mini App ham botdagi `find_top_movies` ni ishlatadi.
- **2-3 harfli qidiruv alias bo'yicha topilgan kinoni tashlab yuborardi** (masalan "It" aliasi bilan "Ono"). Endi DB qaysi nom yoki alias bo'yicha topganini qaytaradi va tekshiruv shunga qaraydi.
- **1 kunlik obuna berilgan zahoti "1 kun qoldi, uzaytirasizmi?" xabari ketardi.** Endi berish paytida tushib qolgan eslatmalar yuborilgan deb belgilanadi.

### /start matni va boshqa auditlar bo‘yicha tuzatishlar (2026-12-14)

- `/start`: ID satri olib tashlandi, foydalanuvchi ismi (HTML-escape qilingan) bilan salomlashadi; ruxsat bor/yo‘q holatlari uchun yangi matn.
- Admin callback'larida `callback.answer()` yetishmasdi (tugma "loading"da qolardi) — qo‘shildi.
- Broadcast rejimi 10 daqiqadan keyin o‘zi bekor bo‘ladi va `/cancel` bilan bekor qilinadi (oldin admin keyinroq tasodifan reply qilsa ham hammaga ketardi).
- Post parser: "Multik: Shrek 2" satri reklama deb tashlanib, kino nomi "Tili: O'zbek" bo‘lib qolardi; "Janri: Multik" ham yo‘qolardi. Maydon satrlariga so‘z-filtr endi qo‘llanmaydi.
- Mini App: `trailer_url` faqat http(s) bo‘lsa havola qilinadi (`javascript:` havolalar bloklandi).
- API: `_LAST_WATCH` lug‘ati 5000 yozuvdan oshsa eski yozuvlar tozalanadi.
- README: SQLAlchemy emas, asyncpg ishlatiladi.

### Siz tanlagan o‘zgarishlar (2026-12-14, 2–5-bandlar va menyu)

- Ban: `is_banned` endi qidiruv, Mini App va ruxsat so‘rashda tekshiriladi. Admin buyruqlari: `/ban ID`, `/unban ID`. Ban qilinganda ochiq so‘rov yopiladi va adminlardagi tugmalari olinadi. Ban qilingan foydalanuvchiga `/grant`/`/extend` qilinsa ogohlantirish chiqadi.
- Broadcast (`/admin` → Broadcast, `/post`, `/postobuna`, `/postbezobuna`) endi "📣 Yuborilsinmi?" tasdig‘ini so‘raydi (10 daqiqa amal qiladi, ikki marta bosilsa ham bir marta ketadi).
- Imlo xatoli qidiruv butun bazadan nomzod oladi (pg_trgm `%>`, chegara 0.3, 300 ta), keyin RapidFuzz 70% bilan saralaydi. pg_trgm bo‘lmasa yoki hech narsa topilmasa, eski usul (oxirgi 1000 kino).
- Kanalda post tahrirlansa (`edited_channel_post`), nom yangilanadi va shu postning aliaslari almashtiriladi; nom ajratilmasa, eski yozuvga tegilmaydi.
- "/" menyusi: hamma uchun /start, /obuna, /help; adminlarga qo‘shimcha admin buyruqlari. Bot tavsifi va qisqa tavsifi o‘zbekcha o‘rnatiladi (faqat farq qilsa). Yangi `/help` buyrug‘i.
