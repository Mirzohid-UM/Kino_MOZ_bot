# Mini App'ni Railway'ga chiqarish (reja, hech narsa o'zgartirilmagan)

## Holat
- Bot service va Postgres **alohida** Railway projectlarda. Demak bot bazaga
  public URL (`*.proxy.rlwy.net`) orqali ulanadi, private network emas.
- Public proxy orqali trafik **egress** sifatida hisoblanadi (pul turadi).
  Uzoq muddatda Postgres'ni bot projectiga ko'chirish arzonroq, lekin bu
  ma'lumot ko'chirishni talab qiladi — shoshilmang.
- asyncpg standart `sslmode=prefer` bilan ishlaydi. Agar ulanish xatosi
  bo'lsa, `DATABASE_URL` oxiriga `?sslmode=require` qo'shib ko'ring.

## API service (bot projectida yangi service)
1. Xuddi shu GitHub repo, Root Directory: bot bilan bir xil (repo ildizi).
2. Variables:
   - `RAILWAY_DOCKERFILE_PATH=Dockerfile.api`
   - `DATABASE_URL`, `BOT_TOKEN`, `CHANNEL_ID`, `ADMIN_IDS` — bot service'dagi
     qiymatlarning o'zi (Railway reference: `${{<bot service nomi>.DATABASE_URL}}`
     kabi; qiymatlarni chatga yozmang).
3. Start command: Dockerfile ichida
   `uvicorn webapp.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'`
   (Railpack bilan qilinsa ham shu buyruq).
4. Healthcheck Path: `/health`.
5. Settings → Networking → Generate Domain → `https://....up.railway.app`.
6. Brauzerda `https://<domen>/health` → `{"status":"ok"}` chiqishi kerak.

## Bot service
1. `WEBAPP_URL=https://<API domeni>` qo'shing → /start da «🎬 Kino katalogi»
   tugmasi chiqadi (bo'sh bo'lsa tugma ko'rinmaydi, bot buzilmaydi).
2. Start command'dan `python scripts/migrate_sqlite.py &&` ni olib tashlash
   xavfsiz: skript faqat lokal `movies.db` (SQLite) bilan ishlaydi, Postgres'ga
   umuman tegmaydi. Railway'da `movies.db` yo'q (`*.db` gitignore'da), shuning
   uchun u hozir har safar "Table not found" deb chiqib ketyapti. Yangi buyruq:
   `python bot.py`.
3. Yangi kodni deploy qilishdan oldin `requirements.txt` yangilanganini tekshiring
   (bot uchun fastapi kerak emas, lekin zarar ham qilmaydi).

## Tekshirish tartibi
1. API service deploy → `/health` ok.
2. Bot'ga `WEBAPP_URL` → redeploy → `/start` → tugma → Mini App Telegram ichida ochiladi.
3. Obunali va obunasiz akkaunt bilan: katalog, qidiruv, "Telegram orqali ko'rish".
