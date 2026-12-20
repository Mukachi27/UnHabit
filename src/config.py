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


def _parse_int_tuple(value: str | None) -> tuple[int, ...]:
    if not value:
        return ()
    result: list[int] = []
    for part in value.split(","):
        clean = part.strip()
        if not clean:
            continue
        try:
            result.append(int(clean))
        except ValueError:
            continue
    return tuple(result)


def normalize_database_url(raw_url: str | None) -> str:
    url = (raw_url or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str
    host: str
    port: int
    db_path: Path
    allow_browser_demo: bool
    web_dir: Path
    owner_db_path: Path = BASE_DIR / "data" / "owner_db.sqlite"
    admin_tg_ids: tuple[int, ...] = ()
    admin_token: str = ""
    database_url: str = ""


def get_settings() -> Settings:
    raw_db = os.getenv("DB_PATH", str(BASE_DIR / "data" / "unhabit.db"))
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    raw_owner_db = os.getenv("OWNER_DB_PATH", str(BASE_DIR / "data" / "owner_db.sqlite"))
    owner_db_path = Path(raw_owner_db)
    if not owner_db_path.is_absolute():
        owner_db_path = (BASE_DIR / owner_db_path).resolve()

    space_host = os.getenv("SPACE_HOST", "").strip()
    hf_url = f"https://{space_host}" if space_host else ""
    webapp_url = (
        os.getenv("WEBAPP_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        or hf_url
        or "https://unhabit.edlsss.claude-hub.ru"
    ).rstrip("/")

    default_port = "7860" if os.getenv("SPACE_ID") else "8766"
    port = int(os.getenv("PORT", "").strip() or default_port)

    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        webapp_url=webapp_url,
        host=os.getenv("HOST", "0.0.0.0").strip(),
        port=port,
        db_path=db_path,
        allow_browser_demo=_to_bool(os.getenv("ALLOW_BROWSER_DEMO"), default=True),
        web_dir=Path(__file__).resolve().parent / "web",
        owner_db_path=owner_db_path,
        admin_tg_ids=_parse_int_tuple(os.getenv("ADMIN_TG_IDS")),
        admin_token=os.getenv("ADMIN_TOKEN", "").strip(),
        database_url=normalize_database_url(os.getenv("DATABASE_URL")),
    )
