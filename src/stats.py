"""Чистые функции расчёта статистики, серий и прогресса по дням."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .content import MILESTONES


def user_today(tz_offset: int = 3) -> str:
    """Возвращает текущую локальную дату пользователя в формате YYYY-MM-DD."""
    now_utc = datetime.now(timezone.utc)
    local_now = now_utc + timedelta(hours=tz_offset)
    return local_now.date().isoformat()


def user_local_now(tz_offset: int = 3) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=tz_offset)


def _parse_iso(date_str: str) -> date:
    return date.fromisoformat(date_str)


def compute_stats(checkins: list[dict[str, Any]], today_str: str) -> dict[str, Any]:
    """Считает текущую и лучшую серию, процент чистоты, среднее настроение, вехи и триггеры."""
    by_date: dict[str, dict[str, Any]] = {}
    for row in checkins:
        by_date[row["date"]] = row

    today_d = _parse_iso(today_str)

    # Текущая серия: начинаем с сегодня, если отмечено как clean;
    # если сегодня ещё не отмечено — начинаем со вчерашнего дня.
    current_streak = 0
    cursor = today_d
    today_row = by_date.get(today_str)
    if today_row is None:
        cursor = today_d - timedelta(days=1)
    elif today_row.get("status") == "relapse":
        current_streak = 0
        cursor = None  # type: ignore[assignment]

    if cursor is not None:
        while True:
            row = by_date.get(cursor.isoformat())
            if row and row.get("status") == "clean":
                current_streak += 1
                cursor -= timedelta(days=1)
            else:
                break

    # Лучшая серия по всей истории
    sorted_dates = sorted(by_date.keys())
    best_streak = 0
    run = 0
    prev_date: date | None = None
    for d_str in sorted_dates:
        row = by_date[d_str]
        d = _parse_iso(d_str)
        if row.get("status") == "clean":
            if prev_date is not None and (d - prev_date).days == 1:
                run += 1
            else:
                run = 1
            if run > best_streak:
                best_streak = run
            prev_date = d
        else:
            run = 0
            prev_date = None

    total_clean = sum(1 for r in by_date.values() if r.get("status") == "clean")
    total_relapses = sum(1 for r in by_date.values() if r.get("status") == "relapse")
    total_checkins = total_clean + total_relapses
    clean_rate = round((total_clean / total_checkins) * 100) if total_checkins > 0 else 0

    moods = [int(r["mood"]) for r in by_date.values() if r.get("mood") in (1, 2, 3, 4, 5)]
    avg_mood = round(sum(moods) / len(moods), 1) if moods else None

    mood_distribution = {str(level): 0 for level in range(1, 6)}
    for m in moods:
        mood_distribution[str(m)] += 1

    trigger_counter: Counter[str] = Counter()
    for r in by_date.values():
        trig = (r.get("trigger") or "").strip()
        if trig and r.get("status") == "relapse":
            trigger_counter[trig] += 1
    top_triggers = [
        {"name": name, "count": count}
        for name, count in trigger_counter.most_common(5)
    ]

    # Следующая веха
    prev_milestone = 0
    next_milestone = MILESTONES[-1]
    for m in MILESTONES:
        if current_streak < m:
            next_milestone = m
            break
        prev_milestone = m

    if current_streak >= MILESTONES[-1]:
        milestone_progress = 100
        days_to_milestone = 0
    else:
        milestone_progress = max(0, min(100, round((current_streak / max(next_milestone, 1)) * 100)))
        days_to_milestone = max(0, next_milestone - current_streak)

    return {
        "current_streak": current_streak,
        "best_streak": best_streak,
        "total_clean": total_clean,
        "total_relapses": total_relapses,
        "total_checkins": total_checkins,
        "clean_rate": clean_rate,
        "avg_mood": avg_mood,
        "next_milestone": next_milestone,
        "prev_milestone": prev_milestone,
        "days_to_milestone": days_to_milestone,
        "milestone_progress": milestone_progress,
        "mood_distribution": mood_distribution,
        "top_triggers": top_triggers,
    }


def compute_month_summary(checkins: list[dict[str, Any]]) -> dict[str, Any]:
    clean_days = sum(1 for r in checkins if r.get("status") == "clean")
    relapse_days = sum(1 for r in checkins if r.get("status") == "relapse")
    total = clean_days + relapse_days
    clean_rate = round((clean_days / total) * 100) if total > 0 else 0

    moods = [int(r["mood"]) for r in checkins if r.get("mood") in (1, 2, 3, 4, 5)]
    avg_mood = round(sum(moods) / len(moods), 1) if moods else None

    mood_distribution = {str(level): 0 for level in range(1, 6)}
    for m in moods:
        mood_distribution[str(m)] += 1

    trigger_counter: Counter[str] = Counter()
    for r in checkins:
        trig = (r.get("trigger") or "").strip()
        if trig and r.get("status") == "relapse":
            trigger_counter[trig] += 1

    return {
        "clean_days": clean_days,
        "relapse_days": relapse_days,
        "total_days": total,
        "clean_rate": clean_rate,
        "avg_mood": avg_mood,
        "mood_distribution": mood_distribution,
        "top_triggers": [
            {"name": name, "count": count}
            for name, count in trigger_counter.most_common(4)
        ],
    }
