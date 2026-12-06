"""Запуск через long polling (VPS / Docker / локально)."""
import asyncio
import logging
import os

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

from .core import dp
from . import biz  # noqa: F401  (регистрирует Business-обработчики)
from . import web as webapp

log = logging.getLogger("tgaibot")


async def main():
    proxy = os.getenv("TELEGRAM_PROXY") or None
    session = AiohttpSession(proxy=proxy) if proxy else None
    bot = Bot(os.environ["BOT_TOKEN"], session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    log.info("Started as @%s", (await bot.get_me()).username)
    await bot.delete_webhook(drop_pending_updates=True)
    try:  # Business Mode включаем сами — вручную в @BotFather это делать не нужно
        await bot.set_my_settings(can_connect_to_business=True)
    except Exception as e:
        log.warning("не удалось включить can_connect_to_business (включите в @BotFather → Bot Settings → Business Mode): %s", e)
    await bot.set_my_commands([BotCommand(command="menu", description="Меню и режимы"),
                               BotCommand(command="reset", description="Новый диалог")])
    await webapp.start(int(os.getenv("WEB_PORT", "8080")))  # сервер мини-приложения (внутри контейнера)
    url = os.getenv("WEBAPP_URL")
    if url:  # кнопка «Открыть» вместо стандартной «Menu» слева от поля ввода
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Открыть", web_app=WebAppInfo(url=url)))
        except Exception as e:
            log.warning("не удалось поставить кнопку мини-приложения: %s", e)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
