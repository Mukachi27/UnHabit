"""Персистентное FSM-хранилище aiogram поверх Database (SQLite или PostgreSQL)."""

from __future__ import annotations

from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey

from .database import Database


def _make_key(key: StorageKey) -> str:
    return f"{key.bot_id}:{key.chat_id}:{key.user_id}"


class DatabaseFSMStorage(BaseStorage):
    """Сохраняет шаги анкеты и отметки в таблице bot_fsm_states (переживает serverless cold start)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        raw_state = state.state if isinstance(state, State) else state
        await self.db.set_fsm_state(_make_key(key), raw_state)

    async def get_state(self, key: StorageKey) -> str | None:
        return await self.db.get_fsm_state(_make_key(key))

    async def set_data(self, key: StorageKey, data: dict[str, Any]) -> None:
        await self.db.set_fsm_data(_make_key(key), dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        return await self.db.get_fsm_data(_make_key(key))

    async def close(self) -> None:
        return None
