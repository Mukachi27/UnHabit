"""Отдельная синхронизируемая база данных владельца (SQLite) и экспорт в Excel / CSV."""

from __future__ import annotations

import asyncio
import csv
import io
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiosqlite
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .content import MOOD_LEVELS
from .stats import compute_stats, user_today

if TYPE_CHECKING:
    from .database import Database

MOOD_LABELS: dict[int, str] = {int(m["level"]): str(m["label"]) for m in MOOD_LEVELS}

OWNER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS owner_users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    name TEXT DEFAULT '',
    age INTEGER,
    habit_name TEXT DEFAULT '',
    habit_duration TEXT DEFAULT '',
    motivation TEXT DEFAULT '',
    penalty_mode TEXT DEFAULT 'tasks',
    custom_penalty TEXT DEFAULT '',
    reminder_enabled INTEGER DEFAULT 1,
    reminder_time TEXT DEFAULT '21:00',
    tz_offset INTEGER DEFAULT 3,
    onboarded INTEGER DEFAULT 0,
    current_streak INTEGER DEFAULT 0,
    best_streak INTEGER DEFAULT 0,
    total_clean INTEGER DEFAULT 0,
    total_relapses INTEGER DEFAULT 0,
    clean_rate INTEGER DEFAULT 0,
    avg_mood REAL,
    active_penalties INTEGER DEFAULT 0,
    last_checkin_date TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS owner_checkins (
    id INTEGER PRIMARY KEY,
    tg_id INTEGER NOT NULL,
    username TEXT DEFAULT '',
    user_name TEXT DEFAULT '',
    habit_name TEXT DEFAULT '',
    date TEXT NOT NULL,
    status TEXT NOT NULL,
    status_ru TEXT NOT NULL,
    mood INTEGER NOT NULL,
    mood_label TEXT DEFAULT '',
    craving INTEGER DEFAULT 1,
    trigger TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS owner_penalties (
    id INTEGER PRIMARY KEY,
    tg_id INTEGER NOT NULL,
    username TEXT DEFAULT '',
    user_name TEXT DEFAULT '',
    checkin_date TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    category TEXT DEFAULT '',
    status TEXT NOT NULL,
    status_ru TEXT NOT NULL,
    completion_note TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    completed_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS owner_meta (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def status_to_ru(status: str) -> str:
    return "Чистый день" if status == "clean" else "Срыв"


def penalty_status_to_ru(status: str) -> str:
    return "Выполнено" if status == "completed" else "Активно"


def enrich_users_with_stats(
    users: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    penalties: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ci_by_user: dict[int, list[dict[str, Any]]] = {}
    for c in checkins:
        ci_by_user.setdefault(int(c["tg_id"]), []).append(c)

    pending_by_user: dict[int, int] = {}
    for p in penalties:
        if p.get("status") == "pending":
            uid = int(p["tg_id"])
            pending_by_user[uid] = pending_by_user.get(uid, 0) + 1

    result: list[dict[str, Any]] = []
    for u in users:
        uid = int(u["tg_id"])
        u_checkins = sorted(ci_by_user.get(uid, []), key=lambda x: x["date"])
        tz = int(u.get("tz_offset") if u.get("tz_offset") is not None else 3)
        stats = compute_stats(u_checkins, user_today(tz))
        last_ci = u_checkins[-1] if u_checkins else None

        result.append(
            {
                **u,
                "is_demo": uid < 0,
                "current_streak": stats["current_streak"],
                "best_streak": stats["best_streak"],
                "total_clean": stats["total_clean"],
                "total_relapses": stats["total_relapses"],
                "total_checkins": stats["total_checkins"],
                "clean_rate": stats["clean_rate"],
                "avg_mood": stats["avg_mood"],
                "active_penalties": pending_by_user.get(uid, 0),
                "last_checkin_date": last_ci["date"] if last_ci else "",
                "last_checkin_status": last_ci["status"] if last_ci else "",
                "last_checkin_mood": last_ci["mood"] if last_ci else None,
                "last_checkin_note": last_ci.get("note", "") if last_ci else "",
            }
        )
    return result


class OwnerDatabase:
    """Атомарно обновляемая отдельная SQLite-база только с реальными пользователями."""

    def __init__(self, owner_db_path: Path) -> None:
        self.owner_db_path = Path(owner_db_path)
        self._lock = asyncio.Lock()

    def get_file_info(self) -> dict[str, Any]:
        if not self.owner_db_path.exists():
            return {"exists": False, "size_bytes": 0, "updated_at": ""}
        stat = self.owner_db_path.stat()
        updated = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
        return {
            "exists": True,
            "size_bytes": stat.st_size,
            "updated_at": updated,
            "path": str(self.owner_db_path),
        }

    async def sync_from_main(self, db: Database) -> dict[str, Any]:
        async with self._lock:
            users = await db.get_all_users(include_demo=False)
            checkins = await db.get_all_checkins_admin(include_demo=False, limit=100000)
            penalties = await db.get_all_penalties_admin(include_demo=False, limit=100000)
            enriched_users = enrich_users_with_stats(users, checkins, penalties)

            self.owner_db_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.owner_db_path.with_suffix(".sqlite.tmp")
            if tmp_path.exists():
                tmp_path.unlink()

            synced_at = _now_iso()
            conn = await aiosqlite.connect(tmp_path)
            try:
                # DELETE journal_mode -> один цельный файл без -wal/-shm, удобно скачивать и открывать на Windows
                await conn.execute("PRAGMA journal_mode = DELETE")
                await conn.executescript(OWNER_SCHEMA_SQL)

                for u in enriched_users:
                    await conn.execute(
                        """
                        INSERT INTO owner_users (
                            tg_id, username, name, age, habit_name, habit_duration, motivation,
                            penalty_mode, custom_penalty, reminder_enabled, reminder_time, tz_offset,
                            onboarded, current_streak, best_streak, total_clean, total_relapses,
                            clean_rate, avg_mood, active_penalties, last_checkin_date,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(u["tg_id"]),
                            str(u.get("username") or ""),
                            str(u.get("name") or ""),
                            u.get("age"),
                            str(u.get("habit_name") or ""),
                            str(u.get("habit_duration") or ""),
                            str(u.get("motivation") or ""),
                            str(u.get("penalty_mode") or "tasks"),
                            str(u.get("custom_penalty") or ""),
                            1 if u.get("reminder_enabled") else 0,
                            str(u.get("reminder_time") or "21:00"),
                            int(u.get("tz_offset") if u.get("tz_offset") is not None else 3),
                            1 if u.get("onboarded") else 0,
                            int(u.get("current_streak") or 0),
                            int(u.get("best_streak") or 0),
                            int(u.get("total_clean") or 0),
                            int(u.get("total_relapses") or 0),
                            int(u.get("clean_rate") or 0),
                            u.get("avg_mood"),
                            int(u.get("active_penalties") or 0),
                            str(u.get("last_checkin_date") or ""),
                            str(u.get("created_at") or ""),
                            str(u.get("updated_at") or ""),
                        ),
                    )

                for c in checkins:
                    tags_val = c.get("tags") or []
                    tags_str = ", ".join(tags_val) if isinstance(tags_val, list) else str(tags_val)
                    mood_int = int(c.get("mood") or 3)
                    await conn.execute(
                        """
                        INSERT INTO owner_checkins (
                            id, tg_id, username, user_name, habit_name, date, status, status_ru,
                            mood, mood_label, craving, trigger, tags, note, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(c["id"]),
                            int(c["tg_id"]),
                            str(c.get("username") or ""),
                            str(c.get("user_name") or ""),
                            str(c.get("habit_name") or ""),
                            str(c["date"]),
                            str(c["status"]),
                            status_to_ru(str(c["status"])),
                            mood_int,
                            MOOD_LABELS.get(mood_int, ""),
                            int(c.get("craving") or 1),
                            str(c.get("trigger") or ""),
                            tags_str,
                            str(c.get("note") or ""),
                            str(c.get("created_at") or ""),
                            str(c.get("updated_at") or ""),
                        ),
                    )

                for p in penalties:
                    await conn.execute(
                        """
                        INSERT INTO owner_penalties (
                            id, tg_id, username, user_name, checkin_date, title, description,
                            category, status, status_ru, completion_note, created_at, completed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(p["id"]),
                            int(p["tg_id"]),
                            str(p.get("username") or ""),
                            str(p.get("user_name") or ""),
                            str(p["checkin_date"]),
                            str(p["title"]),
                            str(p.get("description") or ""),
                            str(p.get("category") or ""),
                            str(p["status"]),
                            penalty_status_to_ru(str(p["status"])),
                            str(p.get("completion_note") or ""),
                            str(p.get("created_at") or ""),
                            str(p.get("completed_at") or ""),
                        ),
                    )

                meta_rows = [
                    ("synced_at", synced_at),
                    ("users_count", str(len(enriched_users))),
                    ("checkins_count", str(len(checkins))),
                    ("penalties_count", str(len(penalties))),
                ]
                await conn.executemany(
                    "INSERT INTO owner_meta (key, value) VALUES (?, ?)",
                    meta_rows,
                )
                await conn.commit()
            finally:
                await conn.close()

            os.replace(tmp_path, self.owner_db_path)
            size_bytes = self.owner_db_path.stat().st_size if self.owner_db_path.exists() else 0
            return {
                "synced_at": synced_at,
                "users_count": len(enriched_users),
                "checkins_count": len(checkins),
                "penalties_count": len(penalties),
                "size_bytes": size_bytes,
                "path": str(self.owner_db_path),
            }


def _style_sheet(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
    header_fill = PatternFill(start_color="2D6A4F", end_color="2D6A4F", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, color="1B2420")

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 24

    for row_vals in rows:
        ws.append(row_vals)
        r_idx = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r_idx, column=col_idx)
            cell.font = body_font
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    ws.freeze_panes = "A2"
    if len(headers) > 0:
        last_col = get_column_letter(len(headers))
        ws.auto_filter.ref = f"A1:{last_col}{max(ws.max_row, 1)}"

    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for r in rows[:200]:
            val = r[col_idx - 1]
            if val is not None:
                max_len = max(max_len, min(len(str(val)), 46))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, min(max_len + 4, 48))


def build_xlsx_bytes(
    users_enriched: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    penalties: list[dict[str, Any]],
) -> bytes:
    wb = Workbook()

    # Лист 1: Люди
    ws_users = wb.active
    ws_users.title = "Люди"
    u_headers = [
        "Telegram ID", "Username", "Имя", "Возраст", "Привычка", "Стаж",
        "Мотивация", "Режим наказания", "Напоминание", "Анкета",
        "Серия", "Рекорд", "Чистых дней", "Срывов", "% чистоты",
        "Ср. настроение", "Активных заданий", "Последняя отметка", "Регистрация",
    ]
    u_rows = [
        [
            u["tg_id"],
            f"@{u['username']}" if u.get("username") else "",
            u.get("name") or "",
            u.get("age") or "",
            u.get("habit_name") or "",
            u.get("habit_duration") or "",
            u.get("motivation") or "",
            u.get("penalty_mode") or "",
            f"{u.get('reminder_time', '21:00')} (UTC+{u.get('tz_offset', 3)})" if u.get("reminder_enabled") else "Выкл",
            "Да" if u.get("onboarded") else "Нет",
            u.get("current_streak", 0),
            u.get("best_streak", 0),
            u.get("total_clean", 0),
            u.get("total_relapses", 0),
            u.get("clean_rate", 0),
            u.get("avg_mood") if u.get("avg_mood") is not None else "",
            u.get("active_penalties", 0),
            u.get("last_checkin_date") or "",
            u.get("created_at") or "",
        ]
        for u in users_enriched
    ]
    _style_sheet(ws_users, u_headers, u_rows)

    # Лист 2: Отметки
    ws_ci = wb.create_sheet("Отметки")
    c_headers = [
        "Дата", "Имя", "Username", "Telegram ID", "Привычка",
        "Статус", "Настроение (1-5)", "Оценка настроения", "Сила тяги (1-5)",
        "Триггер", "Теги дня", "Заметка (как прошёл день)", "Обновлено",
    ]
    c_rows = [
        [
            c["date"],
            c.get("user_name") or "",
            f"@{c['username']}" if c.get("username") else "",
            c["tg_id"],
            c.get("habit_name") or "",
            status_to_ru(c["status"]),
            c.get("mood"),
            MOOD_LABELS.get(int(c.get("mood") or 3), ""),
            c.get("craving"),
            c.get("trigger") or "",
            ", ".join(c.get("tags") or []) if isinstance(c.get("tags"), list) else str(c.get("tags") or ""),
            c.get("note") or "",
            c.get("updated_at") or "",
        ]
        for c in checkins
    ]
    _style_sheet(ws_ci, c_headers, c_rows)

    # Лист 3: Наказания
    ws_pen = wb.create_sheet("Наказания")
    p_headers = [
        "Дата срыва", "Имя", "Username", "Telegram ID",
        "Задание", "Описание", "Категория", "Статус",
        "Заметка о выполнении", "Создано", "Выполнено",
    ]
    p_rows = [
        [
            p["checkin_date"],
            p.get("user_name") or "",
            f"@{p['username']}" if p.get("username") else "",
            p["tg_id"],
            p["title"],
            p.get("description") or "",
            p.get("category") or "",
            penalty_status_to_ru(p["status"]),
            p.get("completion_note") or "",
            p.get("created_at") or "",
            p.get("completed_at") or "",
        ]
        for p in penalties
    ]
    _style_sheet(ws_pen, p_headers, p_rows)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_csv_bytes(
    table: str,
    users_enriched: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    penalties: list[dict[str, Any]],
) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")

    if table == "users":
        writer.writerow(["tg_id", "username", "name", "age", "habit_name", "onboarded", "current_streak", "best_streak", "total_clean", "total_relapses", "clean_rate", "avg_mood", "active_penalties", "last_checkin_date", "created_at"])
        for u in users_enriched:
            writer.writerow([
                u["tg_id"], u.get("username") or "", u.get("name") or "", u.get("age") or "",
                u.get("habit_name") or "", "Да" if u.get("onboarded") else "Нет",
                u.get("current_streak", 0), u.get("best_streak", 0), u.get("total_clean", 0),
                u.get("total_relapses", 0), u.get("clean_rate", 0),
                u.get("avg_mood") if u.get("avg_mood") is not None else "",
                u.get("active_penalties", 0), u.get("last_checkin_date") or "", u.get("created_at") or "",
            ])
    elif table == "penalties":
        writer.writerow(["id", "checkin_date", "tg_id", "username", "user_name", "title", "category", "status_ru", "completion_note", "completed_at"])
        for p in penalties:
            writer.writerow([
                p["id"], p["checkin_date"], p["tg_id"], p.get("username") or "", p.get("user_name") or "",
                p["title"], p.get("category") or "", penalty_status_to_ru(p["status"]),
                p.get("completion_note") or "", p.get("completed_at") or "",
            ])
    else:
        writer.writerow(["date", "tg_id", "username", "user_name", "habit_name", "status_ru", "mood", "mood_label", "craving", "trigger", "tags", "note"])
        for c in checkins:
            tags = ", ".join(c.get("tags") or []) if isinstance(c.get("tags"), list) else str(c.get("tags") or "")
            m = int(c.get("mood") or 3)
            writer.writerow([
                c["date"], c["tg_id"], c.get("username") or "", c.get("user_name") or "",
                c.get("habit_name") or "", status_to_ru(c["status"]), m, MOOD_LABELS.get(m, ""),
                c.get("craving"), c.get("trigger") or "", tags, c.get("note") or "",
            ])

    return out.getvalue().encode("utf-8-sig")
