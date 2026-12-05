import asyncio
import logging
import os
from collections import defaultdict, deque

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command
from aiogram.types import Message
from anthropic import AsyncAnthropic

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tgaibot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
SYSTEM_PROMPT = os.getenv("SYSTEM_PROMPT", "Ты полезный ассистент в Telegram. Отвечай кратко и по делу, на языке пользователя.")
HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
# Пустой список = бот отвечает всем. Иначе только этим user id (через запятую).
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
# Например socks5://127.0.0.1:1080 или http://host:port, если Telegram напрямую недоступен
TG_PROXY = os.getenv("TELEGRAM_PROXY") or None

claude = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
history: dict[int, deque] = defaultdict(lambda: deque(maxlen=HISTORY_LEN))
dp = Dispatcher()


def allowed(msg: Message) -> bool:
    return not ALLOWED or (msg.from_user and msg.from_user.id in ALLOWED)


@dp.message(Command("start"))
async def start(msg: Message):
    if allowed(msg):
        await msg.answer("Привет! Напиши мне что-нибудь. /reset — очистить контекст.")


@dp.message(Command("reset"))
async def reset(msg: Message):
    if allowed(msg):
        history.pop(msg.chat.id, None)
        await msg.answer("Контекст очищен.")


@dp.message(F.text)
async def chat(msg: Message):
    if not allowed(msg):
        return
    h = history[msg.chat.id]
    h.append({"role": "user", "content": msg.text})
    await msg.bot.send_chat_action(msg.chat.id, "typing")
    try:
        # история должна начинаться с user
        messages = list(h)
        while messages and messages[0]["role"] != "user":
            messages.pop(0)
        resp = await claude.messages.create(
            model=MODEL, max_tokens=1500, system=SYSTEM_PROMPT, messages=messages
        )
        text = "".join(b.text for b in resp.content if b.type == "text") or "(пустой ответ)"
    except Exception:
        log.exception("Claude error")
        h.pop()
        await msg.answer("Ошибка при обращении к ИИ, попробуй позже.")
        return
    h.append({"role": "assistant", "content": text})
    for i in range(0, len(text), 4000):  # лимит Telegram 4096
        await msg.answer(text[i : i + 4000])


async def main():
    session = AiohttpSession(proxy=TG_PROXY) if TG_PROXY else None
    bot = Bot(BOT_TOKEN, session=session)
    me = await bot.get_me()
    log.info("Started as @%s", me.username)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
