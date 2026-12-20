"""Serverless entrypoint для Vercel (FastAPI + Telegram Webhook + Neon PostgreSQL)."""

from src.api import create_app
from src.config import get_settings
from src.database import Database
from src.owner_db import OwnerDatabase

_settings = get_settings()
_db = Database(_settings.db_path, database_url=_settings.database_url)
_owner_db = OwnerDatabase(_settings.owner_db_path)
app = create_app(_settings, _db, owner_db=_owner_db)
