"""Официальная проверка подписи Telegram Mini App initData и безопасный демо-режим."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import zlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl


@dataclass(frozen=True)
class AuthUser:
    tg_id: int
    username: str = ""
    first_name: str = ""
    is_demo: bool = False


@dataclass(frozen=True)
class AdminActor:
    via: str  # "token" | "telegram"
    tg_id: int | None = None
    username: str = ""


class AuthError(ValueError):
    """Ошибка проверки Telegram initData."""


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age_seconds: int = 86400,
) -> AuthUser:
    if not init_data or not bot_token:
        raise AuthError("Отсутствуют данные авторизации Telegram")

    pairs = parse_qsl(init_data, keep_blank_values=True)
    data: dict[str, str] = {}
    received_hash = ""
    for key, value in pairs:
        if key == "hash":
            received_hash = value
        else:
            data[key] = value

    if not received_hash:
        raise AuthError("Не найден hash в initData")

    data_check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise AuthError("Подпись initData не прошла проверку")

    auth_date_raw = data.get("auth_date", "")
    if auth_date_raw:
        try:
            auth_date = int(auth_date_raw)
        except ValueError as exc:
            raise AuthError("Некорректный auth_date") from exc
        if max_age_seconds > 0 and (time.time() - auth_date) > max_age_seconds:
            raise AuthError("Сессия Telegram устарела, откройте приложение заново")

    user_raw = data.get("user")
    if not user_raw:
        raise AuthError("В initData отсутствует объект user")

    try:
        user_obj: dict[str, Any] = json.loads(user_raw)
    except json.JSONDecodeError as exc:
        raise AuthError("Не удалось разобрать данные пользователя Telegram") from exc

    tg_id = user_obj.get("id")
    if not isinstance(tg_id, int) or tg_id <= 0:
        raise AuthError("Некорректный Telegram user id")

    return AuthUser(
        tg_id=tg_id,
        username=str(user_obj.get("username") or "").strip(),
        first_name=str(user_obj.get("first_name") or "").strip(),
        is_demo=False,
    )


def make_demo_user(session_token: str | None) -> AuthUser:
    """Формирует строго отрицательный tg_id для браузерной демо-сессии."""
    clean = (session_token or "default-browser-demo").strip()[:128] or "default-browser-demo"
    crc = zlib.crc32(clean.encode("utf-8")) & 0xFFFFFFFF
    demo_id = -((crc % 1_000_000_000) + 1000)
    return AuthUser(
        tg_id=demo_id,
        username="demo_preview",
        first_name="Гость",
        is_demo=True,
    )


def resolve_auth_user(
    init_data: str | None,
    demo_session: str | None,
    bot_token: str,
    allow_browser_demo: bool,
) -> AuthUser:
    if init_data and init_data.strip():
        return verify_telegram_init_data(init_data.strip(), bot_token)

    if allow_browser_demo:
        return make_demo_user(demo_session)

    raise AuthError("Приложение должно быть открыто внутри Telegram")


def verify_admin_access(
    init_data: str | None,
    admin_token_header: str | None,
    bot_token: str,
    admin_tg_ids: tuple[int, ...],
    admin_token: str,
) -> AdminActor:
    """Проверяет доступ владельца по X-Admin-Token или по подписанному Telegram initData."""
    if admin_token and admin_token_header and admin_token_header.strip():
        if hmac.compare_digest(admin_token_header.strip(), admin_token):
            return AdminActor(via="token")
        raise AuthError("Неверный ключ владельца")

    if init_data and init_data.strip():
        tg_user = verify_telegram_init_data(init_data.strip(), bot_token)
        if tg_user.tg_id in admin_tg_ids:
            return AdminActor(via="telegram", tg_id=tg_user.tg_id, username=tg_user.username)
        raise PermissionError("Доступ только для владельца")

    raise AuthError("Требуется ключ владельца или вход из Telegram")
