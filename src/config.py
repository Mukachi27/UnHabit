"""Конфигурация приложения из переменных окружения."""

from __future__ import annotations

import hashlib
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


def _ensure_https(url: str) -> str:
    clean = url.strip().rstrip("/")
    if not clean:
        return ""
    if clean.startswith("http://") or clean.startswith("https://"):
        return clean
    return f"https://{clean}"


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
    webhook_secret: str = ""
    cron_secret: str = ""


def get_settings() -> Settings:
    is_vercel = bool(os.getenv("VERCEL"))
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    admin_token = os.getenv("ADMIN_TOKEN", "").strip()

    raw_db = os.getenv("DB_PATH", str(Path("/tmp/unhabit.db") if is_vercel else BASE_DIR / "data" / "unhabit.db"))
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    default_owner_path = Path("/tmp/owner_db.sqlite") if is_vercel else BASE_DIR / "data" / "owner_db.sqlite"
    raw_owner_db = os.getenv("OWNER_DB_PATH", "").strip()
    if raw_owner_db:
        owner_db_path = Path(raw_owner_db)
        if not owner_db_path.is_absolute():
            owner_db_path = (BASE_DIR / owner_db_path).resolve()
    else:
        owner_db_path = default_owner_path

    space_host = os.getenv("SPACE_HOST", "").strip()
    hf_url = _ensure_https(space_host) if space_host else ""
    vercel_prod = _ensure_https(os.getenv("VERCEL_PROJECT_PRODUCTION_URL", ""))
    vercel_url = _ensure_https(os.getenv("VERCEL_URL", ""))
    webapp_url = (
        _ensure_https(os.getenv("WEBAPP_URL", ""))
        or _ensure_https(os.getenv("RENDER_EXTERNAL_URL", ""))
        or vercel_prod
        or vercel_url
        or hf_url
        or "https://unhabit.edlsss.claude-hub.ru"
    ).rstrip("/")

    default_port = "7860" if os.getenv("SPACE_ID") else "8766"
    port = int(os.getenv("PORT", "").strip() or default_port)

    webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip()
    if not webhook_secret and bot_token:
        webhook_secret = hashlib.sha256(f"unhabit-wh:{bot_token}".encode("utf-8")).hexdigest()[:32]

    cron_secret = os.getenv("CRON_SECRET", "").strip() or admin_token

    return Settings(
        bot_token=bot_token,
        webapp_url=webapp_url,
        host=os.getenv("HOST", "0.0.0.0").strip(),
        port=port,
        db_path=db_path,
        allow_browser_demo=_to_bool(os.getenv("ALLOW_BROWSER_DEMO"), default=True),
        web_dir=Path(__file__).resolve().parent / "web",
        owner_db_path=owner_db_path,
        admin_tg_ids=_parse_int_tuple(os.getenv("ADMIN_TG_IDS")),
        admin_token=admin_token,
        database_url=normalize_database_url(os.getenv("DATABASE_URL")),
        webhook_secret=webhook_secret,
        cron_secret=cron_secret,
    )
