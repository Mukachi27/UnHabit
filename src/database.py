"""Асинхронная работа с базой данных: локальный SQLite (aiosqlite) или облачный PostgreSQL (psycopg)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from .config import normalize_database_url
from .content import HABIT_NAMES, pick_penalty_for_user
from .stats import user_today

logger = logging.getLogger("unhabit.db")

SCHEMA_SQL_SQLITE = """
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    name TEXT DEFAULT '',
    age INTEGER,
    habit_key TEXT DEFAULT 'custom',
    habit_name TEXT DEFAULT '',
    habit_duration TEXT DEFAULT '',
    motivation TEXT DEFAULT '',
    penalty_mode TEXT DEFAULT 'tasks',
    penalty_categories TEXT DEFAULT '["sport","order","mindfulness"]',
    custom_penalty TEXT DEFAULT '',
    lives_left INTEGER DEFAULT 3,
    lives_reset_month TEXT DEFAULT '',
    reminder_enabled INTEGER DEFAULT 1,
    reminder_time TEXT DEFAULT '21:00',
    tz_offset INTEGER DEFAULT 3,
    theme_pref TEXT DEFAULT 'auto',
    onboarded INTEGER DEFAULT 0,
    last_reminded_date TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS checkins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('clean', 'relapse')),
    mood INTEGER NOT NULL CHECK(mood BETWEEN 1 AND 5),
    craving INTEGER DEFAULT 1 CHECK(craving BETWEEN 1 AND 5),
    note TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    trigger TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '',
    UNIQUE(tg_id, date),
    FOREIGN KEY(tg_id) REFERENCES users(tg_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS penalties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    checkin_date TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    category TEXT DEFAULT 'sport',
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'completed')),
    completion_note TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    completed_at TEXT DEFAULT '',
    FOREIGN KEY(tg_id) REFERENCES users(tg_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bookmarks (
    tg_id INTEGER NOT NULL,
    advice_id TEXT NOT NULL,
    created_at TEXT DEFAULT '',
    PRIMARY KEY (tg_id, advice_id),
    FOREIGN KEY(tg_id) REFERENCES users(tg_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bot_fsm_states (
    fsm_key TEXT PRIMARY KEY,
    state TEXT,
    data TEXT DEFAULT '{}',
    updated_at TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_checkins_user_date ON checkins(tg_id, date);
CREATE INDEX IF NOT EXISTS idx_penalties_user_status ON penalties(tg_id, status);
"""

SCHEMA_STATEMENTS_POSTGRES: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS users (
        tg_id BIGINT PRIMARY KEY,
        username TEXT DEFAULT '',
        name TEXT DEFAULT '',
        age INTEGER,
        habit_key TEXT DEFAULT 'custom',
        habit_name TEXT DEFAULT '',
        habit_duration TEXT DEFAULT '',
        motivation TEXT DEFAULT '',
        penalty_mode TEXT DEFAULT 'tasks',
        penalty_categories TEXT DEFAULT '["sport","order","mindfulness"]',
        custom_penalty TEXT DEFAULT '',
        lives_left INTEGER DEFAULT 3,
        lives_reset_month TEXT DEFAULT '',
        reminder_enabled INTEGER DEFAULT 1,
        reminder_time TEXT DEFAULT '21:00',
        tz_offset INTEGER DEFAULT 3,
        theme_pref TEXT DEFAULT 'auto',
        onboarded INTEGER DEFAULT 0,
        last_reminded_date TEXT DEFAULT '',
        created_at TEXT DEFAULT '',
        updated_at TEXT DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS checkins (
        id BIGSERIAL PRIMARY KEY,
        tg_id BIGINT NOT NULL REFERENCES users(tg_id) ON DELETE CASCADE,
        date TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('clean', 'relapse')),
        mood INTEGER NOT NULL CHECK(mood BETWEEN 1 AND 5),
        craving INTEGER DEFAULT 1 CHECK(craving BETWEEN 1 AND 5),
        note TEXT DEFAULT '',
        tags TEXT DEFAULT '[]',
        trigger TEXT DEFAULT '',
        created_at TEXT DEFAULT '',
        updated_at TEXT DEFAULT '',
        UNIQUE(tg_id, date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS penalties (
        id BIGSERIAL PRIMARY KEY,
        tg_id BIGINT NOT NULL REFERENCES users(tg_id) ON DELETE CASCADE,
        checkin_date TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT DEFAULT '',
        category TEXT DEFAULT 'sport',
        status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'completed')),
        completion_note TEXT DEFAULT '',
        created_at TEXT DEFAULT '',
        completed_at TEXT DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bookmarks (
        tg_id BIGINT NOT NULL REFERENCES users(tg_id) ON DELETE CASCADE,
        advice_id TEXT NOT NULL,
        created_at TEXT DEFAULT '',
        PRIMARY KEY (tg_id, advice_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_fsm_states (
        fsm_key TEXT PRIMARY KEY,
        state TEXT,
        data TEXT DEFAULT '{}',
        updated_at TEXT DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_checkins_user_date ON checkins(tg_id, date)",
    "CREATE INDEX IF NOT EXISTS idx_penalties_user_status ON penalties(tg_id, status)",
]


def adapt_sql(sql: str, is_postgres: bool) -> str:
    """Преобразует плейсхолдеры `?` (SQLite) в `%s` (PostgreSQL)."""
    return sql.replace("?", "%s") if is_postgres else sql


class _DBSession:
    """Единая обёртка над aiosqlite.Connection и psycopg.AsyncConnection."""

    def __init__(self, conn: Any, is_postgres: bool) -> None:
        self._conn = conn
        self.is_postgres = is_postgres

    async def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        return await self._conn.execute(adapt_sql(sql, self.is_postgres), params)

    async def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        cur = await self.execute(sql, params)
        row = await cur.fetchone()
        if row is None:
            return None
        return dict(row)

    async def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cur = await self.execute(sql, params)
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def commit(self) -> None:
        await self._conn.commit()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _month_key(tz_offset: int = 3) -> str:
    return user_today(tz_offset)[:7]


def _serialize_user(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    raw_cats = d.get("penalty_categories") or '["sport","order","mindfulness"]'
    try:
        d["penalty_categories"] = json.loads(raw_cats) if isinstance(raw_cats, str) else list(raw_cats)
    except json.JSONDecodeError:
        d["penalty_categories"] = ["sport", "order", "mindfulness"]
    d["reminder_enabled"] = bool(d.get("reminder_enabled"))
    d["onboarded"] = bool(d.get("onboarded"))
    return d


def _serialize_checkin(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    raw_tags = d.get("tags") or "[]"
    try:
        d["tags"] = json.loads(raw_tags) if isinstance(raw_tags, str) else list(raw_tags)
    except json.JSONDecodeError:
        d["tags"] = []
    return d


class Database:
    def __init__(self, db_path: Path, database_url: str = "") -> None:
        self.db_path = Path(db_path)
        self.database_url = normalize_database_url(database_url)
        self.is_postgres = self.database_url.startswith("postgresql://")
        self._on_real_change: Callable[[], Awaitable[None]] | None = None
        self._reminder_cache: list[dict[str, Any]] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._initialized = False
        self._init_lock = asyncio.Lock()

    def set_on_real_change(self, callback: Callable[[], Awaitable[None]] | None) -> None:
        self._on_real_change = callback

    def has_on_real_change(self) -> bool:
        return self._on_real_change is not None

    def invalidate_reminder_cache(self) -> None:
        self._reminder_cache = None

    async def _run_real_change_safe(self) -> None:
        if self._on_real_change is None:
            return
        try:
            await self._on_real_change()
        except Exception as exc:
            logger.warning("Не удалось синхронизировать базу владельца: %s", exc)

    async def _notify_real_change(self, tg_id: int) -> None:
        if tg_id <= 0 or self._on_real_change is None:
            return
        if self.is_postgres:
            # В облаке не задерживаем ответ пользователю — синхронизируем owner_db.sqlite в фоне
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self._run_real_change_safe())
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)
            except RuntimeError:
                await self._run_real_change_safe()
        else:
            await self._run_real_change_safe()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[_DBSession]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            # prepare_threshold=None обязателен для Neon PgBouncer (-pooler)
            conn = await psycopg.AsyncConnection.connect(
                self.database_url,
                row_factory=dict_row,
                prepare_threshold=None,
            )
            try:
                yield _DBSession(conn, is_postgres=True)
            finally:
                await conn.close()
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self.db_path)
            conn.row_factory = aiosqlite.Row
            try:
                await conn.execute("PRAGMA foreign_keys = ON")
                yield _DBSession(conn, is_postgres=False)
            finally:
                await conn.close()

    async def init(self) -> None:
        if self.is_postgres:
            async with self._session() as s:
                for stmt in SCHEMA_STATEMENTS_POSTGRES:
                    await s.execute(stmt)
                await s.commit()
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self.db_path)
            try:
                await conn.execute("PRAGMA journal_mode = WAL")
                await conn.execute("PRAGMA foreign_keys = ON")
                await conn.executescript(SCHEMA_SQL_SQLITE)
                await conn.commit()
            finally:
                await conn.close()
        self._initialized = True

    async def ensure_initialized(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if not self._initialized:
                await self.init()

    async def get_or_create_user(
        self,
        tg_id: int,
        username: str = "",
        first_name: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        month = _month_key(3)
        created_new = False
        async with self._session() as s:
            row = await s.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            if row is None:
                await s.execute(
                    """
                    INSERT INTO users (
                        tg_id, username, name, lives_left, lives_reset_month,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, 3, ?, ?, ?)
                    """,
                    (tg_id, username or "", first_name or "", month, now, now),
                )
                await s.commit()
                created_new = True
                row = await s.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            else:
                user_dict = _serialize_user(row)
                cur_month = _month_key(int(user_dict.get("tz_offset") or 3))
                updates: dict[str, Any] = {}
                if user_dict.get("lives_reset_month") != cur_month:
                    updates["lives_left"] = 3
                    updates["lives_reset_month"] = cur_month
                if username and username != user_dict.get("username"):
                    updates["username"] = username
                if updates:
                    updates["updated_at"] = now
                    sets = ", ".join(f"{k} = ?" for k in updates)
                    await s.execute(
                        f"UPDATE users SET {sets} WHERE tg_id = ?",
                        (*updates.values(), tg_id),
                    )
                    await s.commit()
                    row = await s.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            assert row is not None
            user_res = _serialize_user(row)

        if created_new:
            if tg_id > 0:
                self.invalidate_reminder_cache()
            await self._notify_real_change(tg_id)
        return user_res

    async def get_user(self, tg_id: int) -> dict[str, Any] | None:
        async with self._session() as s:
            row = await s.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            return _serialize_user(row) if row else None

    async def update_user(self, tg_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "username",
            "name",
            "age",
            "habit_key",
            "habit_name",
            "habit_duration",
            "motivation",
            "penalty_mode",
            "penalty_categories",
            "custom_penalty",
            "lives_left",
            "lives_reset_month",
            "reminder_enabled",
            "reminder_time",
            "tz_offset",
            "theme_pref",
            "onboarded",
            "last_reminded_date",
        }
        payload: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "penalty_categories":
                payload[k] = json.dumps(list(v), ensure_ascii=False)
            elif k in ("reminder_enabled", "onboarded"):
                payload[k] = 1 if v else 0
            else:
                payload[k] = v

        if payload:
            if "habit_key" in payload and not payload.get("habit_name"):
                preset_name = HABIT_NAMES.get(str(payload["habit_key"]))
                if preset_name and payload["habit_key"] != "custom":
                    payload["habit_name"] = preset_name
            payload["updated_at"] = _now_iso()
            sets = ", ".join(f"{k} = ?" for k in payload)
            async with self._session() as s:
                await s.execute(
                    f"UPDATE users SET {sets} WHERE tg_id = ?",
                    (*payload.values(), tg_id),
                )
                await s.commit()
            if tg_id > 0:
                self.invalidate_reminder_cache()
            await self._notify_real_change(tg_id)

        return await self.get_or_create_user(tg_id)

    async def upsert_checkin(
        self,
        tg_id: int,
        checkin_date: str,
        status: str,
        mood: int,
        craving: int = 1,
        note: str = "",
        tags: list[str] | None = None,
        trigger: str = "",
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Создаёт или обновляет отметку дня. При новом срыве назначает наказание."""
        now = _now_iso()
        tags_json = json.dumps(tags or [], ensure_ascii=False)
        clean_note = (note or "").strip()[:1000]
        clean_trigger = (trigger or "").strip()[:100] if status == "relapse" else ""
        created_penalty: dict[str, Any] | None = None

        user = await self.get_or_create_user(tg_id)

        async with self._session() as s:
            existing = await s.fetchone(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            prev_status = existing["status"] if existing else None

            if existing is None:
                await s.execute(
                    """
                    INSERT INTO checkins (
                        tg_id, date, status, mood, craving, note, tags, trigger, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tg_id,
                        checkin_date,
                        status,
                        int(mood),
                        int(craving),
                        clean_note,
                        tags_json,
                        clean_trigger,
                        now,
                        now,
                    ),
                )
            else:
                await s.execute(
                    """
                    UPDATE checkins
                    SET status = ?, mood = ?, craving = ?, note = ?, tags = ?, trigger = ?, updated_at = ?
                    WHERE tg_id = ? AND date = ?
                    """,
                    (
                        status,
                        int(mood),
                        int(craving),
                        clean_note,
                        tags_json,
                        clean_trigger,
                        now,
                        tg_id,
                        checkin_date,
                    ),
                )

            if status == "relapse" and prev_status != "relapse":
                has_pending = await s.fetchone(
                    "SELECT id FROM penalties WHERE tg_id = ? AND checkin_date = ? AND status = 'pending'",
                    (tg_id, checkin_date),
                )
                if has_pending is None:
                    recent_rows = await s.fetchall(
                        "SELECT title FROM penalties WHERE tg_id = ? ORDER BY id DESC LIMIT 6",
                        (tg_id,),
                    )
                    recent_titles = [r["title"] for r in recent_rows]
                    penalty_data, new_lives = pick_penalty_for_user(user, recent_titles)
                    created_penalty = await s.fetchone(
                        """
                        INSERT INTO penalties (
                            tg_id, checkin_date, title, description, category, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                        RETURNING *
                        """,
                        (
                            tg_id,
                            checkin_date,
                            penalty_data["title"],
                            penalty_data["description"],
                            penalty_data["category"],
                            now,
                        ),
                    )
                    if new_lives is not None:
                        await s.execute(
                            "UPDATE users SET lives_left = ?, updated_at = ? WHERE tg_id = ?",
                            (new_lives, now, tg_id),
                        )
            elif status == "clean" and prev_status == "relapse":
                await s.execute(
                    "DELETE FROM penalties WHERE tg_id = ? AND checkin_date = ? AND status = 'pending'",
                    (tg_id, checkin_date),
                )
                if user.get("penalty_mode") == "lives" and int(user.get("lives_left", 3)) < 3:
                    await s.execute(
                        "UPDATE users SET lives_left = ?, updated_at = ? WHERE tg_id = ?",
                        (min(3, int(user["lives_left"]) + 1), now, tg_id),
                    )

            await s.commit()

            saved_row = await s.fetchone(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            assert saved_row is not None
            saved_res = _serialize_checkin(saved_row)

        await self._notify_real_change(tg_id)
        return saved_res, created_penalty

    async def get_checkin_by_date(self, tg_id: int, checkin_date: str) -> dict[str, Any] | None:
        async with self._session() as s:
            row = await s.fetchone(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            return _serialize_checkin(row) if row else None

    async def get_checkins(self, tg_id: int) -> list[dict[str, Any]]:
        async with self._session() as s:
            rows = await s.fetchall(
                "SELECT * FROM checkins WHERE tg_id = ? ORDER BY date ASC",
                (tg_id,),
            )
            return [_serialize_checkin(r) for r in rows]

    async def get_month_checkins(self, tg_id: int, year: int, month: int) -> list[dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        async with self._session() as s:
            rows = await s.fetchall(
                "SELECT * FROM checkins WHERE tg_id = ? AND date LIKE ? ORDER BY date ASC",
                (tg_id, f"{prefix}%"),
            )
            return [_serialize_checkin(r) for r in rows]

    async def get_month_penalties(self, tg_id: int, year: int, month: int) -> list[dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        async with self._session() as s:
            return await s.fetchall(
                "SELECT * FROM penalties WHERE tg_id = ? AND checkin_date LIKE ? ORDER BY id DESC",
                (tg_id, f"{prefix}%"),
            )

    async def get_pending_penalties(self, tg_id: int) -> list[dict[str, Any]]:
        async with self._session() as s:
            return await s.fetchall(
                "SELECT * FROM penalties WHERE tg_id = ? AND status = 'pending' ORDER BY id DESC",
                (tg_id,),
            )

    async def get_all_penalties(self, tg_id: int) -> list[dict[str, Any]]:
        async with self._session() as s:
            return await s.fetchall(
                """
                SELECT * FROM penalties
                WHERE tg_id = ?
                ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, id DESC
                """,
                (tg_id,),
            )

    async def complete_penalty(
        self,
        tg_id: int,
        penalty_id: int,
        completion_note: str = "",
    ) -> dict[str, Any] | None:
        now = _now_iso()
        async with self._session() as s:
            row = await s.fetchone(
                "SELECT * FROM penalties WHERE id = ? AND tg_id = ?",
                (penalty_id, tg_id),
            )
            if row is None:
                return None
            await s.execute(
                """
                UPDATE penalties
                SET status = 'completed', completion_note = ?, completed_at = ?
                WHERE id = ? AND tg_id = ?
                """,
                ((completion_note or "").strip()[:400], now, penalty_id, tg_id),
            )
            await s.commit()
            updated_res = await s.fetchone("SELECT * FROM penalties WHERE id = ?", (penalty_id,))

        if updated_res is not None:
            await self._notify_real_change(tg_id)
        return updated_res

    async def get_bookmarks(self, tg_id: int) -> list[str]:
        async with self._session() as s:
            rows = await s.fetchall(
                "SELECT advice_id FROM bookmarks WHERE tg_id = ? ORDER BY created_at DESC",
                (tg_id,),
            )
            return [r["advice_id"] for r in rows]

    async def toggle_bookmark(self, tg_id: int, advice_id: str) -> bool:
        """Возвращает True, если совет теперь в избранном, иначе False."""
        async with self._session() as s:
            exists = await s.fetchone(
                "SELECT 1 AS ok FROM bookmarks WHERE tg_id = ? AND advice_id = ?",
                (tg_id, advice_id),
            )
            if exists:
                await s.execute(
                    "DELETE FROM bookmarks WHERE tg_id = ? AND advice_id = ?",
                    (tg_id, advice_id),
                )
                await s.commit()
                return False
            await s.execute(
                "INSERT INTO bookmarks (tg_id, advice_id, created_at) VALUES (?, ?, ?)",
                (tg_id, advice_id, _now_iso()),
            )
            await s.commit()
            return True

    async def get_users_for_reminder(self) -> list[dict[str, Any]]:
        async with self._session() as s:
            rows = await s.fetchall(
                "SELECT * FROM users WHERE tg_id > 0 AND onboarded = 1 AND reminder_enabled = 1"
            )
            return [_serialize_user(r) for r in rows]

    async def get_users_for_reminder_cached(self) -> list[dict[str, Any]]:
        """Возвращает список получателей напоминаний из памяти (экономит Neon compute hours)."""
        if self._reminder_cache is None:
            self._reminder_cache = await self.get_users_for_reminder()
        return [dict(u) for u in self._reminder_cache]

    async def mark_reminded(self, tg_id: int, reminded_date: str) -> None:
        async with self._session() as s:
            await s.execute(
                "UPDATE users SET last_reminded_date = ?, updated_at = ? WHERE tg_id = ?",
                (reminded_date, _now_iso(), tg_id),
            )
            await s.commit()
        if self._reminder_cache is not None:
            for item in self._reminder_cache:
                if int(item["tg_id"]) == int(tg_id):
                    item["last_reminded_date"] = reminded_date

    async def reset_user_progress(self, tg_id: int, full_reset: bool = False) -> None:
        now = _now_iso()
        async with self._session() as s:
            await s.execute("DELETE FROM checkins WHERE tg_id = ?", (tg_id,))
            await s.execute("DELETE FROM penalties WHERE tg_id = ?", (tg_id,))
            if full_reset:
                await s.execute("DELETE FROM bookmarks WHERE tg_id = ?", (tg_id,))
                await s.execute(
                    """
                    UPDATE users
                    SET onboarded = 0, name = '', age = NULL, habit_key = 'custom',
                        habit_name = '', habit_duration = '', motivation = '',
                        penalty_mode = 'tasks', custom_penalty = '', lives_left = 3,
                        updated_at = ?
                    WHERE tg_id = ?
                    """,
                    (now, tg_id),
                )
            else:
                await s.execute(
                    "UPDATE users SET lives_left = 3, updated_at = ? WHERE tg_id = ?",
                    (now, tg_id),
                )
            await s.commit()
        if tg_id > 0:
            self.invalidate_reminder_cache()
        await self._notify_real_change(tg_id)

    async def export_user_data(self, tg_id: int) -> dict[str, Any]:
        user = await self.get_or_create_user(tg_id)
        checkins = await self.get_checkins(tg_id)
        penalties = await self.get_all_penalties(tg_id)
        bookmarks = await self.get_bookmarks(tg_id)
        return {
            "app": "UnHabit",
            "exported_at": _now_iso(),
            "profile": user,
            "checkins": checkins,
            "penalties": penalties,
            "bookmarks": bookmarks,
        }

    async def get_all_users(self, include_demo: bool = False) -> list[dict[str, Any]]:
        async with self._session() as s:
            if include_demo:
                rows = await s.fetchall("SELECT * FROM users ORDER BY created_at DESC")
            else:
                rows = await s.fetchall("SELECT * FROM users WHERE tg_id > 0 ORDER BY created_at DESC")
            return [_serialize_user(r) for r in rows]

    async def get_all_checkins_admin(
        self,
        include_demo: bool = False,
        tg_id: int | None = None,
        status: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        q: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if not include_demo:
            where.append("c.tg_id > 0")
        if tg_id is not None:
            where.append("c.tg_id = ?")
            params.append(int(tg_id))
        if status in ("clean", "relapse"):
            where.append("c.status = ?")
            params.append(status)
        if date_from:
            where.append("c.date >= ?")
            params.append(date_from)
        if date_to:
            where.append("c.date <= ?")
            params.append(date_to)
        if q and q.strip():
            like = f"%{q.strip()}%"
            where.append(
                "(LOWER(COALESCE(c.note, '')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(c.trigger, '')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(u.name, '')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(u.username, '')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(u.habit_name, '')) LIKE LOWER(?))"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        sql = f"""
            SELECT c.*, u.username, u.name AS user_name, u.habit_name
            FROM checkins c
            LEFT JOIN users u ON u.tg_id = c.tg_id
            {where_sql}
            ORDER BY c.date DESC, c.updated_at DESC, c.id DESC
            LIMIT ?
        """
        params.append(max(1, min(int(limit), 100000)))
        async with self._session() as s:
            rows = await s.fetchall(sql, tuple(params))
            return [_serialize_checkin(r) for r in rows]

    async def get_all_penalties_admin(
        self,
        include_demo: bool = False,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if not include_demo:
            where.append("p.tg_id > 0")
        if status in ("pending", "completed"):
            where.append("p.status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        sql = f"""
            SELECT p.*, u.username, u.name AS user_name, u.habit_name
            FROM penalties p
            LEFT JOIN users u ON u.tg_id = p.tg_id
            {where_sql}
            ORDER BY CASE WHEN p.status = 'pending' THEN 0 ELSE 1 END, p.id DESC
            LIMIT ?
        """
        params.append(max(1, min(int(limit), 100000)))
        async with self._session() as s:
            return await s.fetchall(sql, tuple(params))

    async def seed_demo_data(self, tg_id: int) -> None:
        """Наполняет 20 дней реалистичной историей. Разрешено ТОЛЬКО для tg_id < 0 (демо-режим)."""
        if tg_id >= 0:
            raise PermissionError("Демо-данные доступны только для браузерной демо-сессии")

        now = _now_iso()
        tz = 3
        today_str = user_today(tz)
        today_d = date.fromisoformat(today_str)

        await self.reset_user_progress(tg_id, full_reset=False)
        await self.update_user(
            tg_id,
            {
                "name": "Артём",
                "age": 27,
                "habit_key": "social",
                "habit_name": "Соцсети и думскроллинг",
                "habit_duration": "2 – 5 лет",
                "motivation": "Хочу больше спокойных вечеров, крепкий сон и живую концентрацию на своих целях.",
                "penalty_mode": "tasks",
                "penalty_categories": ["sport", "order", "mindfulness"],
                "reminder_enabled": True,
                "reminder_time": "21:00",
                "tz_offset": tz,
                "onboarded": True,
            },
        )

        sample_days = [
            (20, "clean", 3, 4, "", ["Много работы"], "Первый день — убрал иконку с главного экрана."),
            (19, "clean", 4, 3, "", ["Прогулка", "Выспался"], "Вечером вместо ленты прошёлся полчаса."),
            (18, "clean", 3, 4, "", ["Был стресс"], "Потянуло после совещания, спас таймер на 10 минут."),
            (17, "clean", 4, 2, "", ["Спорт", "Спокойный вечер"], "После тренировки тяги почти не было."),
            (16, "relapse", 2, 5, "Стресс", ["Много работы", "Был стресс"], "Сорвался поздно вечером после тяжёлого дня."),
            (15, "clean", 3, 3, "", ["Прогулка"], "Выполнил задание и вернулся в строй без лишней вины."),
            (14, "clean", 4, 2, "", ["Выспался", "Спорт"], "Голова заметно яснее с утра."),
            (13, "clean", 5, 1, "", ["Встреча с друзьями", "Вкусно поел"], "Отличный выходной, телефон лежал в сумке."),
            (12, "clean", 4, 2, "", ["Спокойный вечер"], "Читал книгу перед сном 25 минут."),
            (11, "clean", 3, 3, "", ["Много работы"], "После обеда поскучал, но переключился на чай."),
            (10, "clean", 4, 2, "", ["Спорт", "Выспался"], "Держу ровный ритм уже почти неделю."),
            (9, "clean", 4, 2, "", ["Прогулка", "Спокойный вечер"], "Стало проще замечать усталость заранее."),
            (8, "relapse", 2, 4, "Скука", ["Много работы"], "Залип в короткие видео на час перед сном."),
            (7, "clean", 3, 3, "", ["Прогулка"], "Убрал зарядку от кровати в коридор."),
            (6, "clean", 4, 2, "", ["Выспался", "Спокойный вечер"], "Лег спать до полуночи."),
            (5, "clean", 4, 2, "", ["Спорт", "Вкусно поел"], "Отличное самочувствие и ровная энергия."),
            (4, "clean", 5, 1, "", ["Встреча с друзьями", "Прогулка"], "Спокойный день, даже не вспоминал про ленту."),
            (3, "clean", 4, 2, "", ["Выспался", "Много работы"], "Работал блоками по 45 минут — очень зашло."),
            (2, "clean", 4, 2, "", ["Спорт", "Спокойный вечер"], "Пятый чистый день подряд."),
            (1, "clean", 5, 1, "", ["Выспался", "Прогулка", "Спокойный вечер"], "Лучший вечер за месяц, успел почитать и выспаться."),
        ]

        async with self._session() as s:
            for days_ago, status, mood, craving, trigger, tags, note in sample_days:
                d_str = (today_d - timedelta(days=days_ago)).isoformat()
                await s.execute(
                    """
                    INSERT INTO checkins (
                        tg_id, date, status, mood, craving, note, tags, trigger, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tg_id,
                        d_str,
                        status,
                        mood,
                        craving,
                        note,
                        json.dumps(tags, ensure_ascii=False),
                        trigger,
                        now,
                        now,
                    ),
                )

            relapse_old = (today_d - timedelta(days=16)).isoformat()
            relapse_recent = (today_d - timedelta(days=8)).isoformat()
            await s.execute(
                """
                INSERT INTO penalties (
                    tg_id, checkin_date, title, description, category, status, completion_note, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, 'completed', ?, ?, ?)
                """,
                (
                    tg_id,
                    relapse_old,
                    "Разобрать рабочий стол за 10 минут",
                    "Уберите лишние бумаги, протрите поверхность и оставьте только нужное на завтра.",
                    "order",
                    "Убрал всё лишнее и выключил уведомления на вечер.",
                    now,
                    now,
                ),
            )
            await s.execute(
                """
                INSERT INTO penalties (
                    tg_id, checkin_date, title, description, category, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    tg_id,
                    relapse_recent,
                    "Прогулка 15 минут без телефона",
                    "Оставьте экран в кармане, пройдитесь по улице в бодром темпе и обратите внимание на звуки вокруг.",
                    "sport",
                    now,
                ),
            )

            await s.execute(
                """
                INSERT INTO bookmarks (tg_id, advice_id, created_at)
                VALUES (?, 'craving_1', ?)
                ON CONFLICT (tg_id, advice_id) DO NOTHING
                """,
                (tg_id, now),
            )
            await s.execute(
                """
                INSERT INTO bookmarks (tg_id, advice_id, created_at)
                VALUES (?, 'habit_social', ?)
                ON CONFLICT (tg_id, advice_id) DO NOTHING
                """,
                (tg_id, now),
            )
            await s.commit()

    # --- Персистентное FSM-хранилище бота (для Vercel / serverless) ---
    async def get_fsm_state(self, fsm_key: str) -> str | None:
        async with self._session() as s:
            row = await s.fetchone("SELECT state FROM bot_fsm_states WHERE fsm_key = ?", (fsm_key,))
            if not row:
                return None
            return row.get("state")

    async def set_fsm_state(self, fsm_key: str, state: str | None) -> None:
        now = _now_iso()
        async with self._session() as s:
            await s.execute(
                """
                INSERT INTO bot_fsm_states (fsm_key, state, data, updated_at)
                VALUES (?, ?, '{}', ?)
                ON CONFLICT (fsm_key) DO UPDATE SET state = EXCLUDED.state, updated_at = EXCLUDED.updated_at
                """,
                (fsm_key, state, now),
            )
            await s.commit()

    async def get_fsm_data(self, fsm_key: str) -> dict[str, Any]:
        async with self._session() as s:
            row = await s.fetchone("SELECT data FROM bot_fsm_states WHERE fsm_key = ?", (fsm_key,))
            if not row or not row.get("data"):
                return {}
            try:
                parsed = json.loads(row["data"])
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}

    async def set_fsm_data(self, fsm_key: str, data: dict[str, Any]) -> None:
        now = _now_iso()
        encoded = json.dumps(data, ensure_ascii=False)
        async with self._session() as s:
            await s.execute(
                """
                INSERT INTO bot_fsm_states (fsm_key, state, data, updated_at)
                VALUES (?, NULL, ?, ?)
                ON CONFLICT (fsm_key) DO UPDATE SET data = EXCLUDED.data, updated_at = EXCLUDED.updated_at
                """,
                (fsm_key, encoded, now),
            )
            await s.commit()
