# Бесплатный деплой UnHabit 24/7 (0 ₽, БЕЗ карты и домена)

Связка из трёх полностью бесплатных сервисов без привязки банковской карты:
- **Neon.tech (Free)** — облачная база PostgreSQL (500 МБ). Данные сохраняются навсегда.
- **Vercel Hobby (Free)** — хостинг FastAPI + Telegram Mini App + Webhook с готовым бесплатным HTTPS-доменом `https://<проект>.vercel.app`.
- **cron-job.org (Free)** — раз в 15 минут вызывает `/api/cron/reminders` для отправки ежедневных напоминаний.

---

## Шаг 1. База PostgreSQL на Neon.tech (готово)
Если база уже создана, используйте вашу строку подключения `postgresql://neondb_owner:...@...-pooler...neon.tech/neondb?sslmode=require&channel_binding=require` как **`DATABASE_URL`**.

---

## Шаг 2. Запуск на Vercel Hobby (2 минуты, БЕЗ карты)
1. Зайдите на **https://vercel.com** → **Sign Up** → выберите план **Hobby** и войдите через **GitHub** (карту не просит).
2. Нажмите **Add New… → Project** → выберите репозиторий **`Mukachi27/UnHabit`** → **Import**.
3. В разделе **Environment Variables** добавьте 5 переменных:
   - **`BOT_TOKEN`** — токен вашего бота от `@BotFather`
   - **`DATABASE_URL`** — строка подключения из Neon
   - **`ADMIN_TG_IDS`** — ваш Telegram ID (`819051985` для `@mukach1`)
   - **`ADMIN_TOKEN`** — пароль для входа в `/admin` из браузера (и он же защитит cron)
   - **`ALLOW_BROWSER_DEMO`** — `false`
4. Нажмите **Deploy** и подождите ~1 минуту. Вы получите адрес `https://<ваш-проект>.vercel.app`.
5. Откройте `https://<ваш-проект>.vercel.app/admin` → войдите по `ADMIN_TOKEN` → вкладка **«Аналитика»** → нажмите **«Подключить Webhook бота»**.
   - Бот автоматически перейдёт на Webhook и обновит кнопку меню Mini App на ваш постоянный HTTPS-адрес!
   - Все шаги анкеты и отметки сохраняются в PostgreSQL (`bot_fsm_states`), поэтому ничего не теряется между запросами.

---

## Шаг 3. Ежедневные напоминания через cron-job.org (1 минута)
1. Зарегистрируйтесь бесплатно на **https://cron-job.org** (карта не нужна).
2. Нажмите **Create Cronjob**:
   - Title: `UnHabit reminders`
   - URL: `https://<ваш-проект>.vercel.app/api/cron/reminders?secret=<ваш_ADMIN_TOKEN>`
   - Execution schedule: **Every 15 minutes**
3. Нажмите **Create**.

Готово! Бот, Mini App, напоминания и база владельца работают **24/7 за 0 ₽**.

---

## Альтернативные варианты
- **Свой VPS / Docker:** см. [README.md](../README.md) (`docker compose up -d --build`).
- **Render.com:** файл `render.yaml` оставлен в репозитории на случай, если решите использовать Render позже.
