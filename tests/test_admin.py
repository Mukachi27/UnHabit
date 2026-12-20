"""Автотесты отдельной базы данных владельца, защиты /api/admin/* и экспортов."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
from openpyxl import load_workbook

from src.api import create_app
from src.config import Settings
from src.database import Database
from src.owner_db import OwnerDatabase


def _signed_init_data(bot_token: str, user: dict) -> str:
    payload = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{k}={payload[k]}" for k in sorted(payload.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(payload)


def test_owner_db_sync_auth_and_exports(tmp_path: Path) -> None:
    async def _run() -> None:
        token = "999999:OWNER_TEST_TOKEN"
        owner_id = 819051985
        regular_id = 1995217471
        admin_secret = "super-secret-admin-key-123"

        main_db_path = tmp_path / "main.db"
        owner_db_path = tmp_path / "owner_db.sqlite"

        db = Database(main_db_path)
        await db.init()
        owner_db = OwnerDatabase(owner_db_path)
        db.set_on_real_change(lambda: owner_db.sync_from_main(db))  # type: ignore[arg-type,return-value]

        settings = Settings(
            bot_token=token,
            webapp_url="https://unhabit.example.com",
            host="127.0.0.1",
            port=8798,
            db_path=main_db_path,
            allow_browser_demo=True,
            web_dir=Path(__file__).resolve().parent.parent / "src" / "web",
            owner_db_path=owner_db_path,
            admin_tg_ids=(owner_id,),
            admin_token=admin_secret,
        )
        app = create_app(settings, db, owner_db=owner_db)

        owner_headers = {"X-Telegram-Init-Data": _signed_init_data(token, {"id": owner_id, "first_name": "Владелец", "username": "owner"})}
        regular_headers = {"X-Telegram-Init-Data": _signed_init_data(token, {"id": regular_id, "first_name": "Алиса", "username": "alice"})}
        token_headers = {"X-Admin-Token": admin_secret}

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Страница /admin отдаётся без секретов
            page = await client.get("/admin")
            assert page.status_code == 200
            assert admin_secret not in page.text

            # 2. Защита API владельца
            assert (await client.get("/api/admin/overview")).status_code == 401
            assert (await client.get("/api/admin/overview", headers={"X-Admin-Token": "wrong"})).status_code == 401
            assert (await client.get("/api/admin/overview", headers={"X-Demo-Session": "guest"})).status_code == 401
            assert (await client.get("/api/admin/overview", headers=regular_headers)).status_code == 403

            # 3. Реальный пользователь проходит анкету и отмечает срыв (owner_db синхронизируется сам)
            r_ob = await client.post(
                "/api/onboarding",
                headers=regular_headers,
                json={
                    "name": "Алиса",
                    "age": 22,
                    "habit_key": "nails",
                    "motivation": "Красивые руки",
                    "penalty_mode": "tasks",
                    "reminder_enabled": True,
                    "reminder_time": "21:00",
                    "tz_offset": 3,
                },
            )
            assert r_ob.status_code == 200
            today_str = r_ob.json()["today"]

            r_ci = await client.post(
                "/api/checkins",
                headers=regular_headers,
                json={
                    "date": today_str,
                    "status": "relapse",
                    "mood": 2,
                    "craving": 4,
                    "trigger": "Стресс",
                    "tags": ["Был стресс"],
                    "note": "Устала после учёбы",
                },
            )
            assert r_ci.status_code == 200

            # 4. Демо-сессия не должна попадать в owner_db.sqlite
            await client.post("/api/demo/seed", headers={"X-Demo-Session": "demo-user-x"})

            # Проверяем содержимое отдельного файла owner_db.sqlite напрямую через sqlite3
            assert owner_db_path.exists()
            with sqlite3.connect(owner_db_path) as con:
                u_ids = [r[0] for r in con.execute("SELECT tg_id FROM owner_users").fetchall()]
                assert regular_id in u_ids
                assert all(uid > 0 for uid in u_ids)
                notes = [r[0] for r in con.execute("SELECT note FROM owner_checkins").fetchall()]
                assert "Устала после учёбы" in notes
                pen_count = con.execute("SELECT COUNT(*) FROM owner_penalties").fetchone()[0]
                assert pen_count == 1

            # 5. Вход владельца по токену и по Telegram initData
            ov_tok = await client.get("/api/admin/overview", headers=token_headers)
            assert ov_tok.status_code == 200
            assert ov_tok.json()["kpis"]["total_users"] == 1
            assert ov_tok.json()["kpis"]["total_checkins"] == 1
            assert ov_tok.json()["actor"]["via"] == "token"

            ov_tg = await client.get("/api/admin/overview", headers=owner_headers)
            assert ov_tg.status_code == 200
            assert ov_tg.json()["actor"]["via"] == "telegram"

            # 6. Список пользователей (с фильтром include_demo=true видно и демо)
            users_real = await client.get("/api/admin/users", headers=token_headers)
            assert users_real.status_code == 200
            assert users_real.json()["total"] == 1

            users_all = await client.get("/api/admin/users?include_demo=true", headers=token_headers)
            assert users_all.status_code == 200
            assert users_all.json()["total"] == 2

            # 7. Карточка человека
            detail = await client.get(f"/api/admin/users/{regular_id}", headers=token_headers)
            assert detail.status_code == 200
            assert detail.json()["user"]["name"] == "Алиса"
            assert len(detail.json()["checkins"]) == 1
            assert len(detail.json()["penalties"]) == 1

            # 8. Экспорт SQLite
            exp_sql = await client.get("/api/admin/export/sqlite", headers=token_headers)
            assert exp_sql.status_code == 200
            assert exp_sql.content.startswith(b"SQLite format 3\x00")

            # 9. Экспорт Excel (.xlsx)
            exp_xlsx = await client.get("/api/admin/export/xlsx", headers=token_headers)
            assert exp_xlsx.status_code == 200
            assert exp_xlsx.content.startswith(b"PK")
            wb = load_workbook(io.BytesIO(exp_xlsx.content))
            assert wb.sheetnames == ["Люди", "Отметки", "Наказания"]
            assert wb["Отметки"].max_row == 2  # заголовок + 1 отметка

            # 10. Экспорт CSV
            exp_csv = await client.get("/api/admin/export/csv?table=checkins", headers=token_headers)
            assert exp_csv.status_code == 200
            csv_text = exp_csv.content.decode("utf-8-sig")
            assert "Устала после учёбы" in csv_text

    asyncio.run(_run())
