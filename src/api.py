"""FastAPI REST API и раздача Telegram Mini App для UnHabit."""

from __future__ import annotations

import calendar
import hmac
import os
import re
from collections import Counter
from datetime import date, timedelta
from typing import Any, Literal

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import AdminActor, AuthError, AuthUser, resolve_auth_user, verify_admin_access
from .bot import configure_bot_menu, create_bot_and_dispatcher, run_reminders_once
from .config import Settings
from .content import (
    ADVICE_CATEGORIES,
    ADVICE_LIBRARY,
    DAY_TAGS,
    HABIT_DURATIONS,
    HABIT_NAMES,
    HABIT_PRESETS,
    MILESTONES,
    MOOD_LEVELS,
    PENALTY_CATEGORIES,
    PENALTY_MODES,
    TRIGGERS,
    pick_daily_advice,
)
from .database import Database
from .owner_db import (
    OwnerDatabase,
    build_csv_bytes,
    build_xlsx_bytes,
    enrich_users_with_stats,
)
from .stats import compute_month_summary, compute_stats, user_today

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class OnboardingPayload(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    age: int | None = Field(default=None, ge=12, le=100)
    habit_key: str = Field(default="custom", max_length=40)
    habit_name: str = Field(default="", max_length=80)
    habit_duration: str = Field(default="", max_length=60)
    motivation: str = Field(default="", max_length=500)
    penalty_mode: Literal["tasks", "custom", "lives"] = "tasks"
    penalty_categories: list[str] = Field(default_factory=lambda: ["sport", "order", "mindfulness"])
    custom_penalty: str = Field(default="", max_length=240)
    reminder_enabled: bool = True
    reminder_time: str = "21:00"
    tz_offset: int = Field(default=3, ge=-12, le=14)


class ProfilePatchPayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    age: int | None = Field(default=None, ge=12, le=100)
    habit_key: str | None = Field(default=None, max_length=40)
    habit_name: str | None = Field(default=None, max_length=80)
    habit_duration: str | None = Field(default=None, max_length=60)
    motivation: str | None = Field(default=None, max_length=500)
    penalty_mode: Literal["tasks", "custom", "lives"] | None = None
    penalty_categories: list[str] | None = None
    custom_penalty: str | None = Field(default=None, max_length=240)
    reminder_enabled: bool | None = None
    reminder_time: str | None = None
    tz_offset: int | None = Field(default=None, ge=-12, le=14)
    theme_pref: Literal["auto", "light", "dark"] | None = None


class CheckinPayload(BaseModel):
    date: str | None = None
    status: Literal["clean", "relapse"]
    mood: int = Field(ge=1, le=5)
    craving: int = Field(default=1, ge=1, le=5)
    note: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list)
    trigger: str = Field(default="", max_length=100)


class PenaltyCompletePayload(BaseModel):
    completion_note: str = Field(default="", max_length=400)


class ResetPayload(BaseModel):
    full_reset: bool = False


def _validate_time(value: str) -> str:
    clean = value.strip()
    if not TIME_RE.match(clean):
        raise HTTPException(status_code=400, detail="Время напоминания должно быть в формате ЧЧ:ММ")
    return clean


def _validate_checkin_date(raw_date: str | None, today_str: str) -> str:
    if not raw_date:
        return today_str
    try:
        target = date.fromisoformat(raw_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный формат даты") from exc

    today_d = date.fromisoformat(today_str)
    if target > today_d:
        raise HTTPException(status_code=400, detail="Нельзя отмечать будущие дни")
    if (today_d - target).days > 7:
        raise HTTPException(status_code=400, detail="Можно редактировать только последние 7 дней")
    return target.isoformat()


def create_app(
    settings: Settings,
    db: Database,
    owner_db: OwnerDatabase | None = None,
) -> FastAPI:
    app = FastAPI(title="UnHabit API", version="1.0.0", docs_url=None, redoc_url=None)
    owner_database = owner_db or OwnerDatabase(settings.owner_db_path)
    # На Vercel serverless не запускаем фоновый sync (owner_db.sqlite собирается по запросу экспорта)
    if not os.getenv("VERCEL") and not db.has_on_real_change():
        db.set_on_real_change(lambda: owner_database.sync_from_main(db))  # type: ignore[arg-type,return-value]

    @app.middleware("http")
    async def ensure_db_middleware(request: Request, call_next):
        if not request.url.path.startswith("/static") and request.url.path != "/health":
            await db.ensure_initialized()
        return await call_next(request)

    async def get_admin(
        x_telegram_init_data: str | None = Header(default=None, alias="X-Telegram-Init-Data"),
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> AdminActor:
        try:
            return verify_admin_access(
                init_data=x_telegram_init_data,
                admin_token_header=x_admin_token,
                bot_token=settings.bot_token,
                admin_tg_ids=settings.admin_tg_ids,
                admin_token=settings.admin_token,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    async def get_auth_user(
        x_telegram_init_data: str | None = Header(default=None, alias="X-Telegram-Init-Data"),
        x_demo_session: str | None = Header(default=None, alias="X-Demo-Session"),
    ) -> AuthUser:
        try:
            return resolve_auth_user(
                init_data=x_telegram_init_data,
                demo_session=x_demo_session,
                bot_token=settings.bot_token,
                allow_browser_demo=settings.allow_browser_demo,
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    def _presets_payload() -> dict[str, Any]:
        return {
            "habits": HABIT_PRESETS,
            "durations": HABIT_DURATIONS,
            "moods": MOOD_LEVELS,
            "triggers": TRIGGERS,
            "day_tags": DAY_TAGS,
            "penalty_modes": PENALTY_MODES,
            "penalty_categories": PENALTY_CATEGORIES,
            "advice_categories": ADVICE_CATEGORIES,
            "milestones": MILESTONES,
        }

    async def _build_bootstrap(auth_user: AuthUser) -> dict[str, Any]:
        user = await db.get_or_create_user(
            auth_user.tg_id,
            username=auth_user.username,
            first_name=auth_user.first_name,
        )
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkins = await db.get_checkins(auth_user.tg_id)
        stats = compute_stats(checkins, today_str)
        today_checkin = next((c for c in checkins if c["date"] == today_str), None)
        last_checkin = checkins[-1] if checkins else None
        pending_penalties = await db.get_pending_penalties(auth_user.tg_id)
        bookmarks = await db.get_bookmarks(auth_user.tg_id)
        daily_advice = pick_daily_advice(user, stats["current_streak"], last_checkin, today_str)

        return {
            "user": user,
            "is_demo": auth_user.is_demo,
            "today": today_str,
            "today_checkin": today_checkin,
            "stats": stats,
            "pending_penalties": pending_penalties,
            "daily_advice": daily_advice,
            "bookmarks": bookmarks,
            "presets": _presets_payload(),
        }

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "bot": "UnHabit"}

    # --- Telegram Webhook и Serverless Cron (для бесплатного хостинга на Vercel) ---
    @app.post("/api/telegram/webhook")
    async def api_telegram_webhook(
        request: Request,
        x_secret: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
    ) -> dict[str, Any]:
        if not settings.bot_token:
            raise HTTPException(status_code=503, detail="BOT_TOKEN не настроен")
        if not settings.webhook_secret or not x_secret or not hmac.compare_digest(x_secret, settings.webhook_secret):
            raise HTTPException(status_code=403, detail="Неверный secret token webhook")

        update_dict = await request.json()
        await db.ensure_initialized()
        bot, dp = create_bot_and_dispatcher(
            settings.bot_token,
            settings.webapp_url,
            db,
            admin_tg_ids=settings.admin_tg_ids,
            owner_db=owner_database,
        )
        try:
            await dp.feed_raw_update(bot, update_dict)
        finally:
            await bot.session.close()
        return {"ok": True}

    @app.api_route("/api/cron/reminders", methods=["GET", "POST"])
    async def api_cron_reminders(
        secret: str | None = Query(default=None),
        x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
    ) -> dict[str, Any]:
        expected = settings.cron_secret or settings.admin_token
        provided = (x_cron_secret or secret or "").strip()
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail="Неверный ключ cron")
        if not settings.bot_token:
            raise HTTPException(status_code=503, detail="BOT_TOKEN не настроен")

        await db.ensure_initialized()
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        try:
            summary = await run_reminders_once(
                bot,
                db,
                settings.webapp_url,
                window_minutes=30,
                use_cache=False,
            )
        finally:
            await bot.session.close()
        return {"ok": True, **summary}

    @app.post("/api/admin/setup-webhook")
    async def api_admin_setup_webhook(
        request: Request,
        _actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        if not settings.bot_token:
            raise HTTPException(status_code=503, detail="BOT_TOKEN не настроен")

        req_base = str(request.base_url).rstrip("/")
        # На Vercel/HTTPS предпочитаем актуальный хост запроса, если он публичный HTTPS
        if req_base.startswith("https://"):
            base_url = req_base
        else:
            base_url = settings.webapp_url
        if not base_url.startswith("https://"):
            raise HTTPException(status_code=400, detail="Для Telegram Webhook требуется публичный HTTPS-адрес")

        webhook_url = f"{base_url}/api/telegram/webhook"
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        try:
            await bot.set_webhook(
                url=webhook_url,
                secret_token=settings.webhook_secret,
                drop_pending_updates=False,
            )
            await configure_bot_menu(bot, base_url)
        finally:
            await bot.session.close()
        return {"ok": True, "webhook_url": webhook_url, "webapp_url": base_url}

    @app.get("/api/bootstrap")
    async def api_bootstrap(auth_user: AuthUser = Depends(get_auth_user)) -> dict[str, Any]:
        return await _build_bootstrap(auth_user)

    @app.post("/api/onboarding")
    async def api_onboarding(
        payload: OnboardingPayload,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        reminder_time = _validate_time(payload.reminder_time)
        habit_key = payload.habit_key if payload.habit_key in HABIT_NAMES else "custom"
        habit_name = payload.habit_name.strip() or HABIT_NAMES.get(habit_key, "Вредная привычка")
        if habit_key == "custom" and not payload.habit_name.strip():
            habit_name = "Моя привычка"
        cats = [c for c in payload.penalty_categories if c in {"sport", "order", "mindfulness"}]
        if not cats:
            cats = ["sport", "order", "mindfulness"]

        if payload.penalty_mode == "custom" and not payload.custom_penalty.strip():
            raise HTTPException(status_code=400, detail="Опишите своё обещание или выберите другой режим наказания")

        await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        await db.update_user(
            auth_user.tg_id,
            {
                "name": payload.name.strip(),
                "age": payload.age,
                "habit_key": habit_key,
                "habit_name": habit_name,
                "habit_duration": payload.habit_duration.strip(),
                "motivation": payload.motivation.strip(),
                "penalty_mode": payload.penalty_mode,
                "penalty_categories": cats,
                "custom_penalty": payload.custom_penalty.strip(),
                "reminder_enabled": payload.reminder_enabled,
                "reminder_time": reminder_time,
                "tz_offset": payload.tz_offset,
                "onboarded": True,
            },
        )
        return await _build_bootstrap(auth_user)

    @app.patch("/api/profile")
    async def api_profile_patch(
        payload: ProfilePatchPayload,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        data = payload.model_dump(exclude_unset=True)

        if "reminder_time" in data and data["reminder_time"] is not None:
            updates["reminder_time"] = _validate_time(data["reminder_time"])
        if "name" in data and data["name"] is not None:
            updates["name"] = data["name"].strip()
        if "age" in data:
            updates["age"] = data["age"]
        if "habit_key" in data and data["habit_key"] is not None:
            hk = data["habit_key"] if data["habit_key"] in HABIT_NAMES else "custom"
            updates["habit_key"] = hk
            if "habit_name" not in data or not (data["habit_name"] or "").strip():
                if hk != "custom":
                    updates["habit_name"] = HABIT_NAMES[hk]
        if "habit_name" in data and data["habit_name"] is not None and data["habit_name"].strip():
            updates["habit_name"] = data["habit_name"].strip()
        if "habit_duration" in data and data["habit_duration"] is not None:
            updates["habit_duration"] = data["habit_duration"].strip()
        if "motivation" in data and data["motivation"] is not None:
            updates["motivation"] = data["motivation"].strip()
        if "penalty_mode" in data and data["penalty_mode"] is not None:
            updates["penalty_mode"] = data["penalty_mode"]
        if "penalty_categories" in data and data["penalty_categories"] is not None:
            cats = [c for c in data["penalty_categories"] if c in {"sport", "order", "mindfulness"}]
            updates["penalty_categories"] = cats or ["sport", "order", "mindfulness"]
        if "custom_penalty" in data and data["custom_penalty"] is not None:
            updates["custom_penalty"] = data["custom_penalty"].strip()
        if "reminder_enabled" in data and data["reminder_enabled"] is not None:
            updates["reminder_enabled"] = data["reminder_enabled"]
        if "tz_offset" in data and data["tz_offset"] is not None:
            updates["tz_offset"] = data["tz_offset"]
        if "theme_pref" in data and data["theme_pref"] is not None:
            updates["theme_pref"] = data["theme_pref"]

        await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        await db.update_user(auth_user.tg_id, updates)
        return await _build_bootstrap(auth_user)

    @app.post("/api/checkins")
    async def api_upsert_checkin(
        payload: CheckinPayload,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        user = await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkin_date = _validate_checkin_date(payload.date, today_str)

        clean_tags = [str(t).strip()[:40] for t in payload.tags if str(t).strip()][:8]
        saved, created_penalty = await db.upsert_checkin(
            tg_id=auth_user.tg_id,
            checkin_date=checkin_date,
            status=payload.status,
            mood=payload.mood,
            craving=payload.craving,
            note=payload.note,
            tags=clean_tags,
            trigger=payload.trigger,
        )

        refreshed_user = await db.get_or_create_user(auth_user.tg_id)
        checkins = await db.get_checkins(auth_user.tg_id)
        stats = compute_stats(checkins, today_str)
        pending_penalties = await db.get_pending_penalties(auth_user.tg_id)
        daily_advice = pick_daily_advice(refreshed_user, stats["current_streak"], saved, today_str)

        return {
            "checkin": saved,
            "created_penalty": created_penalty,
            "stats": stats,
            "user": refreshed_user,
            "pending_penalties": pending_penalties,
            "daily_advice": daily_advice,
        }

    @app.get("/api/calendar/{year}/{month}")
    async def api_calendar(
        year: int,
        month: int,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        if year < 2020 or year > 2100 or month < 1 or month > 12:
            raise HTTPException(status_code=400, detail="Некорректный год или месяц")

        user = await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        days_in_month = calendar.monthrange(year, month)[1]
        first_weekday = date(year, month, 1).weekday()  # 0 = Пн, 6 = Вс

        checkins = await db.get_month_checkins(auth_user.tg_id, year, month)
        penalties = await db.get_month_penalties(auth_user.tg_id, year, month)
        summary = compute_month_summary(checkins)

        return {
            "year": year,
            "month": month,
            "today": today_str,
            "days_in_month": days_in_month,
            "first_weekday": first_weekday,
            "checkins": checkins,
            "penalties": penalties,
            "summary": summary,
        }

    @app.get("/api/penalties")
    async def api_penalties(auth_user: AuthUser = Depends(get_auth_user)) -> dict[str, Any]:
        await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        items = await db.get_all_penalties(auth_user.tg_id)
        return {"penalties": items}

    @app.post("/api/penalties/{penalty_id}/complete")
    async def api_complete_penalty(
        penalty_id: int,
        payload: PenaltyCompletePayload,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        updated = await db.complete_penalty(
            auth_user.tg_id,
            penalty_id,
            completion_note=payload.completion_note,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Наказание не найдено")
        pending = await db.get_pending_penalties(auth_user.tg_id)
        return {"penalty": updated, "pending_penalties": pending}

    @app.get("/api/advice")
    async def api_advice(auth_user: AuthUser = Depends(get_auth_user)) -> dict[str, Any]:
        user = await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkins = await db.get_checkins(auth_user.tg_id)
        stats = compute_stats(checkins, today_str)
        last_checkin = checkins[-1] if checkins else None
        daily = pick_daily_advice(user, stats["current_streak"], last_checkin, today_str)
        bookmarks = await db.get_bookmarks(auth_user.tg_id)
        bookmark_set = set(bookmarks)
        habit_key = user.get("habit_key") or "custom"

        items: list[dict[str, Any]] = []
        for entry in ADVICE_LIBRARY:
            # Сортируем совет для конкретной привычки пользователя наверх
            items.append(
                {
                    **entry,
                    "bookmarked": entry["id"] in bookmark_set,
                    "is_for_user_habit": entry.get("habit_key") == habit_key,
                }
            )
        items.sort(key=lambda x: (0 if x["is_for_user_habit"] else 1, 0 if x["bookmarked"] else 1))

        return {
            "daily_advice": daily,
            "categories": ADVICE_CATEGORIES,
            "bookmarks": bookmarks,
            "items": items,
        }

    @app.post("/api/bookmarks/{advice_id}")
    async def api_toggle_bookmark(
        advice_id: str,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        valid_ids = {a["id"] for a in ADVICE_LIBRARY}
        if advice_id not in valid_ids:
            raise HTTPException(status_code=404, detail="Совет не найден")
        await db.get_or_create_user(auth_user.tg_id, auth_user.username, auth_user.first_name)
        bookmarked = await db.toggle_bookmark(auth_user.tg_id, advice_id)
        bookmarks = await db.get_bookmarks(auth_user.tg_id)
        return {"advice_id": advice_id, "bookmarked": bookmarked, "bookmarks": bookmarks}

    @app.post("/api/demo/seed")
    async def api_demo_seed(auth_user: AuthUser = Depends(get_auth_user)) -> dict[str, Any]:
        if not auth_user.is_demo or auth_user.tg_id >= 0:
            raise HTTPException(status_code=403, detail="Демо-данные доступны только в браузерном предпросмотре")
        await db.seed_demo_data(auth_user.tg_id)
        return await _build_bootstrap(auth_user)

    @app.get("/api/export")
    async def api_export(auth_user: AuthUser = Depends(get_auth_user)) -> JSONResponse:
        data = await db.export_user_data(auth_user.tg_id)
        return JSONResponse(
            content=data,
            headers={"Content-Disposition": 'attachment; filename="unhabit-export.json"'},
        )

    @app.post("/api/reset")
    async def api_reset(
        payload: ResetPayload,
        auth_user: AuthUser = Depends(get_auth_user),
    ) -> dict[str, Any]:
        await db.reset_user_progress(auth_user.tg_id, full_reset=payload.full_reset)
        return await _build_bootstrap(auth_user)

    # --- База данных и панель владельца (/admin) ---
    @app.get("/api/admin/overview")
    async def api_admin_overview(
        include_demo: bool = Query(default=False),
        actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        users = await db.get_all_users(include_demo=include_demo)
        checkins = await db.get_all_checkins_admin(include_demo=include_demo, limit=100000)
        penalties = await db.get_all_penalties_admin(include_demo=include_demo, limit=100000)
        today_str = user_today(3)

        total_clean = sum(1 for c in checkins if c["status"] == "clean")
        total_relapses = sum(1 for c in checkins if c["status"] == "relapse")
        total_ci = len(checkins)
        clean_rate = round((total_clean / total_ci) * 100) if total_ci > 0 else 0
        moods = [int(c["mood"]) for c in checkins if c.get("mood") in (1, 2, 3, 4, 5)]
        avg_mood = round(sum(moods) / len(moods), 1) if moods else None
        active_today = len({c["tg_id"] for c in checkins if c["date"] == today_str})
        pending_count = sum(1 for p in penalties if p["status"] == "pending")

        habits_counter: Counter[str] = Counter()
        for u in users:
            hname = (u.get("habit_name") or "").strip() or "Не указана"
            habits_counter[hname] += 1

        trig_counter: Counter[str] = Counter()
        for c in checkins:
            trig = (c.get("trigger") or "").strip()
            if trig and c["status"] == "relapse":
                trig_counter[trig] += 1

        file_info = owner_database.get_file_info()
        return {
            "actor": {"via": actor.via, "tg_id": actor.tg_id, "username": actor.username},
            "today": today_str,
            "kpis": {
                "total_users": len(users),
                "onboarded_users": sum(1 for u in users if u.get("onboarded")),
                "active_today": active_today,
                "total_checkins": total_ci,
                "total_clean": total_clean,
                "total_relapses": total_relapses,
                "clean_rate": clean_rate,
                "avg_mood": avg_mood,
                "pending_penalties": pending_count,
            },
            "owner_db": file_info,
            "habits_breakdown": [
                {"name": name, "count": cnt} for name, cnt in habits_counter.most_common(8)
            ],
            "top_triggers": [
                {"name": name, "count": cnt} for name, cnt in trig_counter.most_common(6)
            ],
            "recent_checkins": checkins[:15],
        }

    @app.get("/api/admin/users")
    async def api_admin_users(
        search: str = Query(default=""),
        filter: str = Query(default="all"),
        include_demo: bool = Query(default=False),
        _actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        users = await db.get_all_users(include_demo=include_demo)
        checkins = await db.get_all_checkins_admin(include_demo=include_demo, limit=100000)
        penalties = await db.get_all_penalties_admin(include_demo=include_demo, limit=100000)
        enriched = enrich_users_with_stats(users, checkins, penalties)

        q = search.strip().lower()
        if q:
            enriched = [
                u
                for u in enriched
                if q in str(u.get("name") or "").lower()
                or q in str(u.get("username") or "").lower()
                or q in str(u.get("habit_name") or "").lower()
                or q in str(u["tg_id"])
            ]

        if filter == "onboarded":
            enriched = [u for u in enriched if u.get("onboarded")]
        elif filter == "pending_penalty":
            enriched = [u for u in enriched if int(u.get("active_penalties") or 0) > 0]
        elif filter == "has_relapses":
            enriched = [u for u in enriched if int(u.get("total_relapses") or 0) > 0]

        return {"users": enriched, "total": len(enriched)}

    @app.get("/api/admin/users/{tg_id}")
    async def api_admin_user_detail(
        tg_id: int,
        _actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        user = await db.get_user(tg_id)
        if user is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        checkins = await db.get_checkins(tg_id)
        penalties = await db.get_all_penalties(tg_id)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        stats = compute_stats(checkins, user_today(tz))
        return {
            "user": {**user, "is_demo": tg_id < 0},
            "stats": stats,
            "checkins": list(reversed(checkins)),
            "penalties": penalties,
        }

    @app.get("/api/admin/checkins")
    async def api_admin_checkins(
        tg_id: int | None = Query(default=None),
        status: str = Query(default="all"),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        q: str = Query(default=""),
        include_demo: bool = Query(default=False),
        limit: int = Query(default=150, ge=1, le=2000),
        _actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        items = await db.get_all_checkins_admin(
            include_demo=include_demo,
            tg_id=tg_id,
            status=status if status in ("clean", "relapse") else None,
            date_from=date_from or None,
            date_to=date_to or None,
            q=q,
            limit=limit,
        )
        return {"checkins": items, "total": len(items)}

    @app.get("/api/admin/penalties")
    async def api_admin_penalties(
        status: str = Query(default="all"),
        include_demo: bool = Query(default=False),
        limit: int = Query(default=200, ge=1, le=2000),
        _actor: AdminActor = Depends(get_admin),
    ) -> dict[str, Any]:
        items = await db.get_all_penalties_admin(
            include_demo=include_demo,
            status=status if status in ("pending", "completed") else None,
            limit=limit,
        )
        return {"penalties": items, "total": len(items)}

    @app.post("/api/admin/sync")
    async def api_admin_sync(_actor: AdminActor = Depends(get_admin)) -> dict[str, Any]:
        info = await owner_database.sync_from_main(db)
        return {"ok": True, "owner_db": info}

    @app.get("/api/admin/export/sqlite")
    async def api_admin_export_sqlite(_actor: AdminActor = Depends(get_admin)) -> FileResponse:
        await owner_database.sync_from_main(db)
        return FileResponse(
            path=owner_database.owner_db_path,
            media_type="application/x-sqlite3",
            filename="unhabit-owner-db.sqlite",
        )

    @app.get("/api/admin/export/xlsx")
    async def api_admin_export_xlsx(
        include_demo: bool = Query(default=False),
        _actor: AdminActor = Depends(get_admin),
    ) -> Response:
        await owner_database.sync_from_main(db)
        users = await db.get_all_users(include_demo=include_demo)
        checkins = await db.get_all_checkins_admin(include_demo=include_demo, limit=100000)
        penalties = await db.get_all_penalties_admin(include_demo=include_demo, limit=100000)
        enriched = enrich_users_with_stats(users, checkins, penalties)
        raw = build_xlsx_bytes(enriched, checkins, penalties)
        return Response(
            content=raw,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="unhabit-owner-report.xlsx"'},
        )

    @app.get("/api/admin/export/csv")
    async def api_admin_export_csv(
        table: Literal["users", "checkins", "penalties"] = Query(default="checkins"),
        include_demo: bool = Query(default=False),
        _actor: AdminActor = Depends(get_admin),
    ) -> Response:
        users = await db.get_all_users(include_demo=include_demo)
        checkins = await db.get_all_checkins_admin(include_demo=include_demo, limit=100000)
        penalties = await db.get_all_penalties_admin(include_demo=include_demo, limit=100000)
        enriched = enrich_users_with_stats(users, checkins, penalties)
        raw = build_csv_bytes(table, enriched, checkins, penalties)
        return Response(
            content=raw,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="unhabit-{table}.csv"'},
        )

    # Статика фронтенда
    static_dir = settings.web_dir
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/admin")
    async def admin_page() -> FileResponse:
        admin_path = settings.web_dir / "admin.html"
        if not admin_path.exists():
            raise HTTPException(status_code=404, detail="admin.html не найден")
        return FileResponse(admin_path)

    @app.get("/")
    async def index() -> FileResponse:
        index_path = settings.web_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="index.html не найден")
        return FileResponse(index_path)

    return app
