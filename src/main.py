"""Точка входа: одновременно запускает FastAPI (Mini App + API + /admin), polling бота и напоминания."""

from __future__ import annotations

import asyncio
import logging
import signal

import uvicorn

from .api import create_app
from .bot import configure_bot_menu, create_bot_and_dispatcher, reminder_loop
from .config import get_settings
from .database import Database
from .owner_db import OwnerDatabase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("unhabit.main")


async def _run_bot_with_retry(
    bot_token: str,
    webapp_url: str,
    db: Database,
    owner_db: OwnerDatabase,
    admin_tg_ids: tuple[int, ...],
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        bot, dp = create_bot_and_dispatcher(
            bot_token,
            webapp_url,
            db,
            admin_tg_ids=admin_tg_ids,
            owner_db=owner_db,
        )
        rem_task: asyncio.Task[None] | None = None
        try:
            me = await bot.get_me()
            logger.info("Telegram-бот запущен: @%s (id=%s)", me.username, me.id)
            await configure_bot_menu(bot, webapp_url)
            rem_task = asyncio.create_task(reminder_loop(bot, db, webapp_url, stop_event))
            await dp.start_polling(bot, handle_signals=False, allowed_updates=dp.resolve_used_update_types())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Ошибка Telegram-бота (повтор через 10с): %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass
        finally:
            if rem_task is not None:
                rem_task.cancel()
                try:
                    await rem_task
                except asyncio.CancelledError:
                    pass
            await bot.session.close()


async def main() -> None:
    settings = get_settings()
    db = Database(settings.db_path, database_url=settings.database_url)
    await db.init()
    db_mode = "PostgreSQL (cloud)" if db.is_postgres else f"SQLite ({settings.db_path})"
    logger.info("База данных готова: %s", db_mode)

    owner_db = OwnerDatabase(settings.owner_db_path)
    sync_info = await owner_db.sync_from_main(db)
    db.set_on_real_change(lambda: owner_db.sync_from_main(db))  # type: ignore[arg-type,return-value]
    logger.info(
        "База владельца синхронизирована: %s (пользователей: %s, отметок: %s)",
        settings.owner_db_path,
        sync_info["users_count"],
        sync_info["checkins_count"],
    )

    app = create_app(settings, db, owner_db=owner_db)
    uv_config = uvicorn.Config(
        app=app,
        host=settings.host,
        port=settings.port,
        log_level="info",
        loop="asyncio",
    )
    server = uvicorn.Server(uv_config)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: (stop_event.set(), setattr(server, "should_exit", True)))
        except NotImplementedError:
            pass

    tasks: list[asyncio.Task[None]] = [asyncio.create_task(server.serve())]
    if settings.bot_token:
        tasks.append(
            asyncio.create_task(
                _run_bot_with_retry(
                    settings.bot_token,
                    settings.webapp_url,
                    db,
                    owner_db,
                    settings.admin_tg_ids,
                    stop_event,
                )
            )
        )
    else:
        logger.warning("BOT_TOKEN пуст — запущен только веб-сервер Mini App")

    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        stop_event.set()
        server.should_exit = True
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc:
                logger.error("Фоновая задача завершилась с ошибкой: %s", exc)
    finally:
        logger.info("UnHabit остановлен")


if __name__ == "__main__":
    asyncio.run(main())
