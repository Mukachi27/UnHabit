"""Тесты PostgreSQL-совместимости, нормализации конфига и кэша напоминаний."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from src.config import get_settings, normalize_database_url
from src.database import SCHEMA_STATEMENTS_POSTGRES, Database, adapt_sql


def test_adapt_sql_and_postgres_schema() -> None:
    sql = "SELECT * FROM users WHERE tg_id = ? AND onboarded = ?"
    assert adapt_sql(sql, is_postgres=False) == sql
    assert adapt_sql(sql, is_postgres=True) == "SELECT * FROM users WHERE tg_id = %s AND onboarded = %s"

    joined = "\n".join(SCHEMA_STATEMENTS_POSTGRES)
    assert "tg_id BIGINT" in joined
    assert "id BIGSERIAL PRIMARY KEY" in joined
    assert "AUTOINCREMENT" not in joined.upper()
    assert "INSERT OR IGNORE" not in joined.upper()
    assert "CREATE INDEX IF NOT EXISTS idx_checkins_user_date" in joined
    assert "CREATE INDEX IF NOT EXISTS idx_penalties_user_status" in joined


def test_config_normalization_and_render_url(monkeypatch: pytest.MonkeyPatch) -> None:
    assert normalize_database_url("postgres://user:pass@host/db") == "postgresql://user:pass@host/db"
    assert normalize_database_url("postgresql://user:pass@host/db") == "postgresql://user:pass@host/db"
    assert normalize_database_url("") == ""

    monkeypatch.setenv("DATABASE_URL", "postgres://neon_user:secret@ep-test.neon.tech/unhabit")
    monkeypatch.setenv("WEBAPP_URL", "")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://unhabit-test.onrender.com/")
    settings = get_settings()
    assert settings.database_url == "postgresql://neon_user:secret@ep-test.neon.tech/unhabit"
    assert settings.webapp_url == "https://unhabit-test.onrender.com"

    # Проверка авто-настроек для Hugging Face Spaces
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "")
    monkeypatch.setenv("SPACE_ID", "Mukachi27/UnHabit")
    monkeypatch.setenv("SPACE_HOST", "mukachi27-unhabit.hf.space")
    monkeypatch.delenv("PORT", raising=False)
    hf_settings = get_settings()
    assert hf_settings.port == 7860
    assert hf_settings.webapp_url == "https://mukachi27-unhabit.hf.space"


def test_reminder_cache_avoids_repeated_db_queries(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "cache.db")
        await db.init()

        await db.get_or_create_user(1001, username="u1", first_name="Иван")
        await db.update_user(
            1001,
            {"onboarded": True, "reminder_enabled": True, "reminder_time": "21:00"},
        )

        # Считаем реальные обращения к get_users_for_reminder
        orig = db.get_users_for_reminder
        calls = 0

        async def spy():
            nonlocal calls
            calls += 1
            return await orig()

        db.get_users_for_reminder = spy  # type: ignore[method-assign]

        first = await db.get_users_for_reminder_cached()
        second = await db.get_users_for_reminder_cached()
        third = await db.get_users_for_reminder_cached()
        assert calls == 1
        assert len(first) == 1
        assert len(second) == 1
        assert len(third) == 1

        # mark_reminded обновляет кэш на месте без повторного SELECT
        await db.mark_reminded(1001, "2026-12-20")
        after_mark = await db.get_users_for_reminder_cached()
        assert calls == 1
        assert after_mark[0]["last_reminded_date"] == "2026-12-20"

        # update_user сбрасывает кэш → следующий вызов читает свежие данные
        await db.update_user(1001, {"reminder_time": "22:30"})
        after_update = await db.get_users_for_reminder_cached()
        assert calls == 2
        assert after_update[0]["reminder_time"] == "22:30"

    asyncio.run(_run())
