# Бесплатный деплой UnHabit 24/7 (0 ₽, без карты и домена)

Связка из трёх бесплатных сервисов:
- **Neon.tech (Free)** — облачная база PostgreSQL (500 МБ). Данные сохраняются навсегда и не сбрасываются при перезапусках.
- **Render.com (Free)** — запускает Docker-контейнер прямо из вашего GitHub и даёт бесплатный HTTPS-адрес `https://<имя>.onrender.com`.
- **UptimeRobot (Free)** — раз в 5 минут проверяет `/health`, чтобы бесплатный контейнер на Render не засыпал.

> Примечание: если из РФ какой-то из этих сайтов открывается медленно или просит вход, включите VPN на время регистрации. Сам Telegram-бот на серверах Render работает круглосуточно без VPN.

---

## Шаг 1. База PostgreSQL на Neon.tech (2 минуты)
1. Зайдите на **https://neon.tech** → нажмите **Sign Up** → войдите через **GitHub** (карта не нужна).
2. Нажмите **Create project**:
   - Имя: `unhabit`
   - Регион: любой европейский (например, `AWS Europe (Frankfurt)` или `Ireland`).
3. После создания нажмите **Connect** (или скопируйте строку подключения в разделе *Connection details* — вид `postgresql://neondb_owner:...@...-pooler.../neondb?sslmode=require`).
4. Сохраните эту строку — она понадобится как **`DATABASE_URL`** на следующем шаге.

*(Экономия лимита Neon: фоновый планировщик напоминаний хранит расписание в памяти и не будит базу каждые 30 секунд.)*

---

## Шаг 2. Запуск бота и Mini App на Render.com (3 минуты)
> [!IMPORTANT]
> Один и тот же `BOT_TOKEN` нельзя запускать сразу на двух серверах — Telegram будет обрывать polling. Перед запуском на Render зайдите в `@BotFather` → `/mybots` → выберите бота → **API Token** → **Revoke current token** и скопируйте новый токен.

1. Зайдите на **https://render.com** → **Get Started for Free** → войдите через **GitHub** (карта не нужна).
2. Нажмите **New +** → **Blueprint**.
3. Подключите репозиторий **`Mukachi27/UnHabit`** (Render сам найдёт файл `render.yaml`).
4. Заполните 4 переменные окружения:
   - **`BOT_TOKEN`** — новый токен от `@BotFather`
   - **`DATABASE_URL`** — строка подключения из Neon.tech (Шаг 1)
   - **`ADMIN_TG_IDS`** — ваш Telegram ID (`819051985` для `@mukach1`)
   - **`ADMIN_TOKEN`** — любой длинный пароль для входа в `/admin` из браузера
5. Нажмите **Apply** и подождите 2–4 минуты, пока соберётся Docker-образ.
   - `WEBAPP_URL` указывать не нужно — приложение автоматически подхватит свой адрес из `RENDER_EXTERNAL_URL` и само настроит кнопку меню бота.
6. Когда статус станет **Live**, скопируйте выданный HTTPS-адрес (например, `https://unhabit-xxxx.onrender.com`).

---

## Шаг 3. Не даём контейнеру засыпать через UptimeRobot (1 минута)
Бесплатный Render усыпляет сервис после 15 минут без HTTP-запросов.
1. Зайдите на **https://uptimerobot.com** → бесплатная регистрация.
2. Нажмите **+ Add New Monitor**:
   - Monitor Type: **HTTP(s)**
   - Friendly Name: `UnHabit`
   - URL: `https://<ваш-адрес>.onrender.com/health`
   - Monitoring Interval: **5 minutes**
3. Нажмите **Create Monitor**.

---

## Проверка работы
1. Откройте `https://<ваш-адрес>.onrender.com/health` → должно показать `{"status":"ok","bot":"UnHabit"}`.
2. Напишите боту `@UnHabit_ai` команду `/start` — откроется Mini App уже на постоянном бесплатном сервере 24/7.
3. Отправьте `/admin` боту или откройте `https://<ваш-адрес>.onrender.com/admin` — там база владельца с выгрузками `.sqlite`, `.xlsx` и `.csv` (они всегда строятся по актуальным данным из PostgreSQL).

## Обновление кода в будущем
Любой `git push` в ветку `main` на GitHub **автоматически пересоберёт и обновит** бот на Render (данные в Neon PostgreSQL полностью сохраняются).

## Переезд на платный VPS позже
Когда решите перейти на собственный VPS, достаточно поднять [docker-compose.yml](../docker-compose.yml) и указать тот же `DATABASE_URL` из Neon (или перейти на локальный SQLite, очистив `DATABASE_URL`).
