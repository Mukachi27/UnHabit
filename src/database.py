"""Асинхронная работа с SQLite (aiosqlite, WAL-режим)."""

from __future__ import annotations

import json
import logging
from calendar import monthrange
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from .content import HABIT_NAMES, pick_penalty_for_user
from .stats import user_today

logger = logging.getLogger("unhabit.db")

SCHEMA_SQL = """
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

CREATE INDEX IF NOT EXISTS idx_checkins_user_date ON checkins(tg_id, date);
CREATE INDEX IF NOT EXISTS idx_penalties_user_status ON penalties(tg_id, status);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _month_key(tz_offset: int = 3) -> str:
    return user_today(tz_offset)[:7]


def _serialize_user(row: aiosqlite.Row) -> dict[str, Any]:
    d = dict(row)
    raw_cats = d.get("penalty_categories") or '["sport","order","mindfulness"]'
    try:
        d["penalty_categories"] = json.loads(raw_cats) if isinstance(raw_cats, str) else list(raw_cats)
    except json.JSONDecodeError:
        d["penalty_categories"] = ["sport", "order", "mindfulness"]
    d["reminder_enabled"] = bool(d.get("reminder_enabled"))
    d["onboarded"] = bool(d.get("onboarded"))
    return d


def _serialize_checkin(row: aiosqlite.Row) -> dict[str, Any]:
    d = dict(row)
    raw_tags = d.get("tags") or "[]"
    try:
        d["tags"] = json.loads(raw_tags) if isinstance(raw_tags, str) else list(raw_tags)
    except json.JSONDecodeError:
        d["tags"] = []
    return d


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._on_real_change: Callable[[], Awaitable[None]] | None = None

    def set_on_real_change(self, callback: Callable[[], Awaitable[None]] | None) -> None:
        self._on_real_change = callback

    def has_on_real_change(self) -> bool:
        return self._on_real_change is not None

    async def _notify_real_change(self, tg_id: int) -> None:
        if tg_id > 0 and self._on_real_change is not None:
            try:
                await self._on_real_change()
            except Exception as exc:
                logger.warning("Не удалось синхронизировать базу владельца: %s", exc)

    async def _connect(self) -> aiosqlite.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON")
        return conn

    async def init(self) -> None:
        conn = await self._connect()
        try:
            await conn.execute("PRAGMA journal_mode = WAL")
            await conn.executescript(SCHEMA_SQL)
            await conn.commit()
        finally:
            await conn.close()

    async def get_or_create_user(
        self,
        tg_id: int,
        username: str = "",
        first_name: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        month = _month_key(3)
        created_new = False
        conn = await self._connect()
        try:
            cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            row = await cur.fetchone()
            if row is None:
                await conn.execute(
                    """
                    INSERT INTO users (
                        tg_id, username, name, lives_left, lives_reset_month,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, 3, ?, ?, ?)
                    """,
                    (tg_id, username or "", first_name or "", month, now, now),
                )
                await conn.commit()
                created_new = True
                cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
                row = await cur.fetchone()
            else:
                # Авто-обновление 3 жизней в начале нового месяца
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
                    await conn.execute(
                        f"UPDATE users SET {sets} WHERE tg_id = ?",
                        (*updates.values(), tg_id),
                    )
                    await conn.commit()
                    cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
                    row = await cur.fetchone()
            assert row is not None
            user_res = _serialize_user(row)
        finally:
            await conn.close()
        if created_new:
            await self._notify_real_change(tg_id)
        return user_res

    async def get_user(self, tg_id: int) -> dict[str, Any] | None:
        conn = await self._connect()
        try:
            cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            row = await cur.fetchone()
            return _serialize_user(row) if row else None
        finally:
            await conn.close()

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
            # Если выбрана стандартная привычка и не передано кастомное название — подставляем из пресета
            if "habit_key" in payload and not payload.get("habit_name"):
                preset_name = HABIT_NAMES.get(str(payload["habit_key"]))
                if preset_name and payload["habit_key"] != "custom":
                    payload["habit_name"] = preset_name
            payload["updated_at"] = _now_iso()
            sets = ", ".join(f"{k} = ?" for k in payload)
            conn = await self._connect()
            try:
                await conn.execute(
                    f"UPDATE users SET {sets} WHERE tg_id = ?",
                    (*payload.values(), tg_id),
                )
                await conn.commit()
            finally:
                await conn.close()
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

        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            existing = await cur.fetchone()
            prev_status = existing["status"] if existing else None

            if existing is None:
                await conn.execute(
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
                await conn.execute(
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

            # Управление штрафами
            if status == "relapse" and prev_status != "relapse":
                cur_pen = await conn.execute(
                    "SELECT id FROM penalties WHERE tg_id = ? AND checkin_date = ? AND status = 'pending'",
                    (tg_id, checkin_date),
                )
                has_pending = await cur_pen.fetchone()
                if has_pending is None:
                    cur_recent = await conn.execute(
                        "SELECT title FROM penalties WHERE tg_id = ? ORDER BY id DESC LIMIT 6",
                        (tg_id,),
                    )
                    recent_titles = [r["title"] for r in await cur_recent.fetchall()]
                    penalty_data, new_lives = pick_penalty_for_user(user, recent_titles)
                    cur_ins = await conn.execute(
                        """
                        INSERT INTO penalties (
                            tg_id, checkin_date, title, description, category, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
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
                        await conn.execute(
                            "UPDATE users SET lives_left = ?, updated_at = ? WHERE tg_id = ?",
                            (new_lives, now, tg_id),
                        )
                    cur_new_pen = await conn.execute(
                        "SELECT * FROM penalties WHERE id = ?",
                        (cur_ins.lastrowid,),
                    )
                    new_pen_row = await cur_new_pen.fetchone()
                    created_penalty = dict(new_pen_row) if new_pen_row else None
            elif status == "clean" and prev_status == "relapse":
                # Если пользователь поправил ошибку и сменил срыв на чистый день — снимаем невыполненный штраф
                await conn.execute(
                    "DELETE FROM penalties WHERE tg_id = ? AND checkin_date = ? AND status = 'pending'",
                    (tg_id, checkin_date),
                )
                if user.get("penalty_mode") == "lives" and int(user.get("lives_left", 3)) < 3:
                    await conn.execute(
                        "UPDATE users SET lives_left = ?, updated_at = ? WHERE tg_id = ?",
                        (min(3, int(user["lives_left"]) + 1), now, tg_id),
                    )

            await conn.commit()

            cur_res = await conn.execute(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            saved_row = await cur_res.fetchone()
            assert saved_row is not None
            saved_res = _serialize_checkin(saved_row)
        finally:
            await conn.close()
        await self._notify_real_change(tg_id)
        return saved_res, created_penalty

    async def get_checkin_by_date(self, tg_id: int, checkin_date: str) -> dict[str, Any] | None:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM checkins WHERE tg_id = ? AND date = ?",
                (tg_id, checkin_date),
            )
            row = await cur.fetchone()
            return _serialize_checkin(row) if row else None
        finally:
            await conn.close()

    async def get_checkins(self, tg_id: int) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM checkins WHERE tg_id = ? ORDER BY date ASC",
                (tg_id,),
            )
            rows = await cur.fetchall()
            return [_serialize_checkin(r) for r in rows]
        finally:
            await conn.close()

    async def get_month_checkins(self, tg_id: int, year: int, month: int) -> list[dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM checkins WHERE tg_id = ? AND date LIKE ? ORDER BY date ASC",
                (tg_id, f"{prefix}%"),
            )
            rows = await cur.fetchall()
            return [_serialize_checkin(r) for r in rows]
        finally:
            await conn.close()

    async def get_month_penalties(self, tg_id: int, year: int, month: int) -> list[dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM penalties WHERE tg_id = ? AND checkin_date LIKE ? ORDER BY id DESC",
                (tg_id, f"{prefix}%"),
            )
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def get_pending_penalties(self, tg_id: int) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM penalties WHERE tg_id = ? AND status = 'pending' ORDER BY id DESC",
                (tg_id,),
            )
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def get_all_penalties(self, tg_id: int) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                """
                SELECT * FROM penalties
                WHERE tg_id = ?
                ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, id DESC
                """,
                (tg_id,),
            )
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def complete_penalty(
        self,
        tg_id: int,
        penalty_id: int,
        completion_note: str = "",
    ) -> dict[str, Any] | None:
        now = _now_iso()
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM penalties WHERE id = ? AND tg_id = ?",
                (penalty_id, tg_id),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            await conn.execute(
                """
                UPDATE penalties
                SET status = 'completed', completion_note = ?, completed_at = ?
                WHERE id = ? AND tg_id = ?
                """,
                ((completion_note or "").strip()[:400], now, penalty_id, tg_id),
            )
            await conn.commit()
            cur = await conn.execute("SELECT * FROM penalties WHERE id = ?", (penalty_id,))
            updated = await cur.fetchone()
            updated_res = dict(updated) if updated else None
        finally:
            await conn.close()
        if updated_res is not None:
            await self._notify_real_change(tg_id)
        return updated_res

    async def get_bookmarks(self, tg_id: int) -> list[str]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT advice_id FROM bookmarks WHERE tg_id = ? ORDER BY created_at DESC",
                (tg_id,),
            )
            return [r["advice_id"] for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def toggle_bookmark(self, tg_id: int, advice_id: str) -> bool:
        """Возвращает True, если совет теперь в избранном, иначе False."""
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT 1 FROM bookmarks WHERE tg_id = ? AND advice_id = ?",
                (tg_id, advice_id),
            )
            exists = await cur.fetchone()
            if exists:
                await conn.execute(
                    "DELETE FROM bookmarks WHERE tg_id = ? AND advice_id = ?",
                    (tg_id, advice_id),
                )
                await conn.commit()
                return False
            await conn.execute(
                "INSERT INTO bookmarks (tg_id, advice_id, created_at) VALUES (?, ?, ?)",
                (tg_id, advice_id, _now_iso()),
            )
            await conn.commit()
            return True
        finally:
            await conn.close()

    async def get_users_for_reminder(self) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM users WHERE tg_id > 0 AND onboarded = 1 AND reminder_enabled = 1"
            )
            return [_serialize_user(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def mark_reminded(self, tg_id: int, reminded_date: str) -> None:
        conn = await self._connect()
        try:
            await conn.execute(
                "UPDATE users SET last_reminded_date = ?, updated_at = ? WHERE tg_id = ?",
                (reminded_date, _now_iso(), tg_id),
            )
            await conn.commit()
        finally:
            await conn.close()

    async def reset_user_progress(self, tg_id: int, full_reset: bool = False) -> None:
        now = _now_iso()
        conn = await self._connect()
        try:
            await conn.execute("DELETE FROM checkins WHERE tg_id = ?", (tg_id,))
            await conn.execute("DELETE FROM penalties WHERE tg_id = ?", (tg_id,))
            if full_reset:
                await conn.execute("DELETE FROM bookmarks WHERE tg_id = ?", (tg_id,))
                await conn.execute(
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
                await conn.execute(
                    "UPDATE users SET lives_left = 3, updated_at = ? WHERE tg_id = ?",
                    (now, tg_id),
                )
            await conn.commit()
        finally:
            await conn.close()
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
        conn = await self._connect()
        try:
            if include_demo:
                cur = await conn.execute("SELECT * FROM users ORDER BY created_at DESC")
            else:
                cur = await conn.execute("SELECT * FROM users WHERE tg_id > 0 ORDER BY created_at DESC")
            return [_serialize_user(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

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
            where.append("(c.note LIKE ? OR c.trigger LIKE ? OR u.name LIKE ? OR u.username LIKE ? OR u.habit_name LIKE ?)")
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
        conn = await self._connect()
        try:
            cur = await conn.execute(sql, tuple(params))
            return [_serialize_checkin(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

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
        conn = await self._connect()
        try:
            cur = await conn.execute(sql, tuple(params))
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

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

        # 20 предыдущих дней (сегодня оставляем пустым, чтобы пользователь сразу мог попробовать отметку)
        sample_days = [
            # (days_ago, status, mood, craving, trigger, tags, note)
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

        conn = await self._connect()
        try:
            for days_ago, status, mood, craving, trigger, tags, note in sample_days:
                d_str = (today_d - timedelta(days=days_ago)).isoformat()
                await conn.execute(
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

            # 1 выполненное наказание и 1 активное наказание
            relapse_old = (today_d - timedelta(days=16)).isoformat()
            relapse_recent = (today_d - timedelta(days=8)).isoformat()
            await conn.execute(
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
            await conn.execute(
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

            await conn.execute(
                "INSERT OR IGNORE INTO bookmarks (tg_id, advice_id, created_at) VALUES (?, 'craving_1', ?)",
                (tg_id, now),
            )
            await conn.execute(
                "INSERT OR IGNORE INTO bookmarks (tg_id, advice_id, created_at) VALUES (?, 'habit_social', ?)",
                (tg_id, now),
            )
            await conn.commit()
        finally:
            await conn.close()
