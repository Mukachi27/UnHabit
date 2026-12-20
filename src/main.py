"""Точка входа: одновременно запускает FastAPI (Mini App + API), polling бота и напоминания."""

from __future__ import annotations

import asyncio
import logging
import signal

import uvicorn

from .api import create_app
from .bot import configure_bot_menu, create_bot_and_dispatcher, reminder_loop
from .config import get_settings
from .database import Database

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("unhabit.main")


async def _run_bot_with_retry(
    bot_token: str,
    webapp_url: str,
    db: Database,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        bot, dp = create_bot_and_dispatcher(bot_token, webapp_url, db)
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
    db = Database(settings.db_path)
    await db.init()
    logger.info("База данных SQLite готова: %s", settings.db_path)

    app = create_app(settings, db)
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
                _run_bot_with_retry(settings.bot_token, settings.webapp_url, db, stop_event)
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
