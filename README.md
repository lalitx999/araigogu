# Arai Go Gu (rebuild)

เว็บเรียนภาษากับ "พี่ริว" + ชุมชนโซเชียล สร้างใหม่ทั้งหมดจากโปรเจกต์ PHP เดิม

```
web/         Django 5.2 LTS  — auth, chat, community, admin, templates (เจ้าของ MySQL)
ai-service/  FastAPI         — /v1/chat, /v1/moderate, /v1/comment (stateless, ไม่ต่อ DB)
deploy/      Caddyfile (HTTPS)        scripts/  smoke.sh, backup.sh
docker-compose.yml       dev  (db + ai-service + web/runserver)
docker-compose.prod.yml  prod (db + ai-service + web/gunicorn + caddy; DB ไม่เปิดพอร์ต)
```

## กฎของโปรเจกต์

- **ดีไซน์**: โทนขาว ดำ เทา กระจกฝ้า (โหมดสว่าง/มืด/ตามระบบ) ใช้ไอคอน Bootstrap Icons เท่านั้น ห้ามใช้อิโมจิ
  - ทุกหน้าที่ต้องล็อกอินอยู่ในกรอบเดียวกับแชท (`templates/app/base.html` + `_sidebar.html`): เมนูซ้ายมีแชทใหม่ ชุมชน ความก้าวหน้า หัวข้อการเรียน ประวัติแชท และโปรไฟล์ด้านล่าง
  - สไตล์กลางอยู่ที่ `web/static/css/app.css` (โทเคนสี ปุ่ม แผง ฟอร์ม) ส่วนเฉพาะหน้าอยู่ที่ `web/static/css/pages/` (chat_app, progress, community, settings, auth, about)
  - หน้าเข้าสู่ระบบ/สมัคร/รีเซ็ตรหัส/429/404/500 ใช้ `accounts/auth_base.html`; หน้า About (`/about/`) เป็นหน้าแนะนำแยก
  - จุดที่เปลี่ยนจากของเดิมโดยตั้งใจ: ปิดช่องโหว่ XSS ในแชท, ตัวเลข "Trending" เป็นจำนวนโพสต์จริง, ตัดลิงก์ที่ไม่มีปลายทางออก (ปุ่มติดตามกับตัวเลขผู้ติดตามกลับมาแล้วในเฟส 4 เป็นระบบจริง)
- **ห้าม CDN**: Bootstrap 5.3.8 (เฉพาะ `bootstrap.min.css` กับ `bootstrap.bundle.min.js`), Bootstrap Icons 1.11.1, ฟอนต์ Kanit/Outfit/Inter/Noto Sans Thai และ qrcode-generator
  อยู่ใน `web/static/vendor/` และ `web/static/fonts/` ทั้งหมด บังคับด้วย CSP `default-src 'self'` (บล็อกทุก host ภายนอก) + เทสต์สแกนหา URL ภายนอก
  + เทสต์เรนเดอร์ทุกหน้าแล้วเช็คว่าไฟล์ `/static/...` ที่อ้างถึงมีจริง ข้อยกเว้นเดียวคือลิงก์บริจาค `tipme.in.th` (hyperlink + ข้อมูลใน QR ไม่ใช่ไฟล์ที่โหลดมาใช้)
  CSP อนุญาต inline script/style เพราะดีไซน์เดิมใช้ `onclick=""`, `<script>` และ `style=""` จำนวนมาก
- **แหล่งที่มาของไฟล์ในเครื่อง**: npm registry (bootstrap-icons 1.11.1, @fontsource/kanit 5.3.0, @fontsource-variable/outfit และ inter 5.3.0, qrcode-generator 1.4.4)
  และคัดลอกจากโปรเจกต์อื่นในเครื่องคุณ (Bootstrap 5.3.8 dist, Noto Sans Thai)
- **AJAX แบบเสริม** (`static/js/community.js`, ปิด JS แล้วฟอร์มยังทำงานปกติ): ไลก์/รีโพสต์/บุ๊กมาร์กไม่รีโหลดหน้า, ปุ่ม "โหลดเพิ่ม" ใน feed,
  คอมเมนต์พี่ริวถูกสร้างเบื้องหลังหลังโพสต์ (`POST /community/post/<id>/ryu/`) ผู้โพสต์ไม่ต้องรอ AI; ส่วนอื่นใช้ JS เดิมของแต่ละหน้า
- กฎเดิมที่คงไว้: โพสต์ได้วันละ 1 โพสต์, ตัวละคร A (พี่ริว) เลือกได้เฉพาะแอดมิน, โพสต์ที่ AI ขอให้แก้จะขึ้นหน้าต่าง "พี่ริวขอแนะนำ..." ใน feed

## รันบน localhost (ไม่ใช้ docker)

```bash
scripts/dev.sh setup     # ครั้งแรก: สร้าง .venv, ติดตั้ง, migrate (ใช้ SQLite ไม่ต้องตั้ง DB)
scripts/dev.sh           # เปิด ai-service (:8001) + web (:8000)  กด Ctrl+C หยุดทั้งคู่
scripts/dev.sh user      # สร้างแอดมิน
scripts/dev.sh test      # เทสต์ทั้งหมด
.venv/bin/ruff check .   # lint (ตั้งค่าที่ ruff.toml)
```

- เวอร์ชันไลบรารีล็อกตายตัวใน `web/requirements.txt` และ `ai-service/requirements.txt` (เครื่องมือ dev อยู่ใน `requirements-dev.txt`) จะอัปเกรดให้แก้เลขเวอร์ชันแล้วรันเทสต์
- CI (`.github/workflows/ci.yml`) รันทุก PR: ruff, เทสต์ ai-service, เทสต์ web บน MySQL 8.4, `check --deploy`, smoke test และ build Docker image ใช้ Python 3.12 ตรงกับ Docker

- เว็บ http://localhost:8000 · แอดมิน /admin/ · ai-service http://localhost:8001/health
- secret อ่านจาก `.env` (สุ่มใหม่ ไม่ได้ copy จากโปรเจกต์เดิม) ใส่คีย์ AI อย่างน้อยหนึ่งตัว (`GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`) เพื่อให้ AI ตอบจริง แชทข้อความใช้ Groq ก่อน รูปภาพใช้ Gemini; OpenAI ปิดไว้ (`DISABLED_PROVIDERS=openai`) จนกว่าจะตกลงใช้
  ถ้าเว้นว่าง: แชทแจ้งว่า AI ยังไม่พร้อม (ไม่บันทึกอะไร), โพสต์ลงได้แต่ติด `needs_review` ให้แอดมินตรวจ, ไม่มีคอมเมนต์พี่ริว
- ตรวจ end-to-end 17 ข้อ (ตอนเปิดเซิร์ฟเวอร์อยู่): `scripts/smoke.sh`
- ใช้ MySQL บน localhost แทน SQLite: `USE_MYSQL=1 scripts/dev.sh setup` (ต้อง `brew install mysql pkg-config` และสร้าง DB/user ตามหัวไฟล์ `scripts/dev.sh`)

## docker (ทางเลือก ไม่จำเป็นสำหรับ localhost)

`docker-compose.yml` = dev (db + ai-service + web) ใช้เมื่ออยากได้ MySQL ในคอนเทนเนอร์: `docker compose up --build`
ยังไม่เคยถูกทดสอบ

## Production

1. `cp .env.prod.example .env.prod` บนเซิร์ฟเวอร์ แล้วกรอกทุกค่า (โดเมนต้องชี้ DNS มาที่เครื่องก่อน)
2. `docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build`
   - web/ai-service จะไม่ยอมเริ่มถ้า `DJANGO_SECRET_KEY` หรือ `AI_INTERNAL_TOKEN` ยังเป็น `change-me` หรือสั้นเกินไป (สร้างด้วย `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`)
   - gunicorn ใช้ worker แบบ gthread (`web/gunicorn.conf.py`, ปรับด้วย `GUNICORN_WORKERS`/`GUNICORN_THREADS`) คนที่รอ AI ไม่ทำให้หน้าอื่นค้าง
   - รูปที่ผู้ใช้อัปโหลดเก็บใน volume `media_data` (ไม่หายตอน rebuild) และ Caddy เสิร์ฟ `/media/` เอง
   - **เซิร์ฟเวอร์ที่มี nginx ใช้พอร์ต 80/443 อยู่แล้ว (มีเว็บอื่น):** ไม่เปิด Caddy ใช้
     `docker compose -f docker-compose.prod.yml -f deploy/docker-compose.shared-nginx.yml --env-file .env.prod up -d --build`
     web ฟังแค่ `127.0.0.1:8040` รูปอัปโหลดอยู่ที่ `/srv/araigogu/media` แล้วเพิ่ม site จาก `deploy/nginx-araigogu.conf` + `certbot --nginx`
3. สำรองข้อมูล: `scripts/backup.sh` สำรองทั้งฐานข้อมูลและรูป (`media_data`) ตรวจว่าไฟล์สมบูรณ์ก่อนเก็บ เก็บอย่างละ 14 ชุดล่าสุด
   ใส่ cron รายวัน และตั้ง `BACKUP_REMOTE` (rclone) เพื่อส่งสำเนาออกนอกเครื่อง กู้คืนด้วย `scripts/restore.sh <db.sql.gz> [media.tar.gz]`
4. อีเมลลืมรหัสผ่านใช้ SMTP จาก `EMAIL_*` (ตอน dev พิมพ์ลง console)

## SEO, AI search และ PWA (แอป `web/public/`)

- เนื้อหาที่ให้ AI อ้างอิง (FAQ + คู่มือ) อยู่ที่ `public/content.py` ไฟล์เดียว ใช้สร้างหน้าเว็บ, JSON-LD, `sitemap.xml`, `llms.txt` และ `llms-full.txt`
  ตัวเลขสินค้า (จำนวนภาษา, โควตา) อ่านจาก settings จริง แก้เนื้อหาแล้วเปลี่ยน `CONTENT_UPDATED` ด้วย
- หน้า index ได้: `/`, `/about/`, `/faq/`, `/guides/...`, `/accounts/register/` ที่เหลือเป็น `noindex` (กำหนดใน `public/seo.py`)
- Schema: Organization, WebSite, WebApplication, FAQPage, Article, ItemList, BreadcrumbList
- `robots.txt` อนุญาต AI crawler (GPTBot, ClaudeBot, PerplexityBot ฯลฯ) อ่านเฉพาะหน้าสาธารณะ
- ตั้ง `SITE_URL` (prod ตั้งให้อัตโนมัติจาก `DOMAIN`) เพื่อให้ canonical, sitemap, og:image เป็นโดเมนจริง
- PWA: `/manifest.webmanifest`, `/sw.js` (แคชเฉพาะไฟล์ static + หน้า `/offline/`, ไม่แคชหน้าที่มีข้อมูลส่วนตัว), ปุ่มติดตั้งแอป, share target
- รูปไอคอน/OG สร้างจาก `img/Ryupro.png` (pixel art) เป็น webp/png ขนาดเล็กไว้ใน `static/img/` และ `static/img/icons/`

## การป้องกันค่าใช้จ่าย/การโจมตี

| ที่ | จำกัด |
|---|---|
| โพสต์ | 10/ชม./ผู้ใช้ (ตัดก่อนเรียก AI) |
| คอมเมนต์ | 30/ชม./ผู้ใช้ |
| คอมเมนต์พี่ริว | 20/ชม./ผู้ใช้ |
| แชท (แผนฟรี) | `AI_DAILY_CHAT_LIMIT` (10)/วัน และแนบรูป `FREE_DAILY_IMAGE_LIMIT` (1)/วัน, ไม่มีโหมดเจาะลึก |
| แชท (Lite / Plus / Pro) | 500 / 1,000 / 3,000 ข้อความ และ 10 / 60 / 200 รูป ต่อเดือนปฏิทิน, Lite ไม่มีโหมดเจาะลึก (`web/billing/plans.py`) |
| ส่งสลิป | 10/ชม./ผู้ใช้ (ทุกครั้งใช้โควตา EasySlip) |
| ทดลองใช้แชท (ไม่สมัคร) | `GUEST_DAILY_CHAT_LIMIT` (10)/วัน/เบราว์เซอร์ และ `GUEST_DAILY_IP_LIMIT` (40)/วัน/IP, ไม่แนบรูป, ใช้ Groq เท่านั้น |
| สมัครสมาชิก | 5/ชม./IP |
| ล็อกอินผิด | 10/15 นาที/IP |
| ขอรีเซ็ตรหัส | 5/ชม./IP |
| ai-service | เรียก AI provider พร้อมกันได้ 8 สาย |

| งบ AI ทั้งเว็บ | `AI_DAILY_TOKEN_BUDGET` tokens/วัน (prod ค่าเริ่มต้น 3,000,000) ผู้ทดลองใช้ถูกพักเมื่อถึง `AI_GUEST_BUDGET_SHARE` (50%) สมาชิกถูกพักที่ 100% โพสต์ไปรอแอดมินตรวจ ไม่มีคอมเมนต์พี่ริว |

- สมัครแล้วต้องกดลิงก์ยืนยันในอีเมลก่อน ระหว่างนั้นได้โควตาเท่าผู้ทดลองใช้ ใช้เพดานต่อ IP ร่วมกับผู้ทดลองใช้ และแนบรูปไม่ได้ (ส่งลิงก์ใหม่ได้ 3 ครั้ง/ชม.) บัญชีที่มีอยู่ก่อนถูกตั้งเป็นยืนยันแล้ว
- โควตาแชท (สมาชิก/ผู้ทดลองใช้) นับในตาราง `UsageCounter` จองก่อนเรียก AI ด้วย UPDATE แบบมีเงื่อนไขคำสั่งเดียว (ส่งพร้อมกันก็ไม่เกิน) และคืนให้ถ้า AI ล้ม ลบของเก่าด้วย `python manage.py prune_usage` (ใส่ cron วันละครั้ง)
- ชุมชน: ติดตามกันได้ (ฟีดแท็บ "กำลังติดตาม"), การแจ้งเตือนในเว็บเมื่อมีคนถูกใจ รีโพสต์ คอมเมนต์ ติดตาม หรือพี่ริวคอมเมนต์ (บุ๊กมาร์กไม่แจ้ง) ลบการแจ้งเตือนที่อ่านแล้วเกิน 90 วันด้วย `python manage.py prune_notifications` (ใส่ cron วันละครั้ง)
- จำนวน token ที่ใช้จริงต่อวัน/provider/model ดูได้ในแอดมิน หัวข้อ AI usage (ตั้ง `AI_PRICES_JSON` เพื่อให้ประมาณเป็นดอลลาร์)
- rate limit อื่น ๆ เก็บใน MySQL (DatabaseCache) ใช้ร่วมกันได้ทุก worker; หลัง proxy ต้องตั้ง `DJANGO_BEHIND_PROXY=1` เพื่อใช้ IP จริง

## แพ็กเกจและการชำระเงิน (แอป `web/billing/`)

- หน้า `/billing/` แสดงแผนฟรี, Lite (99 บาท/เดือน, 990/ปี), Plus (149/เดือน, 1,490/ปี) และ Pro (349/เดือน, 3,490/ปี) จ่ายครั้งเดียว ไม่ตัดเงินอัตโนมัติ
- จ่ายโดยโอนเข้าบัญชีใน `PAYMENT_*` แล้วแนบสลิป ระบบส่งรูปให้ EasySlip v2 (`EASYSLIP_API_KEY`) อ่าน แล้วตรวจเองอีกชั้นก่อนเปิดแพ็กเกจ:
  โอนเข้าบัญชีเรา (เลขบัญชีที่ธนาคารโชว์ต้องตรงกันทุกหลักและรหัสธนาคาร), ยอดไม่น้อยกว่าราคา, สลิปไม่เก่ากว่า `SLIP_MAX_AGE_HOURS` (24), และ `transRef` ไม่เคยใช้
- สลิปที่ไม่ผ่านถูกบันทึกเป็น "ไม่ผ่าน" ไม่เก็บ `transRef` (ใช้สลิปเดิมกับแพ็กเกจที่ถูกต้องได้) ไม่เก็บรูปสลิป เก็บแค่คำตอบของ EasySlip ไว้ดูตอนมีข้อโต้แย้ง
- ซื้อแพ็กเกจเดิมซ้ำ = ต่อเวลา, อัปเกรดเริ่มทันที, ซื้อแพ็กเกจที่ต่ำกว่าระหว่างที่แพ็กเกจสูงกว่ายังไม่หมด = เริ่มหลังแพ็กเกจนั้นหมด
- แอดมินให้แพ็กเกจเองได้ที่ admin > Subscriptions (เช่น ลูกค้าโอนแล้วระบบตรวจไม่ผ่านเพราะสลิปเก่า)
- ไม่มี `EASYSLIP_API_KEY`: หน้าชำระเงินบอกให้ยังไม่โอน ไม่รับสลิป
- ชำระสำเร็จ: ส่งใบเสร็จทางอีเมล (ลิงก์ใช้ `SITE_URL`) และแจ้งเตือนในเว็บ ส่งอีเมลไม่ได้ก็ไม่กระทบการเปิดแพ็กเกจ
- แพ็กเกจไม่ต่ออายุเอง: `python manage.py remind_renewals` (ใส่ cron วันละครั้ง) เตือนทางอีเมลและในเว็บ 3 วันก่อนหมด ครั้งเดียวต่อรอบ ไม่เตือนถ้าจ่ายรอบถัดไปไว้แล้ว

## ตรวจสุขภาพระบบ (monitoring)
| ใช้ทำอะไร | ที่ไหน |
|---|---|
| uptime monitor ภายนอก (UptimeRobot, Better Stack ฯลฯ) | `https://โดเมน/healthz/full` ได้ 200 เมื่อ DB และ AI ตอบได้ ได้ 503 เมื่อ DB ล่ม, ai-service ติดต่อไม่ได้ หรือ provider ล้มทุกตัว ตั้งให้เช็คทุก 1–5 นาทีและแจ้งเตือนเมื่อไม่ใช่ 200 |
| healthcheck ของ Docker | `/healthz` เช็คแค่ DB (ห้ามขึ้นกับ AI ไม่อย่างนั้น AI ล่มจะทำให้ Docker restart เว็บที่ปกติดี) |
| provider ไหนใช้ได้ | ai-service `/health` (ภายในเท่านั้น): `docker compose exec web python -c "import httpx;print(httpx.get('http://ai-service:8001/health').text)"` สถานะดูจากการเรียกจริง ไม่ยิงทดสอบ (เสียเงิน) ล้มติดกัน 3 ครั้ง = `failing` |
| error ทั้งสอง service | ตั้ง `SENTRY_DSN` (Sentry หรือ GlitchTip ที่ติดตั้งเอง) ไม่ส่งข้อความแชท, body ของ request, ตัวแปรในโค้ด หรือข้อมูลผู้ใช้ |
| ตามหนึ่ง request ข้าม service | ทุก response มี `X-Request-ID` (Caddy สร้าง) log ของ web และ ai-service เป็น JSON บรรทัดละรายการ มี `request_id` เดียวกัน: `docker compose logs web ai-service \| grep <id>` |

log ของ web บันทึก route pattern (`/accounts/verify/<uidb64>/<token>/`) แทน path จริง เพราะลิงก์ยืนยันอีเมลและรีเซ็ตรหัสมี token อยู่ใน path ตอน dev ใช้ `LOG_FORMAT=text` (ค่าเริ่มต้นเมื่อ `DJANGO_DEBUG=1`)

## ยังไม่ได้ทำ (ตั้งใจ)

- ย้ายข้อมูลผู้ใช้/แชทเดิม (ต้องมี hasher รองรับ `$2y$`)
- ข้อจำกัดบน MySQL: "คอมเมนต์พี่ริวหนึ่งอันต่อโพสต์" บังคับด้วยโค้ด ไม่ใช่ unique index (MySQL ไม่รองรับ conditional index)
