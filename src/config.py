"""Конфигурация приложения из переменных окружения."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str
    host: str
    port: int
    db_path: Path
    allow_browser_demo: bool
    web_dir: Path


def get_settings() -> Settings:
    raw_db = os.getenv("DB_PATH", str(BASE_DIR / "data" / "unhabit.db"))
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        webapp_url=os.getenv("WEBAPP_URL", "https://unhabit.edlsss.claude-hub.ru").strip().rstrip("/"),
        host=os.getenv("HOST", "0.0.0.0").strip(),
        port=int(os.getenv("PORT", "8766")),
        db_path=db_path,
        allow_browser_demo=_to_bool(os.getenv("ALLOW_BROWSER_DEMO"), default=True),
        web_dir=Path(__file__).resolve().parent / "web",
    )
