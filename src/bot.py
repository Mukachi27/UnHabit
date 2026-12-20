"""Telegram-бот UnHabit (aiogram 3): анкета, ежедневные напоминания, чекины, наказания, SOS и советы."""

from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from .bot_storage import DatabaseFSMStorage
from .content import (
    ADVICE_LIBRARY,
    HABIT_NAMES,
    HABIT_PRESETS,
    MOOD_LEVELS,
    TRIGGERS,
    pick_daily_advice,
)
from .database import Database
from .owner_db import OwnerDatabase, build_xlsx_bytes, enrich_users_with_stats
from .stats import compute_stats, user_local_now, user_today

logger = logging.getLogger("unhabit.bot")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class OnboardingStates(StatesGroup):
    name = State()
    age = State()
    habit = State()
    habit_custom = State()
    motivation = State()
    penalty_mode = State()
    custom_penalty = State()
    reminder_time = State()


class CheckinStates(StatesGroup):
    note = State()


def _webapp_button(webapp_url: str, label: str = "Открыть UnHabit") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label, web_app=WebAppInfo(url=webapp_url))


def _main_kb(webapp_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_webapp_button(webapp_url, "Открыть UnHabit (Mini App)")],
            [
                InlineKeyboardButton(text="✅ Чистый день", callback_data="ci_status:clean"),
                InlineKeyboardButton(text="⚠️ Был срыв", callback_data="ci_status:relapse"),
            ],
            [
                InlineKeyboardButton(text="💡 Совет дня", callback_data="quick:advice"),
                InlineKeyboardButton(text="🫁 SOS-помощь", callback_data="quick:sos"),
            ],
        ]
    )


def _new_user_kb(webapp_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_webapp_button(webapp_url, "Пройти анкету в приложении")],
            [InlineKeyboardButton(text="Пройти анкету здесь в чате", callback_data="start_chat_onboarding")],
        ]
    )


def _mood_kb() -> InlineKeyboardMarkup:
    row = [
        InlineKeyboardButton(
            text=f"{m['level']} · {m['short']}",
            callback_data=f"ci_mood:{m['level']}",
        )
        for m in MOOD_LEVELS
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row[:3], row[3:]])


def _trigger_kb() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(TRIGGERS), 2):
        chunk = TRIGGERS[i : i + 2]
        rows.append(
            [InlineKeyboardButton(text=t, callback_data=f"ci_trigger:{idx + i}") for idx, t in enumerate(chunk)]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _days_word(n: int) -> str:
    n_abs = abs(n) % 100
    n1 = n_abs % 10
    if 11 <= n_abs <= 19:
        return "дней"
    if n1 == 1:
        return "день"
    if 2 <= n1 <= 4:
        return "дня"
    return "дней"


def create_bot_and_dispatcher(
    bot_token: str,
    webapp_url: str,
    db: Database,
    admin_tg_ids: tuple[int, ...] = (),
    owner_db: OwnerDatabase | None = None,
) -> tuple[Bot, Dispatcher]:
    bot = Bot(
        token=bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=DatabaseFSMStorage(db))
    router = Router()

    def _is_admin(tg_id: int | None) -> bool:
        return bool(tg_id is not None and tg_id in admin_tg_ids)

    @router.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext) -> None:
        await state.clear()
        tg_user = message.from_user
        if not tg_user:
            return
        user = await db.get_or_create_user(tg_user.id, tg_user.username or "", tg_user.first_name or "")

        if not user["onboarded"]:
            text = (
                "<b>Добро пожаловать в UnHabit</b>\n\n"
                "Я помогу спокойно и системно отказаться от вредной привычки:\n"
                "• короткие ежедневные напоминания и отметка настроения\n"
                "• наглядный календарь прогресса и триггеров\n"
                "• честное наказание за срыв (выбираете формат сами)\n"
                "• бесплатная база КПТ-советов и дыхательный SOS-таймер\n\n"
                "Начнём с короткой анкеты на 1 минуту:"
            )
            await message.answer(text, reply_markup=_new_user_kb(webapp_url))
            return

        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkins = await db.get_checkins(tg_user.id)
        stats = compute_stats(checkins, today_str)
        today_ci = next((c for c in checkins if c["date"] == today_str), None)
        pending = await db.get_pending_penalties(tg_user.id)

        name = html.escape(user.get("name") or tg_user.first_name or "друг")
        habit = html.escape(user.get("habit_name") or "ваша цель")
        streak = stats["current_streak"]
        status_line = (
            "Сегодня уже отмечено ✅"
            if today_ci and today_ci["status"] == "clean"
            else "Сегодня отмечен срыв ⚠️"
            if today_ci
            else "Сегодня ещё не отмечено"
        )
        pen_line = f"\nАктивное задание: <b>{html.escape(pending[0]['title'])}</b>" if pending else ""

        text = (
            f"С возвращением, <b>{name}</b>\n"
            f"Цель: {habit}\n"
            f"Серия: <b>{streak} {_days_word(streak)}</b> · Рекорд: {stats['best_streak']}\n"
            f"Статус: {status_line}{pen_line}"
        )
        await message.answer(text, reply_markup=_main_kb(webapp_url))

    # --- Анкета в чате (FSM) ---
    @router.callback_query(F.data == "start_chat_onboarding")
    async def cb_start_onboarding(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        await state.set_state(OnboardingStates.name)
        await callback.message.answer("Шаг 1 из 6. Как к вам обращаться? Напишите имя:")  # type: ignore[union-attr]

    @router.message(OnboardingStates.name)
    async def ob_name(message: Message, state: FSMContext) -> None:
        name = (message.text or "").strip()
        if not name or len(name) > 60:
            await message.answer("Введите короткое имя (до 60 символов).")
            return
        await state.update_data(name=name)
        await state.set_state(OnboardingStates.age)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Пропустить возраст", callback_data="ob_skip_age")]]
        )
        await message.answer(f"Приятно познакомиться, <b>{html.escape(name)}</b>! Шаг 2 из 6. Сколько вам лет?", reply_markup=kb)

    @router.callback_query(OnboardingStates.age, F.data == "ob_skip_age")
    async def ob_skip_age(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        await state.update_data(age=None)
        await _ask_habit(callback.message, state)  # type: ignore[arg-type]

    @router.message(OnboardingStates.age)
    async def ob_age(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        if not raw.isdigit() or not (12 <= int(raw) <= 100):
            await message.answer("Укажите число от 12 до 100 или нажмите «Пропустить».")
            return
        await state.update_data(age=int(raw))
        await _ask_habit(message, state)

    async def _ask_habit(msg: Message, state: FSMContext) -> None:
        await state.set_state(OnboardingStates.habit)
        rows: list[list[InlineKeyboardButton]] = []
        for i in range(0, len(HABIT_PRESETS), 2):
            chunk = HABIT_PRESETS[i : i + 2]
            rows.append([InlineKeyboardButton(text=p["name"], callback_data=f"ob_habit:{p['key']}") for p in chunk])
        await msg.answer("Шаг 3 из 6. От какой привычки хотите отказаться?", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    @router.callback_query(OnboardingStates.habit, F.data.startswith("ob_habit:"))
    async def ob_habit(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        key = (callback.data or "").split(":", 1)[1]
        if key == "custom":
            await state.set_state(OnboardingStates.habit_custom)
            await callback.message.answer("Напишите свою привычку одной короткой фразой:")  # type: ignore[union-attr]
            return
        await state.update_data(habit_key=key, habit_name=HABIT_NAMES.get(key, "Моя привычка"))
        await _ask_motivation(callback.message, state)  # type: ignore[arg-type]

    @router.message(OnboardingStates.habit_custom)
    async def ob_habit_custom(message: Message, state: FSMContext) -> None:
        name = (message.text or "").strip()
        if not name or len(name) > 80:
            await message.answer("Напишите короткое название (до 80 символов).")
            return
        await state.update_data(habit_key="custom", habit_name=name)
        await _ask_motivation(message, state)

    async def _ask_motivation(msg: Message, state: FSMContext) -> None:
        await state.set_state(OnboardingStates.motivation)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Пропустить", callback_data="ob_skip_mot")]]
        )
        await msg.answer(
            "Шаг 4 из 6. Зачем вам это? Эта фраза будет поддерживать вас в SOS-режиме:",
            reply_markup=kb,
        )

    @router.callback_query(OnboardingStates.motivation, F.data == "ob_skip_mot")
    async def ob_skip_mot(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        await state.update_data(motivation="")
        await _ask_penalty(callback.message, state)  # type: ignore[arg-type]

    @router.message(OnboardingStates.motivation)
    async def ob_motivation(message: Message, state: FSMContext) -> None:
        await state.update_data(motivation=(message.text or "").strip()[:500])
        await _ask_penalty(message, state)

    async def _ask_penalty(msg: Message, state: FSMContext) -> None:
        await state.set_state(OnboardingStates.penalty_mode)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Полезные задания (спорт / порядок / разбор)", callback_data="ob_pen:tasks")],
                [InlineKeyboardButton(text="Своё обещание", callback_data="ob_pen:custom")],
                [InlineKeyboardButton(text="3 жизни на месяц", callback_data="ob_pen:lives")],
            ]
        )
        await msg.answer("Шаг 5 из 6. Как действовать при срыве?", reply_markup=kb)

    @router.callback_query(OnboardingStates.penalty_mode, F.data.startswith("ob_pen:"))
    async def ob_penalty_mode(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        mode = (callback.data or "").split(":", 1)[1]
        await state.update_data(penalty_mode=mode)
        if mode == "custom":
            await state.set_state(OnboardingStates.custom_penalty)
            await callback.message.answer("Напишите ваше правило при срыве (например: «30 отжиманий или час без соцсетей»):")  # type: ignore[union-attr]
            return
        await _ask_reminder_time(callback.message, state)  # type: ignore[arg-type]

    @router.message(OnboardingStates.custom_penalty)
    async def ob_custom_penalty(message: Message, state: FSMContext) -> None:
        text = (message.text or "").strip()
        if not text:
            await message.answer("Опишите короткое правило.")
            return
        await state.update_data(custom_penalty=text[:240])
        await _ask_reminder_time(message, state)

    async def _ask_reminder_time(msg: Message, state: FSMContext) -> None:
        await state.set_state(OnboardingStates.reminder_time)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="20:00", callback_data="ob_time:20:00"),
                    InlineKeyboardButton(text="21:00", callback_data="ob_time:21:00"),
                    InlineKeyboardButton(text="22:00", callback_data="ob_time:22:00"),
                ]
            ]
        )
        await msg.answer(
            "Шаг 6 из 6. Во сколько напоминать отметиться (время МСК, можно изменить позже в Mini App)? "
            "Нажмите кнопку или отправьте в формате <code>ЧЧ:ММ</code>:",
            reply_markup=kb,
        )

    @router.callback_query(OnboardingStates.reminder_time, F.data.startswith("ob_time:"))
    async def ob_time_cb(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        t = (callback.data or "").split(":", 1)[1]
        await _finish_onboarding(callback.from_user.id, callback.message, state, t)  # type: ignore[arg-type]

    @router.message(OnboardingStates.reminder_time)
    async def ob_time_msg(message: Message, state: FSMContext) -> None:
        t = (message.text or "").strip()
        if not TIME_RE.match(t):
            await message.answer("Укажите время в формате <code>ЧЧ:ММ</code>, например <code>21:30</code>.")
            return
        if message.from_user:
            await _finish_onboarding(message.from_user.id, message, state, t)

    async def _finish_onboarding(tg_id: int, msg: Message, state: FSMContext, reminder_time: str) -> None:
        data = await state.get_data()
        await db.get_or_create_user(tg_id)
        await db.update_user(
            tg_id,
            {
                "name": data.get("name", ""),
                "age": data.get("age"),
                "habit_key": data.get("habit_key", "custom"),
                "habit_name": data.get("habit_name", "Моя привычка"),
                "motivation": data.get("motivation", ""),
                "penalty_mode": data.get("penalty_mode", "tasks"),
                "custom_penalty": data.get("custom_penalty", ""),
                "reminder_enabled": True,
                "reminder_time": reminder_time,
                "tz_offset": 3,
                "onboarded": True,
            },
        )
        await state.clear()
        await msg.answer(
            f"Готово! Анкета сохранена.\n"
            f"Привычка: <b>{html.escape(data.get('habit_name', 'Моя привычка'))}</b>\n"
            f"Напоминание: каждый день в <b>{reminder_time}</b>\n\n"
            "Открывайте календарь и отмечайтесь в удобном Mini App:",
            reply_markup=_main_kb(webapp_url),
        )

    # --- Ежедневная отметка (через команду или напоминание) ---
    @router.message(Command("checkin"))
    async def cmd_checkin(message: Message, state: FSMContext) -> None:
        await state.clear()
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Чистый день", callback_data="ci_status:clean"),
                    InlineKeyboardButton(text="⚠️ Был срыв", callback_data="ci_status:relapse"),
                ]
            ]
        )
        await message.answer("Как прошёл сегодняшний день?", reply_markup=kb)

    @router.callback_query(F.data.startswith("ci_status:"))
    async def cb_ci_status(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        status = (callback.data or "").split(":", 1)[1]
        await state.update_data(ci_status=status, ci_trigger="")
        label = "Чистый день — отлично!" if status == "clean" else "Принял без осуждения — это опыт."
        await callback.message.answer(f"{label}\nКак ваше настроение сегодня (1–5)?", reply_markup=_mood_kb())  # type: ignore[union-attr]

    @router.callback_query(F.data.startswith("ci_mood:"))
    async def cb_ci_mood(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        mood = int((callback.data or "").split(":", 1)[1])
        data = await state.get_data()
        await state.update_data(ci_mood=mood)
        if data.get("ci_status") == "relapse":
            await callback.message.answer("Что стало главным триггером?", reply_markup=_trigger_kb())  # type: ignore[union-attr]
            return
        await _ask_ci_note(callback.message, state)  # type: ignore[arg-type]

    @router.callback_query(F.data.startswith("ci_trigger:"))
    async def cb_ci_trigger(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        idx = int((callback.data or "").split(":", 1)[1])
        trigger = TRIGGERS[idx] if 0 <= idx < len(TRIGGERS) else "Другое"
        await state.update_data(ci_trigger=trigger)
        await _ask_ci_note(callback.message, state)  # type: ignore[arg-type]

    async def _ask_ci_note(msg: Message, state: FSMContext) -> None:
        await state.set_state(CheckinStates.note)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Сохранить без заметки", callback_data="ci_skip_note")]]
        )
        await msg.answer("Напишите пару слов: как прошёл день? (или нажмите кнопку ниже)", reply_markup=kb)

    @router.callback_query(CheckinStates.note, F.data == "ci_skip_note")
    async def cb_ci_skip_note(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        await _commit_checkin(callback.from_user.id, callback.message, state, "")  # type: ignore[arg-type]

    @router.message(CheckinStates.note)
    async def msg_ci_note(message: Message, state: FSMContext) -> None:
        if message.from_user:
            await _commit_checkin(message.from_user.id, message, state, (message.text or "").strip())

    async def _commit_checkin(tg_id: int, msg: Message, state: FSMContext, note: str) -> None:
        data = await state.get_data()
        status = data.get("ci_status", "clean")
        mood = int(data.get("ci_mood", 3))
        trigger = data.get("ci_trigger", "")
        user = await db.get_or_create_user(tg_id)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)

        saved, created_penalty = await db.upsert_checkin(
            tg_id=tg_id,
            checkin_date=today_str,
            status=status,
            mood=mood,
            craving=4 if status == "relapse" else 2,
            note=note,
            trigger=trigger,
        )
        checkins = await db.get_checkins(tg_id)
        stats = compute_stats(checkins, today_str)
        await state.clear()

        if status == "clean":
            streak = stats["current_streak"]
            text = (
                f"Отметка сохранена ✅\n"
                f"Текущая серия: <b>{streak} {_days_word(streak)}</b> · Настроение: {mood}/5"
            )
            await msg.answer(text, reply_markup=_main_kb(webapp_url))
        else:
            pen_block = ""
            buttons: list[list[InlineKeyboardButton]] = []
            if created_penalty:
                pen_block = (
                    f"\n\n<b>Наказание / разбор на сегодня:</b>\n"
                    f"• {html.escape(created_penalty['title'])}\n"
                    f"{html.escape(created_penalty['description'])}"
                )
                buttons.append(
                    [InlineKeyboardButton(text="✅ Выполнил задание", callback_data=f"pen_done:{created_penalty['id']}")]
                )
            buttons.append([_webapp_button(webapp_url, "Открыть календарь")])
            text = (
                "Запись сохранена. Один срыв не перечёркивает ваш прошлый прогресс — "
                f"всего чистых дней: <b>{stats['total_clean']}</b>.{pen_block}"
            )
            await msg.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

    # --- Наказания ---
    @router.message(Command("penalty"))
    async def cmd_penalty(message: Message) -> None:
        if not message.from_user:
            return
        pending = await db.get_pending_penalties(message.from_user.id)
        if not pending:
            await message.answer("Активных заданий нет — вы молодец.", reply_markup=_main_kb(webapp_url))
            return
        lines = ["<b>Активные задания после срыва:</b>"]
        kb_rows: list[list[InlineKeyboardButton]] = []
        for p in pending[:5]:
            lines.append(f"\n• <b>{html.escape(p['title'])}</b> ({p['checkin_date']})\n{html.escape(p['description'])}")
            kb_rows.append([InlineKeyboardButton(text=f"✅ Выполнил: {p['title'][:28]}", callback_data=f"pen_done:{p['id']}")])
        kb_rows.append([_webapp_button(webapp_url, "Открыть в приложении")])
        await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))

    @router.callback_query(F.data.startswith("pen_done:"))
    async def cb_pen_done(callback: CallbackQuery) -> None:
        await callback.answer("Отмечено!")
        pen_id = int((callback.data or "").split(":", 1)[1])
        updated = await db.complete_penalty(callback.from_user.id, pen_id)
        if updated:
            await callback.message.answer(  # type: ignore[union-attr]
                f"Задание <b>«{html.escape(updated['title'])}»</b> выполнено. Хорошая работа — двигаемся дальше!"
            )
        else:
            await callback.message.answer("Это задание уже закрыто или не найдено.")  # type: ignore[union-attr]

    # --- Советы ---
    async def _send_advice(tg_id: int, target_msg: Message, random_extra: bool = False) -> None:
        user = await db.get_or_create_user(tg_id)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkins = await db.get_checkins(tg_id)
        stats = compute_stats(checkins, today_str)
        last_ci = checkins[-1] if checkins else None
        if random_extra:
            import random

            advice = random.choice(ADVICE_LIBRARY)
        else:
            advice = pick_daily_advice(user, stats["current_streak"], last_ci, today_str)

        steps_text = "\n".join(f"{i + 1}. {html.escape(s)}" for i, s in enumerate(advice["steps"]))
        text = (
            f"<b>{html.escape(advice['title'])}</b>\n"
            f"{html.escape(advice['summary'])}\n\n"
            f"{steps_text}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Ещё совет", callback_data="quick:advice_next")],
                [_webapp_button(webapp_url, "Все советы в приложении")],
            ]
        )
        await target_msg.answer(text, reply_markup=kb)

    @router.message(Command("advice"))
    async def cmd_advice(message: Message) -> None:
        if message.from_user:
            await _send_advice(message.from_user.id, message, random_extra=False)

    @router.callback_query(F.data == "quick:advice")
    async def cb_quick_advice(callback: CallbackQuery) -> None:
        await callback.answer()
        await _send_advice(callback.from_user.id, callback.message, random_extra=False)  # type: ignore[arg-type]

    @router.callback_query(F.data == "quick:advice_next")
    async def cb_quick_advice_next(callback: CallbackQuery) -> None:
        await callback.answer()
        await _send_advice(callback.from_user.id, callback.message, random_extra=True)  # type: ignore[arg-type]

    # --- SOS ---
    async def _send_sos(tg_id: int, target_msg: Message) -> None:
        user = await db.get_or_create_user(tg_id)
        mot = (user.get("motivation") or "").strip()
        mot_block = f"\n\n<b>Ваша причина:</b> «{html.escape(mot)}»" if mot else ""
        text = (
            "<b>SOS — переждём волну тяги</b>\n\n"
            "1. Сделайте 3 цикла дыхания <b>4–7–8</b>: вдох 4с → задержка 7с → медленный выдох 8с.\n"
            "2. Выпейте стакан воды и смените комнату.\n"
            "3. Подождите 10 минут — пик импульса почти всегда спадает."
            f"{mot_block}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[_webapp_button(webapp_url, "Запустить таймер дыхания")]]
        )
        await target_msg.answer(text, reply_markup=kb)

    @router.message(Command("sos"))
    async def cmd_sos(message: Message) -> None:
        if message.from_user:
            await _send_sos(message.from_user.id, message)

    @router.callback_query(F.data == "quick:sos")
    async def cb_quick_sos(callback: CallbackQuery) -> None:
        await callback.answer()
        await _send_sos(callback.from_user.id, callback.message)  # type: ignore[arg-type]

    # --- Статистика ---
    @router.message(Command("stats"))
    async def cmd_stats(message: Message) -> None:
        if not message.from_user:
            return
        user = await db.get_or_create_user(message.from_user.id)
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        today_str = user_today(tz)
        checkins = await db.get_checkins(message.from_user.id)
        stats = compute_stats(checkins, today_str)
        avg = f"{stats['avg_mood']}/5" if stats["avg_mood"] is not None else "—"
        text = (
            f"<b>Статистика UnHabit</b>\n"
            f"Текущая серия: <b>{stats['current_streak']} {_days_word(stats['current_streak'])}</b>\n"
            f"Рекорд: <b>{stats['best_streak']} {_days_word(stats['best_streak'])}</b>\n"
            f"Чистых дней: <b>{stats['total_clean']}</b> ({stats['clean_rate']}%)\n"
            f"Срывов: {stats['total_relapses']}\n"
            f"Среднее настроение: {avg}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[_webapp_button(webapp_url, "Открыть календарь")]]
        )
        await message.answer(text, reply_markup=kb)

    # --- Настройки ---
    @router.message(Command("settings"))
    async def cmd_settings(message: Message) -> None:
        if not message.from_user:
            return
        user = await db.get_or_create_user(message.from_user.id)
        rem_state = "включены" if user["reminder_enabled"] else "выключены"
        toggle_label = "Выключить напоминания" if user["reminder_enabled"] else "Включить напоминания"
        text = (
            "<b>Настройки</b>\n"
            f"Напоминания: {rem_state} ({user['reminder_time']}, UTC+{user['tz_offset']})\n"
            f"Режим наказания: {user['penalty_mode']}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=toggle_label, callback_data="set:toggle_rem")],
                [_webapp_button(webapp_url, "Все настройки в Mini App")],
            ]
        )
        await message.answer(text, reply_markup=kb)

    @router.callback_query(F.data == "set:toggle_rem")
    async def cb_toggle_rem(callback: CallbackQuery) -> None:
        await callback.answer()
        user = await db.get_or_create_user(callback.from_user.id)
        new_val = not user["reminder_enabled"]
        await db.update_user(callback.from_user.id, {"reminder_enabled": new_val})
        await callback.message.answer(  # type: ignore[union-attr]
            f"Ежедневные напоминания {'включены' if new_val else 'выключены'}."
        )

    # --- Скрытая команда /admin для владельца ---
    async def _send_admin_summary(target_msg: Message) -> None:
        users = await db.get_all_users(include_demo=False)
        checkins = await db.get_all_checkins_admin(include_demo=False, limit=100000)
        penalties = await db.get_all_penalties_admin(include_demo=False, limit=100000)
        today_str = user_today(3)

        onboarded = sum(1 for u in users if u.get("onboarded"))
        today_cnt = len({c["tg_id"] for c in checkins if c["date"] == today_str})
        clean_cnt = sum(1 for c in checkins if c["status"] == "clean")
        clean_rate = round((clean_cnt / len(checkins)) * 100) if checkins else 0
        pending_cnt = sum(1 for p in penalties if p["status"] == "pending")

        lines = [
            "<b>База владельца UnHabit</b>",
            f"Людей: <b>{len(users)}</b> (прошли анкету: {onboarded})",
            f"Отметок: <b>{len(checkins)}</b> · Сегодня: {today_cnt}",
            f"Устойчивость: <b>{clean_rate}%</b> · Активных заданий: {pending_cnt}",
        ]
        if checkins:
            lines.append("\n<b>Последние отметки:</b>")
            for c in checkins[:5]:
                who = html.escape(c.get("user_name") or c.get("username") or str(c["tg_id"]))
                st = "✅" if c["status"] == "clean" else "⚠️"
                note = (c.get("note") or "").strip()
                note_part = f" — «{html.escape(note[:45])}{'…' if len(note) > 45 else ''}»" if note else ""
                lines.append(f"• {c['date']} · <b>{who}</b> {st} {c['mood']}/5{note_part}")
        else:
            lines.append("\nОтметок пока нет.")

        admin_url = f"{webapp_url}/admin"
        kb_rows: list[list[InlineKeyboardButton]] = []
        if admin_url.startswith("https://"):
            kb_rows.append([InlineKeyboardButton(text="Открыть базу владельца", web_app=WebAppInfo(url=admin_url))])
        kb_rows.append(
            [
                InlineKeyboardButton(text="Скачать .sqlite", callback_data="admin:dl_sqlite"),
                InlineKeyboardButton(text="Скачать Excel", callback_data="admin:dl_xlsx"),
            ]
        )
        kb_rows.append([InlineKeyboardButton(text="Обновить сводку", callback_data="admin:refresh")])
        await target_msg.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))

    @router.message(Command("admin"))
    async def cmd_admin(message: Message) -> None:
        if not message.from_user or not _is_admin(message.from_user.id):
            await message.answer("Эта команда доступна только владельцу бота.")
            return
        await _send_admin_summary(message)

    @router.callback_query(F.data.startswith("admin:"))
    async def cb_admin_action(callback: CallbackQuery) -> None:
        if not _is_admin(callback.from_user.id):
            await callback.answer("Доступ только для владельца", show_alert=True)
            return
        action = (callback.data or "").split(":", 1)[1]
        if action == "refresh":
            await callback.answer("Обновляю…")
            await _send_admin_summary(callback.message)  # type: ignore[arg-type]
        elif action == "dl_sqlite":
            if owner_db is None:
                await callback.answer("Отдельная БД не подключена", show_alert=True)
                return
            await callback.answer("Готовлю файл базы…")
            await owner_db.sync_from_main(db)
            raw = owner_db.owner_db_path.read_bytes()
            doc = BufferedInputFile(raw, filename="unhabit-owner-db.sqlite")
            await callback.message.answer_document(doc, caption="Отдельная база владельца (SQLite)")  # type: ignore[union-attr]
        elif action == "dl_xlsx":
            await callback.answer("Собираю Excel…")
            if owner_db is not None:
                await owner_db.sync_from_main(db)
            users = await db.get_all_users(include_demo=False)
            checkins = await db.get_all_checkins_admin(include_demo=False, limit=100000)
            penalties = await db.get_all_penalties_admin(include_demo=False, limit=100000)
            enriched = enrich_users_with_stats(users, checkins, penalties)
            raw = build_xlsx_bytes(enriched, checkins, penalties)
            doc = BufferedInputFile(raw, filename="unhabit-owner-report.xlsx")
            await callback.message.answer_document(doc, caption="Отчёт владельца (Люди, Отметки, Наказания)")  # type: ignore[union-attr]

    dp.include_router(router)
    return bot, dp


async def configure_bot_menu(bot: Bot, webapp_url: str) -> None:
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Главная и Mini App"),
                BotCommand(command="checkin", description="Отметиться за сегодня"),
                BotCommand(command="stats", description="Серия и статистика"),
                BotCommand(command="penalty", description="Активные задания после срыва"),
                BotCommand(command="advice", description="Психологический совет дня"),
                BotCommand(command="sos", description="Экстренная помощь при тяге"),
                BotCommand(command="settings", description="Настройки напоминаний"),
            ]
        )
        if webapp_url.startswith("https://"):
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Открыть UnHabit",
                    web_app=WebAppInfo(url=webapp_url),
                )
            )
        logger.info("Команды и кнопка меню Mini App настроены (%s)", webapp_url)
    except Exception as exc:
        logger.warning("Не удалось настроить меню бота: %s", exc)


def _is_reminder_due(now_mins: int, target_mins: int, window_minutes: int) -> bool:
    if window_minutes <= 2:
        return abs(now_mins - target_mins) <= window_minutes
    delta = (now_mins - target_mins) % 1440
    return 0 <= delta < window_minutes


async def run_reminders_once(
    bot: Bot,
    db: Database,
    webapp_url: str,
    window_minutes: int = 2,
    use_cache: bool = True,
) -> dict[str, int]:
    """Один проход проверки расписания напоминаний (подходит и для polling-цикла, и для serverless cron)."""
    checked = 0
    sent = 0
    skipped = 0
    users = await (db.get_users_for_reminder_cached() if use_cache else db.get_users_for_reminder())
    for user in users:
        checked += 1
        tz = int(user.get("tz_offset") if user.get("tz_offset") is not None else 3)
        local_now = user_local_now(tz)
        today_str = local_now.date().isoformat()

        if user.get("last_reminded_date") == today_str:
            skipped += 1
            continue

        rem_time = str(user.get("reminder_time") or "21:00")
        if not TIME_RE.match(rem_time):
            skipped += 1
            continue
        target_h, target_m = map(int, rem_time.split(":"))
        now_mins = local_now.hour * 60 + local_now.minute
        target_mins = target_h * 60 + target_m
        if not _is_reminder_due(now_mins, target_mins, window_minutes):
            skipped += 1
            continue

        existing = await db.get_checkin_by_date(user["tg_id"], today_str)
        if existing is not None:
            await db.mark_reminded(user["tg_id"], today_str)
            skipped += 1
            continue

        name = html.escape(user.get("name") or "друг")
        habit = html.escape(user.get("habit_name") or "привычки")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [_webapp_button(webapp_url, "Отметиться в UnHabit")],
                [
                    InlineKeyboardButton(text="✅ Чистый день", callback_data="ci_status:clean"),
                    InlineKeyboardButton(text="⚠️ Был срыв", callback_data="ci_status:relapse"),
                ],
            ]
        )
        try:
            await bot.send_message(
                chat_id=user["tg_id"],
                text=(
                    f"Привет, <b>{name}</b>! Пора коротко отметиться за сегодня.\n"
                    f"Как прошёл день без <i>{habit}</i> и какое сейчас настроение?"
                ),
                reply_markup=kb,
            )
            await db.mark_reminded(user["tg_id"], today_str)
            sent += 1
        except Exception as exc:
            logger.warning("Не удалось отправить напоминание %s: %s", user["tg_id"], exc)

    return {"checked": checked, "sent": sent, "skipped": skipped}


async def reminder_loop(bot: Bot, db: Database, webapp_url: str, stop_event: asyncio.Event) -> None:
    """Проверяет расписание каждые 30 секунд и отправляет ежедневные напоминания."""
    while not stop_event.is_set():
        try:
            await run_reminders_once(bot, db, webapp_url, window_minutes=2, use_cache=True)
        except Exception as exc:
            logger.exception("Ошибка в reminder_loop: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass
