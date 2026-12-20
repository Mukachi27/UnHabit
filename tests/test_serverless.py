"""Тесты serverless-режима (Vercel): DatabaseFSMStorage, webhook, cron и автоконфиг."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from src.api import create_app
from src.bot_storage import DatabaseFSMStorage
from src.config import Settings, get_settings
from src.database import Database


def test_database_fsm_storage_persistence(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "fsm.db")
        await db.init()

        s1 = DatabaseFSMStorage(db)
        key = StorageKey(bot_id=100, chat_id=200, user_id=300)

        assert await s1.get_state(key) is None
        assert await s1.get_data(key) == {}

        await s1.set_state(key, "OnboardingStates:name")
        await s1.set_data(key, {"name": "Алиса", "habit_key": "nails"})

        # Новый экземпляр хранилища (имитация serverless cold start) видит те же данные
        s2 = DatabaseFSMStorage(db)
        assert await s2.get_state(key) == "OnboardingStates:name"
        assert await s2.get_data(key) == {"name": "Алиса", "habit_key": "nails"}

        await s2.set_state(key, None)
        assert await s2.get_state(key) is None
        # data сохраняется отдельно от state, как в стандартном BaseStorage aiogram
        assert await s2.get_data(key) == {"name": "Алиса", "habit_key": "nails"}

    asyncio.run(_run())


def test_vercel_config_and_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "unhabit-demo.vercel.app")
    monkeypatch.setenv("WEBAPP_URL", "")
    monkeypatch.delenv("OWNER_DB_PATH", raising=False)
    monkeypatch.setenv("BOT_TOKEN", "12345:TEST_TOKEN")
    monkeypatch.setenv("ADMIN_TOKEN", "adm-secret-xyz")
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("CRON_SECRET", raising=False)

    s = get_settings()
    assert s.webapp_url == "https://unhabit-demo.vercel.app"
    assert str(s.owner_db_path) == "/tmp/owner_db.sqlite"
    assert len(s.webhook_secret) == 32
    assert s.cron_secret == "adm-secret-xyz"

    import api.index as entry

    assert entry.app is not None


def test_webhook_and_cron_security(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "srv.db")
        settings = Settings(
            bot_token="123456:TEST_TOKEN_WEBHOOK",
            webapp_url="https://unhabit-test.vercel.app",
            host="127.0.0.1",
            port=8797,
            db_path=tmp_path / "srv.db",
            allow_browser_demo=False,
            web_dir=Path(__file__).resolve().parent.parent / "src" / "web",
            owner_db_path=tmp_path / "owner.sqlite",
            admin_tg_ids=(819051985,),
            admin_token="adm-tok-123",
            webhook_secret="wh-sec-456",
            cron_secret="cron-sec-789",
        )
        app = create_app(settings, db)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Webhook без секрета / с неверным секретом → 403
            r1 = await client.post("/api/telegram/webhook", json={"update_id": 1})
            assert r1.status_code == 403
            r2 = await client.post(
                "/api/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                json={"update_id": 1},
            )
            assert r2.status_code == 403

            # Webhook с правильным секретом и пустым update_id → 200
            r3 = await client.post(
                "/api/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wh-sec-456"},
                json={"update_id": 1},
            )
            assert r3.status_code == 200
            assert r3.json() == {"ok": True}

            # Cron без секрета → 401
            c1 = await client.get("/api/cron/reminders")
            assert c1.status_code == 401

            # Cron с правильным секретом (пользователей нет → sent=0, в сеть не ходит)
            c2 = await client.get("/api/cron/reminders?secret=cron-sec-789")
            assert c2.status_code == 200
            assert c2.json() == {"ok": True, "checked": 0, "sent": 0, "skipped": 0}

    asyncio.run(_run())
