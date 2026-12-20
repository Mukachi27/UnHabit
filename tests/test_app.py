"""Автотесты для auth, stats и FastAPI REST API UnHabit."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest

from src.api import create_app
from src.auth import AuthError, make_demo_user, verify_telegram_init_data
from src.config import Settings
from src.database import Database
from src.stats import compute_stats


def _build_signed_init_data(bot_token: str, user: dict, auth_date: int | None = None) -> str:
    payload = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{k}={payload[k]}" for k in sorted(payload.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    payload["hash"] = sig
    return urlencode(payload)


def test_verify_init_data_valid_and_invalid() -> None:
    token = "123456:TEST_TOKEN_XYZ"
    user = {"id": 987654, "first_name": "Иван", "username": "ivan_test"}
    signed = _build_signed_init_data(token, user)
    parsed = verify_telegram_init_data(signed, token)
    assert parsed.tg_id == 987654
    assert parsed.username == "ivan_test"
    assert parsed.is_demo is False

    # Подделка подписи
    with pytest.raises(AuthError):
        verify_telegram_init_data(signed + "a", token)

    # Устаревший auth_date
    old = _build_signed_init_data(token, user, auth_date=int(time.time()) - 90000)
    with pytest.raises(AuthError):
        verify_telegram_init_data(old, token)

    # Демо-пользователь всегда с отрицательным id
    demo = make_demo_user("browser-session-1")
    assert demo.tg_id < 0
    assert demo.is_demo is True


def test_compute_stats_streaks_and_triggers() -> None:
    checkins = [
        {"date": "2026-12-15", "status": "clean", "mood": 4, "trigger": ""},
        {"date": "2026-12-16", "status": "clean", "mood": 5, "trigger": ""},
        {"date": "2026-12-17", "status": "relapse", "mood": 2, "trigger": "Стресс"},
        {"date": "2026-12-18", "status": "clean", "mood": 3, "trigger": ""},
        {"date": "2026-12-19", "status": "clean", "mood": 4, "trigger": ""},
    ]
    # Если 20-е ещё не отмечено, серия считается от 19-го (2 дня)
    s1 = compute_stats(checkins, "2026-12-20")
    assert s1["current_streak"] == 2
    assert s1["best_streak"] == 2
    assert s1["total_clean"] == 4
    assert s1["total_relapses"] == 1
    assert s1["clean_rate"] == 80
    assert s1["top_triggers"][0] == {"name": "Стресс", "count": 1}

    # Если 20-е отмечено как clean → серия 3 и новый рекорд 3
    checkins.append({"date": "2026-12-20", "status": "clean", "mood": 5, "trigger": ""})
    s2 = compute_stats(checkins, "2026-12-20")
    assert s2["current_streak"] == 3
    assert s2["best_streak"] == 3


def test_api_full_flow(tmp_path: Path) -> None:
    async def _run() -> None:
        token = "123456:TEST_API_TOKEN"
        db = Database(tmp_path / "test.db")
        await db.init()
        settings = Settings(
            bot_token=token,
            webapp_url="https://unhabit.example.com",
            host="127.0.0.1",
            port=8799,
            db_path=tmp_path / "test.db",
            allow_browser_demo=True,
            web_dir=Path(__file__).resolve().parent.parent / "src" / "web",
        )
        app = create_app(settings, db)
        signed = _build_signed_init_data(token, {"id": 424242, "first_name": "Аня", "username": "anya"})
        tg_headers = {"X-Telegram-Init-Data": signed}

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.get("/health")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"

            # Проверка, что плохая подпись даёт 401 и нельзя подменить tg_id
            bad = await client.get("/api/bootstrap", headers={"X-Telegram-Init-Data": "user=%7B%22id%22%3A1%7D&hash=bad"})
            assert bad.status_code == 401

            # Telegram пользователь не может вызвать /api/demo/seed
            forb = await client.post("/api/demo/seed", headers=tg_headers)
            assert forb.status_code == 403

            # Анкета
            ob = await client.post(
                "/api/onboarding",
                headers=tg_headers,
                json={
                    "name": "Аня",
                    "age": 24,
                    "habit_key": "smoking",
                    "habit_duration": "2 – 5 лет",
                    "motivation": "Свободно дышать",
                    "penalty_mode": "tasks",
                    "penalty_categories": ["sport"],
                    "reminder_enabled": True,
                    "reminder_time": "21:00",
                    "tz_offset": 3,
                },
            )
            assert ob.status_code == 200
            boot = ob.json()
            assert boot["user"]["onboarded"] is True
            assert boot["user"]["habit_name"] == "Курение и вейп"
            today_str = boot["today"]

            # Отметка срыва → создаётся штраф
            rel = await client.post(
                "/api/checkins",
                headers=tg_headers,
                json={
                    "date": today_str,
                    "status": "relapse",
                    "mood": 2,
                    "craving": 5,
                    "trigger": "Стресс",
                    "tags": ["Был стресс"],
                    "note": "Сложный вечер",
                },
            )
            assert rel.status_code == 200
            rel_data = rel.json()
            assert rel_data["created_penalty"] is not None
            pen_id = rel_data["created_penalty"]["id"]

            # Выполнение штрафа
            done = await client.post(
                f"/api/penalties/{pen_id}/complete",
                headers=tg_headers,
                json={"completion_note": "Сделано!"},
            )
            assert done.status_code == 200
            assert done.json()["penalty"]["status"] == "completed"
            assert len(done.json()["pending_penalties"]) == 0

            # Календарь за текущий месяц
            y, m, _ = map(int, today_str.split("-"))
            cal = await client.get(f"/api/calendar/{y}/{m}", headers=tg_headers)
            assert cal.status_code == 200
            assert cal.json()["summary"]["relapse_days"] == 1

            # Демо-сессия может наполнять демо-данные
            demo_headers = {"X-Demo-Session": "pytest-demo-key"}
            seeded = await client.post("/api/demo/seed", headers=demo_headers)
            assert seeded.status_code == 200
            s_boot = seeded.json()
            assert s_boot["is_demo"] is True
            assert s_boot["user"]["tg_id"] < 0
            assert s_boot["stats"]["total_clean"] == 18
            assert s_boot["stats"]["total_relapses"] == 2
            assert len(s_boot["pending_penalties"]) == 1

            # Переключение закладки
            bm = await client.post("/api/bookmarks/craving_2", headers=tg_headers)
            assert bm.status_code == 200
            assert bm.json()["bookmarked"] is True

    asyncio.run(_run())
